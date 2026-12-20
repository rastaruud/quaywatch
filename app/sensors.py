"""Sensor implementations. Each check returns a Result."""
import asyncio
import json
import os
import re
import socket
import ssl
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import httpx

from . import cevents, db, dnsq, expiry, logsearch, netq

SENSOR_TYPES = {
    # key: (label, unit, can be added by hand)
    "ping": ("Ping", "ms", True),
    "http": ("HTTP", "ms", True),
    "port": ("TCP Port", "ms", True),
    "docker_host": ("Docker Host", "running", False),
    "docker_status": ("Container Status", "", True),
    "docker_cpu": ("Container CPU", "%", True),
    "docker_mem": ("Container Memory", "%", True),
    "docker_net": ("Container Network", "kB/s", True),
    "docker_image": ("Image update", "", True),
    "ssl_cert": ("SSL certificate", "days", True),
    "heartbeat": ("Heartbeat (cron job check-in)", "min", True),
    "domain_expiry": ("Domain expiry", "days", True),
    "disk_forecast": ("Disk full forecast", "days", True),
    "dns": ("DNS lookup", "ms", True),
    "inet_quality": ("Internet quality", "ms", True),
    "docker_log": ("Log pattern", "matches", True),
    "docker_event": ("Container event (OOM, restarts, image change)", "events", True),
    "docker_volume": ("Volume size", "GB", True),
    "file_age": ("Backup age (newest file in a folder)", "h", True),
    "agent_status": ("Agent Status", "", False),
    "agent_cpu": ("Agent CPU", "%", False),
    "agent_mem": ("Agent Memory", "%", False),
    "agent_disk": ("Agent Disk", "%", False),
    "agent_users": ("Agent Users", "", False),
    "agent_net": ("Agent Network", "kB/s", False),
    "agent_raid": ("Agent RAID", "", False),
    "agent_temp": ("Agent Temperature", "°C", False),
    "agent_smart": ("Agent Disk health", "", False),
    "agent_ups": ("Agent UPS", "%", False),
    "agent_services": ("Agent Failed services", "", False),
}
# for these a LOW value is bad (days left, battery charge): warn/crit mean "at or below"
LOWER_IS_WORSE = {"ssl_cert", "agent_ups", "domain_expiry", "disk_forecast"}

HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._:-]*[A-Za-z0-9])?$")


@dataclass
class Result:
    status: str = "up"          # up | warning | down | paused | unknown
    value: Optional[float] = None
    message: str = ""
    error: bool = False         # check itself failed -> retry logic applies
    value2: Optional[float] = None  # second series (network: outgoing kB/s)
    meta: Optional[dict] = None     # extra facts for the engine (e.g. container state for auto-restart)


# ---------------------------------------------------------------- docker ----
_clients = {}
_stats_cache = {}
_stats_locks = {}


def split_ref(ref):
    """Container reference -> (host_id or None, container name). Remote containers are 'name@<host id>'."""
    name, sep, h = (ref or "").rpartition("@")
    if sep and h.isdigit() and name:
        return int(h), name
    return None, ref or ""


def make_ref(name, host_id=None):
    return f"{name}@{host_id}" if host_id else name


def docker_client(host=None):
    c = _clients.get(host or 0)
    if c is None:
        from . import hosts
        c = _clients[host or 0] = hosts.make_client(host, 10)
    return c


def reset_docker_client(host=None):
    if host is None:
        _clients.clear()
    else:
        _clients.pop(host, None)


def get_container(ref):
    host, name = split_ref(ref)
    return docker_client(host).containers.get(name)


def list_containers(host=None):
    return [(c.name, c.status) for c in docker_client(host).containers.list(all=True)]


def list_containers_detail(host=None):
    """Containers with labels (used for Traefik URL detection)."""
    out = []
    for c in docker_client(host).containers.list(all=True):
        try:
            labels = c.labels
        except Exception:
            labels = {}
        out.append({"name": c.name, "status": c.status, "labels": labels, "local": _built_here(c)})
    return out


_local_cache = {}      # image id -> True when the image has no registry digest


def _built_here(c):
    """True for an image that was built on this host (or loaded from a file): it has no registry digest to compare with."""
    try:
        iid = c.attrs.get("Image") or ""
        if iid not in _local_cache:
            _local_cache[iid] = not (c.image.attrs.get("RepoDigests") or [])
            if len(_local_cache) > 2000:
                _local_cache.clear()
        return _local_cache[iid]
    except Exception:
        return False


def docker_action_client(host=None, timeout=60):
    """Separate client with a long timeout: stop/restart can take 10-20 s."""
    from . import hosts
    return hosts.make_client(host, timeout)


_HOST_RULE = re.compile(r"Host\(`([^`]+)`")


def traefik_url(labels):
    """First Host(`...`) router rule of a container's Traefik labels -> https://host."""
    for key in sorted(labels or {}):
        m = re.match(r"traefik\.http\.routers\.([^.]+)\.rule$", key)
        if not m:
            continue
        h = _HOST_RULE.search(labels[key] or "")
        if not h:
            continue
        r = m.group(1)
        eps = labels.get(f"traefik.http.routers.{r}.entrypoints", "")
        tls = any(k.startswith(f"traefik.http.routers.{r}.tls") for k in labels)
        scheme = "https" if tls or "websecure" in eps or "https" in eps else "http"
        return f"{scheme}://{h.group(1)}"
    return ""


