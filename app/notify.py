"""Notification delivery: webhook, Discord, Telegram, ntfy, Gotify, Pushover, email."""
import asyncio
import json
import os
import smtplib
import ssl
from email.message import EmailMessage

import httpx

from . import actionlinks, common, db, mailer, webpush

NOTIFY_TYPES = {"webhook", "discord", "telegram", "ntfy", "gotify", "pushover", "email", "webpush"}
NAME = "Quaywatch"      # set by main from NAME


def _title(ev):
    if ev.get("kind") == "info":
        return f"{ev['device_name']} / {ev['sensor_name']}"
    return f"{ev['device_name']} / {ev['sensor_name']} is {ev['new'].upper()}"


def _prio(ev):
    return {"down": 5, "warning": 3, "up": 2}.get(ev["new"], 3)


def format_text(ev):
    if ev.get("kind") == "info":
        return f"🔧 {ev['device_name']} / {ev['sensor_name']}: {ev.get('message') or ''}".strip()
    icon = {"down": "🔴", "warning": "🟡", "up": "🟢"}.get(ev["new"], "⚪")
    text = f"{icon} {ev['device_name']} / {ev['sensor_name']}: {ev['old']} → {ev['new']}\n{ev.get('message') or ''}".strip()
    if ev.get("runbook") and ev["new"] in ("down", "warning"):
        text += f"\n\nWhat to do: {ev['runbook']}"
    if ev.get("last_note") and ev["new"] in ("down", "warning"):
        text += f"\n\nLast time, {ev['last_note']}"
    links = ev.get("links") or {}
    if links:
        text += "\n\n" + "\n".join(f"{actionlinks.LABEL[k]}: {u}" for k, u in links.items() if k in actionlinks.LABEL)
    return text


async def send(n, ev):
    cfg = n["config"]
    text = format_text(ev)
    if n["type"] == "webhook":
        url = cfg.get("url", "")
        if not url.startswith(("http://", "https://")):
            raise ValueError("webhook url must be http(s)")
        payload = {"text": text, "content": text, "event": ev}
        async with httpx.AsyncClient(timeout=10) as cl:
            r = await cl.post(url, json=payload)
            r.raise_for_status()
    elif n["type"] == "discord":
        url = cfg.get("webhook_url", "")
        if not url.startswith("https://"):
            raise ValueError("discord needs the https:// webhook url")
        async with httpx.AsyncClient(timeout=10) as cl:
            (await cl.post(url, json={"content": text[:1900], "username": NAME})).raise_for_status()
    elif n["type"] == "ntfy":
        server, topic = (cfg.get("server") or "https://ntfy.sh").rstrip("/"), cfg.get("topic", "")
        if not topic or not server.startswith(("http://", "https://")):
            raise ValueError("ntfy needs a topic (and a http(s) server)")
        hdr = {"Title": _title(ev).encode("ascii", "ignore").decode() or NAME, "Priority": str(_prio(ev)),
               "Tags": {"down": "rotating_light", "warning": "warning", "up": "white_check_mark"}.get(ev["new"], "wrench")}
        if ev.get("links"):
            hdr["Actions"] = "; ".join(f"view, {actionlinks.LABEL[k]}, {u}" for k, u in ev["links"].items() if k in actionlinks.LABEL)
        if cfg.get("token"):
            hdr["Authorization"] = "Bearer " + cfg["token"]
        async with httpx.AsyncClient(timeout=10) as cl:
            (await cl.post(f"{server}/{topic}", content=text.encode(), headers=hdr)).raise_for_status()
    elif n["type"] == "gotify":
        url, token = (cfg.get("url") or "").rstrip("/"), cfg.get("token", "")
        if not url.startswith(("http://", "https://")) or not token:
            raise ValueError("gotify needs the server url and an application token")
        async with httpx.AsyncClient(timeout=10) as cl:
            r = await cl.post(f"{url}/message", params={"token": token},
                              json={"title": _title(ev), "message": text, "priority": _prio(ev) + 2})
            r.raise_for_status()
    elif n["type"] == "pushover":
        token, user = cfg.get("token", ""), cfg.get("user_key", "")
        if not token or not user:
            raise ValueError("pushover needs the application token and your user key")
        async with httpx.AsyncClient(timeout=10) as cl:
            r = await cl.post("https://api.pushover.net/1/messages.json",
                              data={"token": token, "user": user, "title": _title(ev), "message": text,
                                    "priority": 1 if ev["new"] == "down" else 0})
            r.raise_for_status()
    elif n["type"] == "telegram":
        token, chat = cfg.get("token"), cfg.get("chat_id")
        if not token or not chat:
            raise ValueError("telegram needs token and chat_id")
        async with httpx.AsyncClient(timeout=10) as cl:
            body = {"chat_id": chat, "text": text}
            if ev.get("links"):
                body["reply_markup"] = {"inline_keyboard": [[{"text": actionlinks.LABEL[k], "url": u} for k, u in ev["links"].items() if k in actionlinks.LABEL]]}
            r = await cl.post(f"https://api.telegram.org/bot{token}/sendMessage", json=body)
            r.raise_for_status()
    elif n["type"] == "email":
        await asyncio.to_thread(_send_email, cfg, ev, text)
    elif n["type"] == "webpush":
        if not db.one("SELECT 1 FROM push_subs"):
            raise ValueError("no phone or browser is subscribed yet (Settings > Notifications > Phone notifications)")
        url = f"/#/sensor/{ev['sensor_id']}" if ev.get("sensor_id") else "/"
        payload = webpush.message(_title(ev), (ev.get("message") or text) + (f" – {ev['runbook']}" if ev.get("runbook") and ev["new"] != "up" else ""), url, f"qw-{ev.get('sensor_id') or 0}", ev["new"])
        results = await webpush.broadcast(payload, urgency="high" if ev["new"] == "down" else "normal")
        bad = [r for r in results if not r[2]]
        if bad and len(bad) == len(results):
            raise ValueError("; ".join(f"{r[1]}: {r[3]}" for r in bad)[:200])


