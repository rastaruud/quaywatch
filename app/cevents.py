"""What Docker reported about each container (OOM kill, die, start, health, image change), kept for 30 days.

Fed by the event listener (dockerwatch) and by the event sensors themselves; read by the event sensors and
by the timeline of a device."""
import time

from . import db

KEEP_DAYS = 30
# Docker action -> the short name we store (anything else is ignored)
NAMES = {"oom": "oom", "die": "die", "start": "start", "restart": "restart", "destroy": "destroy", "stop": "stop",
         "health_status: unhealthy": "unhealthy", "health_status: healthy": "healthy"}


def split(ref):
    """'name@3' -> (3, 'name'); 'name' -> (0, 'name')."""
    name, sep, h = (ref or "").rpartition("@")
    if sep and h.isdigit() and name:
        return int(h), name
    return 0, ref or ""


def record(host_id, container, action, detail="", ts=None):
    db.x("INSERT INTO container_events(ts, host_id, container, action, detail) VALUES (?,?,?,?,?)",
         (ts or time.time(), host_id or 0, container, action, detail[:300]))


def record_once(host_id, container, action, detail, ts=None):
    """Same, but not when the identical event (same detail) is already stored: used for facts read from `inspect`."""
    if db.one("SELECT 1 FROM container_events WHERE host_id=? AND container=? AND action=? AND detail=? LIMIT 1",
              (host_id or 0, container, action, detail)):
        return False
    record(host_id, container, action, detail, ts)
    return True


def from_docker(host_id, ev):
    """Store a raw Docker event when it is one we keep. Returns True if stored."""
    if not isinstance(ev, dict) or ev.get("Type") != "container":
        return False
    act = str(ev.get("Action") or ev.get("status") or "")
    key = "health_status: " + act.split(":", 1)[1].strip() if act.startswith("health_status:") else act
    key = key if key in NAMES else None
    if key is None:
        return False
    attrs = (ev.get("Actor") or {}).get("Attributes") or {}
    name = attrs.get("name")
    if not name:
        return False
    detail = ""
    if key == "die":
        detail = f"exit code {attrs.get('exitCode', '?')}"
    elif key in ("start", "restart", "oom"):
        detail = attrs.get("image", "")
    ts = ev.get("time")
    record(host_id, name, NAMES[key], detail, float(ts) if isinstance(ts, (int, float)) else None)
    return True


def since(host_id, container, seconds, actions, now=None):
    now = now or time.time()
    marks = ",".join("?" for _ in actions)
    return db.q(f"SELECT * FROM container_events WHERE host_id=? AND container=? AND ts>=? AND action IN ({marks}) ORDER BY ts DESC",
                (host_id or 0, container, now - seconds, *actions))


def last(host_id, container, action):
    return db.one("SELECT * FROM container_events WHERE host_id=? AND container=? AND action=? ORDER BY id DESC LIMIT 1",
                  (host_id or 0, container, action))


def prune(now=None):
    db.x("DELETE FROM container_events WHERE ts<?", ((now or time.time()) - KEEP_DAYS * 86400,))


def timeline(ref, limit=100):
    """Docker events of one container for the device timeline (image baselines are bookkeeping and stay hidden)."""
    host, name = split(ref)
    return db.q("SELECT * FROM container_events WHERE host_id=? AND container=? AND action!='image' ORDER BY ts DESC LIMIT ?",
                (host, name, limit))