def calc_cpu(st):
    """CPU percent from a docker stats sample (needs precpu_stats)."""
    cpu = st.get("cpu_stats", {})
    pre = st.get("precpu_stats", {})
    cpu_delta = cpu.get("cpu_usage", {}).get("total_usage", 0) - pre.get("cpu_usage", {}).get("total_usage", 0)
    sys_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
    ncpu = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage") or []) or 1
    if sys_delta > 0 and cpu_delta >= 0:
        return cpu_delta / sys_delta * ncpu * 100.0
    return 0.0


def calc_mem(st):
    """(used_bytes, limit_bytes) excluding page cache."""
    m = st.get("memory_stats", {})
    usage = m.get("usage", 0)
    s = m.get("stats", {})
    cache = s.get("inactive_file", s.get("total_inactive_file", s.get("cache", 0)))
    return max(usage - cache, 0), m.get("limit", 0)


def calc_net(st):
    rx = tx = 0
    for n in (st.get("networks") or {}).values():
        rx += n.get("rx_bytes", 0)
        tx += n.get("tx_bytes", 0)
    return rx, tx


def _fetch_stats(name):
    c = get_container(name)
    gen = c.stats(stream=True, decode=True)
    try:
        next(gen)
        return next(gen)
    finally:
        try:
            gen.close()
        except Exception:
            pass


async def get_stats(name):
    """One shared stats sample per container, reused by cpu/mem/net sensors."""
    lock = _stats_locks.setdefault(name, asyncio.Lock())
    async with lock:
        hit = _stats_cache.get(name)
        if hit and time.time() - hit[0] < 5:
            return hit[1]
        st = await asyncio.to_thread(_fetch_stats, name)
        _stats_cache[name] = (time.time(), st)
        return st


def _fmt_dur(sec):
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


_restart_hist = {}      # container -> [(ts, RestartCount)]
LOOP_WINDOW, LOOP_LIMIT = 600, 3


def restart_delta(name, count, now=None):
    """How many times Docker restarted this container within the last 10 minutes (restart-loop detection)."""
    now = now or time.time()
    h = _restart_hist.setdefault(name, [])
    if h and count < h[-1][1]:      # container was recreated -> counter reset
        h.clear()
    h.append((now, count))
    while len(h) > 1 and h[1][0] < now - LOOP_WINDOW:
        h.pop(0)
    return count - h[0][1]


def _container_state(name):
    return get_container(name).attrs


async def check_docker_host(sensor, cfg, state):
    try:
        containers = await asyncio.to_thread(list_containers, cfg.get("host_id"))
    except Exception as e:
        return Result("down", None, f"Docker unreachable: {e}", error=True)
    running = sum(1 for _, s in containers if s == "running")
    return Result("up", float(running), f"{running} running / {len(containers)} total")


