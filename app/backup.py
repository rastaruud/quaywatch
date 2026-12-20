"""Configuration export / import and database backup."""
import json
import os
import re
import tempfile
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response

from . import cfgyaml, common, db, deps, drift, kuma, schedules, sensors
from .common import audit, kv_get, kv_set

FORMAT = "quaywatch-config"
LEGACY_FORMATS = ("dockmon-config",)   # files exported by the old DockMon can still be imported
SETTING_KEYS = ("digest_mode", "digest_to", "digest_hour", "base_url", "status_enabled", "status_title", "status_message", "installer_url",
                "smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_from", "smtp_verify", "require_mfa", "ip_allow",
                # name/look/retention and alert noise (Settings > General), weekly update digest
                "ui_name", "ui_tagline", "ui_accent", "ui_retention_days", "ui_history_days", "ui_flap_changes", "ui_flap_minutes", "ui_group_min", "ui_image_skip", "quiet_hours", "auto_export",
                "updates_mode", "updates_day", "updates_hour", "report_mode", "report_to", "report_csv", "report_pdf")
SECRET_FIELDS = ("token", "password", "user_key", "webhook_url")
MAX_BYTES = 2_000_000


def _sensor_row(s):
    cfg = json.loads(s["config"] or "{}")
    return {"name": s["name"], "type": s["type"], "config": cfg, "interval": s["interval"], "warn": s["warn"], "crit": s["crit"],
            "enabled": bool(s["enabled"]), "auto": bool(s["auto"]), "ext_key": s["ext_key"] or "",
            "runbook": s["runbook"] or "", "flap_limit": s["flap_limit"]}


def export_config():
    devs = db.q("SELECT * FROM devices WHERE source!='agent' ORDER BY id")
    names = {d["id"]: d for d in db.q("SELECT id, name, source, ext_id FROM devices")}
    out_devs = []
    for d in devs:
        plist = [names[i] for i in deps.parents(d) if i in names]
        parent = plist[0] if plist else None
        item = {"name": d["name"], "host": d["host"], "source": d["source"], "ext_id": d["ext_id"] or "", "url": "" if d["url_auto"] else d["url"],
                "tags": d["tags"], "autorestart": bool(d["autorestart"]), "ar_max": d["ar_max"], "ar_delay": d["ar_delay"],
                "public": bool(d["public"]), "auto_update": d["auto_update"] or "",
                "parent": {"name": parent["name"], "source": parent["source"], "ext_id": parent["ext_id"] or ""} if parent else None,
                "parents": [{"name": p["name"], "source": p["source"], "ext_id": p["ext_id"] or ""} for p in plist],
                "sensors": [_sensor_row(s) for s in db.q("SELECT * FROM sensors WHERE device_id=? ORDER BY id", (d["id"],))]}
        if d["source"] == "docker":                     # auto-created: only keep what a person has changed
            item["sensors"] = [s for s in item["sensors"] if not s["auto"] or s["warn"] is not None or s["crit"] is not None or not s["enabled"] or s["runbook"] or s["flap_limit"] is not None]
        out_devs.append(item)
    notifs = []
    for n in db.q("SELECT * FROM notifications ORDER BY id"):
        cfg = json.loads(n["config"] or "{}")
        for k in SECRET_FIELDS:
            if cfg.get(k):
                cfg[k] = "********"
        notifs.append({"name": n["name"], "type": n["type"], "config": cfg, "states": n["states"], "enabled": bool(n["enabled"])})
    rules = [{k: r[k] for k in ("name", "enabled", "scope", "scope_value", "states", "recipients", "delay_min", "cooldown_min",
                                "escalate_min", "escalate_to", "subject", "body")} for r in db.q("SELECT * FROM alert_rules ORDER BY id")]
    maint = [{k: m[k] for k in ("name", "kind", "start_ts", "end_ts", "days", "start_min", "end_min", "enabled")}
             | {"device": names[m["device_id"]]["name"] if m["device_id"] in names else None}
             for m in db.q("SELECT * FROM maintenance WHERE auto=0 ORDER BY id")]
    sched = [{"name": r["name"], "container": r["container"], "action": r["action"], "days": r["days"], "time": schedules.fmt_time(r["minute"]), "enabled": bool(r["enabled"])}
             for r in db.q("SELECT * FROM schedules ORDER BY id")]
    hosts = [{k: h[k] for k in ("name", "kind", "address", "tls", "ssh_user", "ssh_port", "ssh_proxy", "ssh_sni", "enabled", "note")}
             for h in db.q("SELECT * FROM hosts ORDER BY id")]
    settings = {r["key"]: r["value"] for r in db.q("SELECT key, value FROM settings") if r["key"] in SETTING_KEYS or r["key"].startswith("warn_") or r["key"].startswith("crit_")}
    from . import main as _m  # noqa: F401  (limits live next to the app)
    return {"format": FORMAT, "version": 1, "app": common.name(), "app_version": common.VERSION, "exported": time.time(),
            "note": "Secrets (passwords, tokens, keys, certificates, user accounts) are not part of this file.",
            "limits": _m.get_settings(), "settings": settings, "devices": out_devs, "notifications": notifs, "alert_rules": rules,
            "maintenance": maint, "schedules": sched, "hosts": hosts}


