"""Docker housekeeping: disk usage + prune, command runner, image updates with rollback."""
import asyncio
import datetime
import os
import shlex
import socket
import time
from typing import List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import common, containercfg, db, sensors
from .common import audit, kv_get, kv_set

EXEC_ENABLED = os.environ.get("DOCKMON_EXEC", "0") in ("1", "true", "yes")
READONLY = os.environ.get("DOCKMON_READONLY", "0") in ("1", "true", "yes")
MAX_OUTPUT = 65536
OLD_SUFFIX = "-qw-old"          # temporary name of the previous container while an update is running
_updating = set()                    # refs being updated right now (the sweep must leave their old container alone)


def _fmt(n):
    return int(n or 0)


# ------------------------------------------------------------ disk usage ----
def summarize_df(df):
    imgs = []
    for i in df.get("Images") or []:
        tags = [t for t in (i.get("RepoTags") or []) if t and t != "<none>:<none>"]
        used = int(i.get("Containers") or 0) > 0
        imgs.append({"id": (i.get("Id") or "")[7:19], "name": ", ".join(tags) or "<untagged>", "size": _fmt(i.get("Size")),
                     "used": used, "dangling": not tags})
    vols = []
    for v in df.get("Volumes") or []:
        u = v.get("UsageData") or {}
        vols.append({"name": v.get("Name", ""), "size": max(0, _fmt(u.get("Size"))), "used": int(u.get("RefCount") or 0) > 0})
    ctrs = []
    for c in df.get("Containers") or []:
        ctrs.append({"name": ((c.get("Names") or ["?"])[0] or "?").lstrip("/"), "state": c.get("State", ""), "size": _fmt(c.get("SizeRw")),
                     "image": c.get("Image", "")})
    cache = df.get("BuildCache") or []
    tot = lambda rows, f=lambda r: True: sum(r["size"] for r in rows if f(r))
    return {
        "images": {"count": len(imgs), "size": tot(imgs), "unused": tot(imgs, lambda r: not r["used"]), "dangling": tot(imgs, lambda r: r["dangling"]),
                   "top": sorted(imgs, key=lambda r: -r["size"])[:15]},
        "volumes": {"count": len(vols), "size": tot(vols), "unused": tot(vols, lambda r: not r["used"]),
                    "top": sorted(vols, key=lambda r: -r["size"])[:15]},
        "containers": {"count": len(ctrs), "size": tot(ctrs), "stopped": sum(1 for c in ctrs if c["state"] != "running"),
                       "top": sorted(ctrs, key=lambda r: -r["size"])[:15]},
        "build_cache": {"count": len(cache), "size": sum(_fmt(b.get("Size")) for b in cache)},
    }


class WindowIn(BaseModel):
    days: List[int] = Field(default_factory=list, max_length=7)
    start: str = Field(default="03:00", max_length=5)
    end: str = Field(default="05:00", max_length=5)


class PruneIn(BaseModel):
    what: str
    host: Optional[int] = None
    all_images: bool = False            # False = only dangling (untagged) images


def prune(cl, what, all_images=False):
    if what == "images":
        r = cl.images.prune(filters={"dangling": not all_images})
        return {"removed": len(r.get("ImagesDeleted") or []), "reclaimed": _fmt(r.get("SpaceReclaimed"))}
    if what == "containers":
        r = cl.containers.prune()
        return {"removed": len(r.get("ContainersDeleted") or []), "reclaimed": _fmt(r.get("SpaceReclaimed"))}
    if what == "volumes":
        r = cl.volumes.prune()
        return {"removed": len(r.get("VolumesDeleted") or []), "reclaimed": _fmt(r.get("SpaceReclaimed"))}
    if what == "networks":
        r = cl.networks.prune()
        return {"removed": len(r.get("NetworksDeleted") or []), "reclaimed": 0}
    if what == "builder":
        r = cl.api.prune_builds()
        return {"removed": len(r.get("CachesDeleted") or []), "reclaimed": _fmt(r.get("SpaceReclaimed"))}
    raise HTTPException(400, "what must be images, containers, volumes, networks or builder")


