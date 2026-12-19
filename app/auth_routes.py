"""HTTP side of accounts: guard middleware, sign-in (password, MFA, SSO), users, sessions, API keys."""
import asyncio
import json
import os
import re
import secrets
import time
from typing import Optional
from urllib.parse import quote, urlparse

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import auth, db, live, oidc, qr, totp
from .auth import RANK
from . import common
from .common import audit, client_ip, ctx, hash_token, kv_bool, kv_get, kv_set

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")

# reachable without signing in (they carry their own proof, or are the sign-in itself)
PUBLIC_PATHS = {"/login", "/api/login", "/api/login/mfa", "/api/login/passkey/begin", "/api/login/passkey/finish", "/api/logout", "/api/health", "/api/brand", "/api/agent/report",
                "/favicon.ico", "/manifest.webmanifest", "/sw.js", "/offline.html", "/api/oidc/start", "/api/oidc/callback",
                "/status", "/api/public/status", "/api/probe"}
PUBLIC_PREFIXES = ("/static/", "/agent/", "/api/heartbeat/", "/api/hook/", "/a/")
# machine endpoints / public pages are not restricted by the address allow-list
NO_IP_CHECK = ("/api/agent/report", "/api/heartbeat/", "/api/hook/", "/status", "/api/public/status", "/api/health", "/api/probe")


def _is_https(request):
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def public_base(request):
    """Address the browser uses (for SSO redirect URIs): setting, else the request's own host (behind a trusted proxy: its headers)."""
    custom = kv_get("oidc_public_url", "").strip().rstrip("/")
    if custom:
        return custom
    trusted = common._trusted(common._ip(request.client.host if getattr(request, "client", None) else ""))
    scheme = (request.headers.get("x-forwarded-proto", "").split(",")[0].strip() if trusted else "") or request.url.scheme
    host = (request.headers.get("x-forwarded-host", "").split(",")[0].strip() if trusted else "") or request.headers.get("host", "localhost")
    return f"{scheme}://{host}"


def _deny_page(request, status, detail, **extra):
    return JSONResponse({"detail": detail, **extra}, status_code=status)


def agent_mtls_required():
    return os.environ.get("DOCKMON_AGENT_MTLS", "0") in ("1", "true", "yes")


def mtls_verified(request):
    """The TLS front (nginx / NPM) verified the agent's client certificate and says so in X-SSL-Client-Verify.
    Only believed when it comes from a trusted proxy, otherwise anybody could send that header."""
    peer = request.client.host if getattr(request, "client", None) else ""
    return common._trusted(common._ip(peer)) and request.headers.get("x-ssl-client-verify", "") == "SUCCESS"


async def guard(request: Request, call_next):
    path = request.url.path
    ip = client_ip(request)
    who = "-"
    if not path.startswith(NO_IP_CHECK) and path != "/api/health" and not auth.ip_allowed(ip) and ip not in ("127.0.0.1", "::1"):
        return _deny_page(request, 403, "Access from this address is not allowed")
    public = path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
    if path == "/api/agent/report" and agent_mtls_required() and not mtls_verified(request):
        return _deny_page(request, 403, "a valid client certificate is required for agents")
    if auth.auth_enabled() and not public:
        p = auth.principal(request)
        if p is None:
            if path.startswith("/api/") or path == "/metrics":   # no WWW-Authenticate header on purpose: no browser popup
                return JSONResponse({"detail": "auth required"}, status_code=401)
            nxt = quote(path, safe="/")
            return RedirectResponse("/login" + (f"?next={nxt}" if path != "/" else ""), status_code=302)
        who = p["name"]
        if p.get("scope") == "status" and not (path == "/api/status" and request.method in ("GET", "HEAD")):
            return _deny_page(request, 403, "this key may only read /api/status")
        common.role_ctx.set(p["role"])
        need = auth.required_role(request.method, path)
        if RANK[p["role"]] < RANK[need]:
            return _deny_page(request, 403, f"Your role ({p['role']}) is not allowed to do this - it needs {need}")
        if auth.mfa_setup_blocked(p, path):
            return _deny_page(request, 403, "Two-factor authentication must be set up first", mfa_setup=True)
    ctx.set((who, ip))
    # CSRF defence in depth: browsers send Origin on cross-site writes; it must match our own host
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and path != "/api/agent/report" \
            and not path.startswith(("/api/heartbeat/", "/api/hook/", "/api/probe")):
        origin = request.headers.get("origin")
        if origin and origin != "null":
            ok_hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")}
            if urlparse(origin).netloc not in ok_hosts:
                return JSONResponse({"detail": "cross-origin request blocked"}, status_code=403)
    response = await call_next(request)
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and response.status_code < 400:
        live.mark(True)        # any successful edit: tell open pages to reload
    if path.startswith(("/static/", "/agent/")):
        response.headers["Cache-Control"] = "no-cache"   # browsers must revalidate, so updates show up immediately
    return response


