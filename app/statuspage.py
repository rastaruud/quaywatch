"""Public status page (opt-in, shows only what you mark as public)."""
import os
import secrets
import time

from fastapi import HTTPException, Request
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
    access: str = "open"                 # open = anybody who reaches the address, link = only with the secret link
    rotate_key: bool = False             # make a new secret (the old link stops working)


def link_mode():
    return kv_get("status_access", "open") == "link"


def key_ok(given):
    """True when the page may be shown: open mode, or the right secret in link mode."""
    if not link_mode():
        return True
    key = kv_get("status_key")
    return bool(key) and bool(given) and common.same(given, key)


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
    return {"title": kv_get("status_title") or f"{common.name()} Status", "message": kv_get("status_message"), "overall": LABEL[worst],
            "services": items, "incidents": incidents, "generated": now, "name": common.name()}


def register(app):
    async def page(request: Request):
        if not kv_bool("status_enabled") or not key_ok(request.query_params.get("key", "")):
            raise HTTPException(404, "the status page is switched off")
        return FileResponse(os.path.join(STATIC, "status.html"), headers={"Cache-Control": "no-cache"})

    async def data(request: Request):
        global _cache
        if not kv_bool("status_enabled") or not key_ok(request.query_params.get("key", "")):
            raise HTTPException(404, "the status page is switched off")
        now = time.time()
        if _cache[1] is None or now - _cache[0] > 15:
            _cache = (now, build(now))
        return _cache[1]

    async def get_cfg(request: Request):
        from .auth_routes import public_base
        link = f"{public_base(request)}/status" + (f"?key={kv_get('status_key')}" if link_mode() and kv_get("status_key") else "")
        return {"enabled": kv_bool("status_enabled"), "title": kv_get("status_title"), "message": kv_get("status_message"),
                "access": "link" if link_mode() else "open", "link": link,
                "services": [d["name"] for d in db.q("SELECT name FROM devices WHERE public=1 ORDER BY name COLLATE NOCASE")]}

    async def put_cfg(c: StatusCfg, request: Request):
        global _cache
        if c.access not in ("open", "link"):
            raise HTTPException(400, "access must be open or link")
        kv_set("status_access", c.access)
        if c.access == "link" and (c.rotate_key or not kv_get("status_key")):
            kv_set("status_key", secrets.token_urlsafe(12))
        kv_set("status_enabled", "1" if c.enabled else "0")
        kv_set("status_title", c.title.strip())
        kv_set("status_message", c.message.strip())
        _cache = (0.0, None)
        audit("status page settings", "on" if c.enabled else "off", c.access + (", new link" if c.rotate_key else ""))
        return await get_cfg(request)

    app.get("/status")(page)
    app.get("/api/public/status")(data)
    app.get("/api/status-config")(get_cfg)
    app.put("/api/status-config")(put_cfg)
    return {"page": page, "data": data, "get": get_cfg, "put": put_cfg}
