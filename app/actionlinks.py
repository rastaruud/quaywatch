"""Buttons in alerts: one-time, expiring links that acknowledge a problem or restart its container.

Safety rules (every one has a test):
- the link carries 192 random bits; only a hash is stored, so a database copy cannot be used to act;
- opening the link (GET) never does anything - link previews of chat apps would use it up. Only the button on the page (POST) acts;
- each link works exactly once, expires after 6 hours, and stops working when the problem is over;
- links are only added to channels that have the option switched on, and only when a public address is set."""
import html
import secrets
import time

from . import common, db
from .common import audit, hash_token

TTL = 6 * 3600
ACTIONS = ("ack", "restart")
LABEL = {"ack": "Acknowledge", "restart": "Restart"}


def restartable(device):
    ref = device.get("ext_id") or ""
    return device.get("source") == "docker" and bool(ref) and not ref.startswith("__host__")


def make(sensor_id, action, now=None):
    if action not in ACTIONS:
        raise ValueError(action)
    now = now or time.time()
    token = secrets.token_urlsafe(24)
    db.x("INSERT INTO action_links(token_hash, sensor_id, action, created, expires) VALUES (?,?,?,?,?)", (hash_token(token), sensor_id, action, now, now + TTL))
    return token


def links_for(sensor_id, base, readonly=False, now=None):
    """{'ack': url, 'restart': url} for a sensor that has a problem; {} when links make no sense."""
    base = (base or "").rstrip("/")
    if not base or not sensor_id:
        return {}
    row = db.one("SELECT s.status, d.source, d.ext_id FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.id=?", (sensor_id,))
    if not row or row["status"] not in ("down", "warning"):
        return {}
    out = {"ack": f"{base}/a/{make(sensor_id, 'ack', now)}"}
    if restartable(row) and not readonly:
        out["restart"] = f"{base}/a/{make(sensor_id, 'restart', now)}"
    return out


def expire_sensor(sensor_id):
    """The problem is over: its links must not do anything any more."""
    db.x("UPDATE action_links SET used_ts=?, used_by='resolved' WHERE sensor_id=? AND used_ts IS NULL", (time.time(), sensor_id))


def prune(now=None):
    db.x("DELETE FROM action_links WHERE expires<?", ((now or time.time()) - 86400,))


def lookup(token):
    return db.one("SELECT * FROM action_links WHERE token_hash=?", (hash_token(token or ""),))


def claim(row, now=None):
    """Use the link up. True for exactly one caller, even when two clicks arrive together."""
    now = now or time.time()
    nonce = secrets.token_hex(8)
    db.x("UPDATE action_links SET used_ts=?, used_by=? WHERE id=? AND used_ts IS NULL AND expires>?", (now, nonce, row["id"], now))
    got = db.one("SELECT used_by FROM action_links WHERE id=?", (row["id"],))
    return bool(got) and got["used_by"] == nonce


def state(row, now=None):
    """('ok', info) while the link can be used, else (reason, None). The reason is safe to show."""
    now = now or time.time()
    if row is None:
        return "unknown", None
    if row["used_ts"]:
        return "used", None
    if row["expires"] <= now:
        return "expired", None
    info = db.one("SELECT s.id, s.name sname, s.status, s.message, d.name dname, d.source, d.ext_id FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.id=?", (row["sensor_id"],))
    if not info:
        return "gone", None
    if info["status"] not in ("down", "warning"):
        return "resolved", None
    return "ok", info


MESSAGES = {"unknown": "This link is not valid.", "used": "This link has already been used.", "expired": "This link has expired.",
            "gone": "This sensor no longer exists.", "resolved": "The problem is already over - nothing to do."}


def page(title, body, code=200):
    from fastapi.responses import HTMLResponse
    css = "body{font:16px system-ui,sans-serif;background:#0f1a24;color:#e6edf3;margin:0;display:grid;place-items:center;min-height:100vh}main{max-width:30rem;padding:1.5rem;background:#152433;border:1px solid #284055;border-radius:12px;margin:1rem}h1{font-size:1.2rem;margin:0 0 .6rem}p{margin:.4rem 0;color:#b6c6d6}b{color:#fff}button{font:inherit;font-weight:700;padding:.6rem 1.2rem;border-radius:8px;border:0;background:#3fb68b;color:#06281d;cursor:pointer;margin-top:.8rem}button:focus-visible{outline:3px solid #fff}"
    doc = f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><meta name=robots content='noindex,nofollow'><title>{html.escape(title)}</title><style>{css}</style><main><h1>{html.escape(title)}</h1>{body}</main></html>"
    return HTMLResponse(doc, status_code=code, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                                                        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"})


def register(app, run_action, ack_fn, readonly=False):
    """run_action(container_ref, 'restart') performs the action like the button; ack_fn(sensor_id, note) acknowledges."""
    from fastapi import HTTPException, Request

    async def show(token: str):
        row = lookup(token)
        st, info = state(row)
        if st != "ok":
            return page(common.name(), f"<p>{html.escape(MESSAGES[st])}</p>", 404 if st == "unknown" else 410)
        what = "acknowledge this problem" if row["action"] == "ack" else f"restart the container <b>{html.escape(info['ext_id'] or '')}</b>"
        if row["action"] == "restart" and (readonly or not restartable(info)):
            return page(common.name(), "<p>Restarting is not possible for this sensor.</p>", 403)
        body = (f"<p><b>{html.escape(info['dname'])} / {html.escape(info['sname'])}</b> is {html.escape(info['status'].upper())}</p><p>{html.escape(info['message'] or '')}</p>"
                f"<p>Do you want to {what}?</p><form method=post action='/a/{html.escape(token)}'><button type=submit>{LABEL[row['action']]}</button></form>")
        return page(f"{LABEL[row['action']]}?", body)

    async def act(token: str, request: Request):
        row = lookup(token)
        st, info = state(row)
        if st != "ok":
            return page(common.name(), f"<p>{html.escape(MESSAGES[st])}</p>", 404 if st == "unknown" else 410)
        if row["action"] == "restart" and (readonly or not restartable(info)):
            return page(common.name(), "<p>Restarting is not possible for this sensor.</p>", 403)
        if not claim(row):
            return page(common.name(), f"<p>{html.escape(MESSAGES['used'])}</p>", 410)
        common.ctx.set(("alert link", common.client_ip(request)))
        target = f"{info['dname']} / {info['sname']}"
        try:
            if row["action"] == "ack":
                await ack_fn(row["sensor_id"], "via alert link")
                msg = "Acknowledged. The reminders for this problem stop."
            else:
                await run_action(info["ext_id"], "restart")
                audit("restart via alert link", target, info["ext_id"], who="alert link", ip=common.client_ip(request))
                msg = f"Restart requested for {info['ext_id']}."
        except HTTPException as e:
            return page("Did not work", f"<p>{html.escape(str(e.detail))}</p><p>The link is used up; open {html.escape(common.name())} to try again.</p>", 502)
        except Exception as e:
            audit("alert link failed", target, str(e)[:200], who="alert link", ip=common.client_ip(request))
            return page("Did not work", f"<p>{html.escape(str(e)[:200])}</p><p>The link is used up; open {html.escape(common.name())} to try again.</p>", 502)
        return page("Done", f"<p>{html.escape(msg)}</p>")

    app.get("/a/{token}")(show)
    app.post("/a/{token}")(act)
