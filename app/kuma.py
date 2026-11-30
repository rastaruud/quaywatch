"""Uptime Kuma 1.x backup (Settings > Backup > Export, a JSON file) -> a Quaywatch configuration.

Every monitor becomes a device with one sensor; the result goes through the normal import, so you see a preview first.
Not everything has an equivalent here: those monitors are listed as skipped, with the reason."""
import ipaddress
import re
from urllib.parse import urlparse

FORMAT = "quaywatch-config"
SKIP_REASONS = {
    "docker": "Docker monitors are not needed: Quaywatch finds containers itself",
    "group": "groups are only used as a tag here",
}
CERT_WARN, CERT_CRIT = 21, 7           # same defaults as the certificate discovery


def is_backup(data):
    return isinstance(data, dict) and isinstance(data.get("monitorList"), list)


def _int(v, lo, hi, default):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return default
    return n if lo <= n <= hi else default


def _tag(text):
    return re.sub(r"[^\w .:+-]", "", str(text or "")).strip()[:40]


def _codes(raw):
    """Kuma keeps accepted status codes as a list (or a JSON string). One plain number maps to expect_status; ranges like 200-299 are the default here."""
    if isinstance(raw, str):
        try:
            import json
            raw = json.loads(raw)
        except ValueError:
            raw = [raw]
    codes = [str(c).strip() for c in (raw or [])]
    if len(codes) == 1 and codes[0].isdigit() and 100 <= int(codes[0]) <= 599:
        return int(codes[0]), False
    return None, codes not in ([], ["200-299"])


def _host(m):
    host = (m.get("hostname") or "").strip()
    if not host and m.get("url"):
        host = urlparse(str(m["url"])).hostname or ""
    return host


