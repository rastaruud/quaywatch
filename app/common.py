"""Shared helpers: configuration, audit trail, key/value settings, client address."""
import base64
import contextvars
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time

from . import db

def _read_version():
    """The version lives in the VERSION file at the root of the repository (the image build copies it along)."""
    from pathlib import Path
    for f in (Path(__file__).resolve().parent.parent / "VERSION", Path("/srv/VERSION")):
        try:
            v = f.read_text().strip()
            if re.fullmatch(r"\d+(\.\d+){1,3}[a-z]?", v):
                return v
        except OSError:
            pass
    return "0.0.0"


VERSION = _read_version()


def env(key, default=""):
    """Read a setting (the plain name from docker-compose.yml arrives here as DOCKMON_<key>, see app/__init__.py)."""
    return os.environ.get("DOCKMON_" + key) or default


# --- branding (all optional, set in docker-compose.yml; no rebuild needed) ---
NAME = (re.sub(r"[^\w .+-]", "", env("NAME", "Quaywatch")).strip() or "Quaywatch")[:30]
TAGLINE = re.sub(r"[<>\"'`]", "", env("TAGLINE", "Monitoring for your servers, containers and network")).strip()[:80]
ACCENT = env("ACCENT") if re.fullmatch(r"#[0-9a-fA-F]{6}", env("ACCENT")) else ""          # e.g. #2A9DB0


# --- the same values, changeable in Settings > General (stored in the database; empty = use docker-compose.yml) ---
def clean_name(v):
    return (re.sub(r"[^\w .+-]", "", v or "").strip())[:30]


def clean_tagline(v):
    return re.sub(r"[<>\"'`]", "", v or "").strip()[:80]


def clean_accent(v):
    return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v or "") else ""


def name():
    return clean_name(kv_get("ui_name")) or NAME


def tagline():
    return clean_tagline(kv_get("ui_tagline")) or TAGLINE


def accent():
    return clean_accent(kv_get("ui_accent")) or ACCENT


def _days(key, env_key, default):
    try:
        v = float(kv_get(key))
        if v > 0:
            return v
    except ValueError:
        pass
    try:
        return float(env(env_key, str(default)))
    except ValueError:
        return float(default)


def retention_days():
    """How long raw readings are kept (days)."""
    return _days("ui_retention_days", "RETENTION_DAYS", 30)


def history_days():
    """How long the hourly averages for the long graphs are kept (days)."""
    return _days("ui_history_days", "HISTORY_DAYS", 365)


_logo = env("LOGO_URL").strip()
LOGO_URL = _logo if re.fullmatch(r"(/[\w./-]*|https://[\w./:%?=&~+-]+)", _logo) and ".." not in _logo else ""
BRANDING_DIR = env("BRANDING_DIR", "/branding")   # optional folder: put logo.svg / favicon.svg / icon-192.png ... here to replace the built-in ones
DATA_DIR = os.path.dirname(os.path.abspath(os.environ.get("DOCKMON_DB", "data/quaywatch.db")))

# who is doing the current request: (user name, client address)  - read by audit()
ctx = contextvars.ContextVar("dm_ctx", default=("system", ""))
role_ctx = contextvars.ContextVar("dm_role", default="admin")      # role of the caller (admin when auth is off / internal)


def audit(action, target="", detail="", who=None, ip=None):
    """Append to the audit trail (who did what, from where)."""
    u, cip = ctx.get()
    try:
        db.x("INSERT INTO audit(ts, user, ip, action, target, detail) VALUES (?,?,?,?,?,?)",
             (time.time(), who or u, cip if ip is None else ip, action, str(target)[:200], str(detail)[:500]))
    except Exception as e:                       # the trail must never break the action itself
        print(f"[audit] {e}", flush=True)


def hash_token(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def same(a, b):
    return secrets.compare_digest(str(a).encode(), str(b).encode())


# ------------------------------------------------------------ settings kv ----
def kv_get(key, default=""):
    r = db.one("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def kv_set(key, value):
    db.x("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def kv_bool(key, default=False):
    v = kv_get(key, "1" if default else "0")
    return v in ("1", "true", "yes", "on")


def secret_key():
    """Random per-installation secret (heartbeat tokens, signed tickets)."""
    k = kv_get("secret_key")
    if not k:
        k = secrets.token_hex(32)
        kv_set("secret_key", k)
    return k


def derive(label, *parts):
    """Stable token derived from the installation secret (recomputable, never stored)."""
    msg = "|".join([label, *map(str, parts)]).encode()
    return hmac.new(secret_key().encode(), msg, hashlib.sha256).hexdigest()[:40]


def _seal_key():
    return hashlib.sha256(("seal|" + secret_key()).encode()).digest()


def _keystream(key, nonce, n):
    out, i = b"", 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        i += 1
    return out[:n]


def seal(text):
    """Reversible protection for a stored secret (agent tokens): HMAC-CTR stream + MAC, key from the installation secret."""
    key, nonce, data = _seal_key(), os.urandom(16), text.encode()
    ct = bytes(a ^ b for a, b in zip(data, _keystream(key, nonce, len(data))))
    tag = hmac.new(key, b"tag" + nonce + ct, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + ct + tag).decode()


def unseal(blob):
    """Inverse of seal(); None when the value is missing, damaged or was sealed with another secret."""
    try:
        raw = base64.urlsafe_b64decode((blob or "").encode())
        nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
        key = _seal_key()
        if len(raw) < 33 or not hmac.compare_digest(tag, hmac.new(key, b"tag" + nonce + ct, hashlib.sha256).digest()[:16]):
            return None
        return bytes(a ^ b for a, b in zip(ct, _keystream(key, nonce, len(ct)))).decode()
    except Exception:
        return None


# ------------------------------------------------------------ client address ----
def _nets(spec):
    out = []
    for part in re.split(r"[,\s]+", spec or ""):
        if not part:
            continue
        try:
            out.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            pass
    return out


TRUSTED_PROXIES = _nets(os.environ.get(
    "DOCKMON_TRUSTED_PROXIES", "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fd00::/8"))


def _ip(s):
    try:
        return ipaddress.ip_address(str(s).strip())
    except ValueError:
        return None


def _trusted(ip):
    return ip is not None and any(ip in n for n in TRUSTED_PROXIES)


def client_ip(request):
    """Real client address. X-Forwarded-For is honoured only when the direct peer is a trusted proxy
    (private ranges by default, TRUSTED_PROXIES), so nobody can fake their address."""
    peer = (request.client.host if getattr(request, "client", None) else "") or "?"
    if not _trusted(_ip(peer)):
        return peer[:64]
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for h in reversed(hops):                     # walk from the proxy side to the client side
        ip = _ip(h)
        if ip is not None and not _trusted(ip):
            return str(ip)
    return (hops[0] if hops and _ip(hops[0]) else peer)[:64]


def ip_in(ip, spec):
    """Is the address in a comma/space separated list of addresses or CIDR networks?"""
    a = _ip(ip)
    return a is not None and any(a in n for n in _nets(spec))


def valid_cidr_list(spec):
    bad = []
    for part in re.split(r"[,\s]+", spec or ""):
        if part:
            try:
                ipaddress.ip_network(part, strict=False)
            except ValueError:
                bad.append(part)
    return bad
