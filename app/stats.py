"""Uptime percentages and Prometheus metrics."""
import os
import time

from . import db
from . import common
from .common import kv_get, kv_set


AVAIL_TYPES = ("docker_status", "agent_status", "ping", "http", "port")
_cache = (0.0, {})


def uptime(now=None, max_age=60):
    """sensor_id -> {d1, d7, d30, n}: share of checks that were not 'down' (warning counts as up, like PRTG)."""
    global _cache
    now = now or time.time()
    if now - _cache[0] < max_age and _cache[1] is not None and max_age:
        return _cache[1]
    marks = [now - 86400, now - 7 * 86400, now - 30 * 86400]
    ph = ",".join("?" * len(AVAIL_TYPES))
    rows = db.q(
        "SELECT r.sensor_id AS sid, "
        "SUM(r.ts>=? AND r.status!='down') a1, SUM(r.ts>=?) n1, SUM(r.ts>=? AND r.status!='down') a7, SUM(r.ts>=?) n7, "
        "SUM(r.status!='down') a30, COUNT(*) n30 FROM readings r JOIN sensors s ON s.id=r.sensor_id "
        f"WHERE r.ts>=? AND r.status IN ('up','warning','down') AND s.type IN ({ph}) GROUP BY r.sensor_id",
        (marks[0], marks[0], marks[1], marks[1], marks[2], *AVAIL_TYPES))
    out = {}
    pct = lambda a, n: round(100.0 * a / n, 3) if n else None
    for r in rows:
        out[r["sid"]] = {"d1": pct(r["a1"], r["n1"]), "d7": pct(r["a7"], r["n7"]), "d30": pct(r["a30"], r["n30"]), "n": r["n30"]}
    _cache = (now, out)
    return out


STATUS_NUM = {"up": 0, "warning": 1, "down": 2, "paused": 3, "unknown": 4}


def _esc(v):
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def metrics_text(version, host=None):
    devs = {d["id"]: d for d in db.q("SELECT id, name FROM devices")}
    sens = db.q("SELECT id, device_id, name, type, status, value, enabled FROM sensors ORDER BY id")
    L = [f'# HELP quaywatch_info Quaywatch build information', "# TYPE quaywatch_info gauge", f'quaywatch_info{{version="{_esc(version)}"}} 1',
         "# HELP quaywatch_sensor_status 0=up 1=warning 2=down 3=paused 4=unknown", "# TYPE quaywatch_sensor_status gauge"]
    val = []
    counts = {k: 0 for k in STATUS_NUM}
    for s in sens:
        st = "paused" if not s["enabled"] else s["status"]
        st = st if st in STATUS_NUM else "unknown"
        counts[st] += 1
        lab = f'device="{_esc(devs.get(s["device_id"], {}).get("name", "?"))}",sensor="{_esc(s["name"])}",type="{_esc(s["type"])}"'
        L.append(f"quaywatch_sensor_status{{{lab}}} {STATUS_NUM[st]}")
        if s["value"] is not None and st != "paused":
            val.append(f"quaywatch_sensor_value{{{lab}}} {s['value']:g}")
    L += ["# HELP quaywatch_sensor_value Last measured value (unit depends on the sensor type)", "# TYPE quaywatch_sensor_value gauge", *val]
    L += ["# HELP quaywatch_sensors Number of sensors per status", "# TYPE quaywatch_sensors gauge"]
    L += [f'quaywatch_sensors{{status="{k}"}} {n}' for k, n in counts.items()]
    if host and host.get("available"):
        for key, name in (("cpu", "cpu_percent"), ("mem", "memory_percent")):
            if host.get(key) is not None:
                L += [f"# TYPE quaywatch_host_{name} gauge", f"quaywatch_host_{name} {host[key]:g}"]
        if host.get("load"):
            L += ["# TYPE quaywatch_host_load1 gauge", f"quaywatch_host_load1 {host['load'][0]:g}"]
    return "\n".join(L) + "\n"