# --------------------------------------------------------------- command ----
class ExecIn(BaseModel):
    cmd: str = Field(min_length=1, max_length=2000)
    user: str = Field(default="", max_length=64)


def run_exec(ref, cmd, user=""):
    argv = shlex.split(cmd)
    if not argv:
        raise ValueError("empty command")
    c = sensors.get_container(ref)
    if c.status != "running":
        raise ValueError(f"the container is {c.status}, start it first")
    kw = {"user": user} if user else {}
    res = c.exec_run(argv, stdout=True, stderr=True, stdin=False, tty=False, **kw)
    out = res.output.decode("utf-8", "replace") if isinstance(res.output, (bytes, bytearray)) else str(res.output)
    truncated = len(out) > MAX_OUTPUT
    return {"exit_code": res.exit_code, "output": out[-MAX_OUTPUT:], "truncated": truncated}


# --------------------------------------------------------------- updates ----
class UpdateError(Exception):
    pass


def _endpoint_cfg(ep, cid):
    keep = {k: ep[k] for k in ("IPAMConfig", "Links", "DriverOpts") if ep.get(k)}
    aliases = [a for a in (ep.get("Aliases") or []) if a and not cid.startswith(a)]
    if aliases:
        keep["Aliases"] = aliases
    return keep


def recreate(cl, old, image_ref, name):
    """Create a new container with the same settings as 'old' but running image_ref. Returns the new container (not started)."""
    a = old.attrs
    body = dict(a.get("Config") or {})
    body["Image"] = image_ref
    host_cfg = dict(a.get("HostConfig") or {})
    body["HostConfig"] = host_cfg
    containercfg.adapt(body, old.id)
    nets = (a.get("NetworkSettings") or {}).get("Networks") or {}
    first = host_cfg.get("NetworkMode")
    if first not in nets:
        first = next(iter(nets), None)
    if first and first not in ("host", "none") and not str(first).startswith("container:"):
        body["NetworkingConfig"] = {"EndpointsConfig": {first: _endpoint_cfg(nets[first], old.id)}}
    res = cl.api._result(cl.api._post_json(cl.api._url("/containers/create"), data=body, params={"name": name}), True)
    new = cl.containers.get(res["Id"])
    for n, ep in nets.items():
        if n == first or n in ("host", "none"):
            continue
        try:
            cl.networks.get(n).connect(new, **{k: v for k, v in (("aliases", _endpoint_cfg(ep, old.id).get("Aliases")),) if v})
        except Exception:
            pass
    return new


def wait_healthy(new, seconds=45, settle=10):
    """True when the new container stays up (and healthy, if it has a health check)."""
    t0 = time.time()
    stable_since = None
    while time.time() - t0 < seconds:
        new.reload()
        st = (new.attrs.get("State") or {})
        status, health = st.get("Status"), (st.get("Health") or {}).get("Status")
        if status == "running" and health != "unhealthy" and int(new.attrs.get("RestartCount") or 0) == 0:
            stable_since = stable_since or time.time()
            if health in (None, "healthy") and time.time() - stable_since >= settle:
                return True, ""
        else:
            stable_since = None
            if status in ("exited", "dead"):
                return False, f"the new container stopped (exit code {st.get('ExitCode')})"
            if health == "unhealthy":
                return False, "the new container is unhealthy"
        time.sleep(1)
    if stable_since:                              # still starting its health check but running: accept
        return True, ""
    return False, "the new container did not become ready in time"


def _remove_container(c, tries=3):
    """Remove a container for good (not its volumes) and check that it is really gone."""
    last = None
    for i in range(tries):
        try:
            c.remove(force=True)
        except Exception as e:
            last = e
        try:
            c.reload()
        except Exception:
            return True                              # not found any more
        time.sleep(1 + i)
    raise UpdateError(f"could not remove the old container {c.name}: {str(last)[:150]}")


