"""Heartbeat pings from cron jobs and webhook triggers for containers."""
import secrets
import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import common, db, sensors
from .common import audit, hash_token, same, kv_bool

HOOK_ACTIONS = ("restart", "start", "stop", "update")
_hook_last = {}


def heartbeat_token(sid):
    return common.derive("heartbeat", sid)


def find_heartbeat(token):
    for s in db.q("SELECT id FROM sensors WHERE type='heartbeat'"):
        if same(token, heartbeat_token(s["id"])):
            return s["id"]
    return None


class HookIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    container: str = Field(min_length=1, max_length=200)
    action: str = "restart"


def register(app, run_action):
    """run_action(container_ref, action) -> awaitable; it performs the action the same way the buttons do."""

    async def ping(token: str, request: Request, status: str = "", msg: str = ""):
        sid = find_heartbeat(token)
        if sid is None:
            raise HTTPException(404, "unknown heartbeat")
        failed = 1 if status.lower() in ("fail", "failed", "down", "error") else 0
        db.x("INSERT INTO heartbeats(sensor_id, last_ts, fail, msg) VALUES (?,?,?,?) "
             "ON CONFLICT(sensor_id) DO UPDATE SET last_ts=excluded.last_ts, fail=excluded.fail, msg=excluded.msg",
             (sid, time.time(), failed, msg[:200]))
        db.x("UPDATE sensors SET last_check=NULL WHERE id=?", (sid,))        # evaluate right away
        return {"ok": True}

    async def heartbeat_info(sid: int, request: Request):
        from .auth_routes import public_base
        s = db.one("SELECT id, type FROM sensors WHERE id=?", (sid,))
        if not s or s["type"] != "heartbeat":
            raise HTTPException(404, "heartbeat sensor not found")
        base = (common.kv_get("installer_url") or public_base(request)).rstrip("/")
        url = f"{base}/api/heartbeat/{heartbeat_token(sid)}"
        return {"url": url, "examples": {
            "cron": f"0 3 * * *  /usr/local/bin/backup.sh && curl -fsS -m 10 --retry 3 -o /dev/null {url}",
            "fail": f"curl -fsS -m 10 -o /dev/null \"{url}?status=fail&msg=backup+failed\"",
            "windows": f"Invoke-WebRequest -UseBasicParsing {url} | Out-Null",
            "backup": f"restic backup /data && curl -fsS -m 10 --retry 3 -o /dev/null {url} || curl -fsS -m 10 -o /dev/null \"{url}?status=fail&msg=backup+failed\"",
            "borg": f"borg create ::{{hostname}}-{{now}} /data && curl -fsS -m 10 --retry 3 -o /dev/null {url} || curl -fsS -m 10 -o /dev/null \"{url}?status=fail&msg=borg+failed\"",
            "rsync": f"rsync -a --delete /data/ backup:/data/ && curl -fsS -m 10 --retry 3 -o /dev/null {url} || curl -fsS -m 10 -o /dev/null \"{url}?status=fail&msg=rsync+failed\""}}

    async def list_hooks():
        return db.q("SELECT id, name, container, action, created, last_used FROM hooks ORDER BY name COLLATE NOCASE")

    async def add_hook(h: HookIn):
        if h.action not in HOOK_ACTIONS:
            raise HTTPException(400, "action must be " + ", ".join(HOOK_ACTIONS))
        if not h.container.strip():
            raise HTTPException(400, "container is required")
        token = secrets.token_urlsafe(24)
        hid = db.x("INSERT INTO hooks(name, token_hash, container, action, created) VALUES (?,?,?,?,?)",
                   (h.name.strip(), hash_token(token), h.container.strip(), h.action, time.time()))
        audit("webhook created", h.name.strip(), f"{h.action} {h.container.strip()}")
        return {"id": hid, "token": token, "path": f"/api/hook/{token}"}              # shown only once

    async def del_hook(hid: int):
        row = db.one("SELECT name FROM hooks WHERE id=?", (hid,))
        if row:
            db.x("DELETE FROM hooks WHERE id=?", (hid,))
            audit("webhook deleted", row["name"])
        return {"ok": True}

    async def fire(token: str, request: Request):
        row = db.one("SELECT * FROM hooks WHERE token_hash=?", (hash_token(token),))
        if not row:
            raise HTTPException(404, "unknown webhook")
        now = time.time()
        if now - _hook_last.get(row["id"], 0) < 10:
            raise HTTPException(429, "this webhook was triggered a moment ago")
        _hook_last[row["id"]] = now
        db.x("UPDATE hooks SET last_used=? WHERE id=?", (now, row["id"]))
        try:
            out = await run_action(row["container"], row["action"])
        except HTTPException:
            raise
        except Exception as e:
            audit("webhook failed", row["name"], str(e)[:200], who="hook", ip="")
            raise HTTPException(502, f"action failed: {str(e)[:200]}")
        audit("webhook fired", row["name"], f"{row['action']} {row['container']}", who="hook:" + row["name"], ip="")
        return {"ok": True, "action": row["action"], "result": out}

    app.get("/api/heartbeat/{token}")(ping)
    app.post("/api/heartbeat/{token}")(ping)
    app.get("/api/heartbeat-info/{sid}")(heartbeat_info)
    app.get("/api/hooks")(list_hooks)
    app.post("/api/hooks")(add_hook)
    app.delete("/api/hooks/{hid}")(del_hook)
    app.get("/api/hook/{token}")(fire)
    app.post("/api/hook/{token}")(fire)
    return {"ping": ping, "info": heartbeat_info, "list": list_hooks, "add": add_hook, "delete": del_hook, "fire": fire}
