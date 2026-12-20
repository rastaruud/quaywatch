"""Availability targets (SLA) per sensor: this month so far against a target such as 99.5 %."""
import calendar
import json
import time

from . import db, stats
from .common import kv_get


def month_bounds(now):
    lt = time.localtime(now)
    start = time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    ny, nm = (lt.tm_year + 1, 1) if lt.tm_mon == 12 else (lt.tm_year, lt.tm_mon + 1)
    return start, time.mktime((ny, nm, 1, 0, 0, 0, 0, 0, -1)), f"{lt.tm_year:04d}-{lt.tm_mon:02d}"


def month_checks(sid, now):
    """(checks that were not down, all checks) this month: condensed months plus the raw readings that are not condensed yet."""
    start, _end, ym = month_bounds(now)
    row = db.one("SELECT a, n FROM avail_monthly WHERE sensor_id=? AND ym=?", (sid, ym))
    a, n = (row["a"], row["n"]) if row else (0, 0)
    since = max(start, float(kv_get("rollup_upto", "0") or 0))
    raw = db.one("SELECT SUM(status!='down') a, COUNT(*) n FROM readings WHERE sensor_id=? AND ts>=? AND status IN ('up','warning','down')", (sid, since))
    return a + (raw["a"] or 0), n + (raw["n"] or 0)


def target_of(cfg):
    try:
        t = float(cfg.get("sla_target"))
    except (TypeError, ValueError):
        return None
    return t if 0 < t < 100 else None


def evaluate(target, a, n, now):
    """Numbers for one sensor. Downtime is an ESTIMATE: the share of failed checks times the time that has passed."""
    start, end, _ym = month_bounds(now)
    total = (end - start) / 60
    gone = max(0.0, min(now, end) - start) / 60
    avail = 100.0 * a / n if n else None
    allowed = total * (100 - target) / 100
    used = gone * (1 - a / n) if n else 0.0
    state = "nodata" if avail is None else "breached" if avail < target else "risk" if used >= 0.8 * allowed else "ok"
    return {"target": target, "avail": None if avail is None else round(avail, 3), "minutes_allowed": round(allowed, 1), "minutes_used": round(used, 1),
            "minutes_left": round(allowed - used, 1), "state": state, "days_left": round(max(0.0, (end - now) / 86400), 1)}


def build(now=None, sid=None):
    now = now or time.time()
    rows = db.q("SELECT s.id, s.name, s.config, d.name AS device FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.enabled=1 "
                f"AND s.type IN ({','.join('?' * len(stats.AVAIL_TYPES))})" + (" AND s.id=?" if sid else "") + " ORDER BY d.name COLLATE NOCASE, s.name", (*stats.AVAIL_TYPES, *([sid] if sid else [])))
    out = []
    for r in rows:
        try:
            t = target_of(json.loads(r["config"] or "{}"))
        except ValueError:
            t = None
        if t is None:
            continue
        a, n = month_checks(r["id"], now)
        out.append({"sensor_id": r["id"], "device": r["device"], "sensor": r["name"], **evaluate(t, a, n, now)})
    return out


def register(app):
    @app.get("/api/sla")
    async def sla():
        return {"month": time.strftime("%B %Y"), "items": build()}