def forget_old_devices():
    """Drop devices that were auto-created for a temporary '<name>-qw-old' container."""
    for d in db.q("SELECT id, ext_id FROM devices WHERE source='docker' AND (ext_id LIKE ? OR ext_id LIKE ?)",
                  (f"%{OLD_SUFFIX}", f"%{OLD_SUFFIX}@%")):
        db.x("DELETE FROM devices WHERE id=?", (d["id"],))


def update_container(ref, settle=10, wait=45):
    """Pull the image of a container and recreate it; the old one is removed once the new one works,
    and put back if the new one does not come up."""
    _updating.add(ref)
    try:
        return _update_container(ref, settle, wait)
    finally:
        _updating.discard(ref)
        try:
            forget_old_devices()
        except Exception:
            pass


PULL_WAITS = (5, 15, 40)        # seconds to wait before the 2nd, 3rd and 4th try when a registry says "too many requests"


def is_rate_limit(exc):
    """True for the 429 / toomanyrequests answer of a registry (also seen with lscr.io and ghcr.io)."""
    return getattr(exc, "status_code", None) == 429 or "toomanyrequests" in str(exc).lower() or "too many requests" in str(exc).lower()


def pull_with_retry(pull, image_ref, sleep=time.sleep, waits=PULL_WAITS):
    """Run pull(image_ref); when the registry rate-limits, wait and try again a few times before giving up."""
    for i in range(len(waits) + 1):
        try:
            return pull(image_ref)
        except Exception as e:
            if not is_rate_limit(e):
                raise
            if i == len(waits):
                raise UpdateError(f"the registry keeps answering 'too many requests' for {image_ref} – wait a few minutes and try again") from e
            sleep(waits[i])


def _update_container(ref, settle, wait):
    host, name = sensors.split_ref(ref)
    cl = sensors.docker_action_client(host, 600)
    old = cl.containers.get(name)
    if not host:
        try:
            if old.id.startswith(socket.gethostname()):
                raise UpdateError(f"{common.name()} cannot update the container it runs in")
        except AttributeError:
            pass
    image_ref = (old.attrs.get("Config") or {}).get("Image", "")
    if not image_ref or image_ref.startswith("sha256:") or "@sha256:" in image_ref:
        raise UpdateError("the container uses a pinned image (digest), nothing to update")
    old_image_id = old.attrs.get("Image")
    img = pull_with_retry(cl.images.pull, image_ref)
    img = img[0] if isinstance(img, list) else img
    if img.id == old_image_id:
        return {"updated": False, "message": f"{image_ref} is already the newest image"}
    was_running = old.status == "running"
    backup = f"{name}{OLD_SUFFIX}"
    try:
        cl.containers.get(backup).remove(force=True)
    except Exception:
        pass
    old.rename(backup)
    if was_running:
        old.stop(timeout=30)
    new = None
    try:
        new = recreate(cl, old, image_ref, name)
        if was_running:
            new.start()
            ok, why = wait_healthy(new, wait, settle)
            if not ok:
                raise UpdateError(why)
    except Exception as e:
        # roll back: remove the new container, give the old one its name back and start it again
        try:
            if new is not None:
                new.remove(force=True)
        except Exception:
            pass
        old.rename(name)
        if was_running:
            old.start()
        return {"updated": False, "rolled_back": True, "error": str(e)[:300],
                "message": f"update of {image_ref} failed and was rolled back: {str(e)[:200]}"}
    # the new container works: the old one is deleted, not kept under another name
    try:
        _remove_container(old)
    except UpdateError as e:
        return {"updated": True, "leftover": True,
                "message": f"{image_ref} updated and running, but {str(e)[:200]} (it will be removed automatically later)"}
    return {"updated": True, "message": f"{image_ref} updated and running; the old container was deleted"}


