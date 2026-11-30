"""Certificate discovery: devices that have an https address but no SSL certificate sensor for it yet."""
import json
from urllib.parse import urlsplit

from . import db, sensors

DEFAULTS = {"interval": 21600, "warn": 21, "crit": 7}      # the same limits as a hand-made SSL sensor


def target(url):
    """'https://Host.Example.com:8443/path' -> ('host.example.com', 8443); None for anything that is not https or has no valid host."""
    try:
        u = urlsplit((url or "").strip())
        host, port = (u.hostname or "").rstrip(".").lower(), u.port or 443
    except ValueError:
        return None
    if u.scheme != "https" or not host or not sensors._valid_host(host) or not 1 <= port <= 65535:
        return None
    return host, port


def existing_targets(rows):
    """(host, port) pairs of the SSL sensors that already exist; a sensor without a host uses its device's host."""
    out = set()
    for r in rows:
        try:
            cfg = json.loads(r["config"] or "{}")
        except ValueError:
            cfg = {}
        host = (cfg.get("host") or r.get("dhost") or "").strip().lower()
        if host:
            out.add((host, int(cfg.get("port") or 443)))
    return out


def candidates():
    have = existing_targets([dict(r) for r in db.q("SELECT s.config, d.host AS dhost FROM sensors s JOIN devices d ON d.id=s.device_id WHERE s.type='ssl_cert'")])
    out, seen = [], set(have)
    for d in db.q("SELECT id, name, url FROM devices WHERE url!='' ORDER BY name COLLATE NOCASE"):
        t = target(d["url"])
        if not t or t in seen:
            continue
        seen.add(t)
        out.append({"device_id": d["id"], "device": d["name"], "host": t[0], "port": t[1]})
    return out
