"""Passkeys (WebAuthn): register a device, sign in with it.

A passkey (Face ID, Windows Hello, Touch ID, Android, a YubiKey, a password manager ...) is checked with user verification,
so it counts as two factors on its own: signing in with one skips the one-time code.

Algorithms: ES256 (-7) and RS256 (-257) - what browsers and platform authenticators produce.
Attestation is not requested ("none"); the credential is trusted because the signed-in user created it.
Needs the 'cryptography' package; without it the feature switches itself off instead of breaking Quaywatch.
"""
import asyncio
import base64
import hashlib
import json
import secrets
import struct
import time
from typing import Optional
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, auth_routes, common, db
from .common import audit, client_ip, kv_bool

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
    AVAILABLE = True
except ImportError:                                   # pragma: no cover - depends on the image
    AVAILABLE = False

CHALLENGE_TTL = 180
MAX_PER_USER = 10
FLAG_UP, FLAG_UV, FLAG_BE, FLAG_BS, FLAG_AT = 0x01, 0x04, 0x08, 0x10, 0x40
ALGS = (-7, -257)


class PasskeyError(Exception):
    pass


# ------------------------------------------------------------------ helpers ----
def b64e(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s):
    if not isinstance(s, str):
        raise PasskeyError("malformed data")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except Exception:
        raise PasskeyError("malformed data")


def cbor_decode(data, i=0, depth=0):
    """Minimal CBOR reader (ints, byte/text strings, arrays, maps, simple values) -> (value, next offset)."""
    if depth > 8 or i >= len(data):
        raise PasskeyError("malformed CBOR")
    ib = data[i]; i += 1
    major, info = ib >> 5, ib & 31
    if info < 24:
        n = info
    elif info in (24, 25, 26, 27):
        size = {24: 1, 25: 2, 26: 4, 27: 8}[info]
        if i + size > len(data):
            raise PasskeyError("malformed CBOR")
        n = int.from_bytes(data[i:i + size], "big"); i += size
    else:
        raise PasskeyError("unsupported CBOR")
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major in (2, 3):
        if i + n > len(data):
            raise PasskeyError("malformed CBOR")
        chunk = data[i:i + n]
        return (chunk if major == 2 else chunk.decode("utf-8", "replace")), i + n
    if major == 4:
        if n > 64:
            raise PasskeyError("malformed CBOR")
        out = []
        for _ in range(n):
            v, i = cbor_decode(data, i, depth + 1); out.append(v)
        return out, i
    if major == 5:
        if n > 64:
            raise PasskeyError("malformed CBOR")
        out = {}
        for _ in range(n):
            k, i = cbor_decode(data, i, depth + 1)
            v, i = cbor_decode(data, i, depth + 1)
            out[k] = v
        return out, i
    if major == 6:
        return cbor_decode(data, i, depth + 1)
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], i
    raise PasskeyError("unsupported CBOR")


def parse_auth_data(ad, need_credential=False):
    if len(ad) < 37:
        raise PasskeyError("authenticator data too short")
    out = {"rp_hash": ad[:32], "flags": ad[32], "count": struct.unpack(">I", ad[33:37])[0], "cred_id": b"", "cose": b"", "aaguid": b""}
    if need_credential:
        if not out["flags"] & FLAG_AT or len(ad) < 55:
            raise PasskeyError("the authenticator did not send a credential")
        out["aaguid"] = ad[37:53]
        n = struct.unpack(">H", ad[53:55])[0]
        if n < 1 or n > 1023 or len(ad) < 55 + n:
            raise PasskeyError("bad credential id")
        out["cred_id"] = ad[55:55 + n]
        _, end = cbor_decode(ad, 55 + n)
        out["cose"] = ad[55 + n:end]
    return out


def load_public_key(cose_bytes):
    key, _ = cbor_decode(cose_bytes)
    if not isinstance(key, dict):
        raise PasskeyError("bad public key")
    kty, alg = key.get(1), key.get(3)
    if kty == 2 and alg == -7 and key.get(-1) == 1:
        x, y = key.get(-2), key.get(-3)
        if not (isinstance(x, bytes) and isinstance(y, bytes) and len(x) == 32 and len(y) == 32):
            raise PasskeyError("bad public key")
        return -7, ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()).public_key()
    if kty == 3 and alg == -257:
        n, e = key.get(-1), key.get(-2)
        if not (isinstance(n, bytes) and isinstance(e, bytes)) or len(n) < 256:      # 2048 bit minimum
            raise PasskeyError("bad public key")
        return -257, rsa.RSAPublicNumbers(int.from_bytes(e, "big"), int.from_bytes(n, "big")).public_key()
    raise PasskeyError("this passkey uses an algorithm Quaywatch does not support")


