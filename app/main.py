"""A PRTG-style monitor for Docker, hosts and services."""
import asyncio
import base64
import contextvars
import json
import os
import hashlib
import re
import secrets
import socket
import time
from urllib.parse import quote, urlparse
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, auth, auth_routes, autorestart, backup, common, db, dockerops, dockerwatch, hosts, installers, live, logsearch, maint, notify, oidc, passhash, passkeys, sensors, statuspage, stats, triggers
from . import actionlinks, summary, certdisc, cevents, imageskip, autoexport, notes, probe, quiet, schedules, selfcheck, sla, deps, labelmaint, noise, push_routes, releasenotes, report_routes, snooze, stackops, top, updatecheck
from .common import NAME, TAGLINE, ACCENT, LOGO_URL, BRANDING_DIR, VERSION, audit, ctx as _ctx, hash_token as _hash
from .auth_routes import guard, login, login_mfa, logout, login_page, LoginIn, public_base, add_key, list_keys, del_key, KeyIn  # noqa: F401

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(os.path.dirname(HERE), "static")

AUTODISCOVER = os.environ.get("DOCKMON_AUTODISCOVER", "1") not in ("0", "false", "no")
EXCLUDE = {s.strip() for s in os.environ.get("DOCKMON_EXCLUDE", "").split(",") if s.strip()}
IMAGE_CHECK = os.environ.get("DOCKMON_IMAGE_CHECK", "1") not in ("0", "false", "no")
notify.NAME = NAME
FAIL_RETRIES = int(os.environ.get("DOCKMON_FAIL_RETRIES", "2"))  # fails before "down"
READONLY = os.environ.get("DOCKMON_READONLY", "0") in ("1", "true", "yes")  # disable start/stop/restart
AGENT_DIR = os.path.join(os.path.dirname(HERE), "agent")

STATUSES = ("up", "warning", "down", "paused", "unknown")

net_state = {}          # per-sensor scratch data (previous counters)
_bg_tasks = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


# ------------------------------------------------------------- engine ----
def sensor_out(s):
    s = db.parse_cfg(dict(s))
    s["enabled"] = bool(s["enabled"])
    s["auto"] = bool(s["auto"])
    return s


async def apply_result(s, device, res: sensors.Result):
    """Turn a raw check result into a status, persist it, log + notify on change."""
    now = time.time()
    status, msg, fails = res.status, res.message, s["fails"]
    if res.error:
        fails += 1
        # PRTG-style: first failure is "warning" (partial), repeated failure is "down"
        status = "warning" if fails < FAIL_RETRIES else "down"
    else:
        fails = 0
        if status == "up" and res.value is not None:
            low = s["type"] in sensors.LOWER_IS_WORSE          # days left / battery: low is bad
            hit = lambda lim: lim is not None and (res.value <= lim if low else res.value >= lim)
            word = "below" if low else "above"
            if hit(s["crit"]):
                status, msg = "down", f"{msg} ({word} critical limit {s['crit']:g})"
            elif hit(s["warn"]):
                status, msg = "warning", f"{msg} ({word} warning limit {s['warn']:g})"
    old = s["status"]
    if status == "down" and old != "down" and probe.wanted(s):
        status, msg = await probe.confirm(s, device, msg)           # opt-in: a second place must agree before "down"
    unit = sensors.SENSOR_TYPES.get(s["type"], ("", ""))[1]
    since = s["since"] if status == old and s["since"] else now
    db.x("UPDATE sensors SET status=?, value=?, unit=?, message=?, last_check=?, since=?, fails=? WHERE id=?",
         (status, res.value, unit, msg, now, since, fails, s["id"]))
    db.x("INSERT INTO readings(sensor_id, ts, value, value2, status) VALUES (?,?,?,?,?)",
         (s["id"], now, res.value, res.value2, status))
    live.mark(status != old)
    if status == "up" and old != "up":
        actionlinks.expire_sensor(s["id"])
    mw = maint.active(device["id"], now)
    par = None if mw else parent_down(device)
    if status != old:
        note = f" [maintenance: {mw['name']}]" if mw else (f" [suppressed: {par['name']} is down]" if par else "")
        ev = {"ts": now, "sensor_id": s["id"], "device_name": device["name"],
              "sensor_name": s["name"], "old": old, "new": status, "message": msg, "runbook": s.get("runbook") or ""}
        if status in ("warning", "down"):
            ev["last_note"] = notes.last_line(s["id"])
        db.x("INSERT INTO events(ts, sensor_id, device_name, sensor_name, old, new, message) VALUES (?,?,?,?,?,?,?)",
             (now, s["id"], device["name"], s["name"], old, status, msg + note))
        db.x("UPDATE sensors SET ack_by='', ack_ts=NULL, ack_note='' WHERE id=?", (s["id"],))       # a new state needs a new acknowledgement
        srow = db.one("SELECT snooze_until FROM sensors WHERE id=?", (s["id"],))
        snz = snooze.active(srow["snooze_until"] if srow else None, now)
        if snz and not mw and not par:
            db.x("UPDATE events SET message=message||' [snoozed]' WHERE ts=? AND sensor_id=?", (now, s["id"]))
        # notify: problems always; recovery only when coming back from a problem; never during maintenance or while a parent device is down
        if not mw and not par and not snz and (status in ("warning", "down") or (status == "up" and old in ("warning", "down"))):
            flap = noise.note_change(s["id"], s["name"], now, s.get("flap_limit"))
            if flap == "quiet":
                db.x("UPDATE events SET message=message||' [flapping: alert held back]' WHERE ts=? AND sensor_id=?", (now, s["id"]))
            else:
                if flap == "start":
                    spawn(noise.flap_started(ev))
                spawn(noise.submit(ev, device, {**s, "status": status, "value": res.value, "unit": unit, "message": msg, "since": since}))
    if s["type"] == "docker_status" and device.get("autorestart") and device.get("ext_id"):
        spawn(autorestart.consider(device, status, res.meta, since, restart_container, _notify_info, _audit_auto))


PARENT_TYPES = ("docker_status", "agent_status", "ping", "http", "port", "docker_host")


def _parents_of(did):
    row = db.one("SELECT parent_id, parent_ids FROM devices WHERE id=?", (did,))
    return deps.parents(row) if row else []


def _is_down(pid):
    return bool(db.one("SELECT 1 FROM sensors WHERE device_id=? AND enabled=1 AND status='down' AND type IN (%s) LIMIT 1" % ",".join("?" * len(PARENT_TYPES)),
                       (pid, *PARENT_TYPES)))


def parent_down(device):
    """The device this one depends on (directly or further up, through any of its parents) if its availability sensor is down, else None."""
    pid = deps.down_ancestor(deps.parents(device), _parents_of, _is_down)
    return db.one("SELECT id, name, parent_id FROM devices WHERE id=?", (pid,)) if pid else None


def _audit_auto(action, target, detail=""):
    audit(action, target, detail, who="auto", ip="")       # never blame whoever happened to trigger the check


async def _notify_info(device_name, title, message):
    await notify.dispatch_info(device_name, title, message)


async def restart_container(name):
    await asyncio.to_thread(_container_do, name, "restart")


async def run_sensor(sid):
    s = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    if not s or not s["enabled"]:
        return None
    s = db.parse_cfg(s)
    device = db.one("SELECT * FROM devices WHERE id=?", (s["device_id"],))
    res = await sensors.run_check(s, device, net_state)
    # sensor may have been deleted/paused while the check ran
    cur = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    if not cur or not cur["enabled"]:
        return None
    await apply_result(db.parse_cfg(cur), device, res)
    return db.one("SELECT * FROM sensors WHERE id=?", (sid,))


# ---------------------------------------------------------- discovery ----
DOCKER_DEFAULTS = [             # label, type, warn, crit, interval (s)
    ("Status", "docker_status", None, None, 120),
    ("CPU", "docker_cpu", 80, 95, 60),
    ("Memory", "docker_mem", 80, 95, 120),
    ("Network", "docker_net", None, None, 120),
    ("Image update", "docker_image", None, None, 43200),      # twice a day is plenty (registry rate limits)
]


def ensure_device(source, ext_id, name, host="", host_id=None):
    d = db.one("SELECT * FROM devices WHERE source=? AND ext_id=?", (source, ext_id))
    if d:
        return d["id"], False
    return db.x("INSERT INTO devices(name, host, source, ext_id, created, host_id) VALUES (?,?,?,?,?,?)",
                (name, host, source, ext_id, time.time(), host_id)), True


def ensure_sensor(device_id, key, name, type_, cfg, interval, warn=None, crit=None):
    if db.one("SELECT id FROM sensors WHERE device_id=? AND ext_key=?", (device_id, key)):
        return False
    db.x("INSERT INTO sensors(device_id, name, type, config, interval, warn, crit, auto, ext_key) "
         "VALUES (?,?,?,?,?,?,?,1,?)", (device_id, name, type_, json.dumps(cfg), interval, warn, crit, key))
    return True


async def discover_host(host_id=None, host_name=""):
    """Create devices and sensors for the containers of one Docker engine (the local one or a remote host)."""
    try:
        containers = await asyncio.to_thread(sensors.list_containers_detail, host_id)
    except Exception as e:
        sensors.reset_docker_client(host_id)
        if host_id:
            hosts.set_status(host_id, e)
        return {"ok": False, "error": f"Docker unreachable: {e}", "added": 0}
    if host_id:
        hosts.set_status(host_id, "")
    added = 0
    key = "__host__" if not host_id else f"__host__@{host_id}"
    hid, _ = ensure_device("docker", key, "Docker Host" if not host_id else f"Docker {host_name}", "", host_id)
    added += ensure_sensor(hid, "host", "Docker Engine", "docker_host", {"host_id": host_id} if host_id else {}, 30)
    for c in containers:
        name = c["name"]
        if name in EXCLUDE or name.endswith(dockerops.OLD_SUFFIX):    # the old container of a running update
            continue
        ref = sensors.make_ref(name, host_id)
        did, _ = ensure_device("docker", ref, name, "", host_id)
        url = sensors.traefik_url(c["labels"])
        if url:   # auto-link (e.g. https://traefik.home.jaekle.ch) unless the user set a URL by hand
            db.x("UPDATE devices SET url=? WHERE id=? AND url_auto=1", (url, did))
        labelmaint.sync(did, (c["labels"] or {}).get(labelmaint.LABEL, ""))
        grp = (c["labels"] or {}).get("com.docker.compose.project", "")[:60]
        db.x("UPDATE devices SET grp=? WHERE id=? AND grp!=?", (grp, did, grp))
        for label, type_, warn, crit, interval in DOCKER_DEFAULTS:
            if type_ == "docker_image":
                if not IMAGE_CHECK:
                    continue
                if imageskip.skipped(c["name"], c["labels"], c.get("local")):
                    # built here, or listed as self-built: no registry to compare with. Drop the sensor Quaywatch made earlier.
                    db.x("DELETE FROM sensors WHERE device_id=? AND ext_key='docker_image' AND auto=1", (did,))
                    continue
            added += ensure_sensor(did, type_, label, type_, {"container": ref}, interval, warn, crit)
    return {"ok": True, "containers": len(containers), "added": added}


