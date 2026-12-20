"""Accounts, sessions, roles, MFA and access rules (no web framework in here)."""
import hashlib
import json
import os
import re
import secrets
import time

from . import db, passhash, totp
from .common import client_ip, hash_token, ip_in, kv_bool, kv_get, same, valid_cidr_list  # noqa: F401

AUTH_USER = os.environ.get("DOCKMON_USER", "")
AUTH_PASS = os.environ.get("DOCKMON_PASS", "")
AUTH_PASS_HASH = os.environ.get("DOCKMON_PASS_HASH", "")
SESSION_HOURS = float(os.environ.get("DOCKMON_SESSION_HOURS", "12"))
REMEMBER_DAYS = 30
COOKIE = "qw_session"

ROLES = ("viewer", "operator", "admin")
RANK = {"viewer": 1, "operator": 2, "admin": 3}
OPEN = {"kind": "open", "id": 0, "name": "-", "role": "admin", "totp_enabled": False, "source": "open", "sid": ""}
_DUMMY = passhash.make("not-a-real-password", 1000)       # unknown users cost about the same time as known ones

# ------------------------------------------------------------------ switch ----
_auth_cache = [0.0, False]


def invalidate():
    _auth_cache[0] = 0.0


def auth_enabled():
    """Sign-in is required as soon as USER is set or at least one account exists."""
    if AUTH_USER:
        return True
    now = time.time()
    if now - _auth_cache[0] > 3:
        _auth_cache[0], _auth_cache[1] = now, db.one("SELECT COUNT(*) c FROM users")["c"] > 0
    return _auth_cache[1]


# ----------------------------------------------------------------- brute force ----
fails = {}          # key -> [failures, locked_until]


def lock_left(key):
    e = fails.get(key)
    return int(e[1] - time.time()) + 1 if e and e[1] > time.time() else 0


def record_fail(key, limit, lock_s):
    e = fails.setdefault(key, [0, 0.0])
    e[0] += 1
    if e[0] >= limit:
        e[0], e[1] = 0, time.time() + lock_s
    if len(fails) > 1000:   # keep memory bounded
        for k in [k for k, v in fails.items() if v[1] < time.time() and v[0] == 0][:500]:
            fails.pop(k, None)


# ----------------------------------------------------------------- users ----
def ensure_env_user():
    """The account from USER / PASS(_HASH) lives in the users table too (so it can have MFA, sessions...)."""
    if not AUTH_USER:
        return None
    u = db.one("SELECT * FROM users WHERE username=?", (AUTH_USER,))
    if not u:
        db.x("INSERT INTO users(username, role, source, created) VALUES (?, 'admin', 'env', ?)", (AUTH_USER, time.time()))
        invalidate()
        return db.one("SELECT * FROM users WHERE username=?", (AUTH_USER,))
    if u["source"] != "env" or u["role"] != "admin" or u["disabled"] or u["pending"]:
        db.x("UPDATE users SET source='env', role='admin', disabled=0, pending=0, pass_hash='' WHERE id=?", (u["id"],))
        u = db.one("SELECT * FROM users WHERE id=?", (u["id"],))
    return u


def env_pass_ok(pw):
    if AUTH_PASS_HASH:
        return passhash.verify(pw, AUTH_PASS_HASH)
    return bool(AUTH_PASS) and same(pw, AUTH_PASS)           # nothing configured -> nobody gets in


def check_password(u, pw):
    if u["source"] == "env":
        return env_pass_ok(pw)
    if u["source"] == "local" and u["pass_hash"]:
        return passhash.verify(pw, u["pass_hash"])
    return False                                             # SSO accounts have no password


def verify_login(username, password):
    """User row if the credentials are right and the account may sign in, else None (always does the same work)."""
    ensure_env_user()
    u = db.one("SELECT * FROM users WHERE username=?", (str(username).strip(),))
    if u is None:
        passhash.verify(password, _DUMMY)
        return None
    ok = check_password(u, password)
    if not ok or u["disabled"] or u["pending"]:
        return None
    if u["source"] != "env" and not kv_bool("local_login", True):
        return None                                          # SSO only (the USER account always works: break-glass)
    return u


def public_user(u):
    return {"id": u["id"], "username": u["username"], "role": u["role"], "email": u["email"], "source": u["source"],
            "disabled": bool(u["disabled"]), "pending": bool(u["pending"]), "totp_enabled": bool(u["totp_enabled"]),
            "created": u["created"], "last_login": u["last_login"]}


def admins_left(excluding=None):
    return db.one("SELECT COUNT(*) c FROM users WHERE role='admin' AND disabled=0 AND pending=0 AND id!=?", (excluding or 0,))["c"]


def validate_new_password(pw):
    if len(pw) < 10:
        return "The password needs at least 10 characters."
    if len(pw) > 200:
        return "The password is too long."
    if pw.lower() in ("password123", "1234567890", "qwertzuiop") or len(set(pw)) < 4:
        return "That password is too easy to guess."
    return ""


USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{1,63}$")


# -------------------------------------------------------------- sessions ----
def create_session(user, ip, ua="", remember=False):
    token = secrets.token_urlsafe(32)
    ttl = REMEMBER_DAYS * 86400 if remember else SESSION_HOURS * 3600
    now = time.time()
    db.x("INSERT INTO sessions(token_hash, created, expires, ip, user_id, ua, last_seen) VALUES (?,?,?,?,?,?,?)",
         (hash_token(token), now, now + ttl, ip, user["id"], str(ua)[:200], now))
    db.x("UPDATE users SET last_login=? WHERE id=?", (now, user["id"]))
    return token, ttl


def principal_of(u, kind="user", sid=""):
    return {"kind": kind, "id": u["id"], "name": u["username"], "role": u["role"], "email": u["email"], "source": u["source"],
            "totp_enabled": bool(u["totp_enabled"]), "sid": sid}


def session_user(token):
    row = db.one("SELECT s.token_hash, s.expires, s.last_seen, u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                 (hash_token(token),))
    if not row or row["expires"] <= time.time() or row["disabled"] or row["pending"]:
        return None
    now = time.time()
    if now - (row["last_seen"] or 0) > 60:
        db.x("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, row["token_hash"]))
    return principal_of(row, "user", row["token_hash"][:12])


def list_sessions(user_id, current_sid=""):
    rows = db.q("SELECT token_hash, created, expires, ip, ua, last_seen FROM sessions WHERE user_id=? AND expires>? ORDER BY last_seen DESC",
                (user_id, time.time()))
    return [{"sid": r["token_hash"][:12], "created": r["created"], "last_seen": r["last_seen"], "expires": r["expires"], "ip": r["ip"],
             "ua": r["ua"], "current": r["token_hash"][:12] == current_sid} for r in rows]


def revoke_session(user_id, sid):
    db.x("DELETE FROM sessions WHERE user_id=? AND substr(token_hash,1,12)=?", (user_id, sid))


def revoke_others(user_id, keep_sid):
    db.x("DELETE FROM sessions WHERE user_id=? AND substr(token_hash,1,12)!=?", (user_id, keep_sid or "-"))


def revoke_all(user_id):
    db.x("DELETE FROM sessions WHERE user_id=?", (user_id,))


# --------------------------------------------------------- basic + api keys ----
_bcache = {}


def basic_user(header):
    """HTTP Basic for scripts. Accounts with MFA must use API keys instead."""
    import base64
    try:
        name, _, pw = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:
        return None
    ck = hashlib.sha256((name + "\0" + pw).encode()).hexdigest()
    hit = _bcache.get(ck)
    if hit and hit[0] > time.time():
        u = db.one("SELECT * FROM users WHERE id=?", (hit[1],))
    else:
        u = verify_login(name, pw)
        if u:
            if len(_bcache) > 200:
                _bcache.clear()
            _bcache[ck] = (time.time() + 60, u["id"])
    if not u or u["disabled"] or u["totp_enabled"]:
        return None
    return principal_of(u, "basic")


_key_seen = {}


def apikey_user(token, ip):
    if not token.startswith("dmk_"):
        return None
    k = db.one("SELECT * FROM api_keys WHERE key_hash=?", (hash_token(token),))
    if not k:
        return None
    now = time.time()
    if k.get("expires") and k["expires"] < now:
        return None
    if k.get("ip_allow") and not ip_in(ip, k["ip_allow"]):
        return None
    if now - _key_seen.get(k["id"], 0) > 60:         # don't write to the database on every scrape
        _key_seen[k["id"]] = now
        db.x("UPDATE api_keys SET last_used=? WHERE id=?", (now, k["id"]))
    return {"kind": "key", "id": 0, "name": "api:" + k["name"], "role": "viewer", "totp_enabled": False, "source": "key", "sid": "", "scope": k.get("scope") or "read"}


def principal(request):
    """Who is calling? None = not signed in."""
    if not auth_enabled():
        return OPEN
    tok = request.cookies.get(COOKIE)
    if tok:
        p = session_user(tok)
        if p:
            return p
    h = request.headers.get("authorization", "")
    if h.lower().startswith("basic "):
        p = basic_user(h)
        if p:
            return p
    if h.lower().startswith("bearer ") and request.method in ("GET", "HEAD"):
        return apikey_user(h[7:].strip(), client_ip(request))
    return None


# ---------------------------------------------------------------- access rules ----
def _under(path, prefixes):
    return any(path == p or path.startswith(p + "/") for p in prefixes)


ADMIN_GET = ("/api/users", "/api/keys", "/api/audit", "/api/notifications", "/api/alert-rules", "/api/smtp", "/api/hosts", "/api/oidc",
             "/api/agents", "/api/hooks", "/api/backup", "/api/config", "/api/sessions", "/api/installers", "/api/security",
             "/api/docker", "/api/status-config", "/api/mail", "/api/heartbeat-info", "/api/report", "/api/push", "/api/schedules", "/api/second-place", "/api/config/drift", "/api/quiet", "/api/selfcheck", "/api/auto-export")
OPERATOR_GET = re.compile(r"^/api/(logsearch|containers/[^/]+/logs)$")
OPERATOR_WRITE = re.compile(r"^/api/(containers/[^/]+/(start|stop|restart)|stacks/[^/]+/(start|stop|restart)|containers/bulk|sensors/\d+/(pause|resume|check|ack|notes)|notes/\d+|"
                            r"devices/\d+/mute|discover)$")


def required_role(method, path):
    """Lowest role that may call this endpoint."""
    if path == "/api/me" or path.startswith("/api/me/"):
        return "viewer"                                     # everybody manages their own account
    if method in ("GET", "HEAD"):
        if _under(path, ADMIN_GET):
            return "admin"
        return "operator" if OPERATOR_GET.match(path) else "viewer"
    return "operator" if OPERATOR_WRITE.match(path) else "admin"


def passkey_count(uid):
    """Passkeys count as a second factor on their own (they are always verified with fingerprint/face/PIN)."""
    return db.one("SELECT COUNT(*) c FROM passkeys WHERE user_id=?", (uid,))["c"]


def mfa_setup_blocked(p, path):
    """When an admin demands MFA for everybody, accounts without it may only reach their own account page."""
    if p["kind"] != "user" or p["totp_enabled"] or p["source"] in ("oidc", "open") or not kv_bool("require_mfa"):
        return False
    if p["id"] and passkey_count(p["id"]):
        return False
    return not (path == "/api/me" or path.startswith("/api/me/") or path in ("/api/logout", "/api/brand"))


# -------------------------------------------------------------- ip allow list ----
_ip_cache = {"spec": None, "ok": None}


def ip_allowed(ip):
    spec = kv_get("ip_allow", "").strip()
    return not spec or ip_in(ip, spec)


# ------------------------------------------------------------------------ mfa ----
_tickets = {}                    # one-time tickets between "password ok" and "code ok"


def ticket_new(user_id, remember, ip, kind="mfa"):
    for k in [k for k, t in _tickets.items() if t["exp"] < time.time()]:
        _tickets.pop(k, None)
    tk = secrets.token_urlsafe(24)
    _tickets[tk] = {"uid": user_id, "remember": remember, "ip": ip, "exp": time.time() + 300, "tries": 0, "kind": kind}
    return tk


def ticket_get(tk, ip):
    t = _tickets.get(tk)
    if not t or t["exp"] < time.time() or t["tries"] >= 5:
        _tickets.pop(tk, None)
        return None
    return t


def ticket_fail(tk):
    t = _tickets.get(tk)
    if t:
        t["tries"] += 1
        if t["tries"] >= 5:
            _tickets.pop(tk, None)


def ticket_done(tk):
    _tickets.pop(tk, None)


def totp_begin(user_id):
    sec = totp.new_secret()
    db.x("UPDATE users SET totp_pending=? WHERE id=?", (sec, user_id))
    return sec


def totp_confirm(user, code):
    """Check the first code from the app; on success MFA is on. Returns the one-time recovery codes."""
    sec = user["totp_pending"]
    step = totp.verify(sec, code, 0) if sec else None
    if step is None:
        return None
    codes = totp.new_recovery_codes()
    db.x("UPDATE users SET totp_secret=?, totp_pending='', totp_enabled=1, totp_last=?, recovery=? WHERE id=?",
         (sec, step, json.dumps([totp.hash_recovery(c) for c in codes]), user["id"]))
    return codes


def totp_disable(user_id):
    db.x("UPDATE users SET totp_secret='', totp_pending='', totp_enabled=0, totp_last=0, recovery='[]' WHERE id=?", (user_id,))


def regenerate_recovery(user_id):
    codes = totp.new_recovery_codes()
    db.x("UPDATE users SET recovery=? WHERE id=?", (json.dumps([totp.hash_recovery(c) for c in codes]), user_id))
    return codes


def second_factor_ok(user, code):
    """A current authenticator code or an unused recovery code."""
    user = db.one("SELECT * FROM users WHERE id=?", (user["id"],))
    if not user or not user["totp_enabled"]:
        return False
    step = totp.verify(user["totp_secret"], code, user["totp_last"])
    if step is not None:
        db.x("UPDATE users SET totp_last=? WHERE id=?", (step, user["id"]))
        return True
    try:
        left = json.loads(user["recovery"] or "[]")
    except ValueError:
        left = []
    h = totp.hash_recovery(code)
    if len(totp.norm_recovery(code)) in totp.CODE_LENGTHS and h in left:
        left.remove(h)
        db.x("UPDATE users SET recovery=? WHERE id=?", (json.dumps(left), user["id"]))
        return True
    return False


def recovery_left(user):
    try:
        return len(json.loads(user["recovery"] or "[]"))
    except ValueError:
        return 0