# ------------------------------------------------------------------ models ----
class LoginIn(BaseModel):
    username: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=500)
    remember: bool = False


class MfaLoginIn(BaseModel):
    ticket: str = Field(default="", max_length=100)
    code: str = Field(default="", max_length=40)


class PasswordIn(BaseModel):
    current: str = Field(default="", max_length=500)
    new: str = Field(default="", max_length=500)


class ReauthIn(BaseModel):
    password: str = Field(default="", max_length=500)
    code: str = Field(default="", max_length=40)


class UserIn(BaseModel):
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=500)
    role: Optional[str] = None
    email: Optional[str] = Field(default=None, max_length=200)
    disabled: Optional[bool] = None
    approve: bool = False


class PrefsIn(BaseModel):
    prefs: dict = {}


class SecurityIn(BaseModel):
    require_mfa: Optional[bool] = None
    ip_allow: Optional[str] = Field(default=None, max_length=1000)
    local_login: Optional[bool] = None


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    expires_days: Optional[int] = Field(default=None, ge=1, le=3650)
    ip_allow: str = Field(default="", max_length=500)
    scope: str = Field(default="read", max_length=10)


HIDEABLE = ("maint", "stacks", "recent", "top")
SORT_KEYS = ("name", "status", "stack", "host")


def clean_views(raw):
    """Saved Manage views: [{name, q, stack, maint, key, dir}] - at most 10, every field checked."""
    out = []
    for v in raw[:100]:
        if len(out) >= 10:
            break
        if not isinstance(v, dict):
            continue
        name = re.sub(r"[<>\"'`]", "", str(v.get("name", ""))).strip()[:40]
        if not name or any(o["name"].lower() == name.lower() for o in out):
            continue
        out.append({"name": name, "q": str(v.get("q", ""))[:80], "stack": str(v.get("stack", ""))[:60], "maint": bool(v.get("maint")),
                    "key": v.get("key") if v.get("key") in SORT_KEYS else "status", "dir": -1 if v.get("dir") == -1 else 1})
    return out


PREF_KEYS = {"view": ("dials", "graphs", "list"), "theme": ("auto", "dark", "light"), "lang": ("en", "de"), "group": ("none", "stack")}


def _issue(user, request, remember, who_note=""):
    ip = client_ip(request)
    token, ttl = auth.create_session(user, ip, request.headers.get("user-agent", ""), remember)
    audit("login", user["username"], ("remember" if remember else "") + who_note, who=user["username"], ip=ip)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, token, max_age=int(ttl) if remember else None, httponly=True,
                    samesite="lax", secure=_is_https(request), path="/")
    return resp


def _me_user(request):
    p = auth.principal(request)
    if not p or p["kind"] != "user":
        raise HTTPException(400, "This needs a personal account (sign in with a user name)")
    u = db.one("SELECT * FROM users WHERE id=?", (p["id"],))
    if not u:
        raise HTTPException(401, "auth required")
    return u, p