async def discover():
    res = await discover_host()
    total_added, total_ctr, errors = res.get("added", 0), res.get("containers", 0), {}
    local_ok, local_err = res["ok"], res.get("error", "")
    for h in hosts.enabled_hosts():
        r = await discover_host(h["id"], h["name"])
        total_added += r.get("added", 0)
        total_ctr += r.get("containers", 0)
        if not r["ok"]:
            errors[h["name"]] = r["error"]
    out = {"ok": local_ok, "containers": total_ctr, "added": total_added}
    if not local_ok:
        out["error"] = local_err
    if errors:
        out["host_errors"] = errors
    return out


# ---------------------------------------------------------- scheduler ----
async def scheduler():
    running = set()
    last_discover = last_purge = last_digest = last_clean = 0.0

    async def one_check(sid):
        try:
            await run_sensor(sid)
        except Exception as e:
            print(f"[scheduler] sensor {sid}: {e}", flush=True)
        finally:
            running.discard(sid)

    while True:
        try:
            now = time.time()
            if AUTODISCOVER and now - last_discover > 30:
                last_discover = now
                spawn(discover())
            if now - last_clean > 120:
                last_clean = now
                spawn(dockerops.run_cleanup())
            if now - last_digest > 60:
                last_digest = now
                spawn(alerts.maybe_send_digest())
                spawn(alerts.maybe_send_updates())
                spawn(report_routes.maybe_send())
                spawn(noise.check_stable())
                spawn(dockerops.run_scheduled(_notify_info, _after_action))
                spawn(schedules.run_due(hook_action, _notify_info))
                spawn(asyncio.to_thread(autoexport.maybe_run))
                actionlinks.prune()
            if now - last_purge > 3600:
                last_purge = now
                cutoff = now - common.retention_days() * 86400
                try:
                    stats.rollup(now, common.retention_days())
                except Exception as e:
                    print(f"[history] rollup failed: {e}", flush=True)
                db.x("DELETE FROM readings WHERE ts < ?", (cutoff,))
                db.x("DELETE FROM events WHERE ts < ?", (now - max(common.retention_days(), 90) * 86400,))
                db.x("DELETE FROM sessions WHERE expires < ?", (now,))
                db.x("DELETE FROM audit WHERE ts < ?", (now - 180 * 86400,))
                maint.purge_expired()
            due = db.q("SELECT id FROM sensors WHERE enabled=1 AND "
                       "(last_check IS NULL OR last_check + interval <= ?)", (now,))
            for r in due:
                if r["id"] not in running:
                    running.add(r["id"])
                    spawn(one_check(r["id"]))
        except Exception as e:
            print(f"[scheduler] loop error: {e}", flush=True)
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    db.init()
    notify.NAME = common.name()
    if auth.AUTH_USER and not (auth.AUTH_PASS or auth.AUTH_PASS_HASH):
        print("[auth] USER is set but neither PASS nor PASS_HASH - nobody can sign in!", flush=True)
    auth.ensure_env_user()
    if not auth.auth_enabled():
        print("[auth] WARNING: no accounts are configured - the dashboard is open to everybody. Set USER/PASS or create an administrator under Settings > Users.", flush=True)
    task = asyncio.create_task(scheduler())
    live_task = asyncio.create_task(live.run())
    watch_task = asyncio.create_task(dockerwatch.run())
    yield
    task.cancel()
    live_task.cancel()
    watch_task.cancel()


app = FastAPI(title=NAME, lifespan=lifespan)


@app.websocket("/ws")
async def live_socket(ws: WebSocket):
    """Live "something changed" signals for the new interface (see live.py)."""
    await live.serve(ws)


auth_routes.register(app)
passkeys.register(app)
alerts.register(app)
installers.register(app)
hosts.register(app)
backup.register(app)
report_routes.register(app)
push_routes.register(app)
statuspage.register(app)


# ---------------------------------------------------------------- API ----
class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    host: str = Field(default="", max_length=255)
    url: str = Field(default="", max_length=500)
    tags: str = Field(default="", max_length=300)
    autorestart: bool = False
    ar_max: int = Field(default=3, ge=1, le=20)           # restarts per hour before giving up
    ar_delay: int = Field(default=60, ge=10, le=3600)     # seconds a container must be down first
    parent_id: Optional[int] = None                       # old single parent (still accepted)
    parent_ids: Optional[List[int]] = Field(default=None, max_length=20)   # alerts of this device are muted while any of these is down
    public: bool = False                                  # show on the public status page
    auto_update: str = Field(default="", max_length=6)    # "HH:MM" = pull + recreate every day at that time; "window" = only when a newer image is waiting, inside the update window


class MaintIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    device_id: Optional[int] = None                       # None = all devices
    kind: str = "once"                                    # once | weekly
    start_ts: Optional[float] = None
    end_ts: Optional[float] = None
    days: str = ""
    start_min: Optional[int] = Field(default=None, ge=0, le=1439)
    end_min: Optional[int] = Field(default=None, ge=0, le=1439)
    enabled: bool = True


class MuteIn(BaseModel):
    minutes: int = Field(default=60, ge=1, le=60 * 24 * 30)


class BulkIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=100)
    action: str


RUNBOOK_MAX = 600