def verify_signature(cose_bytes, message, signature):
    alg, pub = load_public_key(cose_bytes)
    try:
        if alg == -7:
            pub.verify(signature, message, ec.ECDSA(hashes.SHA256()))
        else:
            pub.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise PasskeyError("the signature is wrong")
    except Exception:
        raise PasskeyError("the signature could not be checked")


def user_handle(u):
    """Opaque, stable id of the account for the authenticator (no personal data)."""
    return hashlib.sha256(f"dockmon-user:{u['id']}:{u['created']}".encode()).digest()


def has_passkey(uid):
    return bool(AVAILABLE and db.one("SELECT 1 FROM passkeys WHERE user_id=?", (uid,)))


def rp_of(request):
    """(relying party id, expected origin) from the address the browser uses."""
    base = auth_routes.public_base(request)
    p = urlparse(base)
    if not p.hostname:
        raise HTTPException(400, "cannot work out this site's address")
    return p.hostname, f"{p.scheme}://{p.netloc}"


def secure_enough(origin, rp_id):
    return origin.startswith("https://") or rp_id in ("localhost", "127.0.0.1", "::1")


# ---------------------------------------------------------------- challenges ----
_chal = {}


def chal_new(purpose, uid, ip, extra=None):
    now = time.time()
    for k in [k for k, v in _chal.items() if v["exp"] < now]:
        _chal.pop(k, None)
    if len(_chal) > 2000:
        raise HTTPException(429, "too many sign-ins at the moment, try again in a minute")
    cid = secrets.token_urlsafe(18)
    ch = secrets.token_bytes(32)
    _chal[cid] = {"ch": ch, "purpose": purpose, "uid": uid, "ip": ip, "exp": now + CHALLENGE_TTL, **(extra or {})}
    return cid, ch


def chal_take(cid, purpose, ip, uid=None):
    c = _chal.pop(cid or "", None)                       # one use only
    if not c or c["exp"] < time.time() or c["purpose"] != purpose or c["ip"] != ip or (uid is not None and c["uid"] != uid):
        raise PasskeyError("the request expired - please try again")
    return c


def check_client_data(raw, typ, challenge, origin):
    try:
        cd = json.loads(raw.decode("utf-8"))
    except Exception:
        raise PasskeyError("malformed client data")
    if cd.get("type") != typ:
        raise PasskeyError("wrong request type")
    if not secrets.compare_digest(str(cd.get("challenge", "")), b64e(challenge)):
        raise PasskeyError("the challenge does not match")
    if cd.get("origin") != origin:
        raise PasskeyError(f"the page address {cd.get('origin')} does not match {origin}")
    if cd.get("crossOrigin"):
        raise PasskeyError("cross-origin use is not allowed")


# --------------------------------------------------------- registration logic ----
def verify_registration(cred, challenge, rp_id, origin):
    """-> dict(cred_id, cose, count, synced, transports). Raises PasskeyError."""
    r = (cred or {}).get("response") or {}
    raw_client = b64d(r.get("clientDataJSON"))
    check_client_data(raw_client, "webauthn.create", challenge, origin)
    att, _ = cbor_decode(b64d(r.get("attestationObject")))
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise PasskeyError("malformed attestation")
    ad = parse_auth_data(att["authData"], need_credential=True)
    if not secrets.compare_digest(ad["rp_hash"], hashlib.sha256(rp_id.encode()).digest()):
        raise PasskeyError("the passkey was made for a different site")
    if not ad["flags"] & FLAG_UP or not ad["flags"] & FLAG_UV:
        raise PasskeyError("the passkey must be unlocked with your fingerprint, face or PIN")
    if b64e(ad["cred_id"]) != cred.get("id"):
        raise PasskeyError("credential id mismatch")
    load_public_key(ad["cose"])                          # supported algorithm, valid key
    tr = r.get("transports")
    tr = [str(t)[:20] for t in tr[:6]] if isinstance(tr, list) else []
    return {"cred_id": b64e(ad["cred_id"]), "cose": b64e(ad["cose"]), "count": ad["count"],
            "synced": bool(ad["flags"] & FLAG_BS), "transports": ",".join(tr), "aaguid": ad["aaguid"].hex()}