def sweep_old():
    """Clean up after an interrupted update: delete a left-over '<name>-qw-old' when '<name>' runs again,
    or give it its name back when '<name>' is missing. Returns a list of what was done."""
    from . import hosts
    done = []
    targets = [None] + [h["id"] for h in hosts.enabled_hosts()]
    for host in targets:
        try:
            cl = sensors.docker_action_client(host, 60)
            cs = {c.name: c for c in cl.containers.list(all=True)}
        except Exception:
            continue
        for n, c in cs.items():
            if not n.endswith(OLD_SUFFIX):
                continue
            base = n[:-len(OLD_SUFFIX)]
            if not base or sensors.make_ref(base, host) in _updating:
                continue
            cur = cs.get(base)
            try:
                if cur is None:
                    c.rename(base)
                    done.append(f"restored {base}")
                elif cur.status == "running":
                    _remove_container(c)
                    done.append(f"deleted old {n}")
            except Exception as e:
                done.append(f"{n}: {str(e)[:100]}")
    for line in done:
        audit("update cleanup", line, "", who="auto", ip="")
    return done


# ------------------------------------------------------------- scheduled ----
def parse_time(v):
    """'HH:MM' -> minutes since midnight, or None (off/invalid)."""
    try:
        h, m = str(v).split(":")
        h, m = int(h), int(m)
        return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None
    except Exception:
        return None


WINDOW = "window"      # auto_update value: "update whenever a newer image is waiting, but only inside the update window"


def get_window():
    """{'days': [0..6] (Monday = 0), 'start': 'HH:MM', 'end': 'HH:MM'} - the allowed time for automatic updates."""
    days = sorted({int(x) for x in kv_get("upd_window_days", "").split(",") if x.strip().isdigit() and 0 <= int(x) <= 6})
    start, end = kv_get("upd_window_start", "03:00"), kv_get("upd_window_end", "05:00")
    return {"days": days, "start": start if parse_time(start) is not None else "03:00", "end": end if parse_time(end) is not None else "05:00"}


def in_window(now=None):
    """Is `now` inside the update window?  A window may run over midnight (22:00 - 02:00 belongs to the day it started)."""
    now = now or datetime.datetime.now()
    w = get_window()
    a, b, m = parse_time(w["start"]), parse_time(w["end"]), now.hour * 60 + now.minute
    if not w["days"] or a == b:
        return False
    if a < b:
        return now.weekday() in w["days"] and a <= m < b
    if m >= a:
        return now.weekday() in w["days"]
    return (now.weekday() - 1) % 7 in w["days"] and m < b


def update_waiting(device_id):
    r = db.one("SELECT 1 FROM sensors WHERE device_id=? AND type='docker_image' AND enabled=1 AND status='warning' LIMIT 1", (device_id,))
    return bool(r)


def due_updates(now=None):
    """Containers to update now: fixed daily time reached and not done today, or window mode with a newer image waiting inside the window."""
    now = now or datetime.datetime.now()
    today, minute = now.strftime("%Y-%m-%d"), now.hour * 60 + now.minute
    out = []
    for d in db.q("SELECT id, name, ext_id, auto_update FROM devices WHERE source='docker' AND auto_update!='' AND ext_id NOT LIKE '\\_\\_host\\_\\_%' ESCAPE '\\'"):
        if d["auto_update"] == WINDOW:
            if in_window(now) and update_waiting(d["id"]) and kv_get(f"autoupd_{d['id']}") != today:
                out.append(d)
            continue
        t = parse_time(d["auto_update"])
        if t is not None and minute >= t and kv_get(f"autoupd_{d['id']}") != today:
            out.append(d)
    return out


async def run_cleanup():
    forget_old_devices()
    if not READONLY:
        await asyncio.to_thread(sweep_old)


