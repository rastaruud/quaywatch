"""Maintenance windows: while one is active, notifications and auto-restart for the device are suppressed."""
import time

from . import db

FAR = 3650 * 86400


def _weekly_active(w, now):
    lt = time.localtime(now)
    days = {int(x) for x in (w["days"] or "").split(",") if x.strip().isdigit()}
    a, b = w["start_min"], w["end_min"]
    if a is None or b is None or not days:
        return False
    cur = lt.tm_hour * 60 + lt.tm_min
    if a <= b:
        return lt.tm_wday in days and a <= cur < b
    # window crosses midnight (e.g. 22:00-02:00): evening part belongs to today, morning part to yesterday
    return (lt.tm_wday in days and cur >= a) or (((lt.tm_wday - 1) % 7) in days and cur < b)


def window_active(w, now):
    if not w["enabled"]:
        return False
    if w["kind"] == "weekly":
        return _weekly_active(w, now)
    return w["start_ts"] is not None and w["start_ts"] <= now < (w["end_ts"] or 0)


def active(device_id, now=None):
    """The first active window that covers this device (or everything), else None."""
    now = now or time.time()
    for w in db.q("SELECT * FROM maintenance WHERE enabled=1 AND (device_id IS NULL OR device_id=?)", (device_id,)):
        if window_active(w, now):
            return w
    return None


def active_map(now=None):
    """device_id -> window name for every device currently in maintenance (None key = global)."""
    now = now or time.time()
    out = {}
    for w in db.q("SELECT * FROM maintenance WHERE enabled=1"):
        if window_active(w, now):
            out.setdefault(w["device_id"], w)
    return out


def mute(device_id, seconds, name, auto=1):
    now = time.time()
    return db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts, auto) VALUES (?,?,?,?,?,?)",
                (name, device_id, "once", now, now + seconds, auto))


def unmute_auto(device_id):
    db.x("DELETE FROM maintenance WHERE device_id=? AND auto=1", (device_id,))


def purge_expired():
    db.x("DELETE FROM maintenance WHERE kind='once' AND end_ts < ?", (time.time() - 86400,))