def clean_runbook(text):
    """A short 'what to do' note: lines are kept, control characters and blank runs are not."""
    lines = [re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", l).rstrip() for l in str(text or "").replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:RUNBOOK_MAX]


class SensorIn(BaseModel):
    device_id: int
    name: str = Field(min_length=1, max_length=100)
    type: str
    config: dict = {}
    interval: int = Field(default=60, ge=5, le=86400)
    warn: Optional[float] = None
    crit: Optional[float] = None
    runbook: str = Field(default="", max_length=RUNBOOK_MAX)
    flap_limit: Optional[int] = Field(default=None, ge=0, le=50)     # None = the general setting, 0 = never "flapping"


class SensorPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    config: Optional[dict] = None
    interval: Optional[int] = Field(default=None, ge=5, le=86400)
    warn: Optional[float] = None
    crit: Optional[float] = None
    clear_warn: bool = False
    clear_crit: bool = False
    runbook: Optional[str] = Field(default=None, max_length=RUNBOOK_MAX)
    flap_limit: Optional[int] = Field(default=None, ge=0, le=50)
    clear_flap: bool = False


class NotifIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: str
    config: dict = {}
    states: str = "down,warning,up"
    enabled: bool = True


def norm_tags(raw):
    out = []
    for t in str(raw or "").split(","):
        t = re.sub(r"[^\w .:+-]", "", t).strip()[:30]
        if t and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return ",".join(out[:8])


def check_autorestart(d, dev):
    if d.autorestart and not (dev["source"] == "docker" and not str(dev.get("ext_id") or "").startswith("__host__")):
        raise HTTPException(400, "auto-restart only works for Docker containers")


def check_auto_update(d, dev):
    v = (d.auto_update or "").strip()
    if not v:
        return ""
    if v != dockerops.WINDOW and dockerops.parse_time(v) is None:
        raise HTTPException(400, "update time must look like 03:30, or the word window")
    if not (dev["source"] == "docker" and not str(dev.get("ext_id") or "").startswith("__host__")):
        raise HTTPException(400, "scheduled updates only work for Docker containers")
    return v


def check_parents(did, ids):
    """The devices this one depends on: must exist, not be the device itself, and not lead back to it. Returns the cleaned list."""
    out, err = deps.clean(ids, did, lambda i: bool(db.one("SELECT 1 FROM devices WHERE id=?", (i,))), _parents_of)
    if err:
        raise HTTPException(400, err)
    return out


def wanted_parents(d):
    """The parents a DeviceIn asks for: parent_ids when given, else the old single parent_id."""
    return d.parent_ids if d.parent_ids is not None else ([d.parent_id] if d.parent_id else [])


def _parent_cols(ids):
    return (ids[0] if ids else None, deps.dump(ids))


def check_url(url):
    url = (url or "").strip()
    if url and not re.match(r"^https?://[^\s]+$", url):
        raise HTTPException(400, "URL must start with http:// or https://")
    return url


def validate_sensor(type_, cfg, device):
    if type_ not in sensors.SENSOR_TYPES:
        raise HTTPException(400, f"unknown sensor type '{type_}'")
    if type_.startswith("agent_"):
        return
    if type_ == "http" and not str(cfg.get("url", "")).startswith(("http://", "https://")):
        raise HTTPException(400, "HTTP sensor needs a url starting with http:// or https://")
    if type_ == "port":
        try:
            p = int(cfg.get("port"))
            assert 0 < p < 65536
        except Exception:
            raise HTTPException(400, "Port sensor needs a port between 1 and 65535")
    if type_ in ("ping", "port"):
        host = cfg.get("host") or device["host"]
        if not sensors._valid_host(host):
            raise HTTPException(400, "a valid host/IP is required (set it on the sensor or the device)")
    if type_ == "ssl_cert":
        host = cfg.get("host") or device["host"]
        if not sensors._valid_host(host):
            raise HTTPException(400, "SSL sensor needs a host name (set it on the sensor or the device)")
        try:
            assert 0 < int(cfg.get("port") or 443) < 65536
        except Exception:
            raise HTTPException(400, "port must be between 1 and 65535")
    if type_ == "domain_expiry":
        if not (sensors.expiry.clean_domain(cfg.get("domain")) or sensors.expiry.guess_domain(cfg.get("domain") or device["host"])):
            raise HTTPException(400, "Domain sensor needs a domain name like example.com (set it on the sensor)")
    if type_ == "disk_forecast":
        if not str(cfg.get("disk") or "").strip():
            raise HTTPException(400, "Name the disk sensor of this device to forecast (for example: Volume 1)")
    if type_ == "dns":
        import ipaddress
        name = str(cfg.get("name") or "").strip()
        try:
            from . import dnsq
            dnsq.encode_name(name)
        except ValueError:
            raise HTTPException(400, "DNS sensor needs a host name to look up, e.g. example.com")
        rtype = str(cfg.get("rtype") or "A").upper()
        if rtype not in ("A", "AAAA", "CNAME"):
            raise HTTPException(400, "record type must be A, AAAA or CNAME")
        server = str(cfg.get("server") or "").strip()
        if server:
            try:
                ipaddress.ip_address(server)
            except ValueError:
                raise HTTPException(400, "DNS server must be an IP address (blank = the system resolver)")
        elif rtype == "CNAME":
            raise HTTPException(400, "CNAME lookups need a DNS server (the system resolver only gives addresses)")
    if type_ == "inet_quality":
        host = str(cfg.get("host") or "1.1.1.1").strip()
        if not sensors._valid_host(host):
            raise HTTPException(400, "a valid host or IP address is required")
        for k, lo, hi in (("port", 1, 65535), ("count", 3, 20), ("loss_warn", 0, 100), ("loss_down", 0, 100)):
            if cfg.get(k) not in (None, ""):
                try:
                    assert lo <= float(cfg[k]) <= hi
                except Exception:
                    raise HTTPException(400, f"'{k}' must be between {lo} and {hi}")
    if type_ == "docker_log":
        if not str(cfg.get("pattern") or "").strip():
            raise HTTPException(400, "name the text (or regular expression) to look for in the log")
        try:
            sensors._log_matcher(cfg)
        except (ValueError, re.error) as e:
            raise HTTPException(400, f"bad search pattern: {e}")
        try:
            assert 1 <= int(cfg.get("minutes") or 10) <= 1440
        except Exception:
            raise HTTPException(400, "minutes must be between 1 and 1440")
    if type_ == "heartbeat":
        for k, lo, hi in (("every", 1, 10080), ("grace", 0, 10080)):
            try:
                v = float(cfg.get(k, 60 if k == "every" else 5))
                assert lo <= v <= hi
            except Exception:
                raise HTTPException(400, f"heartbeat: '{k}' must be between {lo} and {hi} minutes")
    if type_ in ("docker_status", "docker_cpu", "docker_mem", "docker_net", "docker_image", "docker_log", "docker_event") and not cfg.get("container"):
        raise HTTPException(400, "container name is required")
    if type_ == "docker_event":
        if cfg.get("kind") not in sensors.EVENT_KINDS:
            raise HTTPException(400, "choose what to watch: oom, restarts or image")
        for k, lo, hi in (("minutes", 1, 10080), ("limit", 1, 100)):
            if cfg.get(k) not in (None, ""):
                try:
                    assert lo <= float(cfg[k]) <= hi
                except Exception:
                    raise HTTPException(400, f"'{k}' must be between {lo} and {hi}")
    if type_ == "docker_volume" and not (cfg.get("volume") or "").strip():
        raise HTTPException(400, "volume name is required")
    if type_ == "file_age" and not (cfg.get("path") or "").strip().startswith("/"):
        raise HTTPException(400, "path is required and must be an absolute path inside the container, e.g. /backups")
    if cfg.get("sla_target") not in (None, ""):
        try:
            assert 0 < float(cfg["sla_target"]) < 100
        except Exception:
            raise HTTPException(400, "availability target must be between 0 and 100 percent, for example 99.5")
    nt = cfg.get("notify_to")
    if nt not in (None, "") and not (isinstance(nt, list) and all(isinstance(x, str) for x in nt) and len(nt) <= 50):
        raise HTTPException(400, "notify_to must be a list of notification channel names")


@app.get("/api/health")
async def health():
    return {"ok": True, "time": time.time()}


@app.get("/api/brand")
async def brand():
    return {"name": common.name(), "tagline": common.tagline(), "accent": common.accent(), "logo": _logo_url(), "version": VERSION, "sso": oidc.public_info(), "passkeys": passkeys.AVAILABLE}


@app.get("/api/update")
def update_info():
    """Is a newer Quaywatch version published on GitHub?  (plain def: the lookup may block, FastAPI runs it in a thread)"""
    return updatecheck.status()


@app.post("/api/update/check")
def update_check():
    return updatecheck.status(force=True)


@app.get("/metrics")
async def prometheus():
    """Prometheus scrape endpoint. Use an API key:  Authorization: Bearer dmk_...  (Settings > API keys)."""
    try:
        host = await host_load()
    except Exception:
        host = None
    return Response(stats.metrics_text(VERSION, host), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/api/status")
async def status_summary(group: str = "", device: str = "", limit: int = 20):
    """Small JSON for dashboards (Home Assistant, Homepage ...). Works with a key of access 'only /api/status'."""
    res = summary.build(group, device, limit)
    if (group or device) and not res.pop("matched"):
        raise HTTPException(404, "no such group or device")
    res.pop("matched", None)
    return res


@app.get("/api/uptime")
async def uptime():
    """Availability per status-type sensor over 24 h / 7 d / 30 d."""
    return stats.uptime()


_cpu_prev = None          # (total_jiffies, idle_jiffies, timestamp)
_cpu_last = None          # last computed CPU percent
_ctr_cache = (0.0, None)  # (timestamp, (running, total))


def _read_cpu():
    with open("/proc/stat") as f:
        lines = f.read().splitlines()
    vals = [int(x) for x in lines[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)   # idle + iowait
    cores = sum(1 for ln in lines[1:] if ln.startswith("cpu") and ln[3:4].isdigit())
    return sum(vals), idle, max(cores, 1)


@app.get("/api/host")
async def host_load():
    """Host-wide load for the dashboard dials. /proc is not namespaced for these files,
    so inside the container it shows the Docker host's values."""
    global _cpu_prev, _cpu_last, _ctr_cache
    try:
        total, idle, cores = _read_cpu()
        if _cpu_prev is None:                      # first call: take a short sample
            await asyncio.sleep(0.4)
            t2, i2, _ = _read_cpu()
            if t2 > total:
                _cpu_last = (1 - (i2 - idle) / (t2 - total)) * 100
            total, idle = t2, i2
            _cpu_prev = (total, idle, time.time())
        elif time.time() - _cpu_prev[2] >= 2 and total > _cpu_prev[0]:
            _cpu_last = (1 - (idle - _cpu_prev[1]) / (total - _cpu_prev[0])) * 100
            _cpu_prev = (total, idle, time.time())
        mem = {}
        with open("/proc/meminfo") as f:
            for ln in f:
                k, _, rest = ln.partition(":")
                if k in ("MemTotal", "MemAvailable"):
                    mem[k] = int(rest.split()[0]) * 1024
        load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
    except (OSError, ValueError, IndexError):
        return {"available": False}
    mt, ma = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    now = time.time()
    if now - _ctr_cache[0] > 10:                    # don't hit the Docker API on every poll
        try:
            cs = await asyncio.to_thread(sensors.list_containers)
            _ctr_cache = (now, (sum(1 for _, s in cs if s == "running"), len(cs)))
        except Exception:
            _ctr_cache = (now, None)
    ctr = _ctr_cache[1]
    return {
        "available": True, "cores": cores,
        "cpu": round(max(0.0, min(100.0, _cpu_last)), 1) if _cpu_last is not None else None,
        "mem_total": mt, "mem_used": mt - ma,
        "mem": round((mt - ma) / mt * 100, 1) if mt else None,
        "load": load,
        "containers": {"running": ctr[0], "total": ctr[1]} if ctr else None,
        "limits": get_settings(),
    }


@app.get("/api/overview")
async def overview():
    devs = db.q("SELECT * FROM devices ORDER BY CASE source WHEN 'docker' THEN 1 ELSE 0 END, name COLLATE NOCASE")
    sens = [sensor_out(s) for s in db.q("SELECT * FROM sensors ORDER BY id")]
    by_dev = {}
    counts = {k: 0 for k in STATUSES}
    for s in sens:
        st = "paused" if not s["enabled"] else s["status"]
        counts[st if st in counts else "unknown"] += 1
        by_dev.setdefault(s["device_id"], []).append(s)
    agents = {a["device_id"]: a for a in db.q("SELECT id, device_id, last_seen, report FROM agents")}
    mw = maint.active_map()
    host_names = {h["id"]: h["name"] for h in db.q("SELECT id, name FROM hosts")}
    for d in devs:
        d["host_name"] = host_names.get(d["host_id"]) if d.get("host_id") else None
        d["sensors"] = by_dev.get(d["id"], [])
        w = mw.get(d["id"]) or mw.get(None)
        d["maint"] = {"name": w["name"], "until": w["end_ts"] if w["kind"] == "once" else None, "auto": bool(w["auto"])} if w else None
        d["autorestart"] = bool(d["autorestart"])
        d["parent_ids"] = deps.parents(d)
        a = agents.get(d["id"])
        if a:
            try:
                rep_ = json.loads(a["report"] or "{}")
            except ValueError:
                rep_ = {}
            d["agent"] = {"id": a["id"], "last_seen": a["last_seen"], "hostname": rep_.get("hostname"),
                          "os": rep_.get("os"), "version": rep_.get("agent_version"), "cores": rep_.get("cores")}
    return {"counts": counts, "devices": devs, "time": time.time(), "readonly": READONLY, "version": VERSION,
            "auth": auth.auth_enabled(), "user": _ctx.get()[0], "role": common.role_ctx.get(), "name": common.name(), "tagline": common.tagline(), "accent": common.accent(), "logo": _logo_url(),
            "tz": time.strftime("%Z (UTC%z)"), "server_time": time.strftime("%H:%M"),
            "types": {k: {"label": v[0], "unit": v[1], "manual": v[2], "low": k in sensors.LOWER_IS_WORSE}
                      for k, v in sensors.SENSOR_TYPES.items()}}


@app.post("/api/devices")
async def add_device(d: DeviceIn):
    url = check_url(d.url)
    if d.autorestart:
        raise HTTPException(400, "auto-restart only works for Docker containers")
    pcols = _parent_cols(check_parents(None, wanted_parents(d)))
    did = db.x("INSERT INTO devices(name, host, source, created, url, url_auto, tags, parent_id, parent_ids, public) VALUES (?,?, 'manual', ?, ?, ?, ?, ?, ?, ?)",
               (d.name.strip(), d.host.strip(), time.time(), url, 0 if url else 1, norm_tags(d.tags), *pcols, int(d.public)))
    audit("device added", d.name.strip())
    return db.one("SELECT * FROM devices WHERE id=?", (did,))


@app.put("/api/devices/{did}")
async def edit_device(did: int, d: DeviceIn):
    old = db.one("SELECT * FROM devices WHERE id=?", (did,))
    if not old:
        raise HTTPException(404, "device not found")
    url = check_url(d.url)
    check_autorestart(d, old)
    # an emptied URL goes back to auto-detection; an unchanged one keeps its current mode
    auto = 1 if not url else (old["url_auto"] if url == old["url"] else 0)
    pcols = _parent_cols(check_parents(did, wanted_parents(d)))
    au = check_auto_update(d, old)
    db.x("UPDATE devices SET name=?, host=?, url=?, url_auto=?, tags=?, autorestart=?, ar_max=?, ar_delay=?, parent_id=?, parent_ids=?, public=?, auto_update=? WHERE id=?",
         (d.name.strip(), d.host.strip(), url, auto, norm_tags(d.tags), int(d.autorestart), d.ar_max, d.ar_delay, *pcols, int(d.public), au, did))
    audit("device edited", d.name.strip(), "auto-restart " + ("on" if d.autorestart else "off"))
    return db.one("SELECT * FROM devices WHERE id=?", (did,))


class DevBulkIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=300)
    action: str
    value: str = Field(default="", max_length=300)


@app.post("/api/devices/bulk")
async def devices_bulk(b: DevBulkIn):
    """Manage page: one change for many devices (monitoring on/off, tags, status page, auto-restart, update time, mute, delete)."""
    actions = ("pause", "resume", "tag_add", "tag_remove", "public", "unpublic", "autorestart_on", "autorestart_off", "update_at", "mute", "unmute", "parent", "parent_add", "delete")
    if b.action not in actions:
        raise HTTPException(400, "unknown action")
    devs = [d for d in (db.one("SELECT * FROM devices WHERE id=?", (i,)) for i in dict.fromkeys(b.ids)) if d]
    if not devs:
        raise HTTPException(404, "no such devices")
    done, skipped = 0, []
    tag = norm_tags(b.value)
    if b.action in ("tag_add", "tag_remove") and not tag:
        raise HTTPException(400, "enter a tag")
    if b.action == "update_at" and b.value and b.value.strip() != dockerops.WINDOW and dockerops.parse_time(b.value) is None:
        raise HTTPException(400, "update time must look like 03:30, the word window, or empty (= off)")
    mins = 0
    if b.action == "mute":
        try:
            mins = int(b.value)
            assert 1 <= mins <= 43200
        except Exception:
            raise HTTPException(400, "minutes must be between 1 and 43200")
    pid = None
    if b.action in ("parent", "parent_add"):
        pid = int(b.value) if b.value.strip().isdigit() else None
        if b.action == "parent_add" and pid is None:
            raise HTTPException(400, "choose the device to add")
    for d in devs:
        is_ctr = d["source"] == "docker" and not str(d["ext_id"] or "").startswith("__host__")
        if b.action == "pause":
            db.x("UPDATE sensors SET enabled=0, status='paused', message='Paused by user', since=? WHERE device_id=? AND enabled=1", (time.time(), d["id"]))
        elif b.action == "resume":
            db.x("UPDATE sensors SET enabled=1, status='unknown', last_check=NULL, fails=0, message='Resumed' WHERE device_id=? AND enabled=0", (d["id"],))
        elif b.action in ("tag_add", "tag_remove"):
            cur = [t for t in str(d["tags"] or "").split(",") if t.strip()]
            cur = cur + [tag] if b.action == "tag_add" and tag.lower() not in [t.lower() for t in cur] else [t for t in cur if b.action != "tag_remove" or t.lower() != tag.lower()]
            db.x("UPDATE devices SET tags=? WHERE id=?", (norm_tags(",".join(cur)), d["id"]))
        elif b.action in ("public", "unpublic"):
            db.x("UPDATE devices SET public=? WHERE id=?", (int(b.action == "public"), d["id"]))
        elif b.action in ("autorestart_on", "autorestart_off"):
            if not is_ctr:
                skipped.append(d["name"]); continue
            db.x("UPDATE devices SET autorestart=? WHERE id=?", (int(b.action == "autorestart_on"), d["id"]))
        elif b.action == "update_at":
            if not is_ctr:
                skipped.append(d["name"]); continue
            db.x("UPDATE devices SET auto_update=? WHERE id=?", (b.value.strip(), d["id"]))
        elif b.action == "mute":
            maint.mute(d["id"], mins * 60, "Muted by user", auto=0)
        elif b.action == "unmute":
            for w in db.q("SELECT * FROM maintenance WHERE device_id=? AND kind='once'", (d["id"],)):
                if maint.window_active(w, time.time()):
                    db.x("DELETE FROM maintenance WHERE id=?", (w["id"],))
        elif b.action in ("parent", "parent_add"):
            want = ([] if pid is None else [pid]) if b.action == "parent" else [*deps.parents(d), pid]
            try:
                ids = check_parents(d["id"], want)
            except HTTPException:
                skipped.append(d["name"]); continue
            db.x("UPDATE devices SET parent_id=?, parent_ids=? WHERE id=?", (*_parent_cols(ids), d["id"]))
        elif b.action == "delete":
            db.x("DELETE FROM devices WHERE id=?", (d["id"],))
        done += 1
    audit("bulk " + b.action, f"{done} devices", b.value[:100])
    return {"ok": done, "skipped": skipped}


@app.delete("/api/devices/{did}")
async def del_device(did: int):
    old = db.one("SELECT name FROM devices WHERE id=?", (did,))
    db.x("DELETE FROM devices WHERE id=?", (did,))
    audit("device deleted", old["name"] if old else did)
    return {"ok": True}


@app.post("/api/sensors")
async def add_sensor(s: SensorIn):
    dev = db.one("SELECT * FROM devices WHERE id=?", (s.device_id,))
    if not dev:
        raise HTTPException(404, "device not found")
    if s.type in sensors.SENSOR_TYPES and not sensors.SENSOR_TYPES[s.type][2]:
        raise HTTPException(400, f"'{s.type}' sensors are created automatically")
    validate_sensor(s.type, s.config, dev)
    sid = db.x("INSERT INTO sensors(device_id, name, type, config, interval, warn, crit, unit, runbook, flap_limit) VALUES (?,?,?,?,?,?,?,?,?,?)",
               (s.device_id, s.name.strip(), s.type, json.dumps(s.config), s.interval, s.warn, s.crit,
                sensors.SENSOR_TYPES[s.type][1], clean_runbook(s.runbook), s.flap_limit))
    audit("sensor added", f"{dev['name']} / {s.name.strip()}", s.type)
    return sensor_out(db.one("SELECT * FROM sensors WHERE id=?", (sid,)))


class CertAddIn(BaseModel):
    device_ids: List[int] = Field(default_factory=list, max_length=200)


@app.get("/api/cert-discovery")
async def cert_discovery():
    """Devices with an https address (Traefik labels or set by hand) that have no SSL certificate sensor for it yet."""
    return {"candidates": certdisc.candidates()}


@app.post("/api/cert-discovery")
async def cert_discovery_add(b: CertAddIn):
    """Adds an SSL certificate sensor (21 / 7 days warning) for each chosen candidate."""
    wanted, added = set(b.device_ids), []
    for c in certdisc.candidates():
        if c["device_id"] not in wanted:
            continue
        sid = db.x("INSERT INTO sensors(device_id, name, type, config, interval, warn, crit, unit) VALUES (?,?,?,?,?,?,?,?)",
                   (c["device_id"], "SSL certificate", "ssl_cert", json.dumps({"host": c["host"], "port": c["port"]}), certdisc.DEFAULTS["interval"],
                    certdisc.DEFAULTS["warn"], certdisc.DEFAULTS["crit"], sensors.SENSOR_TYPES["ssl_cert"][1]))
        audit("sensor added", f"{c['device']} / SSL certificate", f"discovered {c['host']}:{c['port']}")
        added.append({"sensor_id": sid, "device": c["device"], "host": c["host"], "port": c["port"]})
    return {"added": added}


@app.get("/api/sensors/{sid}")
async def get_sensor(sid: int):
    s = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "sensor not found")
    return sensor_out(s)


@app.put("/api/sensors/{sid}")
async def edit_sensor(sid: int, p: SensorPatch):
    s = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "sensor not found")
    s = db.parse_cfg(s)
    dev = db.one("SELECT * FROM devices WHERE id=?", (s["device_id"],))
    cfg = p.config if p.config is not None else s["config"]
    validate_sensor(s["type"], cfg, dev)
    warn = None if p.clear_warn else (p.warn if p.warn is not None else s["warn"])
    crit = None if p.clear_crit else (p.crit if p.crit is not None else s["crit"])
    runbook = s["runbook"] if p.runbook is None else clean_runbook(p.runbook)
    flap = None if p.clear_flap else (p.flap_limit if p.flap_limit is not None else s["flap_limit"])
    db.x("UPDATE sensors SET name=?, config=?, interval=?, warn=?, crit=?, runbook=?, flap_limit=?, last_check=NULL WHERE id=?",
         ((p.name or s["name"]).strip(), json.dumps(cfg), p.interval or s["interval"], warn, crit, runbook, flap, sid))
    audit("sensor edited", f"{dev['name']} / {s['name']}")
    return sensor_out(db.one("SELECT * FROM sensors WHERE id=?", (sid,)))


