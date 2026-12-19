"""Does the running Quaywatch still match the configuration file you keep in Git?

Compares a configuration file (YAML or JSON, as exported) with the configuration exported right now.
- only_file:    in the file, not here (deleted or renamed since)
- only_running: here, not in the file (added since)
- differs:      in both, with different values (fields listed)
Secrets are masked in exports and never compared. A key the file does not have at all (older file) is not compared."""
MASK = "********"
MAX_ITEMS = 500
DEVICE_FIELDS = ("host", "url", "tags", "autorestart", "ar_max", "ar_delay", "public", "auto_update", "parents")
SENSOR_FIELDS = ("type", "config", "interval", "warn", "crit", "enabled", "runbook", "flap_limit")
AREAS = {"notifications": ("type", "config", "states", "enabled"),
         "alert_rules": ("enabled", "scope", "scope_value", "states", "recipients", "delay_min", "cooldown_min", "escalate_min", "escalate_to", "subject", "body"),
         "maintenance": ("kind", "start_ts", "end_ts", "days", "start_min", "end_min", "enabled", "device"),
         "schedules": ("container", "action", "days", "time", "enabled"),
         "hosts": ("kind", "address", "tls", "ssh_user", "ssh_port", "ssh_proxy", "ssh_sni", "enabled", "note")}


def _empty(v):
    return v is None or v == "" or v == [] or v == {}


def same(a, b):
    if a == MASK or b == MASK:
        return True
    if _empty(a) and _empty(b):
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return all(same(a.get(k), b.get(k)) for k in set(a) | set(b))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-9
    return a == b


def _fields(file_item, run_item, names):
    out = []
    for f in names:
        if f not in file_item:                      # an older file without this key: nothing to compare
            continue
        a, b = file_item.get(f), run_item.get(f)
        if f == "parents":
            a = [p.get("name") if isinstance(p, dict) else p for p in (a or [])]
            b = [p.get("name") if isinstance(p, dict) else p for p in (b or [])]
        if not same(a, b):
            out.append({"field": f, "file": a, "running": b})
    return out


def _index(items, keyfn):
    out = {}
    for it in items or []:
        if isinstance(it, dict):
            out.setdefault(keyfn(it), it)
    return out


def _diff(area, file_items, run_items, keyfn, fieldnames, label=lambda i: str(i.get("name", ""))):
    fi, ri = _index(file_items, keyfn), _index(run_items, keyfn)
    out = []
    for k in sorted(set(fi) | set(ri), key=str):
        if k not in ri:
            out.append({"area": area, "name": label(fi[k]), "kind": "only_file", "fields": []})
        elif k not in fi:
            out.append({"area": area, "name": label(ri[k]), "kind": "only_running", "fields": []})
        else:
            fl = _fields(fi[k], ri[k], fieldnames)
            if fl:
                out.append({"area": area, "name": label(ri[k]), "kind": "differs", "fields": fl})
    return out


def compare(file_cfg, running):
    items = []
    dev_key = lambda d: (d.get("source", ""), d.get("ext_id") or d.get("name", "")) if d.get("source") != "manual" else ("manual", d.get("name", ""))
    fdev, rdev = _index(file_cfg.get("devices"), dev_key), _index(running.get("devices"), dev_key)
    for k in sorted(set(fdev) | set(rdev), key=str):
        f, r = fdev.get(k), rdev.get(k)
        name = (r or f).get("name", "")
        if r is None:
            items.append({"area": "devices", "name": name, "kind": "only_file", "fields": []})
            continue
        if f is None:
            items.append({"area": "devices", "name": name, "kind": "only_running", "fields": []})
            continue
        fl = _fields(f, r, DEVICE_FIELDS)
        if fl:
            items.append({"area": "devices", "name": name, "kind": "differs", "fields": fl})
        skey = lambda s: s.get("ext_key") or s.get("name", "")
        for it in _diff("sensors", f.get("sensors"), r.get("sensors"), skey, SENSOR_FIELDS):
            it["name"] = f"{name} / {it['name']}"
            items.append(it)
    for area, names in AREAS.items():
        items += _diff(area, file_cfg.get(area), running.get(area), lambda i: str(i.get("name", "")).lower(), names)
    for area in ("settings", "limits"):
        f, r = file_cfg.get(area) or {}, running.get(area) or {}
        for k in sorted(set(f) | set(r)):
            if k not in r:
                items.append({"area": area, "name": k, "kind": "only_file", "fields": []})
            elif k not in f:
                items.append({"area": area, "name": k, "kind": "only_running", "fields": []})
            elif not same(f[k], r[k]):
                items.append({"area": area, "name": k, "kind": "differs", "fields": [{"field": "value", "file": f[k], "running": r[k]}]})
    summary = {k: sum(1 for i in items if i["kind"] == k) for k in ("only_file", "only_running", "differs")}
    return {"in_sync": not items, "summary": summary, "total": len(items), "items": items[:MAX_ITEMS], "truncated": len(items) > MAX_ITEMS}