async def _need_password(u, pw):
    if u["source"] not in ("local", "env"):
        return                                           # SSO account: the identity provider authenticates
    ok = await asyncio.to_thread(auth.check_password, u, pw)
    if not ok:
        await asyncio.sleep(0.6)
        raise HTTPException(403, "The password is wrong")


# ------------------------------------------------------------------- login ----
async def login(body: LoginIn, request: Request):
    if not auth.auth_enabled():
        return {"ok": True, "auth": False}
    ip = client_ip(request)
    left = max(auth.lock_left(ip), auth.lock_left("*"))
    if left:
        raise HTTPException(429, f"Too many failed attempts. Try again in {left} s.")
    u = await asyncio.to_thread(auth.verify_login, body.username, body.password)
    if not u:
        auth.record_fail(ip, 5, 60)        # 5 wrong tries from one address -> 60 s lock
        auth.record_fail("*", 40, 60)      # ...or 40 from anywhere -> everyone waits 60 s
        audit("login failed", body.username[:60], who="-", ip=ip)
        await asyncio.sleep(0.6)
        raise HTTPException(401, "Wrong username or password")
    auth.fails.pop(ip, None)
    if u["totp_enabled"]:
        return {"ok": True, "mfa": True, "ticket": auth.ticket_new(u["id"], body.remember, ip)}
    return _issue(u, request, body.remember)


async def login_mfa(body: MfaLoginIn, request: Request):
    ip = client_ip(request)
    left = max(auth.lock_left("mfa:" + ip), auth.lock_left("*"))
    if left:
        raise HTTPException(429, f"Too many failed attempts. Try again in {left} s.")
    t = auth.ticket_get(body.ticket, ip)
    if not t:
        raise HTTPException(401, "The sign-in expired - please enter your password again")
    u = db.one("SELECT * FROM users WHERE id=?", (t["uid"],))
    if not u or u["disabled"]:
        raise HTTPException(401, "The sign-in expired - please enter your password again")
    if not await asyncio.to_thread(auth.second_factor_ok, u, body.code):
        auth.ticket_fail(body.ticket)
        auth.record_fail("mfa:" + ip, 6, 60)
        auth.record_fail("*", 40, 60)
        audit("login code failed", u["username"], who=u["username"], ip=ip)
        await asyncio.sleep(0.6)
        raise HTTPException(401, "That code is not valid")
    auth.ticket_done(body.ticket)
    return _issue(u, request, t["remember"], " +MFA")


async def logout(request: Request):
    tok = request.cookies.get(auth.COOKIE)
    if tok:
        db.x("DELETE FROM sessions WHERE token_hash=?", (hash_token(tok),))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