def verify_assertion(cred, challenge, rp_id, origin, row):
    """Check a sign-in against the stored passkey row. -> new sign count. Raises PasskeyError."""
    r = (cred or {}).get("response") or {}
    raw_client = b64d(r.get("clientDataJSON"))
    check_client_data(raw_client, "webauthn.get", challenge, origin)
    auth_data = b64d(r.get("authenticatorData"))
    ad = parse_auth_data(auth_data)
    if not secrets.compare_digest(ad["rp_hash"], hashlib.sha256(rp_id.encode()).digest()):
        raise PasskeyError("the passkey belongs to a different site")
    if not ad["flags"] & FLAG_UP or not ad["flags"] & FLAG_UV:
        raise PasskeyError("the passkey was not unlocked (fingerprint, face or PIN is required)")
    verify_signature(b64d(row["public_key"]), auth_data + hashlib.sha256(raw_client).digest(), b64d(r.get("signature")))
    old, new = int(row["sign_count"] or 0), ad["count"]
    if (old or new) and new <= old:
        raise PasskeyError("the passkey's counter went backwards - it may have been copied")
    return new


# -------------------------------------------------------------------- models ----
class BeginIn(BaseModel):
    password: str = Field(default="", max_length=300)


class FinishIn(BaseModel):
    cid: str = Field(max_length=100)
    credential: dict
    name: str = Field(default="", max_length=60)


class LoginFinishIn(BaseModel):
    cid: str = Field(max_length=100)
    credential: dict
    remember: bool = False


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _need_ready():
    if not AVAILABLE:
        raise HTTPException(501, "Passkeys need the Python package 'cryptography' (rebuild the image: docker compose up -d --build)")


def _row_public(r):
    return {"id": r["id"], "name": r["name"], "created": r["created"], "last_used": r["last_used"], "synced": bool(r["synced"]),
            "transports": r["transports"]}


def _guess_name(request, given):
    if given.strip():
        return given.strip()[:60]
    ua = request.headers.get("user-agent", "")
    for key, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows PC"), ("Macintosh", "Mac"), ("Linux", "Linux PC")):
        if key in ua:
            return f"{label} passkey"
    return "Passkey"


# -------------------------------------------------------------------- routes ----
async def list_mine(request: Request):
    u, _ = auth_routes._me_user(request)
    rows = db.q("SELECT * FROM passkeys WHERE user_id=? ORDER BY created", (u["id"],))
    return {"available": AVAILABLE, "passkeys": [_row_public(r) for r in rows]}


async def begin_register(body: BeginIn, request: Request):
    _need_ready()
    u, _ = auth_routes._me_user(request)
    rp_id, origin = rp_of(request)
    if not secure_enough(origin, rp_id):
        raise HTTPException(400, "Passkeys only work over HTTPS (or on localhost). Open Quaywatch through your HTTPS address.")
    if db.one("SELECT COUNT(*) c FROM passkeys WHERE user_id=?", (u["id"],))["c"] >= MAX_PER_USER:
        raise HTTPException(400, f"You can register at most {MAX_PER_USER} passkeys")
    await auth_routes._need_password(u, body.password)
    cid, ch = chal_new("register", u["id"], client_ip(request))
    existing = [{"type": "public-key", "id": r["cred_id"]} for r in db.q("SELECT cred_id FROM passkeys WHERE user_id=?", (u["id"],))]
    return {"cid": cid, "options": {
        "challenge": b64e(ch), "rp": {"id": rp_id, "name": common.NAME},
        "user": {"id": b64e(user_handle(u)), "name": u["username"], "displayName": u["username"]},
        "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in ALGS],
        "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
        "attestation": "none", "timeout": 120000, "excludeCredentials": existing}}


async def finish_register(body: FinishIn, request: Request):
    _need_ready()
    u, _ = auth_routes._me_user(request)
    rp_id, origin = rp_of(request)
    try:
        c = chal_take(body.cid, "register", client_ip(request), u["id"])
        info = await asyncio.to_thread(verify_registration, body.credential, c["ch"], rp_id, origin)
    except PasskeyError as e:
        audit("passkey registration failed", u["username"], str(e)[:150])
        raise HTTPException(400, str(e))
    if db.one("SELECT 1 FROM passkeys WHERE cred_id=?", (info["cred_id"],)):
        raise HTTPException(409, "This passkey is already registered")
    if db.one("SELECT COUNT(*) c FROM passkeys WHERE user_id=?", (u["id"],))["c"] >= MAX_PER_USER:
        raise HTTPException(400, f"You can register at most {MAX_PER_USER} passkeys")
    name = _guess_name(request, body.name)
    pid = db.x("INSERT INTO passkeys(user_id, cred_id, public_key, sign_count, name, transports, synced, aaguid, created) VALUES (?,?,?,?,?,?,?,?,?)",
               (u["id"], info["cred_id"], info["cose"], info["count"], name, info["transports"], int(info["synced"]), info["aaguid"], time.time()))
    audit("passkey added", u["username"], name)
    return {"ok": True, "id": pid, "name": name}


