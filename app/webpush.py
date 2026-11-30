"""Web Push: alerts on a phone or computer through the browser's own push service (no account and no third-party app).

Written against the standards, with `cryptography` only:
  RFC 8030  (the HTTP request to the push service), RFC 8291 (message encryption, aes128gcm), RFC 8292 (VAPID, the signed 'vapid' header).
The browser needs HTTPS (or localhost) to subscribe; the push service itself is run by the browser maker (Google, Mozilla, Apple, Microsoft)
and only sees an encrypted message."""
import asyncio
import base64
import json
import os
import time
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import db
from .common import kv_get, kv_set

RECORD_SIZE = 4096
MAX_PLAIN = 3000            # push services accept about 4 KB per message; alerts are far shorter
GONE = (404, 410)           # the subscription no longer exists (app uninstalled, permission removed)
DEFAULT_SUB = "mailto:admin@example.com"


def b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64d(text):
    text = str(text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _public_bytes(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


# ----------------------------------------------------------------- keys ----
def generate_keys():
    """(private, public) as base64url: the 32-byte private number and the 65-byte uncompressed public point."""
    key = ec.generate_private_key(ec.SECP256R1())
    return b64e(key.private_numbers().private_value.to_bytes(32, "big")), b64e(_public_bytes(key))


def load_private(private_b64):
    return ec.derive_private_key(int.from_bytes(b64d(private_b64), "big"), ec.SECP256R1())


def keys():
    """The server's VAPID key pair; made on first use and kept in the settings (never part of a configuration export)."""
    priv, pub = kv_get("webpush_private"), kv_get("webpush_public")
    if priv and pub:
        try:
            if b64e(_public_bytes(load_private(priv))) == pub:
                return priv, pub
        except Exception:
            pass
    priv, pub = generate_keys()
    kv_set("webpush_private", priv)
    kv_set("webpush_public", pub)
    return priv, pub


# ------------------------------------------------------------- encryption ----
def encrypt(plaintext, ua_public, auth_secret, as_private=None, salt=None):
    """RFC 8291: the body for one push message. ua_public (65 bytes) and auth_secret (16 bytes) come from the browser's subscription.
    as_private / salt are only given by the test with the RFC's example values."""
    if len(plaintext) > MAX_PLAIN:
        raise ValueError("message too long")
    if len(ua_public) != 65 or ua_public[0] != 4:
        raise ValueError("the subscription key is not a P-256 public key")
    as_key = as_private or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(as_key)
    ecdh = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = HKDF(hashes.SHA256(), 32, auth_secret, b"WebPush: info\x00" + ua_public + as_public).derive(ecdh)
    salt = salt or os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    sealed = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)          # 0x02 = last (and only) record
    return salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public + sealed


def decrypt(body, ua_private, auth_secret):
    """The receiving side (used by the tests, and the proof that encrypt() is symmetric to the RFC)."""
    salt, idlen = body[:16], body[20]
    as_public, sealed = body[21:21 + idlen], body[21 + idlen:]
    ua_public = _public_bytes(ua_private)
    ecdh = ua_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ikm = HKDF(hashes.SHA256(), 32, auth_secret, b"WebPush: info\x00" + ua_public + as_public).derive(ecdh)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    plain = AESGCM(cek).decrypt(nonce, sealed, None)
    plain = plain.rstrip(b"\x00")
    return plain[:-1] if plain.endswith(b"\x02") else plain


# ------------------------------------------------------------------ VAPID ----
def vapid_headers(private_b64, public_b64, endpoint, sub, now=None, ttl=12 * 3600):
    """The Authorization header proving that the message comes from the owner of the VAPID key (RFC 8292)."""
    u = urlparse(endpoint)
    head = b64e(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64e(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(now or time.time()) + ttl, "sub": sub}, separators=(",", ":")).encode())
    signed = f"{head}.{claims}".encode()
    r, s = decode_dss_signature(load_private(private_b64).sign(signed, ec.ECDSA(hashes.SHA256())))
    jwt = f"{head}.{claims}.{b64e(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return {"Authorization": f"vapid t={jwt}, k={public_b64}"}


def check_endpoint(url):
    """A push service address from the browser: https and a real host name (never an IP address or a local name)."""
    u = urlparse(str(url or ""))
    host = u.hostname or ""
    if u.scheme != "https" or "." not in host or host.replace(".", "").isdigit() or ":" in host or host.endswith((".local", ".internal", ".lan")) or len(str(url)) > 1000:
        raise ValueError("that is not the address of a push service")
    return str(url)


def subject():
    """The 'sub' claim: a contact for the push service. The public address of this installation if it has one, else the mail sender."""
    base = kv_get("base_url")
    if base.startswith("https://"):
        return base.rstrip("/")
    sender = kv_get("smtp_from")
    if "@" in sender:
        return "mailto:" + sender.split("<")[-1].strip(" >")
    return DEFAULT_SUB


# ---------------------------------------------------------------- sending ----
def message(title, body, url="/", tag="quaywatch", state=""):
    return json.dumps({"title": str(title)[:120], "body": str(body)[:400], "url": url, "tag": tag, "state": state}, ensure_ascii=False, separators=(",", ":")).encode()


async def send_one(sub, payload, urgency="normal", ttl=3600):
    """POST one message to one subscription. Returns the HTTP status. Raises on network errors."""
    import httpx
    priv, pub = keys()
    body = encrypt(payload, b64d(sub["p256dh"]), b64d(sub["auth"]))
    headers = {**vapid_headers(priv, pub, sub["endpoint"], subject()), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
               "TTL": str(ttl), "Urgency": urgency}
    async with httpx.AsyncClient(timeout=15) as cl:
        r = await cl.post(sub["endpoint"], content=body, headers=headers)
    return r.status_code, r.text[:120]


async def broadcast(payload, urgency="normal", only=None):
    """Send to every subscription (or the one id in `only`). Dead subscriptions are removed. Returns [(id, label, ok, text)]."""
    subs = db.q("SELECT * FROM push_subs" + (" WHERE id=?" if only else " ORDER BY id"), (only,) if only else ())
    out = []

    async def one(s):
        try:
            code, text = await send_one(s, payload, urgency)
        except Exception as e:
            db.x("UPDATE push_subs SET last_error=? WHERE id=?", (f"{type(e).__name__}: {e}"[:150], s["id"]))
            return (s["id"], s["label"], False, f"{type(e).__name__}: {e}"[:150])
        if code in GONE:
            db.x("DELETE FROM push_subs WHERE id=?", (s["id"],))
            return (s["id"], s["label"], False, "the browser no longer accepts messages; it was removed")
        if 200 <= code < 300:
            db.x("UPDATE push_subs SET last_ok=?, last_error='' WHERE id=?", (time.time(), s["id"]))
            return (s["id"], s["label"], True, "sent")
        db.x("UPDATE push_subs SET last_error=? WHERE id=?", (f"HTTP {code} {text}"[:150], s["id"]))
        return (s["id"], s["label"], False, f"push service answered HTTP {code}")

    if subs:
        out = list(await asyncio.gather(*(one(s) for s in subs)))
    return out