async def run_scheduled(notify_fn, after_fn, now=None):
    for d in due_updates(now):
        kv_set(f"autoupd_{d['id']}", (now or datetime.datetime.now()).strftime("%Y-%m-%d"))
        if READONLY:
            continue
        try:
            res = await asyncio.to_thread(update_container, d["ext_id"])
        except Exception as e:
            res = {"updated": False, "message": f"update failed: {str(e)[:200]}"}
        audit("scheduled update", d["name"], res["message"], who="auto", ip="")
        if res.get("updated") or res.get("rolled_back") or "failed" in res["message"]:
            await notify_fn(d["name"], "Update", res["message"])
        after_fn(d["ext_id"], "update")


# ----------------------------------------------------------------- routes ----
def register(app, after_action):
    """after_action(ref, action) re-checks the sensors and silences alerts, like the buttons do."""

    def _need_write():
        if READONLY:
            raise HTTPException(403, "container actions are disabled (READONLY=1)")

    async def get_update_window():
        w = get_window()
        n = db.one("SELECT COUNT(*) c FROM devices WHERE source='docker' AND auto_update=?", (WINDOW,))["c"]
        return {**w, "containers": n, "open_now": in_window()}

    async def put_update_window(w: WindowIn):
        if parse_time(w.start) is None or parse_time(w.end) is None:
            raise HTTPException(400, "start and end must look like 03:00")
        if w.start == w.end and w.days:
            raise HTTPException(400, "start and end must differ")
        kv_set("upd_window_days", ",".join(str(x) for x in sorted(set(w.days))))
        kv_set("upd_window_start", w.start)
        kv_set("upd_window_end", w.end)
        audit("settings changed", "update window", f"{w.start}-{w.end} on {len(set(w.days))} days")
        return await get_update_window()

    async def docker_df(host: int = 0):
        cl = sensors.docker_action_client(host or None, 120)
        try:
            return summarize_df(await asyncio.to_thread(cl.df))
        except Exception as e:
            raise HTTPException(502, f"Docker error: {e}")

    async def docker_prune(p: PruneIn):
        _need_write()
        cl = sensors.docker_action_client(p.host or None, 300)
        try:
            res = await asyncio.to_thread(prune, cl, p.what, p.all_images)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"Docker error: {e}")
        audit("docker prune", p.what, f"{res['removed']} removed, {res['reclaimed']} bytes" + (" (all images)" if p.all_images else ""))
        return res

    async def container_exec(name: str, b: ExecIn):
        _need_write()
        if not EXEC_ENABLED:
            raise HTTPException(403, "the command runner is switched off. Set EXEC=1 on the container to enable it (admins only).")
        try:
            res = await asyncio.wait_for(asyncio.to_thread(run_exec, name, b.cmd, b.user), timeout=60)
        except asyncio.TimeoutError:
            audit("container exec", name, b.cmd[:200] + " (timed out)")
            raise HTTPException(504, "the command did not finish within 60 seconds")
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(502, f"Docker error: {e}")
        audit("container exec", name, f"{b.cmd[:200]}  (exit {res['exit_code']})")
        return res

    async def container_update(name: str):
        _need_write()
        try:
            res = await asyncio.to_thread(update_container, name)
        except UpdateError as e:
            raise HTTPException(409, str(e))
        except Exception as e:
            raise HTTPException(502, f"Docker error: {e}")
        audit("container update", name, res["message"])
        after_action(name, "update")
        return res

    app.get("/api/docker/update-window")(get_update_window)
    app.put("/api/docker/update-window")(put_update_window)
    app.get("/api/docker/df")(docker_df)
    app.post("/api/docker/prune")(docker_prune)
    app.post("/api/containers/{name}/exec")(container_exec)
    app.post("/api/containers/{name}/update")(container_update)
    return {"df": docker_df, "prune": docker_prune, "exec": container_exec, "update": container_update}