async def login_page(request: Request):
    if not auth.auth_enabled() or (request.cookies.get(auth.COOKIE) and auth.session_user(request.cookies[auth.COOKIE])):
        return RedirectResponse("/", status_code=302)
    return FileResponse(os.path.join(STATIC, "login.html"), headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- my account ----
async def me(request: Request):
    p = auth.principal(request)
    if p is None:
        raise HTTPException(401, "auth required")
    out = {"user": p["name"], "role": p["role"], "kind": p["kind"], "open": p["kind"] == "open", "prefs": {}}
    if p["kind"] == "user":
        u = db.one("SELECT * FROM users WHERE id=?", (p["id"],))
        try:
            prefs = json.loads(u["prefs"] or "{}")
        except ValueError:
            prefs = {}
        out.update({"email": u["email"], "source": u["source"], "totp_enabled": bool(u["totp_enabled"]),
                    "recovery_left": auth.recovery_left(u), "passkeys": auth.passkey_count(u["id"]), "prefs": prefs, "can_password": u["source"] == "local",
                    "last_login": u["last_login"]})
        out["must_setup_mfa"] = bool(kv_bool("require_mfa") and not u["totp_enabled"] and u["source"] in ("local", "env") and not auth.passkey_count(u["id"]))
    out["require_mfa"] = kv_bool("require_mfa")
    return out


async def me_prefs(body: PrefsIn, request: Request):
    u, _ = _me_user(request)
    clean = {}
    for k, v in (body.prefs or {}).items():
        if k in PREF_KEYS:
            if v in PREF_KEYS[k]:
                clean[k] = v
        elif k == "filters" and isinstance(v, list):               # saved filter shortcuts
            clean[k] = [str(x)[:60] for x in v[:12] if str(x).strip()]
        elif k in ("collapsed", "sort", "grange") and isinstance(v, (str, bool)):
            clean[k] = v if not isinstance(v, str) else v[:30]
        elif k == "hide" and isinstance(v, list):                  # overview panels the user does not want to see
            clean[k] = [x for x in v if x in HIDEABLE][:len(HIDEABLE)]
        elif k == "views" and isinstance(v, list):                 # saved views of the Manage list
            clean[k] = clean_views(v)
    try:
        cur = json.loads(u["prefs"] or "{}")
    except ValueError:
        cur = {}
    cur.update(clean)
    blob = json.dumps(cur)
    if len(blob) > 6000:
        raise HTTPException(400, "too many saved settings (remove a saved view)")
    db.x("UPDATE users SET prefs=? WHERE id=?", (blob, u["id"]))
    return {"ok": True, "prefs": cur}


async def me_password(body: PasswordIn, request: Request):
    u, p = _me_user(request)
    if u["source"] != "local":
        raise HTTPException(400, "This account's password is managed elsewhere (docker-compose or your SSO provider)")
    await _need_password(u, body.current)
    msg = auth.validate_new_password(body.new)
    if msg:
        raise HTTPException(400, msg)
    from . import passhash
    db.x("UPDATE users SET pass_hash=? WHERE id=?", (await asyncio.to_thread(passhash.make, body.new), u["id"]))
    auth.revoke_others(u["id"], p["sid"])
    audit("password changed", u["username"])
    return {"ok": True}


async def mfa_setup(body: ReauthIn, request: Request):
    u, _ = _me_user(request)
    if u["source"] == "oidc":
        raise HTTPException(400, "Two-factor authentication for SSO accounts is handled by your identity provider")
    if u["totp_enabled"]:
        raise HTTPException(400, "Two-factor authentication is already on")
    await _need_password(u, body.password)
    secret = auth.totp_begin(u["id"])
    uri = totp.uri(secret, u["username"], common.name())
    return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri, "qr_svg": qr.svg(uri)}


async def mfa_enable(body: ReauthIn, request: Request):
    u, _ = _me_user(request)
    codes = auth.totp_confirm(u, body.code)
    if codes is None:
        raise HTTPException(400, "That code is not right - check the time on your phone and try the next code")
    audit("mfa enabled", u["username"])
    return {"ok": True, "recovery_codes": codes}


async def mfa_disable(body: ReauthIn, request: Request):
    u, _ = _me_user(request)
    if kv_bool("require_mfa"):
        raise HTTPException(400, "An administrator requires two-factor authentication for everybody")
    await _need_password(u, body.password)
    if not await asyncio.to_thread(auth.second_factor_ok, u, body.code):
        raise HTTPException(403, "The code is not valid")
    auth.totp_disable(u["id"])
    audit("mfa disabled", u["username"])
    return {"ok": True}


async def mfa_recovery(body: ReauthIn, request: Request):
    u, _ = _me_user(request)
    if not u["totp_enabled"]:
        raise HTTPException(400, "Two-factor authentication is not on")
    await _need_password(u, body.password)
    if not await asyncio.to_thread(auth.second_factor_ok, u, body.code):
        raise HTTPException(403, "The code is not valid")
    audit("recovery codes renewed", u["username"])
    return {"recovery_codes": auth.regenerate_recovery(u["id"])}