def monitor(m, groups):
    """(device dict or None, [notes], reason or None) for one Kuma monitor."""
    kind = str(m.get("type") or "")
    name = str(m.get("name") or "").strip()[:100]
    if not name:
        return None, [], "a monitor without a name"
    if kind in SKIP_REASONS:
        return None, [], SKIP_REASONS[kind]
    if m.get("upsideDown"):
        return None, [], "'upside down mode' (down when reachable) has no equivalent"
    interval = _int(m.get("interval"), 5, 86400, 60)
    enabled = m.get("active") is not False
    notes, sensors = [], []
    host, url = _host(m), ""
    if kind in ("http", "keyword"):
        url = str(m.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return None, [], "no http(s) address"
        cfg = {"url": url}
        if m.get("ignoreTls"):
            cfg["verify_tls"] = False
        if _int(m.get("maxredirects"), 0, 100, 10) == 0:
            cfg["follow_redirects"] = False
        expect, lost = _codes(m.get("accepted_statuscodes", m.get("accepted_statuscodes_json")))
        if expect:
            cfg["expect_status"] = expect
        elif lost:
            notes.append(f"{name}: the accepted status codes are not imported (anything below 400 counts as up)")
        if kind == "keyword":
            if not str(m.get("keyword") or ""):
                return None, [], "keyword monitor without a keyword"
            if m.get("invertKeyword"):
                return None, [], "'invert keyword' has no equivalent"
            cfg["keyword"] = str(m["keyword"])[:200]
        sensors.append({"name": "HTTP" if kind == "http" else "HTTP keyword", "type": "http", "config": cfg, "interval": interval, "enabled": enabled})
        if url.startswith("https://") and m.get("expiryNotification"):
            sensors.append({"name": "Certificate", "type": "ssl_cert", "config": {"host": host, "port": _int(urlparse(url).port, 1, 65535, 443), "verify": not m.get("ignoreTls")},
                            "interval": 3600, "warn": CERT_WARN, "crit": CERT_CRIT, "enabled": enabled})
    elif kind == "port":
        port = _int(m.get("port"), 1, 65535, 0)
        if not host or not port:
            return None, [], "host or port missing"
        sensors.append({"name": f"Port {port}", "type": "port", "config": {"host": host, "port": port}, "interval": interval, "enabled": enabled})
    elif kind == "ping":
        if not host:
            return None, [], "no host"
        sensors.append({"name": "Ping", "type": "ping", "config": {"host": host}, "interval": interval, "enabled": enabled})
    elif kind == "dns":
        rtype = str(m.get("dns_resolve_type") or "A").upper()
        if rtype not in ("A", "AAAA", "CNAME") or not host:
            return None, [], f"DNS record type {rtype} is not supported (only A, AAAA, CNAME)"
        server = str(m.get("dns_resolve_server") or "").strip()
        try:
            ipaddress.ip_address(server)
        except ValueError:
            server = ""
        if rtype == "CNAME" and not server:
            server = "1.1.1.1"
        sensors.append({"name": f"DNS {rtype}", "type": "dns", "config": {"name": host, "rtype": rtype, **({"server": server} if server else {})}, "interval": max(interval, 30), "enabled": enabled})
    elif kind == "push":
        every = max(1, -(-interval // 60))
        sensors.append({"name": "Heartbeat", "type": "heartbeat", "config": {"every": every, "grace": 5}, "interval": 60, "enabled": enabled})
        notes.append(f"{name}: a heartbeat needs a new address; copy it from the new sensor into the job that used the Kuma push URL")
    else:
        return None, [], f"monitor type '{kind}' is not supported"
    tags = [_tag(t.get("name") if isinstance(t, dict) else t) for t in (m.get("tags") or [])]
    parent = groups.get(m.get("parent"))
    if parent:
        tags.append(_tag(parent))
    dev = {"name": name, "host": host[:200], "source": "manual", "url": url[:500], "tags": ",".join(dict.fromkeys(t for t in tags if t))[:200],
           "sensors": [{"ext_key": "", "auto": False, "warn": None, "crit": None, **s} for s in sensors]}
    return dev, notes, None


def _channel(n):
    """(Quaywatch notification dict or None, reason) for one Kuma notification entry."""
    import json
    try:
        c = json.loads(n.get("config") or "{}")
    except (TypeError, ValueError):
        return None, "unreadable settings"
    kind = str(c.get("type") or "")
    name = str(n.get("name") or c.get("name") or kind).strip()[:100] or kind
    if kind == "telegram":
        cfg = {"token": c.get("telegramBotToken"), "chat_id": c.get("telegramChatID")}
    elif kind == "discord":
        cfg = {"webhook_url": c.get("discordWebhookUrl")}
    elif kind == "ntfy":
        cfg = {"server": c.get("ntfyserverurl") or "https://ntfy.sh", "topic": c.get("ntfytopic")}
        if c.get("ntfyAuthenticationMethod") == "accessToken" and c.get("ntfyaccesstoken"):
            cfg["token"] = c["ntfyaccesstoken"]
        elif c.get("ntfyAuthenticationMethod") == "usernamePassword":
            return None, "ntfy with user name and password is not supported (use an access token)"
    elif kind == "gotify":
        cfg = {"url": c.get("gotifyserverurl"), "token": c.get("gotifyapplicationToken")}
    elif kind == "pushover":
        cfg = {"token": c.get("pushoverapptoken"), "user_key": c.get("pushoveruserkey")}
    elif kind == "webhook":
        cfg = {"url": c.get("webhookURL")}
    else:
        return None, f"notification type '{kind or '?'}' is not supported (set it up again in Settings > Notifications)"
    cfg = {k: str(v) for k, v in cfg.items() if v}
    if not cfg:
        return None, "no settings found"
    return {"name": name, "type": kind, "config": cfg, "states": "down,warning,up", "enabled": n.get("active") is not False}, None


def convert(data):
    """(configuration dict, skipped messages, notes) for a parsed Kuma backup."""
    monitors = [m for m in data.get("monitorList") or [] if isinstance(m, dict)]
    groups = {m.get("id"): m.get("name") for m in monitors if m.get("type") == "group"}
    devices, skipped, notes = [], [], []
    for m in monitors:
        dev, n, why = monitor(m, groups)
        if why:
            if m.get("type") != "group":
                skipped.append(f"{m.get('name') or '?'}: {why}")
            continue
        notes.extend(n)
        devices.append(dev)
    channels = []
    for n in data.get("notificationList") or []:
        if not isinstance(n, dict):
            continue
        ch, why = _channel(n)
        if ch:
            channels.append(ch)
        else:
            skipped.append(f"notification {n.get('name') or '?'}: {why}")
    if channels:
        notes.append("Kuma lets you pick notifications per monitor; here every channel gets every alert (change that in Settings > Notifications and Alert rules)")
    if any(m.get("parent") for m in monitors):
        notes.append("groups became tags")
    return {"format": FORMAT, "version": 1, "devices": devices, "notifications": channels}, skipped, notes