async def check_docker_status(sensor, cfg, state):
    import docker
    name = cfg.get("container", "")
    try:
        attrs = await asyncio.to_thread(_container_state, name)
    except docker.errors.NotFound:
        return Result("down", None, "Container not found")
    except Exception as e:
        return Result("down", None, f"Docker unreachable: {e}", error=True)
    st = attrs.get("State", {})
    status = st.get("Status", "unknown")
    health = (st.get("Health") or {}).get("Status")
    restarts = attrs.get("RestartCount", 0)
    extra = f", {restarts} restarts" if restarts else ""
    code = st.get("ExitCode")
    meta = {"state": status, "exit_code": code, "health": health}
    loop = restart_delta(name, restarts)
    if status == "running":
        try:
            started = datetime.strptime(st["StartedAt"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            up = f"up {_fmt_dur((datetime.now(timezone.utc) - started).total_seconds())}"
        except Exception:
            up = "running"
        if health == "unhealthy":
            return Result("down", 0.0, f"running but unhealthy ({up}){extra}", meta=meta)
        if loop >= LOOP_LIMIT:
            return Result("warning", 1.0, f"restart loop: {loop} restarts in 10 min ({up}){extra}", meta=meta)
        if health == "starting":
            return Result("warning", 1.0, f"health check starting ({up}){extra}", meta=meta)
        h = f", {health}" if health else ""
        return Result("up", 1.0, f"{up}{h}{extra}", meta=meta)
    if status == "paused":
        return Result("paused", None, "container paused", meta=meta)
    if status == "restarting":
        if loop >= LOOP_LIMIT:
            return Result("down", 0.0, f"restart loop: {loop} restarts in 10 min{extra} (exit code {code})", meta=meta)
        return Result("warning", None, f"restarting{extra}", meta=meta)
    if status == "created":
        return Result("down", 0.0, "created, never started", meta=meta)
    down = ""
    try:
        fin = st.get("FinishedAt", "")
        if fin and not fin.startswith("0001"):
            t = datetime.strptime(fin[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            down = f"down for {_fmt_dur((datetime.now(timezone.utc) - t).total_seconds())} "
    except Exception:
        pass
    return Result("down", 0.0, f"{down or status + ' '}(exit code {code}){extra}", meta=meta)


async def _stats_sensor(cfg, fn):
    import docker
    name = cfg.get("container", "")
    try:
        attrs = await asyncio.to_thread(_container_state, name)
    except docker.errors.NotFound:
        return None, Result("unknown", None, "Container not found")
    except Exception as e:
        return None, Result("down", None, f"Docker unreachable: {e}", error=True)
    if attrs.get("State", {}).get("Status") != "running":
        return None, Result("unknown", None, f"Container is {attrs['State'].get('Status')}")
    try:
        st = await get_stats(name)
    except Exception as e:
        return None, Result("down", None, f"stats failed: {e}", error=True)
    return st, None


async def check_docker_cpu(sensor, cfg, state):
    st, err = await _stats_sensor(cfg, calc_cpu)
    if err:
        return err
    pct = calc_cpu(st)
    return Result("up", round(pct, 2), f"{pct:.1f}% CPU")


async def check_docker_mem(sensor, cfg, state):
    st, err = await _stats_sensor(cfg, calc_mem)
    if err:
        return err
    used, limit = calc_mem(st)
    mib = used / 1048576
    if limit <= 0:
        return Result("up", round(mib, 1), f"{mib:.0f} MiB")
    pct = used / limit * 100
    return Result("up", round(pct, 2), f"{mib:.0f} MiB of {limit / 1048576:.0f} MiB ({pct:.1f}%)")


async def check_docker_net(sensor, cfg, state):
    st, err = await _stats_sensor(cfg, calc_net)
    if err:
        return err
    rx, tx = calc_net(st)
    now = time.time()
    prev = state.get(sensor["id"])
    state[sensor["id"]] = (now, rx, tx)
    if not prev or now <= prev[0] or rx < prev[1] or tx < prev[2]:
        return Result("up", None, "calculating...")
    dt = now - prev[0]
    rxs, txs = (rx - prev[1]) / dt / 1024, (tx - prev[2]) / dt / 1024
    return Result("up", round(rxs + txs, 2), f"in {rxs:.1f} kB/s, out {txs:.1f} kB/s", value2=round(txs, 2))


def _image_state(name):
    """Compare the image a container runs with what the registry currently serves for its tag."""
    c = get_container(name)
    ref = (c.attrs.get("Config") or {}).get("Image", "")
    if not ref or ref.startswith("sha256:") or "@sha256:" in ref:
        return "pinned", ref, ""
    try:
        local = {d.split("@", 1)[-1] for d in (c.image.attrs.get("RepoDigests") or [])}
    except Exception:
        return "noimage", ref, ""
    if not local:
        return "local", ref, ""
    remote = docker_action_client(split_ref(name)[0], 45).images.get_registry_data(ref).id
    return ("current" if remote in local else "update"), ref, remote


async def check_docker_image(sensor, cfg, state):
    import docker
    name = cfg.get("container", "")
    try:
        kind, ref, remote = await asyncio.to_thread(_image_state, name)
    except docker.errors.NotFound:
        return Result("unknown", None, "Container not found")
    except Exception as e:                       # registry unreachable, rate limited, private image, ...
        return Result("unknown", None, f"could not check the registry: {str(e)[:150]}")
    if kind == "update":
        return Result("warning", 1.0, f"newer image available for {ref}")
    if kind == "current":
        return Result("up", 0.0, f"up to date ({ref})")
    if kind == "local":
        return Result("unknown", None, f"{ref}: built locally, no registry to compare with")
    if kind == "pinned":
        return Result("unknown", None, "image is pinned by digest, nothing to compare")
    return Result("unknown", None, "image no longer present on this host")


# ---------------------------------------------------- container events ----
EVENT_KINDS = {"oom": "killed for running out of memory", "restarts": "restart loop", "image": "image changed"}
EVENT_DEFAULT_MIN = {"oom": 1440, "restarts": 10, "image": 1440}


def _ago(sec):
    return "just now" if sec < 60 else f"{_fmt_dur(sec)} ago"


def event_window(cfg, kind):
    try:
        v = float(cfg.get("minutes") or EVENT_DEFAULT_MIN[kind])
    except (TypeError, ValueError):
        v = EVENT_DEFAULT_MIN[kind]
    return max(1.0, min(v, 10080.0))


def _inspect_facts(ref):
    """Facts only `inspect` knows: was the last run OOM-killed, which image id is running."""
    c = get_container(ref)
    st = c.attrs.get("State") or {}
    return {"oom": bool(st.get("OOMKilled")), "finished": st.get("FinishedAt", ""), "image_id": c.attrs.get("Image", ""),
            "image_ref": (c.attrs.get("Config") or {}).get("Image", "")}


async def check_docker_event(sensor, cfg, state):
    import docker
    ref = cfg.get("container", "")
    kind = cfg.get("kind") if cfg.get("kind") in EVENT_KINDS else "oom"
    host, name = cevents.split(ref)
    window = event_window(cfg, kind) * 60
    now = time.time()
    try:
        facts = await asyncio.to_thread(_inspect_facts, ref)
    except docker.errors.NotFound:
        return Result("unknown", None, "Container not found")
    except Exception as e:
        return Result("down", None, f"Docker unreachable: {e}", error=True)
    label = EVENT_KINDS[kind]
    span = _fmt_dur(window)
    if kind == "oom":
        if facts["oom"] and facts["finished"] and not facts["finished"].startswith("0001"):   # missed by the event stream
            cevents.record_once(host, name, "oom", f"last run ended at {facts['finished'][:19]}Z")
        hits = cevents.since(host, name, window, ["oom"], now)
        if hits:
            return Result("down", float(len(hits)), f"killed for running out of memory {len(hits)}× in the last {span} (last {_ago(now - hits[0]['ts'])}): raise the memory limit or find the leak")
        return Result("up", 0.0, f"no memory kills in the last {span}")
    if kind == "restarts":
        try:
            limit = max(1, min(int(float(cfg.get("limit") or 3)), 100))
        except (TypeError, ValueError):
            limit = 3
        hits = cevents.since(host, name, window, ["start"], now)
        n = len(hits)
        if n >= 2 * limit:
            return Result("down", float(n), f"restart loop: started {n}× in the last {span}")
        if n >= limit:
            return Result("warning", float(n), f"restarting often: started {n}× in the last {span} (limit {limit})")
        return Result("up", float(n), f"{n} start(s) in the last {span} (limit {limit})")
    # image
    cur = facts["image_id"]
    prev = cevents.last(host, name, "image")
    if not prev:
        cevents.record(host, name, "image", cur, now)
    elif prev["detail"] != cur:
        cevents.record(host, name, "image_changed", f"{prev['detail'][7:19]} → {cur[7:19]} ({facts['image_ref']})", now)
        cevents.record(host, name, "image", cur, now)
    hits = cevents.since(host, name, window, ["image_changed"], now)
    if hits:
        return Result("warning", float(len(hits)), f"image changed {_ago(now - hits[0]['ts'])}: {hits[0]['detail']}")
    return Result("up", 0.0, f"same image for the last {span} ({facts['image_ref'] or 'unknown'})")


# ----------------------------------------------------------- volume size ----
_vol_cache = {}      # host id -> (time, {volume name: bytes})
VOL_TTL = 600


def _volume_sizes(host_id):
    """Sizes of all volumes of one engine. One call serves every volume sensor of that host for 10 minutes."""
    hit = _vol_cache.get(host_id or 0)
    if hit and time.time() - hit[0] < VOL_TTL:
        return hit[1]
    client = docker_action_client(host_id or None, 120)
    try:
        try:
            data = client.api._result(client.api._get(client.api._url("/system/df"), params={"type": "volume"}), True)   # engine 25+: volumes only, fast
        except Exception:
            data = client.df()
    finally:
        try:
            client.close()
        except Exception:
            pass
    out = {}
    for v in (data.get("Volumes") or []):
        size = ((v.get("UsageData") or {}).get("Size"))
        out[v.get("Name", "")] = size if isinstance(size, (int, float)) else -1
    _vol_cache[host_id or 0] = (time.time(), out)
    return out


async def check_docker_volume(sensor, cfg, state):
    ref = (cfg.get("volume") or "").strip()
    host, name = cevents.split(ref)
    if not name:
        return Result("down", None, "no volume name", error=True)
    try:
        sizes = await asyncio.to_thread(_volume_sizes, host)
    except Exception as e:
        return Result("unknown", None, f"could not read volume sizes: {str(e)[:150]}")
    if name not in sizes:
        return Result("unknown", None, f"volume '{name}' not found on this host")
    b = sizes[name]
    if b < 0:
        return Result("unknown", None, "the engine did not report a size for this volume")
    gb = b / 1e9
    txt = f"{gb:.2f} GB" if gb >= 1 else f"{b / 1e6:.0f} MB"
    return Result("up", round(gb, 3), f"{txt} used")


def newest_file(path, pattern="*", limit=20000):
    """(mtime, name, size, count) of the newest file below path (or of path itself when it is a file); None when there is none."""
    import fnmatch
    if os.path.isfile(path):
        st = os.stat(path)
        return st.st_mtime, os.path.basename(path), st.st_size, 1
    best, n = None, 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            if not fnmatch.fnmatch(f, pattern or "*"):
                continue
            try:
                st = os.stat(os.path.join(root, f))
            except OSError:
                continue
            n += 1
            if best is None or st.st_mtime > best[0]:
                best = (st.st_mtime, f, st.st_size)
            if n >= limit:
                break
    return (*best, n) if best else None


async def check_file_age(sensor, cfg, state):
    """The newest file in a folder (mounted into Quaywatch) must not be older than the limits: a backup that stopped running."""
    path, pattern = (cfg.get("path") or "").strip(), (cfg.get("pattern") or "*").strip() or "*"
    if not path:
        return Result("down", None, "no path", error=True)
    if not os.path.exists(path):
        return Result("down", None, f"{path} does not exist here (is the folder mounted into the Quaywatch container?)")
    try:
        found = await asyncio.to_thread(newest_file, path, pattern)
    except OSError as e:
        return Result("unknown", None, f"could not read {path}: {str(e)[:120]}")
    if not found:
        return Result("down", None, f"no file matching {pattern} in {path}")
    mtime, name, size, n = found
    hours = max(0.0, (time.time() - mtime) / 3600)
    age = f"{hours * 60:.0f} min" if hours < 1 else f"{hours:.1f} h" if hours < 48 else f"{hours / 24:.1f} days"
    sz = f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{size} bytes"
    return Result("up", round(hours, 2), f"newest: {name} ({sz}), {age} old")


# ------------------------------------------------------------- heartbeat ----
async def check_heartbeat(sensor, cfg, state):
    """A job pings /api/heartbeat/<token> when it runs; silence for longer than 'every' (+ 'grace') minutes is a problem."""
    every = max(1.0, float(cfg.get("every") or 60))
    grace = max(0.0, float(cfg.get("grace") if cfg.get("grace") is not None else 5))
    row = db.one("SELECT last_ts, fail, msg FROM heartbeats WHERE sensor_id=?", (sensor["id"],))
    if not row:
        return Result("unknown", None, "waiting for the first ping")
    mins = (time.time() - row["last_ts"]) / 60
    if row["fail"]:
        return Result("down", round(mins, 1), "the job reported a failure" + (f": {row['msg']}" if row["msg"] else ""))
    ago = f"{mins:.0f} min ago" if mins >= 1 else "just now"
    if mins <= every:
        return Result("up", round(mins, 1), f"last ping {ago}")
    if mins <= every + grace:
        return Result("warning", round(mins, 1), f"late: last ping {ago} (expected every {every:g} min)")
    return Result("down", round(mins, 1), f"no ping for {mins:.0f} min (expected every {every:g} min)")


# ------------------------------------------------------------------- ssl ----
def _decode_unverified(der):
    """Parse a certificate we could not validate (expired / self-signed) just to read its dates."""
    pem = ssl.DER_cert_to_PEM_cert(der)
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(pem)
        path = f.name
    try:
        return ssl._ssl._test_decode_cert(path)       # stdlib helper, stable for years
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _cert_fetch(host, port, verify, sni=None):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=8) as sock:
        with ctx.wrap_socket(sock, server_hostname=sni or host) as ss:
            cert = ss.getpeercert()
            return cert or _decode_unverified(ss.getpeercert(binary_form=True))


def _cert_days(cert, now=None):
    exp = ssl.cert_time_to_seconds(cert["notAfter"])
    return (exp - (now or time.time())) / 86400.0


def _cn(cert):
    for rdn in cert.get("subject", ()):
        for k, v in rdn:
            if k == "commonName":
                return v
    return ""


def _ssl_target(cfg):
    host, port = cfg.get("host", ""), int(cfg.get("port") or 443)
    return host, port


async def check_ssl_cert(sensor, cfg, state):
    host, port = _ssl_target(cfg)
    if not _valid_host(host):
        return Result("down", None, f"invalid host '{host}'", error=True)
    verify = cfg.get("verify", True) is not False
    try:
        cert = await asyncio.to_thread(_cert_fetch, host, port, verify)
    except ssl.SSLCertVerificationError as e:
        # chain/hostname invalid or expired: still read the dates so the sensor shows how long it has been wrong
        try:
            cert = await asyncio.to_thread(_cert_fetch, host, port, False)
            d = _cert_days(cert)
            why = (e.verify_message or str(e))[:90]
            return Result("down", round(d, 1), f"certificate not valid: {why} ({'expired ' + str(int(-d)) + ' d ago' if d < 0 else str(int(d)) + ' d left'})")
        except Exception:
            return Result("down", None, f"certificate not valid: {(e.verify_message or str(e))[:120]}", error=True)
    except (OSError, ssl.SSLError) as e:
        return Result("down", None, f"{type(e).__name__}: {e}"[:200], error=True)
    d = _cert_days(cert)
    who = _cn(cert)
    if d < 0:
        return Result("down", round(d, 1), f"certificate {who} expired {int(-d)} days ago")
    return Result("up", round(d, 1), f"{who or host}: valid for {int(d)} more days (until {datetime.fromtimestamp(ssl.cert_time_to_seconds(cert['notAfter']), timezone.utc):%Y-%m-%d})")


# ------------------------------------------------------- domain expiry ----
def _domain_target(cfg, device_host=""):
    return expiry.clean_domain(cfg.get("domain")) or expiry.guess_domain(cfg.get("domain") or device_host)


async def check_domain_expiry(sensor, cfg, state):
    domain = _domain_target(cfg, cfg.get("_host", ""))
    if not domain:
        return Result("down", None, "no valid domain name (set it on the sensor, e.g. example.com)", error=True)
    try:
        doc = await asyncio.to_thread(expiry.fetch_rdap, domain)
    except ValueError as e:
        return Result("unknown", None, str(e)[:200])
    except OSError as e:
        return Result("unknown", None, f"registry not reachable: {e}"[:200], error=True)
    ts = expiry.parse_rdap_expiry(doc)
    if ts is None:
        return Result("unknown", None, f"{domain}: the registry gives no expiry date")
    d = expiry.days_left(ts)
    when = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    if d < 0:
        return Result("down", round(d, 1), f"{domain} expired {int(-d)} days ago ({when})")
    return Result("up", round(d, 1), f"{domain} is registered until {when} ({int(d)} days)")


# ------------------------------------------------------- disk forecast ----
async def check_disk_forecast(sensor, cfg, state):
    name = (cfg.get("disk") or "").strip().lower()
    src = None
    for r in db.q("SELECT id, name FROM sensors WHERE device_id=? AND type='agent_disk'", (sensor["device_id"],)):
        if r["name"].strip().lower() == name:
            src = r
    if not src:
        return Result("unknown", None, f"no disk sensor named '{cfg.get('disk')}' on this device")
    since = time.time() - 14 * 86400
    pts = [(r["ts"], r["value"]) for r in db.q("SELECT ts, value FROM readings WHERE sensor_id=? AND ts>=? AND value IS NOT NULL ORDER BY ts", (src["id"], since))]
    if len(pts) > 600:                                   # thin out: the fit does not need every reading
        pts = pts[::len(pts) // 600 + 1]
    days, slope = expiry.forecast_days(pts)
    if days is None and slope == 0.0:
        return Result("unknown", None, "collecting data (needs about half a day of readings)")
    if days is None:
        return Result("up", None, f"{src['name']} is not growing ({slope:+.2f} % per day)")
    return Result("up", round(min(days, 9999), 1), f"{src['name']} would be full in about {days:.0f} days ({slope:+.2f} % per day)")



# ------------------------------------------------------------------ dns ----
def _num(cfg, key, default):
    try:
        v = cfg.get(key)
        return default if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return default


async def check_dns(sensor, cfg, state):
    name = (cfg.get("name") or "").strip()
    qtype = (cfg.get("rtype") or "A").upper()
    server = (cfg.get("server") or "").strip()
    expect = {x.strip().rstrip(".").lower() for x in re.split(r"[,\s]+", cfg.get("expect") or "") if x.strip()}
    if not name:
        return Result("down", None, "no name to look up", error=True)
    t0 = time.perf_counter()
    try:
        if server:
            rcode, answers, ms = await asyncio.to_thread(dnsq.query, server, name, qtype, 3.0)
        else:
            infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
                name, None, family=socket.AF_INET6 if qtype == "AAAA" else socket.AF_INET, type=socket.SOCK_STREAM), 3.0)
            rcode, answers, ms = 0, sorted({i[4][0] for i in infos}), (time.perf_counter() - t0) * 1000
    except socket.gaierror as e:
        return Result("down", None, f"{name} does not resolve: {e.strerror or e}"[:200])
    except (asyncio.TimeoutError, TimeoutError):
        return Result("down", None, f"no answer within 3 s ({server or 'system resolver'})", error=True)
    except (OSError, ValueError) as e:
        return Result("down", None, f"DNS query failed: {e}"[:200], error=True)
    who = server or "system resolver"
    if rcode:
        return Result("down", round(ms, 1), f"{name}: {dnsq.RCODES.get(rcode, f'error {rcode}')} from {who}", error=rcode == 2)
    if not answers:
        return Result("down", round(ms, 1), f"{name}: {who} gave no {qtype} record")
    shown = ", ".join(answers[:4]) + (" …" if len(answers) > 4 else "")
    if expect and not expect & {a.rstrip(".").lower() for a in answers}:
        return Result("down", round(ms, 1), f"{name} gave {shown}, expected {', '.join(sorted(expect))}")
    return Result("up", round(ms, 1), f"{name} → {shown} in {ms:.0f} ms ({who})")


# ----------------------------------------------------- internet quality ----
async def check_inet_quality(sensor, cfg, state):
    host = (cfg.get("host") or "1.1.1.1").strip()
    if not _valid_host(host):
        return Result("down", None, f"invalid host '{host}'", error=True)
    port = int(_num(cfg, "port", 443))
    count = max(3, min(20, int(_num(cfg, "count", 10))))
    s = netq.summarize(await netq.probe(host, port, count))
    if s["avg"] is None:
        return Result("down", None, f"all {s['sent']} probes to {host}:{port} were lost", error=True)
    text = f"{s['avg']:.0f} ms average, jitter {s['jitter']:.1f} ms, loss {s['loss']:g} % ({s['sent']} probes to {host}:{port})"
    if s["loss"] >= _num(cfg, "loss_down", 50):
        return Result("down", s["avg"], text)
    if s["loss"] >= _num(cfg, "loss_warn", 10):
        return Result("warning", s["avg"], text)
    return Result("up", s["avg"], text)


# ----------------------------------------------------------- log pattern ----
def _log_matcher(cfg):
    return logsearch.make_matcher(cfg.get("pattern"), bool(cfg.get("regex")))


async def check_docker_log(sensor, cfg, state):
    import docker
    name = cfg.get("container", "")
    try:
        match = _log_matcher(cfg)
    except (ValueError, re.error) as e:
        return Result("down", None, f"bad pattern: {e}"[:200], error=True)
    minutes = max(1, min(1440, int(_num(cfg, "minutes", 10))))
    level = cfg.get("level") if cfg.get("level") in ("warning", "error") else "all"

    def fetch():
        c = get_container(name)
        if c.status != "running":
            return None, c.status
        return c.logs(since=int(time.time()) - minutes * 60, timestamps=True, tail=3000, stdout=True, stderr=True).decode("utf-8", "replace"), "running"

    try:
        raw, st = await asyncio.to_thread(fetch)
    except docker.errors.NotFound:
        return Result("unknown", None, "Container not found")
    except Exception as e:
        return Result("down", None, f"Docker unreachable: {e}"[:200], error=True)
    if raw is None:
        return Result("unknown", None, f"Container is {st}")
    n, last = logsearch.count_matches(raw, match, level)
    if not n:
        return Result("up", 0.0, f"no matching log line in the last {minutes} min")
    return Result("up", float(n), f"{n} matching line{'s' if n != 1 else ''} in the last {minutes} min, last: {last[:160]}")

# --------------------------------------------------------------- generic ----
def _valid_host(h):
    return bool(h) and bool(HOST_RE.match(h))


async def check_ping(sensor, cfg, state):
    host = cfg.get("host", "")
    if not _valid_host(host):
        return Result("down", None, f"invalid host '{host}'", error=True)
    try:
        proc = await asyncio.create_subprocess_exec(
            "ping", "-c", "1", "-W", "2", "--", host,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=6)
    except FileNotFoundError:
        return Result("down", None, "ping binary not installed", error=True)
    except asyncio.TimeoutError:
        return Result("down", None, "ping timeout", error=True)
    text = out.decode(errors="replace")
    m = re.search(r"time[=<]([\d.]+)\s*ms", text)
    if proc.returncode == 0 and m:
        ms = float(m.group(1))
        return Result("up", ms, f"{ms:.1f} ms")
    return Result("down", None, "no reply", error=True)


async def check_http(sensor, cfg, state):
    url = cfg.get("url", "")
    if not url.startswith(("http://", "https://")):
        return Result("down", None, "URL must start with http:// or https://", error=True)
    timeout = float(cfg.get("timeout") or 10)
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=bool(cfg.get("verify_tls", True)),
                                     follow_redirects=bool(cfg.get("follow_redirects", True))) as cl:
            r = await cl.get(url)
    except httpx.TimeoutException:
        return Result("down", None, f"timeout after {timeout:g}s", error=True)
    except Exception as e:
        return Result("down", None, f"{type(e).__name__}: {e}"[:200], error=True)
    ms = (time.perf_counter() - t0) * 1000
    expect = cfg.get("expect_status")
    ok = (r.status_code == int(expect)) if expect else r.status_code < 400
    if not ok:
        return Result("down", round(ms, 1), f"HTTP {r.status_code}", error=True)
    kw = cfg.get("keyword")
    if kw and kw not in r.text:
        return Result("down", round(ms, 1), f"HTTP {r.status_code}, keyword '{kw}' not found", error=True)
    return Result("up", round(ms, 1), f"HTTP {r.status_code} in {ms:.0f} ms")


async def check_port(sensor, cfg, state):
    host = cfg.get("host", "")
    try:
        port = int(cfg.get("port"))
    except (TypeError, ValueError):
        return Result("down", None, "invalid port", error=True)
    if not _valid_host(host):
        return Result("down", None, f"invalid host '{host}'", error=True)
    t0 = time.perf_counter()
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=float(cfg.get("timeout") or 5))
        w.close()
        try:
            await w.wait_closed()
        except Exception:
            pass
    except asyncio.TimeoutError:
        return Result("down", None, "connection timeout", error=True)
    except Exception as e:
        return Result("down", None, f"{type(e).__name__}: {e}"[:200], error=True)
    ms = (time.perf_counter() - t0) * 1000
    return Result("up", round(ms, 1), f"port {port} open ({ms:.0f} ms)")


