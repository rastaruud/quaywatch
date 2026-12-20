"""Quiet hours: in a daily time window only real outages ("down" and their recovery) are sent; warnings wait."""
import json
import re
import time

from . import common
from .common import kv_get, kv_set

_T = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
DEFAULT = {"enabled": False, "start": "22:00", "end": "07:00", "days": []}


def _minutes(t):
    m = _T.match(t or "")
    if not m:
        raise ValueError("times look like 22:00")
    return int(m.group(1)) * 60 + int(m.group(2))


def get():
    try:
        cfg = {**DEFAULT, **json.loads(kv_get("quiet_hours") or "{}")}
    except ValueError:
        cfg = dict(DEFAULT)
    cfg["days"] = [d for d in (cfg.get("days") or []) if d in range(7)]
    return cfg


def save(enabled, start, end, days):
    _minutes(start), _minutes(end)
    if start == end and enabled:
        raise ValueError("start and end must differ")
    days = sorted({int(d) for d in days if 0 <= int(d) <= 6})
    kv_set("quiet_hours", json.dumps({"enabled": bool(enabled), "start": start, "end": end, "days": days}))
    return get()


def active(now=None, cfg=None):
    """Is it quiet right now? days = weekdays (0 = Monday) on which the window STARTS; empty = every day."""
    cfg = cfg or get()
    if not cfg["enabled"]:
        return False
    lt = time.localtime(now if now is not None else time.time())
    cur, a, b = lt.tm_hour * 60 + lt.tm_min, _minutes(cfg["start"]), _minutes(cfg["end"])
    days = cfg["days"]
    if a < b:
        return a <= cur < b and (not days or lt.tm_wday in days)
    if cur >= a:                                    # the evening part belongs to today
        return not days or lt.tm_wday in days
    if cur < b:                                     # the morning part belongs to yesterday's window
        return not days or (lt.tm_wday - 1) % 7 in days
    return False


def allows(ev, now=None):
    """May this event be sent now?  Outside the window everything; inside only down, and the recovery from down."""
    if not active(now):
        return True
    if ev.get("new") == "down" or (ev.get("new") == "up" and ev.get("old") == "down"):
        return True
    return False


def register(app):
    from fastapi import HTTPException
    from pydantic import BaseModel, Field

    class QuietIn(BaseModel):
        enabled: bool
        start: str = Field(max_length=5)
        end: str = Field(max_length=5)
        days: list[int] = Field(default_factory=list, max_length=7)

    @app.get("/api/quiet")
    async def get_quiet():
        return {**get(), "now_quiet": active(), "tz": time.strftime("%Z")}

    @app.put("/api/quiet")
    async def put_quiet(b: QuietIn):
        try:
            cfg = save(b.enabled, b.start, b.end, b.days)
        except ValueError as e:
            raise HTTPException(400, str(e))
        common.audit("quiet hours " + ("on" if cfg["enabled"] else "off"), "", f"{cfg['start']}-{cfg['end']}")
        return {**cfg, "now_quiet": active(), "tz": time.strftime("%Z")}
