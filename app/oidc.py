"""Single sign-on: OpenID Connect (Keycloak, Authentik, Authelia, Entra ID, Google ...), GitHub, or any plain OAuth 2.0 provider.
Authorization-code flow with PKCE, standard library only."""
import base64
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import db
from .common import kv_bool, kv_get, kv_set

DEFAULTS = {
    "enabled": "0", "kind": "oidc",                  # oidc (discovery) | github | oauth2 (manual endpoints)
    "issuer": "", "client_id": "", "client_secret": "", "scopes": "openid profile email",
    "authorize_url": "", "token_url": "", "userinfo_url": "",
    "button": "Sign in with SSO", "username_claim": "preferred_username", "groups_claim": "groups",
    "admin_group": "", "operator_group": "", "default_role": "viewer",
    "auto_create": "0", "require_approval": "0", "link_existing": "0",
    "allowed_domains": "", "allowed_users": "", "local_login": "1", "public_url": "",
}
SECRET = ("client_secret",)
GITHUB = {"authorize_url": "https://github.com/login/oauth/authorize", "token_url": "https://github.com/login/oauth/access_token",
          "userinfo_url": "https://api.github.com/user", "scopes": "read:user user:email"}


class OidcError(Exception):
    """Message is safe to show to the person signing in."""


def get_config(mask=True):
    cfg = {k: kv_get("oidc_" + k, d) for k, d in DEFAULTS.items()}
    cfg["local_login"] = "1" if kv_bool("local_login", True) else "0"
    if mask:
        for k in SECRET:
            if cfg.get(k):
                cfg[k] = "********"
    for k in ("enabled", "auto_create", "require_approval", "link_existing", "local_login"):
        cfg[k] = cfg[k] in ("1", "true", "yes", "on", True)
    return cfg


def configured(cfg=None):
    cfg = cfg or get_config(mask=False)
    if not cfg["enabled"] or not cfg["client_id"] or not cfg["client_secret"]:
        return False
    if cfg["kind"] == "oidc":
        return bool(cfg["issuer"])
    if cfg["kind"] == "github":
        return True
    return bool(cfg["authorize_url"] and cfg["token_url"])


def public_info():
    cfg = get_config(mask=False)
    return {"enabled": configured(cfg), "button": cfg["button"][:60], "local_login": cfg["local_login"] or not configured(cfg)}


def save_config(body):
    cur = get_config(mask=False)
    new = dict(cur)
    for k in DEFAULTS:
        if k in body and body[k] is not None:
            v = body[k]
            if k in SECRET and v == "********":
                continue
            new[k] = v
    if new["kind"] not in ("oidc", "github", "oauth2"):
        raise ValueError("kind must be oidc, github or oauth2")
    if new["default_role"] not in ("viewer", "operator", "admin"):
        raise ValueError("default role must be viewer, operator or admin")
    for k in ("issuer", "authorize_url", "token_url", "userinfo_url", "public_url"):
        v = str(new[k]).strip()
        if v and not re.match(r"^https?://[^\s]+$", v):
            raise ValueError(f"{k.replace('_', ' ')} must start with https:// (or http://)")
        new[k] = v.rstrip("/") if k in ("issuer", "public_url") else v
    for k in ("issuer", "authorize_url", "token_url", "userinfo_url"):
        if new[k].startswith("http://") and not re.match(r"^http://(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", new[k]):
            raise ValueError(f"{k.replace('_', ' ')}: plain http:// is only accepted for private addresses")
    if new["kind"] == "github" and not (str(new["allowed_users"]).strip() or str(new["allowed_domains"]).strip()):
        raise ValueError("GitHub accounts are public: list the allowed GitHub user names or e-mail domains first")
    if new["enabled"] in (True, "1", 1) and not (new["client_id"] and new["client_secret"]):
        raise ValueError("client id and client secret are required")
    for k in DEFAULTS:
        v = new[k]
        kv_set("oidc_" + k, "1" if v is True else "0" if v is False else str(v).strip())
    kv_set("local_login", "1" if new["local_login"] in (True, "1", 1) else "0")