# ----------------------------------------------------------------- import ----
def _num(v, lo=None, hi=None, default=None):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if lo is not None and f < lo:
        return default
    if hi is not None and f > hi:
        return default
    return f


def _find_device(spec):
    if not isinstance(spec, dict):
        return None
    if spec.get("source") in ("docker", "agent") and spec.get("ext_id"):
        return db.one("SELECT * FROM devices WHERE source=? AND ext_id=?", (spec["source"], spec["ext_id"]))
    return db.one("SELECT * FROM devices WHERE source='manual' AND name=?", (spec.get("name", ""),))


def _parents_of(did):
    row = db.one("SELECT parent_id, parent_ids FROM devices WHERE id=?", (did,))
    return deps.parents(row) if row else []


def import_config(data, dry=False):
    if not isinstance(data, dict) or data.get("format") not in (FORMAT, *LEGACY_FORMATS):
        raise HTTPException(400, "this is not a Quaywatch configuration file")
    if int(data.get("version", 0)) != 1:
        raise HTTPException(400, "unsupported configuration version")
    r = {"devices_added": 0, "devices_updated": 0, "sensors_added": 0, "sensors_updated": 0, "notifications": 0, "rules": 0,
         "maintenance": 0, "schedules": 0, "hosts": 0, "settings": 0, "skipped": [], "warnings": []}
    devs = data.get("devices") or []
    if not isinstance(devs, list) or len(devs) > 5000:
        raise HTTPException(400, "devices must be a list (max 5000)")
    pending_parents = []
    for item in devs:
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            r["skipped"].append("a device without a name"); continue
        if item.get("source") not in ("manual", "docker"):
            r["skipped"].append(f"{item.get('name')}: source {item.get('source')!r} is not imported"); continue
        cur = _find_device(item)
        url = str(item.get("url") or "")[:500]
        if url and not url.startswith(("http://", "https://")):
            url = ""
        fields = (str(item["name"]).strip()[:100], str(item.get("host") or "")[:200], url, 0 if url else 1,
                  re.sub(r"[^\w .:+,-]", "", str(item.get("tags") or ""))[:200], int(bool(item.get("autorestart"))),
                  int(_num(item.get("ar_max"), 1, 20, 3)), int(_num(item.get("ar_delay"), 10, 3600, 60)), int(bool(item.get("public"))),
                  str(item.get("auto_update") or "")[:5])
        if cur:
            r["devices_updated"] += 1
            if not dry:
                db.x("UPDATE devices SET name=?, host=?, url=?, url_auto=?, tags=?, autorestart=?, ar_max=?, ar_delay=?, public=?, auto_update=? WHERE id=?",
                     (*fields, cur["id"]))
            did = cur["id"]
        else:
            if item["source"] == "docker":
                r["skipped"].append(f"{item['name']}: container does not exist on this system (yet)")
                continue
            r["devices_added"] += 1
            did = None
            if not dry:
                did = db.x("INSERT INTO devices(name, host, source, created, url, url_auto, tags, autorestart, ar_max, ar_delay, public, auto_update) "
                           "VALUES (?,?, 'manual', ?, ?,?,?,?,?,?,?,?)", (fields[0], fields[1], time.time(), *fields[2:]))
        want = item.get("parents") if isinstance(item.get("parents"), list) else ([item["parent"]] if item.get("parent") else [])
        if want:
            pending_parents.append((did, want[:deps.MAX_PARENTS]))
        for s in item.get("sensors") or []:
            if not isinstance(s, dict) or s.get("type") not in sensors.SENSOR_TYPES or not isinstance(s.get("config", {}), dict):
                r["skipped"].append(f"{item['name']}: sensor {s.get('name') if isinstance(s, dict) else '?'} not valid"); continue
            iv = int(_num(s.get("interval"), 5, 86400, 60))
            warn, crit = _num(s.get("warn")), _num(s.get("crit"))
            runbook = str(s.get("runbook") or "").replace("\r", "").strip()[:600]
            fl = _num(s.get("flap_limit"), 0, 50, None)
            fl = None if fl is None else int(fl)
            ex = None
            if did:
                ex = db.one("SELECT * FROM sensors WHERE device_id=? AND ((ext_key!='' AND ext_key=?) OR name=?)", (did, s.get("ext_key") or "\0", str(s.get("name", ""))))
            if ex:
                r["sensors_updated"] += 1
                if not dry:
                    db.x("UPDATE sensors SET interval=?, warn=?, crit=?, enabled=? WHERE id=?", (iv, warn, crit, int(bool(s.get("enabled", True))), ex["id"]))
                    if "runbook" in s or "flap_limit" in s:             # files from older versions do not have these: keep what is stored
                        db.x("UPDATE sensors SET runbook=?, flap_limit=? WHERE id=?", (runbook, fl, ex["id"]))
            elif not s.get("auto"):
                r["sensors_added"] += 1
                if not dry and did:
                    db.x("INSERT INTO sensors(device_id, name, type, config, interval, warn, crit, enabled, unit, runbook, flap_limit) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (did, str(s.get("name", "sensor"))[:100], s["type"], json.dumps(s.get("config") or {}), iv, warn, crit,
                          int(bool(s.get("enabled", True))), sensors.SENSOR_TYPES[s["type"]][1], runbook, fl))
    if not dry:
        for did, specs in pending_parents:
            if not did:
                continue
            ids = []
            for spec in specs:
                par = _find_device(spec)
                if par and par["id"] != did and par["id"] not in ids and not deps.reaches(par["id"], did, _parents_of):
                    ids.append(par["id"])
            db.x("UPDATE devices SET parent_id=?, parent_ids=? WHERE id=?", (ids[0] if ids else None, deps.dump(ids), did))
    for n in data.get("notifications") or []:
        if not isinstance(n, dict) or not n.get("name") or not n.get("type") or not isinstance(n.get("config", {}), dict):
            continue
        from . import notify
        if n["type"] not in notify.NOTIFY_TYPES:
            r["skipped"].append(f"notification {n['name']}: unknown type"); continue
        ex = db.one("SELECT * FROM notifications WHERE name=?", (n["name"],))
        cfg = dict(n["config"])
        old = json.loads(ex["config"]) if ex else {}
        for k in SECRET_FIELDS:
            if cfg.get(k) in ("********", "", None):
                if old.get(k):
                    cfg[k] = old[k]
                else:
                    cfg.pop(k, None)
                    if k in n["config"]:
                        r["warnings"].append(f"notification {n['name']}: {k} is missing, enter it again")
        r["notifications"] += 1
        if not dry:
            if ex:
                db.x("UPDATE notifications SET type=?, config=?, states=?, enabled=? WHERE id=?",
                     (n["type"], json.dumps(cfg), str(n.get("states") or "down,warning,up"), int(bool(n.get("enabled", True))), ex["id"]))
            else:
                db.x("INSERT INTO notifications(name, type, config, states, enabled) VALUES (?,?,?,?,?)",
                     (n["name"][:100], n["type"], json.dumps(cfg), str(n.get("states") or "down,warning,up"), int(bool(n.get("enabled", True)))))
    for a in data.get("alert_rules") or []:
        if not isinstance(a, dict) or not a.get("name"):
            continue
        vals = (str(a["name"])[:100], int(bool(a.get("enabled", True))), a.get("scope") if a.get("scope") in ("all", "device", "tag", "stack", "type") else "all",
                str(a.get("scope_value") or "")[:200], str(a.get("states") or "down,warning,up")[:50], str(a.get("recipients") or "")[:500],
                int(_num(a.get("delay_min"), 0, 1440, 0)), int(_num(a.get("cooldown_min"), 0, 1440, 0)), int(_num(a.get("escalate_min"), 0, 10080, 0)),
                str(a.get("escalate_to") or "")[:500], str(a.get("subject") or "")[:300], str(a.get("body") or "")[:5000])
        ex = db.one("SELECT id FROM alert_rules WHERE name=?", (vals[0],))
        r["rules"] += 1
        if not dry:
            if ex:
                db.x("UPDATE alert_rules SET name=?, enabled=?, scope=?, scope_value=?, states=?, recipients=?, delay_min=?, cooldown_min=?, escalate_min=?, escalate_to=?, subject=?, body=? WHERE id=?", (*vals, ex["id"]))
            else:
                db.x("INSERT INTO alert_rules(name, enabled, scope, scope_value, states, recipients, delay_min, cooldown_min, escalate_min, escalate_to, subject, body) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", vals)
    for m in data.get("maintenance") or []:
        if not isinstance(m, dict) or not m.get("name") or m.get("kind") not in ("once", "weekly"):
            continue
        dev = db.one("SELECT id FROM devices WHERE name=?", (m.get("device"),)) if m.get("device") else None
        if db.one("SELECT 1 FROM maintenance WHERE name=? AND auto=0", (m["name"],)):
            continue
        r["maintenance"] += 1
        if not dry:
            db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts, days, start_min, end_min, enabled) VALUES (?,?,?,?,?,?,?,?,?)",
                 (m["name"][:100], dev["id"] if dev else None, m["kind"], _num(m.get("start_ts")), _num(m.get("end_ts")), str(m.get("days") or "")[:20],
                  m.get("start_min"), m.get("end_min"), int(bool(m.get("enabled", True)))))
    for sc in data.get("schedules") or []:
        try:
            minute, days = schedules.parse_time(sc.get("time")), schedules.clean_days(sc.get("days"))
            ok = isinstance(sc, dict) and sc.get("name") and sc.get("action") in schedules.ACTIONS and minute is not None and sc.get("container")
        except (ValueError, AttributeError):
            ok = False
        if not ok:
            r["skipped"].append(f"schedule {sc.get('name') if isinstance(sc, dict) else '?'}: not valid")
            continue
        if db.one("SELECT 1 FROM schedules WHERE name=?", (sc["name"],)):
            continue
        r["schedules"] += 1
        if not dry:
            db.x("INSERT INTO schedules(name, container, action, days, minute, enabled, created) VALUES (?,?,?,?,?,?,?)",
                 (str(sc["name"])[:60], str(sc["container"])[:200], sc["action"], days, minute, int(bool(sc.get("enabled", True))), time.time()))
    for h in data.get("hosts") or []:
        if not isinstance(h, dict) or not h.get("name") or h.get("kind") not in ("tcp", "ssh"):
            continue
        if db.one("SELECT 1 FROM hosts WHERE name=?", (h["name"],)):
            continue
        from . import hosts as H
        try:
            hi = H.validate(H.HostIn(name=h["name"], kind=h["kind"], address=h.get("address", ""), tls=bool(h.get("tls", True)),
                                     ssh_user=h.get("ssh_user") or "root", ssh_port=int(h.get("ssh_port") or 22), ssh_proxy=h.get("ssh_proxy") or "",
                                     ssh_sni=h.get("ssh_sni") or "", enabled=bool(h.get("enabled", True)), note=h.get("note") or ""))
        except HTTPException as e:
            r["skipped"].append(f"host {h['name']}: {e.detail}"); continue
        r["hosts"] += 1
        r["warnings"].append(f"host {h['name']}: upload its certificates / SSH key again")
        if not dry:
            db.x("INSERT INTO hosts(name, kind, address, tls, ssh_user, ssh_port, ssh_proxy, ssh_sni, enabled, note, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (hi.name, hi.kind, hi.address, int(hi.tls), hi.ssh_user, hi.ssh_port, hi.ssh_proxy, hi.ssh_sni, int(hi.enabled), hi.note, time.time()))
    for k, v in (data.get("settings") or {}).items():
        if k in SETTING_KEYS and k not in ("ip_allow", "require_mfa") and isinstance(v, (str, int, float)):
            r["settings"] += 1
            if not dry:
                kv_set(k, v)
    lim = data.get("limits")
    if isinstance(lim, dict):
        from . import main as _m
        for k, v in lim.items():
            if k in _m.SETTING_DEFAULTS and _num(v, 1, 100) is not None:
                r["settings"] += 1
                if not dry:
                    db.x("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(_num(v))))
    return r


def parse_upload(raw):
    """Bytes of an uploaded file -> (configuration dict, extra skipped, extra notes, where it came from).
    JSON or YAML; an Uptime Kuma backup is converted first."""
    text = raw.decode("utf-8-sig", "replace")
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = cfgyaml.load(text)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if kuma.is_backup(data):
        cfg, skipped, notes = kuma.convert(data)
        return cfg, skipped, notes, "kuma"
    return data, [], [], "quaywatch"


def register(app):
    async def export_yaml():
        data = export_config()
        audit("configuration exported", "", f"{len(data['devices'])} devices, YAML")
        return Response(cfgyaml.dump(data), media_type="text/yaml; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{common.name().lower()}-config.yaml"', "Cache-Control": "no-store"})

    async def export():
        data = export_config()
        audit("configuration exported", "", f"{len(data['devices'])} devices")
        stamp = time.strftime("%Y%m%d-%H%M")
        return Response(json.dumps(data, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{common.name().lower()}-config-{stamp}.json"', "Cache-Control": "no-store"})

    async def import_(request: Request, dry: bool = False):
        raw = await request.body()
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "file too large")
        data, skipped, notes, origin = parse_upload(raw)
        res = import_config(data, dry=bool(dry))
        res["skipped"] = skipped + res["skipped"]
        res["warnings"] = notes + res["warnings"]
        if not dry:
            audit("configuration imported", "", f"{res['devices_added']} new devices, {res['sensors_added']} new sensors" + (" (from Uptime Kuma)" if origin == "kuma" else ""))
        return {"dry": bool(dry), "origin": origin, **res}

    def drift_of(raw):
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "file too large")
        data, _skipped, _notes, origin = parse_upload(raw)
        if origin != "quaywatch" or not isinstance(data, dict) or data.get("format") not in (FORMAT, *LEGACY_FORMATS):
            raise HTTPException(400, "this is not a Quaywatch configuration file")
        return {**drift.compare(data, export_config())}

    async def drift_upload(request: Request):
        res = drift_of(await request.body())
        audit("configuration compared", "", f"{res['total']} difference(s)")
        return {"source": "upload", **res}

    async def drift_file():
        path = os.environ.get("DOCKMON_CONFIG_FILE", "").strip()
        if not path:
            raise HTTPException(404, "no file configured: set CONFIG_FILE in the stack (a path inside the container, for example /config/quaywatch.yaml)")
        try:
            with open(path, "rb") as f:
                raw = f.read(MAX_BYTES + 1)
        except OSError as e:
            raise HTTPException(404, f"cannot read {path}: {e.strerror or e}")
        return {"source": path, **drift_of(raw)}

    async def database():
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.backup_to(path)
            with open(path, "rb") as f:
                blob = f.read()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        audit("database backup downloaded", "", f"{len(blob)} bytes")
        stamp = time.strftime("%Y%m%d-%H%M")
        return Response(blob, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="{common.name().lower()}-{stamp}.db"', "Cache-Control": "no-store"})

    app.get("/api/config/export")(export)
    app.get("/api/config/export.yaml")(export_yaml)
    app.post("/api/config/import")(import_)
    app.post("/api/config/drift")(drift_upload)
    app.get("/api/config/drift")(drift_file)
    app.get("/api/backup/database")(database)
    return {"export": export, "export_yaml": export_yaml, "import": import_, "database": database}
