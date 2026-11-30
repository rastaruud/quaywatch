"""Endpoints for phone / browser notifications (Web Push)."""
import hashlib

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import common, db, webpush
from .common import audit


def fingerprint(endpoint):
    """Short id of an endpoint: lets the browser recognise its own entry in the list without the server handing out the address."""
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


def _sub_out(s):
    return {**{k: s[k] for k in ("id", "label", "ua", "who", "created", "last_ok", "last_error")}, "fp": fingerprint(s["endpoint"])}


async def get_push():
    _, pub = webpush.keys()
    ch = db.one("SELECT id, enabled, states FROM notifications WHERE type='webpush' ORDER BY id LIMIT 1")
    return {"public_key": pub, "subscriptions": [_sub_out(s) for s in db.q("SELECT * FROM push_subs ORDER BY id")],
            "channel": {"id": ch["id"], "enabled": bool(ch["enabled"]), "states": ch["states"]} if ch else None}


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys
    label: str = Field(default="", max_length=60)


async def subscribe(b: SubIn, request: Request):
    try:
        endpoint = webpush.check_endpoint(b.endpoint)
        p256dh, auth = webpush.b64d(b.keys.p256dh), webpush.b64d(b.keys.auth)
    except Exception:
        raise HTTPException(400, "that subscription is not valid")
    if len(p256dh) != 65 or p256dh[0] != 4 or len(auth) < 16:
        raise HTTPException(400, "that subscription is not valid")
    ua = request.headers.get("user-agent", "")[:200]
    label = " ".join(b.label.split()) or "This browser"
    who = common.ctx.get()[0] or ""
    import time
    old = db.one("SELECT id FROM push_subs WHERE endpoint=?", (endpoint,))
    if old:
        db.x("UPDATE push_subs SET p256dh=?, auth=?, label=?, ua=?, who=?, last_error='' WHERE id=?", (b.keys.p256dh, b.keys.auth, label, ua, who, old["id"]))
        sid = old["id"]
    else:
        n = db.one("SELECT COUNT(*) AS n FROM push_subs")["n"]
        if n >= 30:
            raise HTTPException(400, "at most 30 devices can receive notifications; remove one first")
        sid = db.x("INSERT INTO push_subs(endpoint, p256dh, auth, label, ua, who, created) VALUES (?,?,?,?,?,?,?)", (endpoint, b.keys.p256dh, b.keys.auth, label, ua, who, time.time()))
    made = False
    if not db.one("SELECT 1 FROM notifications WHERE type='webpush'"):          # a channel is needed to send anything
        db.x("INSERT INTO notifications(name, type, config, states, enabled) VALUES ('Phone notifications','webpush','{}','down,warning',1)")
        made = True
    audit("phone notifications enabled", label)
    return {"id": sid, "channel_created": made}


async def unsubscribe(sid: int):
    s = db.one("SELECT label FROM push_subs WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "not found")
    db.x("DELETE FROM push_subs WHERE id=?", (sid,))
    audit("phone notifications removed", s["label"])
    return {"ok": True}


class TestIn(BaseModel):
    id: int = 0


async def test(b: TestIn):
    if not db.one("SELECT 1 FROM push_subs" + (" WHERE id=?" if b.id else ""), (b.id,) if b.id else ()):
        raise HTTPException(400, "no device is subscribed yet")
    payload = webpush.message(common.name(), "This is a test notification. If you can read it, alerts will reach this device.", "/", "qw-test", "up")
    res = await webpush.broadcast(payload, only=b.id or None)
    return {"results": [{"id": i, "label": l, "ok": ok, "text": t} for i, l, ok, t in res]}


def register(app):
    app.get("/api/push")(get_push)
    app.post("/api/push/subscribe")(subscribe)
    app.delete("/api/push/{sid}")(unsubscribe)
    app.post("/api/push/test")(test)