@app.delete("/api/sensors/{sid}")
async def del_sensor(sid: int):
    old = db.one("SELECT name FROM sensors WHERE id=?", (sid,))
    db.x("DELETE FROM sensors WHERE id=?", (sid,))
    audit("sensor deleted", old["name"] if old else sid)
    return {"ok": True}


@app.post("/api/sensors/{sid}/pause")
async def pause_sensor(sid: int):
    db.x("UPDATE sensors SET enabled=0, status='paused', message='Paused by user', since=? WHERE id=?",
         (time.time(), sid))
    return {"ok": True}


@app.post("/api/sensors/{sid}/resume")
async def resume_sensor(sid: int):
    db.x("UPDATE sensors SET enabled=1, status='unknown', last_check=NULL, fails=0, message='Resumed' WHERE id=?",
         (sid,))
    return {"ok": True}


@app.post("/api/sensors/{sid}/check")
async def check_now(sid: int):
    s = await run_sensor(sid)
    if s is None:
        raise HTTPException(404, "sensor not found or paused")
    return sensor_out(s)


RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400, "365d": 365 * 86400}


@app.get("/api/history")
async def history_batch(ids: str = "", range: str = "1h"):
    """History of several sensors in one request (graph overview)."""
    out = {}
    for part in [p for p in ids.split(",") if p.strip().isdigit()][:60]:
        out[part.strip()] = await history(int(part), range)
    return out


