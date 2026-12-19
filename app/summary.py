"""A small, stable JSON summary for dashboards (Home Assistant, Homepage, Grafana, scripts): GET /api/status.

Fields never get renamed; new ones may be added. Filter with ?group=<stack> or ?device=<name>."""
import time

from . import common, db, maint

ORDER = {"down": 0, "warning": 1, "unknown": 2}


def build(group="", device="", limit=20, now=None):
    now = now or time.time()
    mw = maint.active_map(now)
    devs = {d["id"]: d for d in db.q("SELECT id, name, grp FROM devices")}
    group_l, device_l = (group or "").strip().lower(), (device or "").strip().lower()
    counts = {"up": 0, "warning": 0, "down": 0, "unknown": 0, "paused": 0, "maintenance": 0}
    problems, groups = [], {}
    matched = False
    for s in db.q("SELECT id, device_id, name, status, message, since, enabled FROM sensors ORDER BY id"):
        d = devs.get(s["device_id"])
        if not d:
            continue
        if group_l and (d["grp"] or "").lower() != group_l:
            continue
        if device_l and d["name"].lower() != device_l:
            continue
        matched = True
        g = groups.setdefault(d["grp"] or "", {"name": d["grp"] or "", "up": 0, "warning": 0, "down": 0, "unknown": 0, "total": 0})
        if not s["enabled"]:
            counts["paused"] += 1
            continue
        st = s["status"] if s["status"] in ("up", "warning", "down") else "unknown"
        if mw.get(s["device_id"]) or mw.get(None):
            if st != "up":                                    # a problem during maintenance is expected: not counted as one
                counts["maintenance"] += 1
                continue
        counts[st] += 1
        g[st] += 1
        g["total"] += 1
        if st != "up":
            problems.append({"device": d["name"], "sensor": s["name"], "status": st, "message": (s["message"] or "")[:200], "since": s["since"]})
    problems.sort(key=lambda p: (ORDER[p["status"]], p["since"] or 0))
    total = sum(counts[k] for k in ("up", "warning", "down", "unknown"))
    status = "down" if counts["down"] else "warning" if counts["warning"] else "ok"
    text = {"ok": "Everything is fine", "warning": f"{counts['warning']} warning(s)", "down": f"{counts['down']} down"}[status]
    return {"matched": matched, "status": status, "text": text, **counts, "total": total, "problems": problems[:max(0, min(limit, 100))],
            "groups": sorted(groups.values(), key=lambda g: g["name"].lower()), "version": common.VERSION, "time": now}
