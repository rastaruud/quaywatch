"""A second place to look from: before a sensor reports "down", another Quaywatch (at a friend's, on a VPS, on mobile data)
checks the same target. Down from both = really down; reachable from there = the problem is probably on this side."""
import asyncio
import hmac
import secrets
import time

import httpx

from . import common, db, sensors
from .common import kv_bool, kv_get, kv_set

TYPES = ("http", "port", "ping")
ALLOWED = {"http": ("url", "timeout", "verify_tls", "follow_redirects", "expect_status", "keyword"), "port": ("host", "port", "timeout"), "ping": ("host",)}
_hits = []            # recent requests, for a simple rate limit


def enabled():
    return kv_bool("probe_enabled") and bool(kv_get("probe_secret"))


def enable(on):
    kv_set("probe_enabled", "1" if on else "0")
    if on and not kv_get("probe_secret"):
        kv_set("probe_secret", secrets.token_urlsafe(24))


def regenerate():
    kv_set("probe_secret", secrets.token_urlsafe(24))
    return kv_get("probe_secret")


def authorised(header):
    got = (header or "")[7:].strip() if (header or "").lower().startswith("bearer ") else ""
    want = kv_get("probe_secret")
    return enabled() and bool(got) and hmac.compare_digest(got.encode(), want.encode())


def rate_ok(now=None, limit=60):
    now = now or time.time()
    _hits[:] = [t for t in _hits if now - t < 60]
    if len(_hits) >= limit:
        return False
    _hits.append(now)
    return True


def clean_config(typ, cfg):
    """Only the keys a check needs, with timeouts capped: the remote side never runs anything else."""
    out = {k: cfg[k] for k in ALLOWED[typ] if k in (cfg or {})}
    if "timeout" in out:
        try:
            out["timeout"] = max(1.0, min(float(out["timeout"]), 10.0))
        except (TypeError, ValueError):
            out.pop("timeout")
    return out


async def run_remote(typ, cfg):
    """What the probe side does: one check, never raises."""
    if typ not in TYPES:
        return {"status": "unknown", "message": "type not allowed"}
    cfg = clean_config(typ, cfg)
    res = await sensors.run_check({"type": typ, "config": cfg, "id": 0}, {}, {})
    return {"status": res.status, "message": (res.message or "")[:200]}


def wanted(sensor):
    return sensor["type"] in TYPES and bool((sensor.get("config") or {}).get("confirm_second"))


def target_config(sensor, device):
    cfg = dict(sensor.get("config") or {})
    if sensor["type"] in ("ping", "port") and not cfg.get("host"):
        cfg["host"] = device.get("host", "")
    return cfg


async def ask(p, typ, cfg):
    try:
        async with httpx.AsyncClient(timeout=20) as cl:
            r = await cl.post(p["url"].rstrip("/") + "/api/probe", headers={"Authorization": "Bearer " + p["secret"]}, json={"type": typ, "config": clean_config(typ, cfg)})
        if r.status_code == 401:
            return p["name"], None, "the key was refused"
        r.raise_for_status()
        j = r.json()
        return p["name"], str(j.get("status")), str(j.get("message") or "")
    except Exception as e:
        return p["name"], None, str(e)[:120] or type(e).__name__


def verdict(answers, msg):
    """answers: [(name, status|None, message)] -> (status, message) for the sensor."""
    up = [a for a in answers if a[1] == "up"]
    seen = [a for a in answers if a[1] is not None]
    if up:
        return "warning", f"{msg}; but reachable from {up[0][0]}: the problem is probably on this side of the network"
    if seen:
        return "down", f"{msg} (confirmed down from {seen[0][0]})"
    if answers:
        return "down", f"{msg} (could not ask the second place: {answers[0][2]})"
    return "down", msg


async def confirm(sensor, device, msg):
    ps = db.q("SELECT * FROM probes ORDER BY id")
    if not ps:
        return "down", msg
    cfg = target_config(sensor, device)
    answers = await asyncio.gather(*(ask(p, sensor["type"], cfg) for p in ps))
    return verdict(list(answers), msg)


def register(app):
    from fastapi import HTTPException, Request
    from pydantic import BaseModel, Field
    from .common import audit

    class ProbeReq(BaseModel):
        type: str = Field(max_length=10)
        config: dict = Field(default_factory=dict)

    class ProbeIn(BaseModel):
        name: str = Field(min_length=1, max_length=60)
        url: str = Field(min_length=8, max_length=300)
        secret: str = Field(min_length=8, max_length=200)

    class EnableIn(BaseModel):
        enabled: bool

    async def serve(b: ProbeReq, request: Request):
        """Called by ANOTHER Quaywatch that wants a second opinion. Only with the shared key, only these three check types."""
        if not authorised(request.headers.get("authorization")):
            raise HTTPException(401, "second place is off or the key is wrong")
        if b.type not in TYPES:
            raise HTTPException(400, "type must be " + ", ".join(TYPES))
        if not rate_ok():
            raise HTTPException(429, "too many requests")
        return await run_remote(b.type, b.config)

    def public_url(request):
        from .auth_routes import public_base
        return (common.kv_get("base_url") or public_base(request)).rstrip("/") + "/api/probe"

    async def info(request: Request):
        return {"enabled": enabled(), "secret": kv_get("probe_secret") if enabled() else "", "url": public_url(request),
                "probes": db.q("SELECT id, name, url, created FROM probes ORDER BY name COLLATE NOCASE")}

    async def set_enabled(b: EnableIn, request: Request):
        enable(b.enabled)
        audit("second place " + ("enabled" if b.enabled else "disabled"))
        return await info(request)

    async def new_key(request: Request):
        regenerate()
        audit("second place key renewed")
        return await info(request)

    async def add_probe(b: ProbeIn):
        url = b.url.strip().rstrip("/")
        if url.endswith("/api/probe"):
            url = url[:-len("/api/probe")]
        if not url.startswith(("http://", "https://")):
            raise HTTPException(400, "the address must start with http:// or https://")
        pid = db.x("INSERT INTO probes(name, url, secret, created) VALUES (?,?,?,?)", (b.name.strip(), url, b.secret.strip(), time.time()))
        audit("second place added", b.name.strip(), url)
        return {"id": pid}

    async def del_probe(pid: int):
        row = db.one("SELECT name FROM probes WHERE id=?", (pid,))
        if row:
            db.x("DELETE FROM probes WHERE id=?", (pid,))
            audit("second place removed", row["name"])
        return {"ok": True}

    async def test_probe(pid: int):
        p = db.one("SELECT * FROM probes WHERE id=?", (pid,))
        if not p:
            raise HTTPException(404, "not found")
        name, status, msg = await ask(p, "ping", {"host": "127.0.0.1"})
        if status is None:
            raise HTTPException(502, f"{name} did not answer: {msg}")
        return {"ok": True, "message": f"{name} answered ({status})"}

    app.post("/api/probe")(serve)
    app.get("/api/second-place")(info)
    app.put("/api/second-place")(set_enabled)
    app.post("/api/second-place/key")(new_key)
    app.post("/api/second-place/probes")(add_probe)
    app.delete("/api/second-place/probes/{pid}")(del_probe)
    app.post("/api/second-place/probes/{pid}/test")(test_probe)