@app.get("/api/sensors/{sid}/history")
async def history(sid: int, range: str = "1h"):
    if range not in RANGES:
        raise HTTPException(400, f"range must be one of {', '.join(RANGES)}")
    span = RANGES[range]
    now = time.time()
    bucket = max(1, span // 240)
    if span > common.retention_days() * 86400:          # older than the raw readings: hourly averages + the recent raw part
        return {"range": range, "from": now - span, "to": now, "bucket": bucket, "points": stats.history_points(sid, span, now, bucket)}
    rows = db.q(
        "SELECT CAST(ts/? AS INTEGER)*? AS t, AVG(value) AS v, MAX(value) AS vmax, AVG(value2) AS v2, "
        "MAX(CASE status WHEN 'down' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END) AS r "
        "FROM readings WHERE sensor_id=? AND ts>=? GROUP BY t ORDER BY t",
        (bucket, bucket, sid, now - span))
    return {"range": range, "from": now - span, "to": now, "bucket": bucket, "points": rows}


COMPARE = {"previous": None, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}


@app.get("/api/sensors/{sid}/compare")
async def compare_history(sid: int, range: str = "24h", against: str = "previous"):
    """The same sensor over two periods of equal length, for example this week and the week before."""
    if range not in RANGES:
        raise HTTPException(400, f"range must be one of {', '.join(RANGES)}")
    if against not in COMPARE:
        raise HTTPException(400, f"against must be one of {', '.join(COMPARE)}")
    if not db.one("SELECT 1 FROM sensors WHERE id=?", (sid,)):
        raise HTTPException(404, "sensor not found")
    span = RANGES[range]
    offset = COMPARE[against] or span
    if offset < span:
        raise HTTPException(400, "the earlier period would overlap: choose a shorter range or compare with 'previous'")
    now = time.time()
    bucket = max(1, span // 240)
    cur = stats.window_points(sid, now - span, None, bucket)
    ref = stats.window_points(sid, now - span - offset, now - offset, bucket)
    return {"range": range, "against": against, "offset": offset, "from": now - span, "to": now, "bucket": bucket,
            "current": {"points": cur, "summary": stats.summarize(cur)}, "reference": {"points": ref, "summary": stats.summarize(ref)}}


@app.get("/api/devices/{did}/timeline")
async def device_timeline(did: int, limit: int = 100):
    """Everything that happened to one device, newest first: sensor status changes and Docker's own events."""
    d = db.one("SELECT * FROM devices WHERE id=?", (did,))
    if not d:
        raise HTTPException(404, "device not found")
    limit = max(1, min(limit, 500))
    out = []
    for e in db.q("SELECT e.* FROM events e JOIN sensors s ON s.id=e.sensor_id WHERE s.device_id=? ORDER BY e.ts DESC LIMIT ?", (did, limit)):
        out.append({"ts": e["ts"], "kind": "status", "title": f"{e['sensor_name']}: {e['old'] or '?'} → {e['new']}", "text": e["message"] or "", "tone": e["new"]})
    if d["source"] == "docker" and d["ext_id"]:
        words = {"oom": ("Killed: out of memory", "down"), "die": ("Stopped", "warning"), "start": ("Started", "up"), "restart": ("Restarted", "up"),
                 "stop": ("Stop requested", "warning"), "destroy": ("Removed", "down"), "unhealthy": ("Health check failing", "down"),
                 "healthy": ("Health check passing", "up"), "image_changed": ("Image changed", "warning")}
        for e in cevents.timeline(d["ext_id"], limit):
            title, tone = words.get(e["action"], (e["action"], "up"))
            out.append({"ts": e["ts"], "kind": "docker", "title": title, "text": e["detail"], "tone": tone})
    out.sort(key=lambda x: -x["ts"])
    return out[:limit]


@app.get("/api/events")
async def events(limit: int = 100, sensor_id: Optional[int] = None, q: str = "", state: str = ""):
    limit = max(1, min(limit, 1000))
    where, args = [], []
    if sensor_id:
        where.append("sensor_id=?"); args.append(sensor_id)
    if state in ("up", "warning", "down"):
        where.append("new=?"); args.append(state)
    if q.strip():
        like = "%" + q.strip().replace("%", "").replace("_", "") + "%"
        where.append("(device_name LIKE ? OR sensor_name LIKE ? OR message LIKE ?)"); args += [like, like, like]
    sql = "SELECT * FROM events" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts DESC LIMIT ?"
    return db.q(sql, (*args, limit))


@app.get("/api/audit")
async def audit_log(limit: int = 200, q: str = ""):
    limit = max(1, min(limit, 1000))
    if q.strip():
        like = "%" + q.strip().replace("%", "").replace("_", "") + "%"
        return db.q("SELECT * FROM audit WHERE action LIKE ? OR target LIKE ? OR detail LIKE ? OR user LIKE ? ORDER BY ts DESC LIMIT ?",
                    (like, like, like, like, limit))
    return db.q("SELECT * FROM audit ORDER BY ts DESC LIMIT ?", (limit,))


@app.get("/api/audit/export")
async def audit_export(fmt: str = "csv", days: int = 90, q: str = ""):
    """The audit log as a file download (csv or json), newest first, at most 50 000 rows."""
    from . import auditexport
    if fmt not in ("csv", "json"):
        raise HTTPException(400, "fmt must be csv or json")
    since = time.time() - max(1, min(days, 3650)) * 86400
    sql, args = "SELECT * FROM audit WHERE ts>=?", [since]
    if q.strip():
        like = "%" + q.strip().replace("%", "").replace("_", "") + "%"
        sql += " AND (action LIKE ? OR target LIKE ? OR detail LIKE ? OR user LIKE ?)"
        args += [like] * 4
    rows = db.q(sql + " ORDER BY ts DESC LIMIT 50000", tuple(args))
    audit("audit log exported", fmt, f"{len(rows)} rows")
    body = auditexport.to_csv(rows) if fmt == "csv" else auditexport.to_json(rows)
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(body, media_type="text/csv; charset=utf-8" if fmt == "csv" else "application/json",
                    headers={"Content-Disposition": f'attachment; filename="{common.name().lower()}-audit-{stamp}.{fmt}"', "Cache-Control": "no-store"})


@app.post("/api/discover")
async def discover_now():
    return await discover()


# ---------------------------------------------------------- containers ----
def _own_container(c):
    """True if c is the container Quaywatch itself runs in (hostname == short container id)."""
    try:
        return c.id.startswith(socket.gethostname())
    except Exception:
        return False


def _docker_error(e):
    try:
        import docker
        if isinstance(e, docker.errors.NotFound):
            return HTTPException(404, "container not found")
    except ImportError:
        pass
    return HTTPException(502, f"Docker error: {e}")


def _container_do(name, action):
    host, cname = sensors.split_ref(name)
    c = sensors.docker_action_client(host).containers.get(cname)
    if action != "start" and not host and _own_container(c):
        raise PermissionError(f"{common.name()} cannot stop or restart itself from its own UI")
    if action == "start":
        c.start()
    elif action == "stop":
        c.stop(timeout=20)
    else:
        c.restart(timeout=20)
    c.reload()
    return c.status


def _after_action(name, action):
    dev = db.one("SELECT id FROM devices WHERE source='docker' AND ext_id=?", (name,))
    if dev:   # re-check this container's sensors right away
        db.x("UPDATE sensors SET last_check=NULL WHERE device_id=? AND enabled=1", (dev["id"],))
        # you did this on purpose: no alerts and no auto-restart while it is stopped / restarting
        maint.unmute_auto(dev["id"])
        if action == "stop":
            maint.mute(dev["id"], 30 * 86400, f"Stopped via {common.name()}")
        elif action == "restart":
            maint.mute(dev["id"], 120, f"Restarting via {common.name()}")
        elif action == "update":
            maint.mute(dev["id"], 300, f"Updating via {common.name()}")
    sensors._stats_cache.pop(name, None)
    audit("container " + action, name)


def _check_action(action):
    if READONLY:
        raise HTTPException(403, "container actions are disabled (READONLY=1)")
    if action not in ("start", "stop", "restart"):
        raise HTTPException(400, "action must be start, stop or restart")


async def hook_action(ref, action):
    """Used by webhooks: same effect as pressing the button."""
    if READONLY:
        raise HTTPException(403, "container actions are disabled (READONLY=1)")
    if action == "update":
        res = await asyncio.to_thread(dockerops.update_container, ref)
        _after_action(ref, "update")
        return res["message"]
    _check_action(action)
    status = await asyncio.to_thread(_container_do, ref, action)
    _after_action(ref, action)
    return status


triggers.register(app, hook_action)
actionlinks.register(app, hook_action, lambda sid, note: alerts.ack_sensor(sid, alerts.AckIn(note=note)), READONLY)
schedules.register(app, hook_action, _notify_info)
probe.register(app)
quiet.register(app)
selfcheck.register(app)
notes.register(app)
sla.register(app)
autoexport.register(app)
dockerops.register(app, _after_action)


@app.post("/api/containers/bulk")
async def container_bulk(b: BulkIn):
    """Start/stop/restart several containers; one failure does not stop the rest."""
    _check_action(b.action)
    results = []
    for name in dict.fromkeys(b.names):
        try:
            status = await asyncio.to_thread(_container_do, name, b.action)
            _after_action(name, b.action)
            results.append({"name": name, "ok": True, "status": status})
        except PermissionError as e:
            results.append({"name": name, "ok": False, "error": str(e)})
        except Exception as e:
            results.append({"name": name, "ok": False, "error": _docker_error(e).detail})
    return {"results": results, "ok": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"])}


@app.post("/api/containers/{name}/{action}")
async def container_action(name: str, action: str):
    _check_action(action)
    try:
        status = await asyncio.to_thread(_container_do, name, action)
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise _docker_error(e)
    _after_action(name, action)
    return {"ok": True, "status": status}


@app.post("/api/stacks/{stack}/{action}")
async def stack_action(stack: str, action: str):
    """Start, stop, restart or update every container of a stack in dependency order (parent device first; stop goes backwards)."""
    if READONLY:
        raise HTTPException(403, "container actions are disabled (READONLY=1)")
    if action not in stackops.ACTIONS:
        raise HTTPException(400, "action must be start, stop, restart or update")
    devs = [dict(d) for d in db.q("SELECT id, name, parent_id, parent_ids, ext_id FROM devices WHERE source='docker' AND grp=? AND ext_id IS NOT NULL", (stack,))]
    if not devs:
        raise HTTPException(404, "no containers in this stack")
    results, skip = [], set()
    for step, dev in stackops.plan(action, devs):
        ref = dev["ext_id"]
        if ref in skip:
            continue
        try:
            if step == "update":
                res = await asyncio.to_thread(dockerops.update_container, ref)
                msg = res["message"]
                ok = not res.get("rolled_back")
            else:
                msg, ok = await asyncio.to_thread(_container_do, ref, step), True
            _after_action(ref, step)
        except PermissionError as e:
            msg, ok = str(e), False
            skip.add(ref)                  # a restart must not try to start what could not be stopped
        except Exception as e:
            msg, ok = getattr(_docker_error(e), "detail", str(e)), False
        results.append({"name": dev["name"], "step": step, "ok": ok, "message": msg})
    audit("stack " + action, stack)
    return {"results": results, "ok": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"])}


_age_cache = {"t": 0.0, "rows": []}


def _image_ages():
    out = []
    for h in [None] + [x["id"] for x in hosts.enabled_hosts()]:
        try:
            cl = sensors.docker_client(h)
            for c in cl.containers.list():
                try:
                    created = c.image.attrs.get("Created")
                except Exception:
                    continue
                days = top.age_days(created)
                if days is not None:
                    out.append({"name": c.name, "ref": sensors.make_ref(c.name, h), "image": (c.attrs.get("Config") or {}).get("Image", ""), "days": days,
                                "unit": "days"})
        except Exception:
            continue
    return sorted(out, key=lambda r: -r["days"])


@app.get("/api/top")
async def top_list(metric: str = "cpu", limit: int = 10):
    """Busiest containers (cpu, mem, net: now and 7-day average) or the oldest images (age)."""
    limit = max(1, min(limit, 50))
    if metric == "age":
        if time.time() - _age_cache["t"] > 600:
            _age_cache["rows"] = await asyncio.to_thread(_image_ages)
            _age_cache["t"] = time.time()
        return {"metric": "age", "rows": _age_cache["rows"][:limit]}
    if metric not in top.METRICS:
        raise HTTPException(400, "metric must be cpu, mem, net or age")
    return {"metric": metric, "rows": await asyncio.to_thread(top.rows, metric, None, limit)}


@app.get("/api/containers/{name}/release-notes")
async def container_release_notes(name: str):
    """Link to the release page of the image a container runs (for the update dialog)."""
    def fetch():
        c = sensors.get_container(name)
        image = (c.attrs.get("Config") or {}).get("Image", "")
        try:
            labels = c.image.labels or {}
        except Exception:
            labels = {}
        return {"image": image, **releasenotes.guess(image, labels)}
    try:
        return await asyncio.to_thread(fetch)
    except Exception as e:
        raise _docker_error(e)


@app.get("/api/containers/{name}/logs")
async def container_logs(name: str, tail: int = 300, timestamps: bool = True):
    tail = max(1, min(tail, 5000))

    def fetch():
        c = sensors.get_container(name)
        return c.logs(tail=tail, timestamps=timestamps, stdout=True, stderr=True).decode("utf-8", "replace")

    try:
        text = await asyncio.to_thread(fetch)
    except Exception as e:
        raise _docker_error(e)
    return {"lines": [ln[:4000] for ln in text.splitlines()[-tail:]], "tail": tail}


@app.get("/api/containers/{name}/info")
async def container_info(name: str):
    def fetch():
        c = sensors.get_container(name)
        a = c.attrs
        st, cfg, ns = a.get("State", {}), a.get("Config", {}), a.get("NetworkSettings", {})
        try:
            img_created = c.image.attrs.get("Created")
        except Exception:
            img_created = None
        ports = set()
        for cport, binds in (ns.get("Ports") or {}).items():
            for b in binds or []:
                ports.add(f"{b.get('HostIp') or '0.0.0.0'}:{b.get('HostPort')} → {cport}")
        return {"image": cfg.get("Image"), "created": a.get("Created"), "started": st.get("StartedAt"),
                "status": st.get("Status"), "restart_count": a.get("RestartCount", 0),
                "ports": sorted(ports), "networks": sorted((ns.get("Networks") or {}).keys()),
                "is_self": _own_container(c), "healthcheck": bool((cfg.get("Healthcheck") or {}).get("Test") not in (None, [], ["NONE"])),
                "exec_enabled": dockerops.EXEC_ENABLED and not READONLY,
                "image_created": img_created, "image_age_days": top.age_days(img_created)}

    try:
        return await asyncio.to_thread(fetch)
    except Exception as e:
        raise _docker_error(e)


@app.get("/api/logsearch")
async def log_search(q: str = "", since: int = 3600, containers: str = "", level: str = "all",
                     limit: int = 500, regex: bool = False):
    """Search the recent logs of several containers at once (newest last)."""
    since = max(60, min(since, 7 * 86400))
    limit = max(1, min(limit, 2000))
    if level not in ("all", "warning", "error"):
        raise HTTPException(400, "level must be all, warning or error")
    try:
        match = logsearch.make_matcher(q, regex)
    except (ValueError, re.error) as e:
        raise HTTPException(400, f"bad search pattern: {e}")
    names = [n.strip() for n in containers.split(",") if n.strip()][:60]
    if not names:
        try:
            names = [n for n, st in await asyncio.to_thread(sensors.list_containers) if st == "running"][:60]
        except Exception as e:
            raise _docker_error(e)
        for h in hosts.enabled_hosts():
            try:
                names += [sensors.make_ref(n, h["id"]) for n, st in await asyncio.to_thread(sensors.list_containers, h["id"]) if st == "running"]
            except Exception:
                pass
        names = names[:60]
    sem = asyncio.Semaphore(6)
    t_from = int(time.time()) - since

    def fetch(name):
        c = sensors.get_container(name)
        raw = c.logs(since=t_from, timestamps=True, tail=3000, stdout=True, stderr=True).decode("utf-8", "replace")
        return logsearch.filter_lines(raw, match, level)

    async def one(name):
        async with sem:
            try:
                return name, await asyncio.to_thread(fetch, name), None
            except Exception as e:
                return name, [], _docker_error(e).detail

    res = await asyncio.gather(*(one(n) for n in names))
    lines, per, errs = [], {}, {}
    for name, ls, err in res:
        per[name] = len(ls)
        if err:
            errs[name] = err
        lines += [{**ln, "container": name} for ln in ls]
    lines.sort(key=lambda x: x["ts"])
    return {"lines": lines[-limit:], "total": len(lines), "truncated": len(lines) > limit, "containers": per, "errors": errs}


# ---------------------------------------------------------- maintenance ----
def check_maint(m: MaintIn):
    if m.device_id is not None and not db.one("SELECT id FROM devices WHERE id=?", (m.device_id,)):
        raise HTTPException(404, "device not found")
    if m.kind == "once":
        if m.start_ts is None or m.end_ts is None or m.end_ts <= m.start_ts:
            raise HTTPException(400, "pick a start and an end time (end after start)")
    elif m.kind == "weekly":
        days = [x for x in m.days.split(",") if x.strip()]
        if not days or any(not x.strip().isdigit() or not 0 <= int(x) <= 6 for x in days):
            raise HTTPException(400, "pick at least one weekday")
        if m.start_min is None or m.end_min is None or m.start_min == m.end_min:
            raise HTTPException(400, "pick a start and an end time of day (they must differ)")
    else:
        raise HTTPException(400, "kind must be once or weekly")


def maint_out(w, now):
    w = dict(w)
    w["enabled"], w["auto"] = bool(w["enabled"]), bool(w["auto"])
    w["active"] = maint.window_active(dict(w, enabled=1 if w["enabled"] else 0), now)
    d = db.one("SELECT name FROM devices WHERE id=?", (w["device_id"],)) if w["device_id"] else None
    w["device_name"] = d["name"] if d else None
    return w


@app.get("/api/maintenance")
async def list_maint():
    now = time.time()
    return [maint_out(w, now) for w in db.q("SELECT * FROM maintenance ORDER BY auto, id DESC")]


@app.post("/api/maintenance")
async def add_maint(m: MaintIn):
    check_maint(m)
    mid = db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts, days, start_min, end_min, enabled) VALUES (?,?,?,?,?,?,?,?,?)",
               (m.name.strip(), m.device_id, m.kind, m.start_ts, m.end_ts, m.days.replace(" ", ""), m.start_min, m.end_min, int(m.enabled)))
    audit("maintenance added", m.name.strip())
    return maint_out(db.one("SELECT * FROM maintenance WHERE id=?", (mid,)), time.time())


@app.put("/api/maintenance/{mid}")
async def edit_maint(mid: int, m: MaintIn):
    if not db.one("SELECT id FROM maintenance WHERE id=?", (mid,)):
        raise HTTPException(404, "maintenance window not found")
    check_maint(m)
    db.x("UPDATE maintenance SET name=?, device_id=?, kind=?, start_ts=?, end_ts=?, days=?, start_min=?, end_min=?, enabled=?, auto=0 WHERE id=?",
         (m.name.strip(), m.device_id, m.kind, m.start_ts, m.end_ts, m.days.replace(" ", ""), m.start_min, m.end_min, int(m.enabled), mid))
    audit("maintenance edited", m.name.strip())
    return maint_out(db.one("SELECT * FROM maintenance WHERE id=?", (mid,)), time.time())


@app.delete("/api/maintenance/{mid}")
async def del_maint(mid: int):
    db.x("DELETE FROM maintenance WHERE id=?", (mid,))
    audit("maintenance deleted", mid)
    return {"ok": True}


@app.post("/api/devices/{did}/mute")
async def mute_device(did: int, b: MuteIn):
    dev = db.one("SELECT name FROM devices WHERE id=?", (did,))
    if not dev:
        raise HTTPException(404, "device not found")
    maint.mute(did, b.minutes * 60, "Muted by user", auto=0)
    audit("muted", dev["name"], f"{b.minutes} min")
    return {"ok": True}


@app.delete("/api/devices/{did}/mute")
async def unmute_device(did: int):
    """End every currently active one-off window of this device (weekly schedules stay)."""
    now = time.time()
    n = 0
    for w in db.q("SELECT * FROM maintenance WHERE device_id=? AND kind='once'", (did,)):
        if maint.window_active(w, now):
            db.x("DELETE FROM maintenance WHERE id=?", (w["id"],))
            n += 1
    audit("unmuted", did)
    return {"ok": True, "ended": n}


# ------------------------------------------------------------- settings ----
SETTING_DEFAULTS = {"cpu_warn": 70.0, "cpu_crit": 90.0, "mem_warn": 70.0, "mem_crit": 90.0,
                    "load_warn": 70.0, "load_crit": 90.0}   # limits for the host dials on the overview


def get_settings():
    out = dict(SETTING_DEFAULTS)
    for r in db.q("SELECT key, value FROM settings"):
        if r["key"] in out:
            try:
                out[r["key"]] = float(r["value"])
            except ValueError:
                pass
    return out


@app.get("/api/general")
async def read_general():
    """Name, look and retention: what is stored in the database, and what docker-compose.yml would give."""
    return {"name": common.kv_get("ui_name"), "tagline": common.kv_get("ui_tagline"), "accent": common.kv_get("ui_accent"),
            "retention_days": common.kv_get("ui_retention_days"), "history_days": common.kv_get("ui_history_days"),
            "flap_changes": common.kv_get("ui_flap_changes"), "flap_minutes": common.kv_get("ui_flap_minutes"), "group_min": common.kv_get("ui_group_min"), "image_skip": common.kv_get("ui_image_skip"),
            "defaults": {"name": common.NAME, "tagline": common.TAGLINE, "accent": common.ACCENT,
                         "retention_days": common._days("-", "RETENTION_DAYS", 30), "history_days": common._days("-", "HISTORY_DAYS", 365),
                         "flap_changes": 6, "flap_minutes": 30, "group_min": 4},
            "in_use": {"name": common.name(), "tagline": common.tagline(), "accent": common.accent(),
                       "retention_days": common.retention_days(), "history_days": common.history_days()}}


@app.put("/api/general")
async def write_general(body: dict):
    """Empty text = remove the override (docker-compose.yml applies again)."""
    out = {}
    for k in ("name", "tagline", "accent", "retention_days", "history_days", "flap_changes", "flap_minutes", "group_min", "image_skip"):
        if k not in body:
            continue
        v = str(body[k] if body[k] is not None else "").strip()
        if k == "image_skip":
            names = imageskip.split(v)
            if len(names) > 200 or any(len(n) > 100 or not re.fullmatch(r"[a-z0-9_.*?@-]+", n) for n in names):
                raise HTTPException(400, "one container name per line: letters, digits and . _ - @, with * or ? as wildcards")
            v = "\n".join(names)
        elif k == "name":
            if v and common.clean_name(v) != v:
                raise HTTPException(400, "the name may only contain letters, digits, spaces and . + - (max. 30)")
        elif k == "tagline":
            if v and common.clean_tagline(v) != v:
                raise HTTPException(400, "the tagline may not contain quotes or < > (max. 80 characters)")
        elif k == "accent":
            if v and not common.clean_accent(v):
                raise HTTPException(400, "the accent colour must look like #2A9DB0")
        else:
            if v:
                try:
                    n = float(v)
                except ValueError:
                    raise HTTPException(400, f"{k.replace('_', ' ')} must be a number")
                lo, hi = {"retention_days": (1, 3650), "history_days": (7, 3650), "flap_changes": (0, 50), "flap_minutes": (5, 240), "group_min": (0, 50)}[k]
                if not lo <= n <= hi:
                    raise HTTPException(400, f"{k.replace('_', ' ')} must be between {lo} and {hi}")
                v = str(int(n)) if n == int(n) else str(n)
        out[k] = v
    for k, v in out.items():
        common.kv_set("ui_" + k, v)
    notify.NAME = common.name()
    audit("settings changed", "general", ", ".join(out))
    return await read_general()


@app.get("/api/settings")
async def read_settings():
    return get_settings()


@app.put("/api/settings")
async def write_settings(body: dict):
    cur = get_settings()
    for k, v in body.items():
        if k not in SETTING_DEFAULTS:
            raise HTTPException(400, f"unknown setting '{k}'")
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{k} must be a number")
        if not 1 <= v <= 100:
            raise HTTPException(400, f"{k} must be between 1 and 100")
        cur[k] = v
    for pre in ("cpu", "mem", "load"):
        if cur[pre + "_warn"] >= cur[pre + "_crit"]:
            raise HTTPException(400, f"{pre}: the warning limit must be below the down limit")
    for k, v in cur.items():
        db.x("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
             (k, str(v)))
    audit("settings changed", "dial limits")
    return cur


# --------------------------------------------------------------- agents ----
class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


def _num(v, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def clean_report(r):
    """Whitelist + coerce an agent report so junk can never reach the database."""
    net = r.get("net") if isinstance(r.get("net"), dict) else {}
    users = r.get("users") if isinstance(r.get("users"), list) else []
    disks = []
    for d in (r.get("disks") if isinstance(r.get("disks"), list) else [])[:32]:
        if not isinstance(d, dict):
            continue
        used, total = _num(d.get("used"), 0), _num(d.get("total"), 0)
        if str(d.get("mount", "")) and total and used is not None:
            disks.append({"mount": str(d["mount"])[:100], "used": used, "total": total})
    raid = []
    for a in (r.get("raid") if isinstance(r.get("raid"), list) else [])[:16]:
        if isinstance(a, dict) and a.get("name"):
            raid.append({"name": str(a["name"])[:40], "level": str(a.get("level") or "")[:20],
                         "state": a.get("state") if a.get("state") in ("ok", "degraded", "rebuilding", "failed") else "failed",
                         "active": int(_num(a.get("active"), 0, 999) or 0), "total": int(_num(a.get("total"), 0, 999) or 0)})
    temps = []
    for t in (r.get("temps") if isinstance(r.get("temps"), list) else [])[:32]:
        c = _num(t.get("c"), -50, 250) if isinstance(t, dict) else None
        if c is not None and t.get("name"):
            temps.append({"name": str(t["name"])[:40], "c": c})
    smart = [{"name": str(x["name"])[:40], "ok": bool(x.get("ok"))} for x in
             (r.get("smart") if isinstance(r.get("smart"), list) else [])[:32] if isinstance(x, dict) and x.get("name")]
    ups = None
    if isinstance(r.get("ups"), dict):
        u = r["ups"]
        ups = {"status": str(u.get("status", ""))[:20], "charge": _num(u.get("charge"), 0, 100),
               "runtime_min": _num(u.get("runtime_min"), 0), "load": _num(u.get("load"), 0, 200)}
    failed = [str(x)[:80] for x in r["failed_units"][:50]] if isinstance(r.get("failed_units"), list) else None
    return {
        "raid": raid, "temps": temps, "smart": smart, "ups": ups, "failed_units": failed,
        "agent_version": str(r.get("agent_version", ""))[:20], "hostname": str(r.get("hostname", ""))[:100],
        "os": str(r.get("os", ""))[:100], "interval": _num(r.get("interval"), 5, 3600) or 30.0,
        "uptime_s": _num(r.get("uptime_s"), 0), "cpu": _num(r.get("cpu"), 0, 100),
        "cores": int(_num(r.get("cores"), 1, 4096) or 1), "mem": _num(r.get("mem"), 0, 100),
        "mem_used": _num(r.get("mem_used"), 0), "mem_total": _num(r.get("mem_total"), 0),
        "load": [x for x in (_num(v, 0) for v in (r.get("load") if isinstance(r.get("load"), list) else [])[:3]) if x is not None],
        "users": [str(u)[:60] for u in users[:50]],
        "net": {"rx_kbs": _num(net.get("rx_kbs"), 0), "tx_kbs": _num(net.get("tx_kbs"), 0)},
        "disks": disks,
    }


def ensure_agent_sensors(a, rep):
    did, cfg = a["device_id"], {"agent_id": a["id"]}
    ensure_sensor(did, "cpu", "CPU", "agent_cpu", cfg, 30, 80, 95)
    ensure_sensor(did, "mem", "Memory", "agent_mem", cfg, 30, 80, 95)
    ensure_sensor(did, "users", "Users", "agent_users", cfg, 30)
    ensure_sensor(did, "net", "Network", "agent_net", cfg, 30)
    for d in rep["disks"]:
        ensure_sensor(did, f"disk:{d['mount']}", f"Disk {d['mount']}", "agent_disk",
                      {**cfg, "mount": d["mount"]}, 60, 80, 90)
    if rep.get("raid"):
        ensure_sensor(did, "raid", "RAID", "agent_raid", cfg, 60)
    if rep.get("temps"):
        ensure_sensor(did, "temp", "Temperature", "agent_temp", cfg, 60, 60, 75)
    if rep.get("smart"):
        ensure_sensor(did, "smart", "Disk health", "agent_smart", cfg, 300)
    if rep.get("ups") is not None:
        ensure_sensor(did, "ups", "UPS", "agent_ups", cfg, 60, 50, 20)         # battery: warn/down when AT OR BELOW
    if rep.get("failed_units") is not None:
        ensure_sensor(did, "services", "Failed services", "agent_services", cfg, 60, 1, 5)
    if rep["hostname"]:
        db.x("UPDATE devices SET host=? WHERE id=? AND host=''", (rep["hostname"], did))


@app.get("/api/agents")
async def list_agents():
    return db.q("SELECT id, name, device_id, last_seen, created FROM agents ORDER BY id")


@app.post("/api/agents")
async def add_agent(a: AgentIn):
    token = secrets.token_urlsafe(32)
    did = db.x("INSERT INTO devices(name, host, source, created) VALUES (?, '', 'agent', ?)",
               (a.name.strip(), time.time()))
    aid = db.x("INSERT INTO agents(name, token_hash, token_enc, device_id, created) VALUES (?,?,?,?,?)",
               (a.name.strip(), _hash(token), common.seal(token), did, time.time()))
    db.x("UPDATE devices SET ext_id=? WHERE id=?", (str(aid), did))
    ensure_sensor(did, "status", "Status", "agent_status", {"agent_id": aid}, 30)
    audit("agent created", a.name.strip())
    return {"id": aid, "device_id": did, "name": a.name.strip(), "token": token}   # token is shown only once


@app.post("/api/agents/{aid}/token")
async def new_agent_token(aid: int):
    if not db.one("SELECT id FROM agents WHERE id=?", (aid,)):
        raise HTTPException(404, "agent not found")
    token = secrets.token_urlsafe(32)
    db.x("UPDATE agents SET token_hash=?, token_enc=? WHERE id=?", (_hash(token), common.seal(token), aid))
    audit("agent token renewed", aid)
    return {"id": aid, "token": token}


@app.delete("/api/agents/{aid}")
async def del_agent(aid: int):
    a = db.one("SELECT device_id FROM agents WHERE id=?", (aid,))
    if a:
        db.x("DELETE FROM devices WHERE id=?", (a["device_id"],))   # cascades to agent + sensors
        audit("agent deleted", aid)
    return {"ok": True}


@app.post("/api/agent/report")
async def agent_report(request: Request):
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    a = db.one("SELECT * FROM agents WHERE token_hash=?", (_hash(token),)) if token else None
    if not a:
        raise HTTPException(401, "invalid agent token")
    raw = await request.body()
    if len(raw) > 65536:
        raise HTTPException(413, "report too large")
    try:
        rep = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "invalid JSON")
    if not isinstance(rep, dict):
        raise HTTPException(400, "report must be a JSON object")
    rep = clean_report(rep)
    db.x("UPDATE agents SET last_seen=?, report=? WHERE id=?", (time.time(), json.dumps(rep), a["id"]))
    ensure_agent_sensors(a, rep)
    db.x("UPDATE sensors SET last_check=NULL WHERE device_id=? AND enabled=1", (a["device_id"],))  # re-evaluate now
    return {"ok": True, "interval": rep["interval"]}


# ------------------------------------------------------ notifications ----
SECRET_FIELDS = ("token", "password", "user_key", "webhook_url")


def notif_out(n):
    n = db.parse_cfg(dict(n))
    n["enabled"] = bool(n["enabled"])
    for secret in SECRET_FIELDS:  # never echo secrets back to the browser
        if n["config"].get(secret):
            n["config"][secret] = "********"
    return n


def check_notif(n: NotifIn):
    if n.type not in notify.NOTIFY_TYPES:
        raise HTTPException(400, f"type must be one of {', '.join(sorted(notify.NOTIFY_TYPES))}")
    bad = [s for s in n.states.split(",") if s.strip() not in ("up", "warning", "down")]
    if bad:
        raise HTTPException(400, "states must be a comma list of up, warning, down")


@app.get("/api/notifications")
async def list_notifs():
    return [notif_out(n) for n in db.q("SELECT * FROM notifications ORDER BY id")]


@app.post("/api/notifications")
async def add_notif(n: NotifIn):
    check_notif(n)
    nid = db.x("INSERT INTO notifications(name, type, config, states, enabled) VALUES (?,?,?,?,?)",
               (n.name.strip(), n.type, json.dumps(n.config), n.states.replace(" ", ""), int(n.enabled)))
    audit("notification added", n.name.strip(), n.type)
    return notif_out(db.one("SELECT * FROM notifications WHERE id=?", (nid,)))


@app.put("/api/notifications/{nid}")
async def edit_notif(nid: int, n: NotifIn):
    check_notif(n)
    old = db.one("SELECT * FROM notifications WHERE id=?", (nid,))
    if not old:
        raise HTTPException(404, "notification not found")
    old = db.parse_cfg(old)
    cfg = dict(n.config)
    for secret in SECRET_FIELDS:  # keep stored secret if the UI sent the mask back
        if cfg.get(secret) == "********":
            cfg[secret] = old["config"].get(secret, "")
    db.x("UPDATE notifications SET name=?, type=?, config=?, states=?, enabled=? WHERE id=?",
         (n.name.strip(), n.type, json.dumps(cfg), n.states.replace(" ", ""), int(n.enabled), nid))
    audit("notification edited", n.name.strip())
    return notif_out(db.one("SELECT * FROM notifications WHERE id=?", (nid,)))


@app.delete("/api/notifications/{nid}")
async def del_notif(nid: int):
    db.x("DELETE FROM notifications WHERE id=?", (nid,))
    audit("notification deleted", nid)
    return {"ok": True}


@app.post("/api/notifications/{nid}/test")
async def test_notif(nid: int):
    n = db.one("SELECT * FROM notifications WHERE id=?", (nid,))
    if not n:
        raise HTTPException(404, "notification not found")
    ev = {"ts": time.time(), "sensor_id": 0, "device_name": common.name(), "sensor_name": "Test",
          "old": "up", "new": "down", "message": "This is a test notification."}
    try:
        await notify.send(db.parse_cfg(n), ev)
    except Exception as e:
        raise HTTPException(502, f"delivery failed: {e}")
    return {"ok": True}


# ------------------------------------------------------------- static ----
WEB_DIST = os.path.join(os.path.dirname(HERE), "web", "dist")      # the new React interface (built in the Docker image)


@app.get("/")
async def index():
    page = os.path.join(WEB_DIST, "index.html")
    if not os.path.isfile(page):          # the image was built without the interface (web/dist is missing)
        return HTMLResponse("<h1>The interface is missing</h1><p>Rebuild the image: docker compose build --no-cache</p>", status_code=503)
    with open(page, encoding="utf-8") as f:
        html = f.read().replace("{{NAME}}", common.name())
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon_ico():
    return FileResponse(os.path.join(STATIC, "favicon-32.png"), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/manifest.webmanifest")
async def manifest():
    body = {"name": common.name(), "short_name": common.name(), "description": f"{common.name()} - {common.tagline()}", "start_url": "/",
            "scope": "/", "display": "standalone", "background_color": "#0f1319", "theme_color": "#0f1319",
            "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
                      {"src": "/static/favicon.svg", "sizes": "any", "type": "image/svg+xml"}]}
    return Response(json.dumps(body), media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


SW_JS = ("// Makes the page installable and shows push notifications. It deliberately caches nothing: a monitor must always show live data.\n"
         "self.addEventListener('install', () => self.skipWaiting());\n"
         "self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));\n"
         "self.addEventListener('fetch', () => {});\n"
         "self.addEventListener('push', e => {\n"
         "  let d = {}; try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : '' }; }\n"
         "  e.waitUntil(self.registration.showNotification(d.title || 'Alert', { body: d.body || '', tag: d.tag || 'alert', renotify: d.state !== 'up',\n"
         "    icon: '/static/icon-192.png', badge: '/static/favicon-32.png', data: { url: d.url || '/' } }));\n"
         "});\n"
         "self.addEventListener('notificationclick', e => {\n"
         "  e.notification.close();\n"
         "  const url = new URL((e.notification.data && e.notification.data.url) || '/', self.location.origin).href;\n"
         "  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {\n"
         "    for (const c of list) { if ('focus' in c) { c.navigate(url).catch(() => undefined); return c.focus(); } }\n"
         "    return self.clients.openWindow(url);\n"
         "  }));\n"
         "});\n")


@app.get("/sw.js")
async def service_worker():
    return Response(SW_JS, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


BRAND_FILES = {"favicon.svg", "favicon-32.png", "apple-touch-icon.png", "icon-192.png", "icon-512.png", "logo-mark.svg", "logo.svg"}
_tpl_cache = {}


def _logo_url():
    """Header/login logo: LOGO_URL, else logo.svg from the branding folder, else the built-in mark."""
    if LOGO_URL:
        return LOGO_URL
    if os.path.isfile(os.path.join(BRANDING_DIR, "logo.svg")):
        return "/static/logo.svg"
    return "/static/logo-mark.svg"


@app.get("/static/{fn:path}")
async def static_file(fn: str):
    """Static files. Text pages/scripts get {{NAME}} replaced by the configured name; files in the branding folder win."""
    base = os.path.basename(fn)
    if fn == base and base in BRAND_FILES:
        alt = os.path.join(BRANDING_DIR, base)
        if os.path.isfile(alt):
            return FileResponse(alt, headers={"Cache-Control": "no-cache"})
    full = os.path.realpath(os.path.join(STATIC, fn))
    if not full.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(full):
        raise HTTPException(404, "not found")
    if full.endswith((".js", ".html")):
        mt = os.path.getmtime(full)
        hit = _tpl_cache.get(full)
        if not hit or hit[0] != mt or hit[2] != common.name():
            with open(full, encoding="utf-8") as f:
                hit = (mt, f.read().replace("{{NAME}}", common.name()), common.name())
            _tpl_cache[full] = hit
        return Response(hit[1], media_type="text/javascript" if full.endswith(".js") else "text/html", headers={"Cache-Control": "no-cache"})
    return FileResponse(full, headers={"Cache-Control": "no-cache"})


if os.path.isdir(os.path.join(WEB_DIST, "assets")):   # hashed file names: safe to cache for a long time
    app.mount("/assets", StaticFiles(directory=os.path.join(WEB_DIST, "assets")), name="assets")
_OLD_AGENT_NAMES = {"dockmon-agent.py": "quaywatch-agent.py", "dockmon-agent.ps1": "quaywatch-agent.ps1"}


@app.get("/agent/{fn}")
async def _agent_old_names(fn: str):
    """Agents and scripts from before the rename still ask for dockmon-agent.*: serve the renamed file."""
    new = _OLD_AGENT_NAMES.get(fn)
    path = os.path.join(AGENT_DIR, new) if new else ""
    if not new or not os.path.isfile(path):
        raise HTTPException(404, "not found")
    return FileResponse(path)


if os.path.isdir(AGENT_DIR):   # agent files are public on purpose (no secrets) so `curl | sh` works
    app.mount("/agent", StaticFiles(directory=AGENT_DIR), name="agent")
