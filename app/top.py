"""Busiest containers (now / 7-day average) and the age of the images they run."""
import time
from datetime import datetime, timezone

from . import db
from .common import kv_get

METRICS = {"cpu": ("docker_cpu", "%"), "mem": ("docker_mem", "%"), "net": ("docker_net", "kB/s")}
DAYS = 7


def avg_since(sid, since, now):
    """Average of a sensor from `since` to `now`: hourly rollups for the old part, raw readings for the rest."""
    upto = float(kv_get("rollup_upto", "0") or 0)
    s = n = 0.0
    for r in db.q("SELECT SUM(v*n) sv, SUM(CASE WHEN v IS NULL THEN 0 ELSE n END) n FROM readings_hourly WHERE sensor_id=? AND ts>=? AND ts<?",
                  (sid, since, upto)):
        s += r["sv"] or 0
        n += r["n"] or 0
    for r in db.q("SELECT SUM(value) sv, COUNT(value) n FROM readings WHERE sensor_id=? AND ts>=? AND ts>=? AND ts<=?", (sid, since, upto, now)):
        s += r["sv"] or 0
        n += r["n"] or 0
    return round(s / n, 2) if n else None


def rows(metric, now=None, limit=10):
    """Top containers by current value. Sensors that are paused or unknown (value None) sort last."""
    typ, unit = METRICS[metric]
    now = now or time.time()
    out = []
    for s in db.q("SELECT s.id, s.value, s.unit, d.id did, d.name, d.grp FROM sensors s JOIN devices d ON d.id=s.device_id "
                  "WHERE s.type=? AND s.enabled=1", (typ,)):
        out.append({"device_id": s["did"], "sensor_id": s["id"], "name": s["name"], "stack": s["grp"] or "",
                    "now": s["value"], "avg": avg_since(s["id"], now - DAYS * 86400, now), "unit": s["unit"] or unit})
    return sorted(out, key=lambda r: (r["now"] is None, -(r["now"] or 0), r["name"]))[:limit]


def age_days(created, now=None):
    """Days since an image was built; created is Docker's ISO timestamp (nanoseconds, 'Z')."""
    try:
        t = datetime.fromisoformat(str(created)[:19] + "+00:00")
    except ValueError:
        return None
    return max(0, int(((now or time.time()) - t.timestamp()) // 86400))