# ----------------------------------------------------------------- agent ----
# Agents push reports to /api/agent/report; these checks only read the last report.
def _fmt_bytes(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024 or u == "PB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def _agent(cfg):
    a = db.one("SELECT * FROM agents WHERE id=?", (cfg.get("agent_id"),))
    rep = {}
    if a:
        try:
            rep = json.loads(a["report"] or "{}")
        except ValueError:
            rep = {}
    return a, rep


def _agent_state(a, rep):
    if not a:
        return "missing"
    if not a["last_seen"]:
        return "waiting"
    limit = max(90.0, 3 * float(rep.get("interval") or 30))
    return "offline" if time.time() - a["last_seen"] > limit else "online"


async def check_agent_status(sensor, cfg, state):
    a, rep = _agent(cfg)
    st = _agent_state(a, rep)
    if st == "missing":
        return Result("down", None, "agent was removed")
    if st == "waiting":
        return Result("unknown", None, "waiting for the first report from the agent")
    if st == "offline":
        return Result("down", 0.0, f"down for {_fmt_dur(time.time() - a['last_seen'])} (no report received)")
    up = rep.get("uptime_s")
    parts = [f"up {_fmt_dur(up)}" if up else "online"]
    if rep.get("os"):
        parts.append(str(rep["os"])[:60])
    return Result("up", 1.0, " · ".join(parts))


async def _agent_metric(cfg, fn):
    a, rep = _agent(cfg)
    st = _agent_state(a, rep)
    if st == "missing":
        return Result("unknown", None, "agent was removed")
    if st == "waiting":
        return Result("unknown", None, "waiting for the first report")
    if st == "offline":
        return Result("unknown", None, "agent offline")
    return fn(rep)


async def check_agent_cpu(sensor, cfg, state):
    def f(rep):
        v = rep.get("cpu")
        if v is None:
            return Result("up", None, "calculating...")
        return Result("up", round(float(v), 1), f"{float(v):.1f}% of {rep.get('cores', '?')} cores")
    return await _agent_metric(cfg, f)


async def check_agent_mem(sensor, cfg, state):
    def f(rep):
        v = rep.get("mem")
        if v is None:
            return Result("up", None, "n/a")
        return Result("up", round(float(v), 1),
                      f"{_fmt_bytes(rep.get('mem_used'))} of {_fmt_bytes(rep.get('mem_total'))} ({float(v):.1f}%)")
    return await _agent_metric(cfg, f)


async def check_agent_disk(sensor, cfg, state):
    def f(rep):
        for d in rep.get("disks") or []:
            if d.get("mount") == cfg.get("mount") and d.get("total"):
                pct = d["used"] / d["total"] * 100
                return Result("up", round(pct, 1),
                              f"{_fmt_bytes(d['used'])} of {_fmt_bytes(d['total'])} used ({pct:.1f}%)")
        return Result("unknown", None, "volume not reported by the agent")
    return await _agent_metric(cfg, f)


async def check_agent_users(sensor, cfg, state):
    def f(rep):
        users = [str(u) for u in (rep.get("users") or [])]
        names = ", ".join(users[:6]) + (f" +{len(users) - 6}" if len(users) > 6 else "")
        return Result("up", float(len(users)), names or "nobody logged in")
    return await _agent_metric(cfg, f)


async def check_agent_net(sensor, cfg, state):
    def f(rep):
        n = rep.get("net") or {}
        if n.get("rx_kbs") is None:
            return Result("up", None, "calculating...")
        rx, tx = float(n["rx_kbs"]), float(n.get("tx_kbs") or 0)
        return Result("up", round(rx + tx, 2), f"in {rx:.1f} kB/s, out {tx:.1f} kB/s", value2=round(tx, 2))
    return await _agent_metric(cfg, f)


async def check_agent_raid(sensor, cfg, state):
    def f(rep):
        arr = [a for a in (rep.get("raid") or []) if isinstance(a, dict)]
        if not arr:
            return Result("unknown", None, "no RAID arrays reported")
        txt = ", ".join(f"{a.get('name')} {a.get('level') or ''} {a.get('state')}".replace("  ", " ") for a in arr)
        bad = [a for a in arr if a.get("state") in ("degraded", "failed")]
        reb = [a for a in arr if a.get("state") == "rebuilding"]
        if bad:
            return Result("down", float(len(bad)), txt)
        if reb:
            return Result("warning", float(len(reb)), txt)
        return Result("up", 0.0, txt)
    return await _agent_metric(cfg, f)


async def check_agent_temp(sensor, cfg, state):
    def f(rep):
        t = [x for x in (rep.get("temps") or []) if isinstance(x, dict) and x.get("c") is not None]
        if not t:
            return Result("unknown", None, "no temperatures reported")
        hottest = max(t, key=lambda x: x["c"])
        return Result("up", round(float(hottest["c"]), 1), ", ".join(f"{x['name']} {x['c']:.0f}°C" for x in t[:8]))
    return await _agent_metric(cfg, f)


async def check_agent_smart(sensor, cfg, state):
    def f(rep):
        d = [x for x in (rep.get("smart") or []) if isinstance(x, dict)]
        if not d:
            return Result("unknown", None, "no disk health reported (smartctl missing?)")
        bad = [x for x in d if not x.get("ok")]
        if bad:
            return Result("down", float(len(bad)), "SMART FAILED: " + ", ".join(x["name"] for x in bad))
        return Result("up", 0.0, f"{len(d)} disk{'s' if len(d) != 1 else ''} healthy")
    return await _agent_metric(cfg, f)


async def check_agent_ups(sensor, cfg, state):
    def f(rep):
        u = rep.get("ups")
        if not isinstance(u, dict):
            return Result("unknown", None, "no UPS reported")
        ch, st = u.get("charge"), str(u.get("status") or "")
        rt = f", {u['runtime_min']:.0f} min left" if u.get("runtime_min") is not None else ""
        txt = f"{'on battery' if 'OB' in st else 'on mains power'}{rt}" + (f", load {u['load']:.0f}%" if u.get("load") is not None else "")
        if "LB" in st:
            return Result("down", ch, "LOW BATTERY - " + txt)
        if "OB" in st:
            return Result("warning", ch, "running on battery - " + txt)
        return Result("up", ch, txt)
    return await _agent_metric(cfg, f)


async def check_agent_services(sensor, cfg, state):
    def f(rep):
        u = rep.get("failed_units")
        if not isinstance(u, list):
            return Result("unknown", None, "not reported (no systemd?)")
        return Result("up", float(len(u)), "all services running" if not u else "failed: " + ", ".join(u[:6]) + (f" +{len(u) - 6}" if len(u) > 6 else ""))
    return await _agent_metric(cfg, f)


CHECKS = {
    "ping": check_ping,
    "http": check_http,
    "port": check_port,
    "docker_host": check_docker_host,
    "docker_status": check_docker_status,
    "docker_cpu": check_docker_cpu,
    "docker_mem": check_docker_mem,
    "docker_net": check_docker_net,
    "docker_image": check_docker_image,
    "heartbeat": check_heartbeat,
    "ssl_cert": check_ssl_cert,
    "domain_expiry": check_domain_expiry,
    "disk_forecast": check_disk_forecast,
    "dns": check_dns,
    "inet_quality": check_inet_quality,
    "docker_log": check_docker_log,
    "docker_event": check_docker_event,
    "docker_volume": check_docker_volume,
    "file_age": check_file_age,
    "agent_raid": check_agent_raid,
    "agent_temp": check_agent_temp,
    "agent_smart": check_agent_smart,
    "agent_ups": check_agent_ups,
    "agent_services": check_agent_services,
    "agent_status": check_agent_status,
    "agent_cpu": check_agent_cpu,
    "agent_mem": check_agent_mem,
    "agent_disk": check_agent_disk,
    "agent_users": check_agent_users,
    "agent_net": check_agent_net,
}

_docker_sem = None  # created lazily inside the running event loop


async def run_check(sensor, device, state):
    """Run one sensor. Never raises."""
    global _docker_sem
    cfg = dict(sensor["config"])
    if sensor["type"] in ("ping", "port", "ssl_cert") and not cfg.get("host"):
        cfg["host"] = device.get("host", "")
    if sensor["type"] == "domain_expiry":
        cfg["_host"] = device.get("host", "")
    fn = CHECKS.get(sensor["type"])
    if fn is None:
        return Result("unknown", None, f"unknown sensor type {sensor['type']}")
    try:
        if sensor["type"].startswith("docker"):
            if _docker_sem is None:
                _docker_sem = asyncio.Semaphore(6)
            async with _docker_sem:
                return await asyncio.wait_for(fn(sensor, cfg, state), timeout=90 if sensor["type"] == "docker_volume" else 30)
        return await asyncio.wait_for(fn(sensor, cfg, state), timeout=30)
    except asyncio.TimeoutError:
        return Result("down", None, "check timed out", error=True)
    except Exception as e:  # defensive: a sensor must never crash the scheduler
        return Result("down", None, f"{type(e).__name__}: {e}"[:200], error=True)