# ------------------------------------------------------ long-term history ----
def rollup(now, retention_days):
    """Condense raw readings that are about to be purged into one row per sensor and hour. Returns the number of rows written."""
    upto = -(-int(now - retention_days * 86400) // 3600) * 3600
    last = float(kv_get("rollup_upto", "0") or 0)
    if upto <= last:
        return 0
    db.x("INSERT OR REPLACE INTO readings_hourly(sensor_id, ts, v, vmax, v2, r, n) "
         "SELECT sensor_id, CAST(ts/3600 AS INTEGER)*3600, AVG(value), MAX(value), AVG(value2), "
         "MAX(CASE status WHEN 'down' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END), COUNT(*) "
         "FROM readings WHERE ts>=? AND ts<? GROUP BY sensor_id, CAST(ts/3600 AS INTEGER)", (last, upto))
    ph = ",".join("?" * len(AVAIL_TYPES))
    db.x("INSERT INTO avail_monthly(sensor_id, ym, a, n) "
         "SELECT r.sensor_id, strftime('%Y-%m', r.ts, 'unixepoch', 'localtime'), SUM(r.status!='down'), COUNT(*) "
         f"FROM readings r JOIN sensors s ON s.id=r.sensor_id WHERE r.ts>=? AND r.ts<? AND r.status IN ('up','warning','down') AND s.type IN ({ph}) "
         "GROUP BY r.sensor_id, strftime('%Y-%m', r.ts, 'unixepoch', 'localtime') "
         "ON CONFLICT(sensor_id, ym) DO UPDATE SET a=a+excluded.a, n=n+excluded.n", (last, upto, *AVAIL_TYPES))
    kv_set("rollup_upto", upto)
    db.x("DELETE FROM readings_hourly WHERE ts<?", (now - common.history_days() * 86400,))
    return 1


def history_points(sid, span, now, bucket):
    """Chart points over a long range: hourly averages for the old part, raw readings for the recent part."""
    return window_points(sid, now - span, None, bucket)


def window_points(sid, start, end, bucket):
    """Chart points between two moments (end None = up to now): hourly averages for the old part, raw readings for the recent part."""
    upto = float(kv_get("rollup_upto", "0") or 0)
    stop = end if end is not None else 4e12
    merged = {}

    def put(t, sv, n, vmax, sv2, r):
        m = merged.setdefault(t, [0.0, 0, None, 0.0, 0])
        if sv is not None and n:
            m[0] += sv
            m[1] += n
        if vmax is not None:
            m[2] = vmax if m[2] is None else max(m[2], vmax)
        m[3] += sv2 or 0.0
        m[4] = max(m[4], r or 0)

    for r in db.q("SELECT CAST(ts/? AS INTEGER)*? AS t, SUM(v*n) sv, SUM(CASE WHEN v IS NULL THEN 0 ELSE n END) n, MAX(vmax) vmax, "
                  "SUM(COALESCE(v2,0)*n) sv2, MAX(r) r FROM readings_hourly WHERE sensor_id=? AND ts>=? AND ts<? AND ts<? GROUP BY t",
                  (bucket, bucket, sid, start, upto, stop)):
        put(r["t"], r["sv"], r["n"], r["vmax"], r["sv2"], r["r"])
    for r in db.q("SELECT CAST(ts/? AS INTEGER)*? AS t, SUM(value) sv, COUNT(value) n, MAX(value) vmax, SUM(COALESCE(value2,0)) sv2, "
                  "MAX(CASE status WHEN 'down' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END) r FROM readings WHERE sensor_id=? AND ts>=? AND ts>=? AND ts<? GROUP BY t",
                  (bucket, bucket, sid, start, upto, stop)):
        put(r["t"], r["sv"], r["n"], r["vmax"], r["sv2"], r["r"])
    out = []
    for t in sorted(merged):
        sv, n, vmax, sv2, r = merged[t]
        out.append({"t": t, "v": (sv / n) if n else None, "vmax": vmax, "v2": (sv2 / n) if n and sv2 else None, "r": r})
    return out


def summarize(points):
    """Average, highest value and approximate availability of a series of chart points (a bucket counts as down when any reading in it was)."""
    vals = [p["v"] for p in points if p.get("v") is not None]
    n = len(points)
    return {"n": n, "avg": (sum(vals) / len(vals)) if vals else None, "max": max((p["vmax"] if p.get("vmax") is not None else p["v"]) for p in points if p.get("v") is not None) if vals else None,
            "min": min(vals) if vals else None, "uptime": round(100.0 * sum(1 for p in points if (p.get("r") or 0) < 2) / n, 2) if n else None,
            "down_buckets": sum(1 for p in points if (p.get("r") or 0) >= 2)}
