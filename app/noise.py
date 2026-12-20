"""Less alert noise: (1) flapping sensors send one alert instead of dozens, (2) many alerts at once become one summary.

Both can be tuned or switched off in Settings > General."""
import asyncio
import collections
import time

import importlib

from . import common, db, quiet


def _m(name):
    """The delivery modules need FastAPI/httpx; they are loaded when first needed (keeps the pure logic testable)."""
    return importlib.import_module("app." + name)

STABLE_MIN = 15           # a flapping sensor counts as stable again after this many quiet minutes
GROUP_SECONDS = 15        # alerts arriving within this window are looked at together


# ---------------------------------------------------------------- settings ----
def _num(key, default):
    try:
        v = float(common.kv_get("ui_" + key))
        return v
    except ValueError:
        return float(default)


def flap_changes():
    """Changes within the window that make a sensor 'flapping' (0 = detection off)."""
    return int(_num("flap_changes", 6))


def flap_minutes():
    return max(1.0, _num("flap_minutes", 30))


def group_min():
    """Alerts within GROUP_SECONDS that are sent as one summary (0 = grouping off)."""
    return int(_num("group_min", 4))


# ---------------------------------------------------------------- flapping ----
_changes = collections.defaultdict(collections.deque)      # sensor id -> timestamps of state changes
_flapping = {}                                             # sensor id -> {"since": ts, "last": ts, "name": str}


def note_change(sid, name, now=None, limit=None):
    """Record a state change. Returns 'start' (just began flapping), 'quiet' (still flapping) or '' (normal).
    `limit` is the sensor's own number of changes (0 = this sensor never counts as flapping); None = the general setting."""
    now = now or time.time()
    n = flap_changes() if limit is None else int(limit)
    if n <= 0:
        _flapping.pop(sid, None)
        return ""
    q = _changes[sid]
    q.append(now)
    while q and q[0] < now - flap_minutes() * 60:
        q.popleft()
    if sid in _flapping:
        _flapping[sid]["last"] = now
        return "quiet"
    if len(q) >= n:
        _flapping[sid] = {"since": now, "last": now, "name": name, "count": len(q)}
        return "start"
    return ""


def is_flapping(sid):
    return sid in _flapping


def stable_now(now=None):
    """Sensors that have been quiet long enough: returns [(sid, info)] and forgets them."""
    now = now or time.time()
    done = [(sid, i) for sid, i in _flapping.items() if now - i["last"] >= STABLE_MIN * 60]
    for sid, _ in done:
        _flapping.pop(sid, None)
        _changes.pop(sid, None)
    return done


async def flap_started(ev):
    n, m = flap_changes(), int(flap_minutes())
    await _m('notify').dispatch_info(ev["device_name"], f"{ev['sensor_name']} is flapping",
                               f"changed state {n} times in {m} min. Further alerts for it are held back until it has been stable for {STABLE_MIN} min.")


async def check_stable():
    """Called every minute by the scheduler."""
    for sid, info in stable_now():
        s = db.one("SELECT s.name, s.status, d.name dn FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.id=?", (sid,))
        if s:
            await _m('notify').dispatch_info(s["dn"], f"{s['name']} is stable again", f"no change for {STABLE_MIN} min; it is now {s['status'].upper()}.")


# ---------------------------------------------------------------- grouping ----
_buf = {"problem": [], "recovery": []}
_timer = {}


async def submit(ev, device, sensor):
    """Entry point for every alert that passed maintenance/parent suppression."""
    kind = "recovery" if ev["new"] == "up" else "problem"
    if not quiet.allows(ev):                                 # quiet hours: only outages get through
        db.x("UPDATE events SET message=message||' [quiet hours: not sent]' WHERE ts=? AND sensor_id=?", (ev["ts"], ev["sensor_id"]))
        return
    only = [x for x in ((sensor or {}).get("config") or {}).get("notify_to") or [] if isinstance(x, str)]
    if only:                                                 # this sensor has its own channels: no grouping, only those
        await _send_each([({**ev, "only": only}, device, sensor)])
        return
    if group_min() <= 0:
        await _send_each([(ev, device, sensor)])
        return
    _buf[kind].append((ev, device, sensor))
    if kind not in _timer:
        _timer[kind] = asyncio.create_task(_flush_later(kind))


async def _flush_later(kind):
    await asyncio.sleep(GROUP_SECONDS)
    items, _buf[kind] = _buf[kind], []
    _timer.pop(kind, None)
    await flush(items, kind)


async def flush(items, kind):
    if not items:
        return
    if len(items) < group_min():
        await _send_each(items)
        return
    await _send_summary(items, kind)


async def _send_each(items):
    for ev, device, sensor in items:
        await _m('notify').dispatch(ev)
        await _m('alerts').on_change(ev, device, sensor)


def summary_text(items, kind):
    word = "recovered" if kind == "recovery" else "have a problem"
    lines = []
    for ev, _d, _s in items[:12]:
        lines.append(f"- {ev['device_name']} / {ev['sensor_name']}: {ev['new']}")
    if len(items) > 12:
        lines.append(f"... and {len(items) - 12} more")
    return f"{len(items)} sensors {word} at about the same time", "\n".join(lines)


async def _send_summary(items, kind):
    title, text = summary_text(items, kind)
    worst = "up" if kind == "recovery" else ("down" if any(e["new"] == "down" for e, _d, _s in items) else "warning")
    await _m('notify').dispatch({"ts": time.time(), "sensor_id": 0, "device_name": common.name(), "sensor_name": title,
                           "old": "info", "new": worst, "message": text})
    # one mail per recipient list (not one per sensor)
    if not _m('mailer').configured():
        return
    sent = set()
    for ev, device, sensor in items:
        for rule in _m('alerts').rules_for(device, sensor):
            states = {s.strip() for s in rule["states"].split(",")}
            if ev["new"] not in states:
                continue
            key = (rule["id"], ev["sensor_id"])
            if kind == "problem":
                _m('alerts')._last_sent[key] = time.time()
                _m('alerts')._problem_mailed.add(key)
            else:
                _m('alerts')._problem_mailed.discard(key)
            sent.add(rule["recipients"])
    for to in sent:
        try:
            await asyncio.to_thread(_m('mailer').send_mail, to, f"[{common.name()}] {title}", text)
        except Exception as e:
            print(f"[noise] summary mail failed: {e}", flush=True)
