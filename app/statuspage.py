"""Public status page (opt-in, shows only what you mark as public)."""
import os
import time

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import common, db, maint, stats
from .common import audit, kv_bool, kv_get, kv_set

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
_cache = (0.0, None)
LABEL = {"up": "operational", "warning": "degraded", "down": "outage", "unknown": "unknown", "maintenance": "maintenance"}
RANK = {"down": 3, "warning": 2, "unknown": 1, "up": 0}


class StatusCfg(BaseModel):
    enabled: bool = False
    title: str = Field(default="", max_length=80)
    message: str = Field(default="", max_length=400)


def build(now=None):
    now = now or time.time()
    devs = db.q("SELECT id, name FROM devices WHERE public=1 ORDER BY name COLLATE NOCASE")
    up = stats.uptime(now)
    items, ids = [], {}
    worst = "up"
    for d in devs:
        sens = db.q("SELECT id, type, status, enabled FROM sensors WHERE device_id=? AND enabled=1", (d["id"],))
        st = "unknown"
        if sens:
            st = max((s["status"] if s["status"] in RANK else "unknown" for s in sens), key=lambda x: RANK[x])
        in_maint = bool(maint.active(d["id"], now))
        shown = "maintenance" if in_maint and st != "up" else st
        avail = [up[s["id"]]["d30"] for s in sens if s["id"] in up and up[s["id"]]["d30"] is not None]
        items.append({"name": d["name"], "status": shown, "label": LABEL[shown],
                      "uptime30": round(sum(avail) / len(avail), 2) if avail else None})
        ids[d["id"]] = d["name"]
        if shown != "maintenance" and RANK[st] > RANK[worst]:
            worst = st
    incidents = []
    if ids:
        ph = ",".join("?" * len(ids))
        rows = db.q(f"SELECT e.ts, e.new, e.old, s.device_id FROM events e JOIN sensors s ON s.id=e.sensor_id WHERE s.device_id IN ({ph}) AND e.ts>=? "
                    "AND (e.new IN ('down','warning') OR e.old IN ('down','warning')) ORDER BY e.ts DESC LIMIT 60", (*ids, now - 14 * 86400))
        for r in rows[:25]:
            kind = "outage" if r["new"] == "down" else "degraded" if r["new"] == "warning" else "recovered"
            incidents.append({"ts": r["ts"], "service": ids[r["device_id"]], "kind": kind})
    return {"title": kv_get("status_title") or f"{common.NAME} status", "message": kv_get("status_message"), "overall": LABEL[worst],
            "services": items, "incidents": incidents, "generated": now, "name": common.NAME}


def register(app):
    async def page():
        if not kv_bool("status_enabled"):
            raise HTTPException(404, "the status page is switched off")
        return FileResponse(os.path.join(STATIC, "status.html"), headers={"Cache-Control": "no-cache"})

    async def data():
        global _cache
        if not kv_bool("status_enabled"):
            raise HTTPException(404, "the status page is switched off")
        now = time.time()
        if _cache[1] is None or now - _cache[0] > 15:
            _cache = (now, build(now))
        return _cache[1]

    async def get_cfg():
        return {"enabled": kv_bool("status_enabled"), "title": kv_get("status_title"), "message": kv_get("status_message"),
                "services": [d["name"] for d in db.q("SELECT name FROM devices WHERE public=1 ORDER BY name COLLATE NOCASE")]}

    async def put_cfg(c: StatusCfg):
        global _cache
        kv_set("status_enabled", "1" if c.enabled else "0")
        kv_set("status_title", c.title.strip())
        kv_set("status_message", c.message.strip())
        _cache = (0.0, None)
        audit("status page settings", "on" if c.enabled else "off")
        return await get_cfg()

    app.get("/status")(page)
    app.get("/api/public/status")(data)
    app.get("/api/status-config")(get_cfg)
    app.put("/api/status-config")(put_cfg)
    return {"page": page, "data": data, "get": get_cfg, "put": put_cfg}