async def rename(pid: int, body: RenameIn, request: Request):
    u, _ = auth_routes._me_user(request)
    if not db.one("SELECT 1 FROM passkeys WHERE id=? AND user_id=?", (pid, u["id"])):
        raise HTTPException(404, "passkey not found")
    db.x("UPDATE passkeys SET name=? WHERE id=?", (body.name.strip()[:60], pid))
    return {"ok": True}


async def remove(pid: int, request: Request):
    u, _ = auth_routes._me_user(request)
    row = db.one("SELECT * FROM passkeys WHERE id=? AND user_id=?", (pid, u["id"]))
    if not row:
        raise HTTPException(404, "passkey not found")
    db.x("DELETE FROM passkeys WHERE id=?", (pid,))
    audit("passkey removed", u["username"], row["name"])
    return {"ok": True}


async def begin_login(request: Request):
    _need_ready()
    ip = client_ip(request)
    if max(auth.lock_left("pk:" + ip), auth.lock_left("*")):
        raise HTTPException(429, "Too many failed attempts. Try again in a minute.")
    rp_id, origin = rp_of(request)
    if not secure_enough(origin, rp_id):
        raise HTTPException(400, "Passkeys only work over HTTPS (or on localhost)")
    cid, ch = chal_new("login", 0, ip)
    return {"cid": cid, "options": {"challenge": b64e(ch), "rpId": rp_id, "timeout": 120000, "userVerification": "required"}}


async def finish_login(body: LoginFinishIn, request: Request):
    _need_ready()
    ip = client_ip(request)
    left = max(auth.lock_left("pk:" + ip), auth.lock_left("*"))
    if left:
        raise HTTPException(429, f"Too many failed attempts. Try again in {left} s.")
    rp_id, origin = rp_of(request)

    async def fail(msg, who="-"):
        auth.record_fail("pk:" + ip, 6, 60)
        auth.record_fail("*", 40, 60)
        audit("passkey login failed", who, msg[:150], who="-", ip=ip)
        await asyncio.sleep(0.4)
        raise HTTPException(401, msg)

    try:
        c = chal_take(body.cid, "login", ip)
    except PasskeyError as e:
        await fail(str(e))
    cred_id = str((body.credential or {}).get("id", ""))
    row = db.one("SELECT * FROM passkeys WHERE cred_id=?", (cred_id,)) if cred_id else None
    if not row:
        await fail("This passkey is not registered here")
    u = db.one("SELECT * FROM users WHERE id=?", (row["user_id"],))
    if not u or u["disabled"] or u["pending"]:
        await fail("This account cannot sign in", u["username"] if u else "-")
    if u["source"] != "env" and not kv_bool("local_login", True):
        await fail("Local sign-in is switched off - use single sign-on", u["username"])
    handle = ((body.credential.get("response") or {}).get("userHandle"))
    try:
        if handle and b64d(handle) != user_handle(u):
            raise PasskeyError("this passkey belongs to another account")
        new_count = await asyncio.to_thread(verify_assertion, body.credential, c["ch"], rp_id, origin, row)
    except PasskeyError as e:
        await fail(str(e), u["username"])
    auth.fails.pop("pk:" + ip, None)
    db.x("UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?", (new_count, time.time(), row["id"]))
    return auth_routes._issue(u, request, body.remember, f" +passkey ({row['name']})")


async def reset_user(uid: int):
    u = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        raise HTTPException(404, "user not found")
    n = db.one("SELECT COUNT(*) c FROM passkeys WHERE user_id=?", (uid,))["c"]
    db.x("DELETE FROM passkeys WHERE user_id=?", (uid,))
    auth.revoke_all(uid)
    audit("passkeys removed", u["username"], f"{n} removed by an administrator")
    return {"ok": True, "removed": n}


def register(app):
    app.get("/api/me/passkeys")(list_mine)
    app.post("/api/me/passkeys/begin")(begin_register)
    app.post("/api/me/passkeys/finish")(finish_register)
    app.put("/api/me/passkeys/{pid}")(rename)
    app.delete("/api/me/passkeys/{pid}")(remove)
    app.post("/api/login/passkey/begin")(begin_login)
    app.post("/api/login/passkey/finish")(finish_login)
    app.post("/api/users/{uid}/passkeys-reset")(reset_user)