def _send_email(cfg, ev, text):
    if not cfg.get("host") and mailer.configured():              # no server on this channel: use the shared one (Settings > Mail)
        g = mailer.get_smtp(mask=False)
        cfg = {"host": g["host"], "port": g["port"], "user": g["user"], "password": g["password"], "from": g["from_addr"],
               "to": cfg.get("to", ""), "ssl": g["security"] == "ssl", "starttls": g["security"] == "starttls"}
    for k in ("host", "from", "to"):
        if not cfg.get(k):
            raise ValueError(f"email needs '{k}'")
    msg = EmailMessage()
    msg["Subject"] = f"[{NAME}] {_title(ev)}"
    msg["From"] = cfg["from"]
    msg["To"] = cfg["to"]
    msg.set_content(text)
    port = int(cfg.get("port") or 587)
    if cfg.get("ssl"):
        s = smtplib.SMTP_SSL(cfg["host"], port, timeout=15, context=ssl.create_default_context())
    else:
        s = smtplib.SMTP(cfg["host"], port, timeout=15)
    try:
        if not cfg.get("ssl") and cfg.get("starttls", True):
            s.starttls(context=ssl.create_default_context())
        if cfg.get("user"):
            s.login(cfg["user"], cfg.get("password", ""))
        s.send_message(msg)
    finally:
        s.quit()


def with_links(n, ev):
    """Add acknowledge/restart links when this channel asked for them (Settings > Notifications) and the event is a problem."""
    if not n["config"].get("action_links") or ev.get("kind") == "info" or ev.get("new") not in ("down", "warning") or not ev.get("sensor_id"):
        return ev
    base = (common.kv_get("base_url") or common.kv_get("oidc_public_url") or "").strip().rstrip("/")
    try:
        links = actionlinks.links_for(ev["sensor_id"], base, os.environ.get("DOCKMON_READONLY", "0") in ("1", "true", "yes"))
    except Exception as e:
        print(f"[notify] could not make action links: {e}", flush=True)
        return ev
    return {**ev, "links": links} if links else ev


async def dispatch(ev):
    """Send an event to every enabled notification subscribed to its new state."""
    rows = db.q("SELECT * FROM notifications WHERE enabled=1")
    if ev.get("only"):                                       # a sensor with its own channels (by name)
        want = {x.lower() for x in ev["only"]}
        rows = [r for r in rows if r["name"].lower() in want]
    for n in rows:
        n = db.parse_cfg(n)
        states = {s.strip() for s in n["states"].split(",")}
        # info events (auto-restart ...) go to every channel that wants problems
        if not (ev["new"] in states or (ev.get("kind") == "info" and states & {"down", "warning"})):
            continue
        try:
            await send(n, with_links(n, ev))
        except Exception as e:
            print(f"[notify] '{n['name']}' failed: {e}", flush=True)


async def dispatch_info(device_name, title, message):
    """Informational message (not a state change), e.g. 'container restarted automatically'."""
    import time
    await dispatch({"ts": time.time(), "sensor_id": 0, "device_name": device_name, "sensor_name": title,
                    "old": "info", "new": "info", "kind": "info", "message": message})
