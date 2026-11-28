"""Live updates over a WebSocket (/ws).

The server never pushes data, only a small signal: {"t":"changed","rev":N} means "reload /api/overview".  Every browser asks
for the data itself, so each user only ever sees what their own role allows, and there is no second copy of the overview.
  - a state change (or any edit through the API) is announced within about 0.3 s,
  - plain value updates (CPU, memory ...) are announced at most every MIN_GAP seconds,
  - {"t":"ping"} every PING_EVERY seconds lets the page notice a dead connection (it shows the "stale data" strip).
The page falls back to polling when the WebSocket cannot be opened (for example a proxy that does not forward upgrades).
"""
import asyncio
import json
import time
from urllib.parse import urlparse

from . import auth, common

MIN_GAP = 5.0          # seconds between announcements that are only value updates
PING_EVERY = 15.0
SEND_TIMEOUT = 5.0
MAX_CLIENTS = 50

_state = {"rev": 0, "dirty": False, "urgent": False}
_clients = {}          # websocket -> session token ("" when sign-in is off)


def mark(urgent=False):
    """Something changed. urgent=True for state changes and edits, False for plain new readings."""
    _state["dirty"] = True
    if urgent:
        _state["urgent"] = True


def client_count():
    return len(_clients)


def _origin_ok(ws):
    """A browser always sends Origin on a WebSocket; it must be this site (blocks cross-site hijacking)."""
    origin = ws.headers.get("origin")
    if not origin:
        return True
    hosts = {ws.headers.get("host"), ws.headers.get("x-forwarded-host")}
    return urlparse(origin).netloc in hosts


def _session_ok(token):
    if not auth.auth_enabled():
        return True
    return bool(token) and auth.session_user(token) is not None


async def _drop(ws, code=1008):
    _clients.pop(ws, None)
    try:
        await ws.close(code=code)
    except Exception:
        pass


async def serve(ws):
    """Handle one connection. Same rules as the HTTP API: allowed address, signed in, same origin."""
    ip = common.client_ip(ws)
    if not _origin_ok(ws) or (ip not in ("127.0.0.1", "::1") and not auth.ip_allowed(ip)):
        await ws.close(code=1008)
        return
    token = ws.cookies.get(auth.COOKIE, "")
    if not _session_ok(token) or len(_clients) >= MAX_CLIENTS:
        await ws.close(code=1008)
        return
    await ws.accept()
    _clients[ws] = token
    try:
        await asyncio.wait_for(ws.send_text(json.dumps({"t": "hello", "rev": _state["rev"]})), SEND_TIMEOUT)
        while True:
            await ws.receive_text()        # the page sends nothing important; this only notices a closed connection
    except Exception:
        pass
    finally:
        _clients.pop(ws, None)


async def _broadcast(msg):
    text = json.dumps(msg)
    for ws in list(_clients):
        try:
            await asyncio.wait_for(ws.send_text(text), SEND_TIMEOUT)
        except Exception:
            await _drop(ws, 1011)


async def _recheck_sessions():
    for ws, token in list(_clients.items()):
        if not _session_ok(token):          # signed out or expired while connected
            await _drop(ws, 1008)


async def run(tick=0.25):
    """Background task: turns marks into announcements and sends pings."""
    last_sent = 0.0
    while True:
        await asyncio.sleep(tick)
        now = time.monotonic()
        msg = None
        if _state["urgent"] or (_state["dirty"] and now - last_sent >= MIN_GAP):
            _state["rev"] += 1
            _state["dirty"] = _state["urgent"] = False
            msg = {"t": "changed", "rev": _state["rev"]}
        elif now - last_sent >= PING_EVERY:
            msg = {"t": "ping", "rev": _state["rev"]}
            await _recheck_sessions()
        if msg:
            last_sent = now
            if _clients:
                await _broadcast(msg)