# ------------------------------------------------------------------- http ----
def _http(url, data=None, headers=None, timeout=10):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None,
                                 headers={"Accept": "application/json", "User-Agent": "quaywatch", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(1_000_000)
    except urllib.error.HTTPError as e:
        raw = e.read(20000)
        try:
            j = json.loads(raw)
            desc = j.get("error_description") or j.get("error") or ""
        except (ValueError, AttributeError):
            desc = raw[:150].decode("utf-8", "replace")
        raise OidcError(f"the identity provider refused the request ({e.code}): {desc}")
    except (urllib.error.URLError, OSError) as e:
        raise OidcError(f"cannot reach the identity provider: {getattr(e, 'reason', e)}")
    try:
        return json.loads(raw)
    except ValueError:
        return dict(urllib.parse.parse_qsl(raw.decode("utf-8", "replace")))          # GitHub may answer form-encoded


_disc = {}


def discovery(issuer):
    hit = _disc.get(issuer)
    if hit and hit[0] > time.time():
        return hit[1]
    d = _http(issuer.rstrip("/") + "/.well-known/openid-configuration")
    for k in ("authorization_endpoint", "token_endpoint"):
        if not d.get(k):
            raise OidcError("the discovery document has no " + k)
    _disc[issuer] = (time.time() + 3600, d)
    return d


def endpoints(cfg):
    if cfg["kind"] == "github":
        return {**GITHUB, "issuer": "github"}
    if cfg["kind"] == "oauth2":
        return {"authorize_url": cfg["authorize_url"], "token_url": cfg["token_url"], "userinfo_url": cfg["userinfo_url"], "issuer": ""}
    d = discovery(cfg["issuer"])
    return {"authorize_url": d["authorization_endpoint"], "token_url": d["token_endpoint"],
            "userinfo_url": d.get("userinfo_endpoint", ""), "issuer": d.get("issuer", cfg["issuer"])}


def test_config():
    cfg = get_config(mask=False)
    ep = endpoints(cfg)
    return {"ok": True, "authorize_url": ep["authorize_url"], "token_url": ep["token_url"], "userinfo_url": ep["userinfo_url"], "issuer": ep["issuer"]}


# ------------------------------------------------------------------- flow ----
_states = {}


def _b64url(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def begin(redirect_uri, next_url="/"):
    cfg = get_config(mask=False)
    if not configured(cfg):
        raise OidcError("single sign-on is not set up")
    ep = endpoints(cfg)
    for k in [k for k, v in _states.items() if v["exp"] < time.time()]:
        _states.pop(k, None)
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    _states[state] = {"nonce": nonce, "verifier": verifier, "next": next_url, "exp": time.time() + 600, "redirect": redirect_uri}
    scopes = cfg["scopes"] or ("read:user user:email" if cfg["kind"] == "github" else "openid profile email")
    q = {"response_type": "code", "client_id": cfg["client_id"], "redirect_uri": redirect_uri, "scope": scopes, "state": state}
    if cfg["kind"] != "github":
        q.update({"nonce": nonce, "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"})
    sep = "&" if "?" in ep["authorize_url"] else "?"
    return ep["authorize_url"] + sep + urllib.parse.urlencode(q)


def _jwt_claims(tok):
    try:
        return json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=" * (-len(tok.split(".")[1]) % 4)))
    except Exception:
        raise OidcError("the identity token is malformed")


def complete(code, state):
    """Exchange the code for tokens and return normalised claims. Raises OidcError."""
    st = _states.pop(state, None)
    if not st or st["exp"] < time.time():
        raise OidcError("the sign-in took too long or was already used - please try again")
    cfg = get_config(mask=False)
    ep = endpoints(cfg)
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": st["redirect"],
            "client_id": cfg["client_id"], "client_secret": cfg["client_secret"]}
    if cfg["kind"] != "github":
        data["code_verifier"] = st["verifier"]
    tok = _http(ep["token_url"], data=data)
    if tok.get("error") or not (tok.get("access_token") or tok.get("id_token")):
        raise OidcError("the provider refused the code: " + str(tok.get("error_description") or tok.get("error") or "no token"))
    claims = {}
    if tok.get("id_token"):                          # received directly from the token endpoint over TLS (OIDC core 3.1.3.7)
        c = _jwt_claims(tok["id_token"])
        want = ep["issuer"]
        aud = c.get("aud")
        if want and str(c.get("iss", "")).rstrip("/") != want.rstrip("/"):
            raise OidcError("the identity token comes from a different issuer")
        if cfg["client_id"] not in (aud if isinstance(aud, list) else [aud]):
            raise OidcError("the identity token is for another application")
        if float(c.get("exp", 0)) < time.time() - 60:
            raise OidcError("the identity token has expired")
        if c.get("nonce") != st["nonce"]:
            raise OidcError("the identity token does not belong to this sign-in")
        claims.update(c)
    if ep["userinfo_url"] and tok.get("access_token"):
        try:
            ui = _http(ep["userinfo_url"], headers={"Authorization": "Bearer " + tok["access_token"]})
            for k, v in ui.items():
                claims.setdefault(k, v)
        except OidcError:
            if not claims:
                raise
    if cfg["kind"] == "github":
        claims["sub"] = str(claims.get("id", ""))
        claims["preferred_username"] = claims.get("login", "")
        try:
            emails = _http("https://api.github.com/user/emails", headers={"Authorization": "Bearer " + tok["access_token"]})
            if isinstance(emails, list):
                prim = next((e for e in emails if e.get("primary") and e.get("verified")), None)
                if prim:
                    claims["email"], claims["email_verified"] = prim["email"], True
        except OidcError:
            pass
    if not claims.get("sub"):
        raise OidcError("the provider did not tell who you are (no subject)")
    claims["_issuer"] = ep["issuer"] or cfg["kind"]
    claims["_next"] = st["next"]
    return claims


# -------------------------------------------------------------- identity ----
def _groups(cfg, claims):
    g = claims.get(cfg["groups_claim"] or "groups", [])
    if isinstance(g, str):
        g = re.split(r"[,\s]+", g)
    return [str(x) for x in g] if isinstance(g, list) else []


def _role_from_groups(cfg, claims):
    if not (cfg["admin_group"] or cfg["operator_group"]):
        return None
    g = _groups(cfg, claims)
    if cfg["admin_group"] and cfg["admin_group"] in g:
        return "admin"
    if cfg["operator_group"] and cfg["operator_group"] in g:
        return "operator"
    return cfg["default_role"]


def _allowed(cfg, claims, username, email):
    users = {x.lower() for x in re.split(r"[,\s]+", cfg["allowed_users"]) if x}
    domains = {x.lower().lstrip("@") for x in re.split(r"[,\s]+", cfg["allowed_domains"]) if x}
    if not users and not domains:
        return True
    if username.lower() in users or (email and email.lower() in users):
        return True
    if email and "@" in email and email.split("@")[-1].lower() in domains and claims.get("email_verified") is not False:
        return True
    return False


def _clean_name(s):
    s = re.sub(r"[^A-Za-z0-9._@+-]", "", str(s or "")).strip(".-")[:60]
    return s if len(s) >= 2 else ""


def pick_user(claims):
    """Map the identity from the provider to a user row (creating / linking per the settings). Raises OidcError."""
    cfg = get_config(mask=False)
    oid = f"{claims['_issuer']}|{claims['sub']}"
    email = str(claims.get("email") or "")[:200]
    username = _clean_name(claims.get(cfg["username_claim"] or "preferred_username") or email.split("@")[0] or claims["sub"]) or "user" + secrets.token_hex(3)
    if not _allowed(cfg, claims, username, email):
        raise OidcError("this account is not allowed to sign in here")
    u = db.one("SELECT * FROM users WHERE oidc_id=?", (oid,))
    role = _role_from_groups(cfg, claims)
    if not u and cfg["link_existing"] and email and claims.get("email_verified") is not False:
        cand = db.one("SELECT * FROM users WHERE lower(email)=lower(?) AND source!='env'", (email,))
        if cand:
            db.x("UPDATE users SET oidc_id=? WHERE id=?", (oid, cand["id"]))
            u = db.one("SELECT * FROM users WHERE id=?", (cand["id"],))
    if not u:
        if not cfg["auto_create"]:
            raise OidcError("no account is linked to this identity - ask an administrator to create or link one")
        name, n = username, 1
        while db.one("SELECT id FROM users WHERE username=?", (name,)):
            n += 1
            name = f"{username}{n}"
        pending = 1 if cfg["require_approval"] else 0
        db.x("INSERT INTO users(username, role, email, source, oidc_id, pending, created) VALUES (?,?,?,?,?,?,?)",
             (name, role or cfg["default_role"], email, "oidc", oid, pending, time.time()))
        u = db.one("SELECT * FROM users WHERE oidc_id=?", (oid,))
        if pending:
            raise OidcError("your account was created and is waiting for approval by an administrator")
    if u["disabled"]:
        raise OidcError("this account is disabled")
    if u["pending"]:
        raise OidcError("your account is waiting for approval by an administrator")
    if role and u["source"] != "env" and u["role"] != role:
        db.x("UPDATE users SET role=? WHERE id=?", (role, u["id"]))
        u = db.one("SELECT * FROM users WHERE id=?", (u["id"],))
    return u