async def my_sessions(request: Request):
    u, p = _me_user(request)
    return auth.list_sessions(u["id"], p["sid"])


async def my_session_delete(sid: str, request: Request):
    u, _ = _me_user(request)
    auth.revoke_session(u["id"], sid)
    audit("session revoked", u["username"], sid)
    return {"ok": True}


async def my_sessions_others(request: Request):
    u, p = _me_user(request)
    auth.revoke_others(u["id"], p["sid"])
    audit("other sessions revoked", u["username"])
    return {"ok": True}


# ------------------------------------------------------------ user management ----
def _user_rows():
    out = []
    now = time.time()
    for u in db.q("SELECT * FROM users ORDER BY username COLLATE NOCASE"):
        row = auth.public_user(u)
        row["sessions"] = db.one("SELECT COUNT(*) c FROM sessions WHERE user_id=? AND expires>?", (u["id"], now))["c"]
        row["sso"] = bool(u["oidc_id"])
        row["passkeys"] = auth.passkey_count(u["id"])
        out.append(row)
    return out


async def list_users():
    return _user_rows()


async def add_user(b: UserIn):
    name = b.username.strip()
    if not auth.USERNAME_RE.match(name):
        raise HTTPException(400, "User name: 2-64 letters, digits or . _ @ + -")
    role = b.role or "viewer"
    if role not in auth.ROLES:
        raise HTTPException(400, "role must be viewer, operator or admin")
    msg = auth.validate_new_password(b.password)
    if msg:
        raise HTTPException(400, msg)
    if db.one("SELECT id FROM users WHERE username=?", (name,)):
        raise HTTPException(409, "That user name is taken")
    from . import passhash
    ph = await asyncio.to_thread(passhash.make, b.password)
    uid = db.x("INSERT INTO users(username, pass_hash, role, email, source, created) VALUES (?,?,?,?, 'local', ?)",
               (name, ph, role, (b.email or "").strip()[:200], time.time()))
    auth.invalidate()
    audit("user created", name, role)
    return auth.public_user(db.one("SELECT * FROM users WHERE id=?", (uid,)))


async def edit_user(uid: int, b: UserIn, request: Request):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404, "user not found")
    me_p = auth.principal(request)
    if b.role is not None and b.role not in auth.ROLES:
        raise HTTPException(400, "role must be viewer, operator or admin")
    role = b.role or u["role"]
    if u["source"] == "env" and (role != "admin" or b.disabled):
        raise HTTPException(400, "This account comes from docker-compose (USER): it is always an enabled administrator")
    losing_admin = u["role"] == "admin" and (role != "admin" or b.disabled) and not u["disabled"]
    if losing_admin and auth.admins_left(uid) == 0:
        raise HTTPException(400, "There must be at least one active administrator")
    if b.disabled and me_p and me_p.get("id") == uid:
        raise HTTPException(400, "You cannot disable your own account")
    changes, revoke = {}, False
    if role != u["role"]:
        changes["role"] = role                           # sessions read the role on every request: effective immediately
    if b.email is not None and b.email.strip() != u["email"]:
        changes["email"] = b.email.strip()[:200]
    if b.disabled is not None and bool(b.disabled) != bool(u["disabled"]):
        changes["disabled"] = int(b.disabled)
        revoke = revoke or bool(b.disabled)
    if b.approve and u["pending"]:
        changes["pending"] = 0
    if b.password:
        if u["source"] != "local":
            raise HTTPException(400, "This account has no local password")
        msg = auth.validate_new_password(b.password)
        if msg:
            raise HTTPException(400, msg)
        from . import passhash
        changes["pass_hash"] = await asyncio.to_thread(passhash.make, b.password)
        revoke = True
    if changes:
        sets = ", ".join(f"{k}=?" for k in changes)
        db.x(f"UPDATE users SET {sets} WHERE id=?", (*changes.values(), uid))
        audit("user edited", u["username"], ", ".join(k for k in changes if k != "pass_hash") + (" password" if "pass_hash" in changes else ""))
    if revoke:
        auth.revoke_all(uid)
    auth.invalidate()
    return auth.public_user(db.one("SELECT * FROM users WHERE id=?", (uid,)))


