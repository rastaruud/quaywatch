"""Auto-restart for containers that went down (per-device opt-in).

Rules: the container must be down for `ar_delay` seconds, not in a maintenance window, not stopped on purpose
(a clean exit code 0 or a stop done through the UI is respected), at most `ar_max` restarts per hour.
After that Quaywatch gives up (one notification) until the container is healthy again.
"""
import time

from . import maint

_hist = {}       # device_id -> [timestamps of our restarts, newest last]
_gaveup = set()  # device ids we already announced "giving up" for


def recent(did, now=None):
    now = now or time.time()
    lst = [t for t in _hist.get(did, []) if now - t < 3600]
    _hist[did] = lst
    return lst


def reset(did):
    """Container is healthy again -> forget failed attempts so a later crash gets a fresh budget."""
    _gaveup.discard(did)
    if did in _hist and not recent(did):
        _hist.pop(did, None)


def should_restart(device, status, meta, since, now=None):
    """Pure decision. Returns (decision, reason): decision is 'restart', 'wait', 'giveup' or 'skip'."""
    now = now or time.time()
    if not device.get("autorestart") or status != "down" or not meta:
        return "skip", ""
    if meta.get("state") in ("created", "paused", "restarting"):
        return "skip", ""
    if meta.get("state") == "exited" and meta.get("exit_code") in (0, None):
        return "skip", "clean exit"
    if maint.active(device["id"], now):
        return "skip", "maintenance"
    if now - (since or now) < int(device.get("ar_delay") or 60):
        return "wait", ""
    hist = recent(device["id"], now)
    if hist and now - hist[-1] < max(int(device.get("ar_delay") or 60), 30):
        return "wait", ""          # cooldown after the last attempt
    if len(hist) >= int(device.get("ar_max") or 3):
        return "giveup", f"{len(hist)} restarts in the last hour"
    return "restart", ""


async def consider(device, status, meta, since, restart_fn, notify_fn, log_fn):
    """Called after every docker_status check of a device with auto-restart enabled."""
    did = device["id"]
    if status == "up":
        reset(did)
        return None
    decision, why = should_restart(device, status, meta, since)
    if decision == "giveup":
        if did not in _gaveup:
            _gaveup.add(did)
            msg = f"Auto-restart gave up: {why}. Please check the container."
            log_fn("auto-restart gave up", device["name"], why)
            await notify_fn(device["name"], "Auto-restart", msg)
        return decision
    if decision != "restart":
        return decision
    _hist.setdefault(did, []).append(time.time())
    n = len(recent(did))
    try:
        await restart_fn(device["ext_id"])
        msg = f"Container was down ({meta.get('state')}, exit {meta.get('exit_code')}) - restarted automatically (attempt {n}/{device.get('ar_max') or 3} this hour)."
        log_fn("auto-restart", device["name"], msg)
        await notify_fn(device["name"], "Auto-restart", msg)
    except Exception as e:
        log_fn("auto-restart failed", device["name"], str(e)[:200])
        await notify_fn(device["name"], "Auto-restart", f"Restart failed: {str(e)[:200]}")
    return decision
