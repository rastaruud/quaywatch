"""E-mail alert rules (who gets which mail, when), escalation, acknowledgement, summary mails."""
import asyncio
import datetime
import html as _html
import re
import time
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import common, db, mailer, maint, snooze, stats
from .common import audit, kv_bool, kv_get, kv_set

SCOPES = ("all", "device", "tag", "stack", "type")
DEFAULT_SUBJECT = "[{name}] {device} / {sensor} is {STATE}"
DEFAULT_BODY = """{device} / {sensor}
Status: {old} -> {new}
{message}
{runbook_line}{last_note_line}
Since: {time}
{url}"""
_tasks = set()
_last_sent = {}              # (rule, sensor) -> ts   (cooldown)
_problem_mailed = set()      # (rule, sensor) a problem mail went out -> a recovery mail is wanted


def _spawn(coro):
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def base_url():
    return (kv_get("base_url") or kv_get("oidc_public_url") or "").strip().rstrip("/")


def render(tpl, values):
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), tpl or "")


def _fmt_ts(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def values_for(ev, device, sensor):
    base = base_url()
    dur = ""
    if sensor and sensor.get("since"):
        s = int(max(0, time.time() - sensor["since"]))
        dur = f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{s // 60}m {s % 60}s"
    unit = (sensor or {}).get("unit") or ""
    val = (sensor or {}).get("value")
    return {"name": common.name(), "device": ev["device_name"], "sensor": ev["sensor_name"], "old": ev["old"], "new": ev["new"],
            "STATE": ev["new"].upper(), "message": ev.get("message") or "", "time": _fmt_ts(ev["ts"]),
            "url": f"{base}/#/sensor/{ev['sensor_id']}" if base and ev.get("sensor_id") else "",
            "value": "" if val is None else f"{val:g} {unit}".strip(), "type": (sensor or {}).get("type", ""),
            "runbook": (sensor or {}).get("runbook") or "", "runbook_line": f"What to do: {sensor['runbook']}\n" if (sensor or {}).get("runbook") and ev["new"] != "up" else "",
            "last_note": ev.get("last_note") or "", "last_note_line": f"Last time: {ev['last_note']}\n" if ev.get("last_note") and ev["new"] != "up" else "",
            "stack": (device or {}).get("grp", ""), "tags": (device or {}).get("tags", ""), "duration": dur}


# ---------------------------------------------------------------- matching ----
def rule_matches(rule, device, sensor):
    sc, val = rule["scope"], (rule["scope_value"] or "").strip()
    if sc == "all":
        return True
    if sc == "device":
        return str(device["id"]) == val or device["name"].lower() == val.lower()
    if sc == "tag":
        return val.lower() in [t.strip().lower() for t in (device.get("tags") or "").split(",") if t.strip()]
    if sc == "stack":
        return (device.get("grp") or "").lower() == val.lower()
    if sc == "type":
        return sensor["type"] == val
    return False


def rules_for(device, sensor):
    return [r for r in db.q("SELECT * FROM alert_rules WHERE enabled=1 ORDER BY id") if rule_matches(r, device, sensor)]


# ---------------------------------------------------------------- dispatch ----
async def _send_rule_mail(rule, ev, device, sensor, to=None, prefix=""):
    v = values_for(ev, device, sensor)
    subject = prefix + render(rule["subject"] or DEFAULT_SUBJECT, v)
    body = render(rule["body"] or DEFAULT_BODY, v)
    try:
        await asyncio.to_thread(mailer.send_mail, to or rule["recipients"], subject, body)
        return True
    except Exception as e:
        print(f"[alerts] rule '{rule['name']}': {e}", flush=True)
        audit("mail failed", rule["name"], str(e)[:200], who="system", ip="")
        return False


def _still(sensor_id, status, since):
    """Is the sensor still in this problem (not recovered, not acknowledged, not in maintenance)?"""
    cur = db.one("SELECT status, since, ack_ts, snooze_until, device_id FROM sensors WHERE id=?", (sensor_id,))
    if not cur or cur["status"] != status or cur["ack_ts"] or snooze.active(cur["snooze_until"]):
        return False
    if maint.active(cur["device_id"], time.time()):
        return False
    return True


async def _delayed(rule, ev, device, sensor):
    await asyncio.sleep(rule["delay_min"] * 60)
    if _still(ev["sensor_id"], ev["new"], sensor.get("since")):
        if await _send_rule_mail(rule, ev, device, sensor):
            _problem_mailed.add((rule["id"], ev["sensor_id"]))
            _last_sent[(rule["id"], ev["sensor_id"])] = time.time()


async def _escalate(rule, ev, device, sensor):
    await asyncio.sleep(rule["escalate_min"] * 60)
    if _still(ev["sensor_id"], ev["new"], sensor.get("since")):
        await _send_rule_mail(rule, ev, device, sensor, to=rule["escalate_to"], prefix="[ESCALATED] ")
        audit("alert escalated", f"{ev['device_name']} / {ev['sensor_name']}", rule["name"], who="system", ip="")


async def on_change(ev, device, sensor):
    """A sensor changed state (and nobody muted it): apply every matching mail rule."""
    if not mailer.configured():
        return
    now = time.time()
    for rule in rules_for(device, sensor):
        states = {s.strip() for s in rule["states"].split(",")}
        key = (rule["id"], ev["sensor_id"])
        if ev["new"] not in states:
            continue
        if ev["new"] == "up":
            wanted = key in _problem_mailed if rule["delay_min"] else ev["old"] in ("warning", "down")
            if not wanted:
                continue
            _problem_mailed.discard(key)
            _spawn(_send_rule_mail(rule, ev, device, sensor))
            continue
        if rule["cooldown_min"] and now - _last_sent.get(key, 0) < rule["cooldown_min"] * 60:
            continue
        if rule["escalate_min"] and rule["escalate_to"]:
            _spawn(_escalate(rule, ev, device, sensor))
        if rule["delay_min"]:
            _spawn(_delayed(rule, ev, device, sensor))
        else:
            _last_sent[key] = now
            _problem_mailed.add(key)
            _spawn(_send_rule_mail(rule, ev, device, sensor))


# ------------------------------------------------------------------ digest ----
def build_digest(days, now=None):
    """(subject, text, html) of the summary mail for the last `days` days."""
    now = now or time.time()
    since = now - days * 86400
    sens = db.q("SELECT s.*, d.name AS dname FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.enabled=1")
    counts = {k: 0 for k in ("up", "warning", "down", "unknown")}
    for s in sens:
        counts[s["status"] if s["status"] in counts else "unknown"] += 1
    problems = sorted([s for s in sens if s["status"] in ("down", "warning")], key=lambda s: (s["status"] != "down", s["dname"]))
    inc = db.q("SELECT device_name, sensor_name, COUNT(*) n FROM events WHERE ts>=? AND new IN ('down','warning') "
               "GROUP BY device_name, sensor_name ORDER BY n DESC LIMIT 8", (since,))
    up = stats.uptime(now)
    key = "d7" if days >= 7 else "d1"
    avail = []
    for s in sens:
        u = up.get(s["id"]) if isinstance(up, dict) else None
        if u and u.get(key) is not None:
            avail.append((u[key], s["dname"], s["name"]))
    avail.sort()
    updates = [s for s in sens if s["type"] == "docker_image" and s["status"] == "warning"]
    period = "week" if days >= 7 else "day"
    subject = f"[{common.name()}] {'Weekly' if days >= 7 else 'Daily'} summary: {counts['down']} down, {counts['warning']} warning"
    t = [f"{common.name()} - summary of the last {period}", "", f"Now: {counts['up']} OK, {counts['warning']} warning, {counts['down']} down, {counts['unknown']} unknown", ""]
    if problems:
        t.append("Open problems:")
        t += [f"  - {s['dname']} / {s['name']}: {s['status'].upper()} - {s['message']}" for s in problems[:20]]
        t.append("")
    if inc:
        t.append(f"Most incidents in the last {period}:")
        t += [f"  - {r['device_name']} / {r['sensor_name']}: {r['n']}x" for r in inc]
        t.append("")
    if avail:
        t.append(f"Lowest availability ({'7 days' if days >= 7 else '24 h'}):")
        t += [f"  - {d} / {n}: {p:.2f} %" for p, d, n in avail[:6] if p < 100]
        t.append("")
    if updates:
        t.append("Image updates available:")
        t += [f"  - {s['dname']}" for s in updates[:20]]
        t.append("")
    if base_url():
        t.append(base_url())
    text = "\n".join(t).strip() + "\n"
    e = _html.escape
    rows = "".join(f"<tr><td>{e(s['dname'])} / {e(s['name'])}</td><td style='color:{'#c62828' if s['status'] == 'down' else '#b8860b'}'><b>{s['status'].upper()}</b></td><td>{e(s['message'])}</td></tr>" for s in problems[:20])
    html = (f"<div style='font-family:system-ui,Segoe UI,sans-serif;font-size:14px'><h2 style='margin:0 0 8px'>{e(common.name())} – last {period}</h2>"
            f"<p><b style='color:#2e7d32'>{counts['up']} OK</b> · <b style='color:#b8860b'>{counts['warning']} warning</b> · <b style='color:#c62828'>{counts['down']} down</b> · {counts['unknown']} unknown</p>"
            + (f"<h3>Open problems</h3><table cellpadding='4' style='border-collapse:collapse'>{rows}</table>" if problems else "<p>No open problems.</p>")
            + ("<h3>Most incidents</h3><ul>" + "".join(f"<li>{e(r['device_name'])} / {e(r['sensor_name'])}: {r['n']}×</li>" for r in inc) + "</ul>" if inc else "")
            + ("<h3>Lowest availability</h3><ul>" + "".join(f"<li>{e(d)} / {e(n)}: {p:.2f} %</li>" for p, d, n in avail[:6] if p < 100) + "</ul>" if any(p < 100 for p, _, _ in avail[:6]) else "")
            + ("<h3>Image updates available</h3><ul>" + "".join(f"<li>{e(s['dname'])}</li>" for s in updates[:20]) + "</ul>" if updates else "")
            + (f"<p><a href='{e(base_url())}'>{e(base_url())}</a></p>" if base_url() else "") + "</div>")
    return subject, text, html


def digest_due(now=None):
    """'daily' / 'weekly' when the summary mail should go out now, else ''."""
    mode = kv_get("digest_mode", "off")
    if mode not in ("daily", "weekly") or not mailer.configured() or not mailer.split_recipients(kv_get("digest_to")):
        return ""
    now = now or time.time()
    lt = time.localtime(now)
    try:
        hour = int(kv_get("digest_hour", "7"))
    except ValueError:
        hour = 7
    if lt.tm_hour < hour or (mode == "weekly" and lt.tm_wday != 0):
        return ""
    today = time.strftime("%Y-%m-%d", lt)
    return mode if kv_get("digest_last") != today else ""


async def maybe_send_digest(now=None):
    mode = digest_due(now)
    if not mode:
        return False
    kv_set("digest_last", time.strftime("%Y-%m-%d", time.localtime(now or time.time())))     # mark first: never send twice
    subject, text, html = build_digest(7 if mode == "weekly" else 1, now)
    try:
        await asyncio.to_thread(mailer.send_mail, kv_get("digest_to"), subject, text, html)
    except Exception as e:
        print(f"[alerts] summary mail failed: {e}", flush=True)
        audit("mail failed", "summary", str(e)[:200], who="system", ip="")
        return False
    audit("summary mail sent", mode, who="system", ip="")
    return True


# --------------------------------------------------- image update digest ----
def pending_updates():
    """[(container/device name, message)] of every enabled image-update sensor that reports a newer image."""
    return [(r["dn"], r["message"] or "") for r in db.q(
        "SELECT d.name AS dn, s.message FROM sensors s JOIN devices d ON d.id=s.device_id "
        "WHERE s.type='docker_image' AND s.enabled=1 AND s.status='warning' ORDER BY d.name COLLATE NOCASE")]


def build_updates_digest():
    """(title, text) or None when nothing is waiting."""
    items = pending_updates()
    if not items:
        return None
    lines = [f"- {n}" + (f": {m}" if m else "") for n, m in items[:40]]
    if len(items) > 40:
        lines.append(f"... and {len(items) - 40} more")
    text = "\n".join(lines) + (f"\n\n{base_url()}" if base_url() else "")
    return f"{len(items)} container image update{'s' if len(items) != 1 else ''} waiting", text


def updates_due(now=None):
    """True when the update digest should go out now (once per chosen weekday, after the chosen hour)."""
    if kv_get("updates_mode", "off") != "weekly":
        return False
    now = now or time.time()
    lt = time.localtime(now)
    try:
        day, hour = int(kv_get("updates_day", "0")), int(kv_get("updates_hour", "8"))
    except ValueError:
        day, hour = 0, 8
    if lt.tm_wday != day or lt.tm_hour < hour:
        return False
    return kv_get("updates_last") != time.strftime("%Y-%m-%d", lt)


async def maybe_send_updates(now=None):
    """Sends the digest to every notification channel and, if mail is set up, to the summary-mail recipients."""
    if not updates_due(now):
        return False
    kv_set("updates_last", time.strftime("%Y-%m-%d", time.localtime(now or time.time())))      # mark first: never twice a day
    built = build_updates_digest()
    if not built:
        return False
    title, text = built
    from . import notify
    try:
        await notify.dispatch_info(common.name(), title, text)
    except Exception as e:
        print(f"[alerts] update digest (channels) failed: {e}", flush=True)
    to = kv_get("digest_to")
    if mailer.configured() and mailer.split_recipients(to):
        try:
            await asyncio.to_thread(mailer.send_mail, to, f"[{common.name()}] {title}", text)
        except Exception as e:
            print(f"[alerts] update digest (mail) failed: {e}", flush=True)
    audit("update digest sent", title, who="system", ip="")
    return True


class UpdatesDigestIn(BaseModel):
    mode: str = "off"
    day: int = Field(default=0, ge=0, le=6)
    hour: int = Field(default=8, ge=0, le=23)


async def get_updates_digest():
    return {"mode": kv_get("updates_mode", "off"), "day": int(kv_get("updates_day", "0") or 0), "hour": int(kv_get("updates_hour", "8") or 8),
            "waiting": len(pending_updates())}


async def put_updates_digest(b: UpdatesDigestIn):
    if b.mode not in ("off", "weekly"):
        raise HTTPException(400, "mode must be off or weekly")
    kv_set("updates_mode", b.mode)
    kv_set("updates_day", b.day)
    kv_set("updates_hour", b.hour)
    audit("settings changed", "update digest", b.mode)
    return await get_updates_digest()


async def send_updates_now():
    """Sends the digest right away (test), regardless of the schedule."""
    built = build_updates_digest()
    if not built:
        return {"sent": False, "message": "No image updates are waiting."}
    from . import notify
    await notify.dispatch_info(common.name(), *built)
    return {"sent": True, "message": built[0]}


# ------------------------------------------------------------------ routes ----
class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    scope: str = "all"
    scope_value: str = Field(default="", max_length=100)
    states: str = "down,warning,up"
    recipients: str = Field(default="", max_length=500)
    delay_min: int = Field(default=0, ge=0, le=1440)
    cooldown_min: int = Field(default=0, ge=0, le=10080)
    escalate_min: int = Field(default=0, ge=0, le=10080)
    escalate_to: str = Field(default="", max_length=500)
    subject: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=4000)


class TestMailIn(BaseModel):
    to: str = Field(default="", max_length=500)


class DigestIn(BaseModel):
    mode: str = "off"
    to: str = Field(default="", max_length=500)
    hour: int = Field(default=7, ge=0, le=23)


def _check_rule(r: RuleIn):
    if r.scope not in SCOPES:
        raise HTTPException(400, "scope must be one of " + ", ".join(SCOPES))
    if r.scope != "all" and not r.scope_value.strip():
        raise HTTPException(400, "choose what the rule applies to")
    bad = [s for s in r.states.split(",") if s.strip() not in ("up", "warning", "down")]
    if bad or not r.states.strip():
        raise HTTPException(400, "states must be a comma list of down, warning, up")
    try:
        rec = mailer.check_recipients(r.recipients)
        esc = mailer.check_recipients(r.escalate_to)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not rec:
        raise HTTPException(400, "at least one recipient is needed")
    if r.escalate_min and not esc:
        raise HTTPException(400, "escalation needs recipients too")


def _rule_out(row):
    row = dict(row)
    row["enabled"] = bool(row["enabled"])
    return row


async def list_rules():
    return [_rule_out(r) for r in db.q("SELECT * FROM alert_rules ORDER BY id")]


def _vals(r: RuleIn):
    return (r.name.strip(), int(r.enabled), r.scope, r.scope_value.strip(), r.states.replace(" ", ""), ",".join(mailer.split_recipients(r.recipients)),
            r.delay_min, r.cooldown_min, r.escalate_min, ",".join(mailer.split_recipients(r.escalate_to)), r.subject.strip(), r.body)


async def add_rule(r: RuleIn):
    _check_rule(r)
    rid = db.x("INSERT INTO alert_rules(name, enabled, scope, scope_value, states, recipients, delay_min, cooldown_min, escalate_min, escalate_to, subject, body) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", _vals(r))
    audit("alert rule added", r.name.strip())
    return _rule_out(db.one("SELECT * FROM alert_rules WHERE id=?", (rid,)))


async def edit_rule(rid: int, r: RuleIn):
    if not db.one("SELECT id FROM alert_rules WHERE id=?", (rid,)):
        raise HTTPException(404, "rule not found")
    _check_rule(r)
    db.x("UPDATE alert_rules SET name=?, enabled=?, scope=?, scope_value=?, states=?, recipients=?, delay_min=?, cooldown_min=?, escalate_min=?, escalate_to=?, subject=?, body=? WHERE id=?",
         (*_vals(r), rid))
    audit("alert rule edited", r.name.strip())
    return _rule_out(db.one("SELECT * FROM alert_rules WHERE id=?", (rid,)))


async def del_rule(rid: int):
    db.x("DELETE FROM alert_rules WHERE id=?", (rid,))
    audit("alert rule deleted", rid)
    return {"ok": True}


async def test_rule(rid: int):
    rule = db.one("SELECT * FROM alert_rules WHERE id=?", (rid,))
    if not rule:
        raise HTTPException(404, "rule not found")
    ev = {"ts": time.time(), "sensor_id": 0, "device_name": "Example device", "sensor_name": "Example sensor", "old": "up", "new": "down",
          "message": "This is a test of your alert rule."}
    v = values_for(ev, {"grp": "example", "tags": "test"}, {"type": "ping", "value": 12.5, "unit": "ms", "since": time.time() - 90})
    try:
        await asyncio.to_thread(mailer.send_mail, rule["recipients"], "[TEST] " + render(rule["subject"] or DEFAULT_SUBJECT, v), render(rule["body"] or DEFAULT_BODY, v))
    except Exception as e:
        raise HTTPException(502, f"sending failed: {e}")
    return {"ok": True, "to": rule["recipients"]}


async def get_smtp():
    c = mailer.get_smtp()
    c["configured"] = mailer.configured()
    return c


async def put_smtp(body: dict):
    try:
        mailer.save_smtp(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit("mail server changed", mailer.get_smtp()["host"])
    return await get_smtp()


async def test_smtp(b: TestMailIn):
    try:
        rec = mailer.check_recipients(b.to)
        assert rec
    except (ValueError, AssertionError):
        raise HTTPException(400, "enter the address that should receive the test")
    try:
        await asyncio.to_thread(mailer.send_mail, rec, mailer.sample_subject(), f"This is a test mail from {common.name()}.\nIf you can read this, the mail server settings work.\n")
    except Exception as e:
        raise HTTPException(502, f"sending failed: {e}")
    return {"ok": True}


async def get_digest():
    return {"mode": kv_get("digest_mode", "off"), "to": kv_get("digest_to"), "hour": int(kv_get("digest_hour", "7") or 7), "base_url": base_url()}


async def put_digest(b: DigestIn):
    if b.mode not in ("off", "daily", "weekly"):
        raise HTTPException(400, "mode must be off, daily or weekly")
    try:
        rec = mailer.check_recipients(b.to)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if b.mode != "off" and not rec:
        raise HTTPException(400, "enter at least one recipient")
    kv_set("digest_mode", b.mode)
    kv_set("digest_to", ",".join(rec))
    kv_set("digest_hour", b.hour)
    audit("summary mail settings changed", b.mode)
    return await get_digest()


async def test_digest(b: TestMailIn):
    try:
        rec = mailer.check_recipients(b.to or kv_get("digest_to"))
        assert rec
    except (ValueError, AssertionError):
        raise HTTPException(400, "enter the address that should receive the summary")
    subject, text, html = build_digest(7)
    try:
        await asyncio.to_thread(mailer.send_mail, rec, "[TEST] " + subject, text, html)
    except Exception as e:
        raise HTTPException(502, f"sending failed: {e}")
    return {"ok": True}


class BaseIn(BaseModel):
    base_url: str = Field(default="", max_length=300)


async def put_base_url(b: BaseIn):
    u = b.base_url.strip().rstrip("/")
    if u and not re.match(r"^https?://[^\s]+$", u):
        raise HTTPException(400, "the address must start with https:// (or http://)")
    kv_set("base_url", u)
    audit("public address changed", u)
    return {"base_url": u}


class AckIn(BaseModel):
    note: str = Field(default="", max_length=400)
    snooze_hours: int = Field(default=0, ge=0, le=snooze.MAX_HOURS)


async def ack_sensor(sid: int, body: Optional[AckIn] = None):
    """Acknowledge a problem (stops escalation) with an optional note; snooze_hours also holds back all notifications of the sensor
    for that long, even when it is not in a problem (planned work)."""
    body = body or AckIn()
    s = db.one("SELECT s.id, s.status, s.name, d.name AS dname FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.id=?", (sid,))
    if not s:
        raise HTTPException(404, "sensor not found")
    problem = s["status"] in ("down", "warning")
    if not problem and not body.snooze_hours:
        raise HTTPException(400, "only a sensor with a problem can be acknowledged (or snooze it for a while)")
    who = common.ctx.get()[0]
    note = snooze.clean_note(body.note)
    now = time.time()
    until = snooze.until(body.snooze_hours, now) if body.snooze_hours else None
    if problem:
        db.x("UPDATE sensors SET ack_by=?, ack_ts=?, ack_note=?, snooze_until=COALESCE(?, snooze_until) WHERE id=?", (who, now, note, until, sid))
    else:
        db.x("UPDATE sensors SET ack_by=?, ack_note=?, snooze_until=? WHERE id=?", (who, note, until, sid))
    audit("alert snoozed" if until else "alert acknowledged", f"{s['dname']} / {s['name']}", (f"{body.snooze_hours} h" if until else "") + (f" – {note}" if note else ""))
    return {"ok": True, "by": who, "snooze_until": until}


async def unack_sensor(sid: int):
    """Remove the acknowledgement and the snooze of a sensor."""
    s = db.one("SELECT s.id, s.name, d.name AS dname FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.id=?", (sid,))
    if not s:
        raise HTTPException(404, "sensor not found")
    db.x("UPDATE sensors SET ack_by='', ack_ts=NULL, ack_note='', snooze_until=NULL WHERE id=?", (sid,))
    audit("acknowledgement removed", f"{s['dname']} / {s['name']}")
    return {"ok": True}


def register(app):
    app.get("/api/alert-rules")(list_rules)
    app.post("/api/alert-rules")(add_rule)
    app.put("/api/alert-rules/{rid}")(edit_rule)
    app.delete("/api/alert-rules/{rid}")(del_rule)
    app.post("/api/alert-rules/{rid}/test")(test_rule)
    app.get("/api/smtp")(get_smtp)
    app.put("/api/smtp")(put_smtp)
    app.post("/api/smtp/test")(test_smtp)
    app.get("/api/mail/digest")(get_digest)
    app.put("/api/mail/digest")(put_digest)
    app.post("/api/mail/digest-test")(test_digest)
    app.put("/api/mail/base-url")(put_base_url)
    app.get("/api/mail/updates-digest")(get_updates_digest)
    app.put("/api/mail/updates-digest")(put_updates_digest)
    app.post("/api/mail/updates-digest/send")(send_updates_now)
    app.post("/api/sensors/{sid}/ack")(ack_sensor)
    app.delete("/api/sensors/{sid}/ack")(unack_sensor)