async def del_user(uid: int, request: Request):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        return {"ok": True}
    p = auth.principal(request)
    if p and p.get("id") == uid:
        raise HTTPException(400, "You cannot delete your own account")
    if u["source"] == "env":
        raise HTTPException(400, "This account comes from docker-compose (USER); remove it there")
    if u["role"] == "admin" and not u["disabled"] and auth.admins_left(uid) == 0:
        raise HTTPException(400, "There must be at least one active administrator")
    db.x("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.x("DELETE FROM users WHERE id=?", (uid,))
    auth.invalidate()
    audit("user deleted", u["username"])
    return {"ok": True}


async def user_mfa_reset(uid: int):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404, "user not found")
    auth.totp_disable(uid)
    auth.revoke_all(uid)
    audit("mfa reset", u["username"])
    return {"ok": True}


async def user_sessions_revoke(uid: int):
    auth.revoke_all(uid)
    audit("sessions revoked", uid)
    return {"ok": True}


# ------------------------------------------------------------------ security ----
async def get_security(request: Request):
    ip = client_ip(request)
    return {"require_mfa": kv_bool("require_mfa"), "ip_allow": kv_get("ip_allow", ""), "local_login": kv_bool("local_login", True),
            "your_ip": ip, "sso_ready": oidc.configured(), "trusted_proxies": [str(n) for n in common.TRUSTED_PROXIES]}


async def put_security(b: SecurityIn, request: Request):
    ip = client_ip(request)
    if b.ip_allow is not None:
        bad = common.valid_cidr_list(b.ip_allow)
        if bad:
            raise HTTPException(400, "Not an address or network: " + ", ".join(bad[:3]))
        spec = b.ip_allow.strip()
        if spec and not common.ip_in(ip, spec):
            raise HTTPException(400, f"Your own address ({ip}) must be in the list, otherwise you would lock yourself out")
        kv_set("ip_allow", spec)
    if b.local_login is not None:
        if not b.local_login and not oidc.configured():
            raise HTTPException(400, "Set up and enable single sign-on first, otherwise nobody could sign in")
        kv_set("local_login", "1" if b.local_login else "0")
    if b.require_mfa is not None:
        kv_set("require_mfa", "1" if b.require_mfa else "0")
    dump = getattr(b, "model_dump", None) or getattr(b, "dict", lambda: {})
    audit("security settings changed", "", json.dumps({k: v for k, v in dump().items() if v is not None}))
    return await get_security(request)


# ----------------------------------------------------------------- api keys ----
async def list_keys():
    return db.q("SELECT id, name, created, last_used, expires, ip_allow, scope FROM api_keys ORDER BY id")


async def add_key(k: KeyIn):
    bad = common.valid_cidr_list(k.ip_allow)
    if bad:
        raise HTTPException(400, "Not an address or network: " + ", ".join(bad[:3]))
    if k.scope not in ("read", "status"):
        raise HTTPException(400, "scope must be read or status")
    token = "dmk_" + secrets.token_urlsafe(32)
    now = time.time()
    kid = db.x("INSERT INTO api_keys(name, key_hash, created, expires, ip_allow, scope) VALUES (?,?,?,?,?,?)",
               (k.name.strip(), hash_token(token), now, now + k.expires_days * 86400 if k.expires_days else None, k.ip_allow.strip(), k.scope))
    audit("api key created", k.name.strip(), "only /api/status" if k.scope == "status" else "")
    return {"id": kid, "name": k.name.strip(), "token": token}      # shown only once


async def del_key(kid: int):
    db.x("DELETE FROM api_keys WHERE id=?", (kid,))
    audit("api key deleted", kid)
    return {"ok": True}


# ---------------------------------------------------------------------- SSO ----
async def oidc_get(request: Request):
    cfg = oidc.get_config()
    cfg["redirect_uri"] = public_base(request) + "/api/oidc/callback"
    cfg["configured"] = oidc.configured()
    return cfg


async def oidc_put(body: dict, request: Request):
    try:
        oidc.save_config(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit("sso settings changed")
    return await oidc_get(request)


async def oidc_test():
    try:
        return await asyncio.to_thread(oidc.test_config)
    except oidc.OidcError as e:
        raise HTTPException(502, str(e))


def _safe_next(n):
    return n if n.startswith("/") and not n.startswith("//") and not n.startswith("/\\") else "/"


async def oidc_start(request: Request, next: str = "/"):
    try:
        url = await asyncio.to_thread(oidc.begin, public_base(request) + "/api/oidc/callback", _safe_next(next))
    except oidc.OidcError as e:
        return RedirectResponse("/login?sso_error=" + quote(str(e)), status_code=302)
    return RedirectResponse(url, status_code=302)


async def oidc_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    ip = client_ip(request)
    if error:
        return RedirectResponse("/login?sso_error=" + quote(error_description or error), status_code=302)
    left = auth.lock_left("sso:" + ip)
    if left or not code or not state:
        return RedirectResponse("/login?sso_error=" + quote("Sign-in failed, please try again"), status_code=302)
    try:
        claims = await asyncio.to_thread(oidc.complete, code, state)
        u = oidc.pick_user(claims)
    except oidc.OidcError as e:
        auth.record_fail("sso:" + ip, 8, 60)
        audit("sso login failed", "", str(e)[:200], who="-", ip=ip)
        return RedirectResponse("/login?sso_error=" + quote(str(e)), status_code=302)
    token, ttl = auth.create_session(u, ip, request.headers.get("user-agent", ""), False)
    audit("login", u["username"], "sso", who=u["username"], ip=ip)
    resp = RedirectResponse(_safe_next(claims.get("_next", "/")), status_code=302)
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", secure=_is_https(request), path="/")
    return resp


def register(app):
    app.middleware("http")(guard)
    app.post("/api/login")(login)
    app.post("/api/login/mfa")(login_mfa)
    app.post("/api/logout")(logout)
    app.get("/login")(login_page)
    app.get("/api/me")(me)
    app.put("/api/me/prefs")(me_prefs)
    app.post("/api/me/password")(me_password)
    app.post("/api/me/mfa/setup")(mfa_setup)
    app.post("/api/me/mfa/enable")(mfa_enable)
    app.post("/api/me/mfa/disable")(mfa_disable)
    app.post("/api/me/mfa/recovery")(mfa_recovery)
    app.get("/api/me/sessions")(my_sessions)
    app.delete("/api/me/sessions/{sid}")(my_session_delete)
    app.post("/api/me/sessions-others")(my_sessions_others)
    app.get("/api/users")(list_users)
    app.post("/api/users")(add_user)
    app.put("/api/users/{uid}")(edit_user)
    app.delete("/api/users/{uid}")(del_user)
    app.post("/api/users/{uid}/mfa-reset")(user_mfa_reset)
    app.post("/api/users/{uid}/sessions-revoke")(user_sessions_revoke)
    app.get("/api/security")(get_security)
    app.put("/api/security")(put_security)
    app.get("/api/keys")(list_keys)
    app.post("/api/keys")(add_key)
    app.delete("/api/keys/{kid}")(del_key)
    app.get("/api/oidc")(oidc_get)
    app.put("/api/oidc")(oidc_put)
    app.post("/api/oidc/test")(oidc_test)
    app.get("/api/oidc/start")(oidc_start)
    app.get("/api/oidc/callback")(oidc_callback)
