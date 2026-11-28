"""Time-based one-time passwords (RFC 6238) and recovery codes - standard library only."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP, DIGITS = 30, 6


def new_secret():
    """160-bit secret, base32 (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret):
    s = secret.replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret, step):
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(n).zfill(DIGITS)


def now_step(now=None):
    return int((now if now is not None else time.time()) // STEP)


def verify(secret, code, last_step=0, now=None, window=1):
    """Return the accepted step (an int) or None. A step can only be used once (replay protection)."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != DIGITS:
        return None
    cur = now_step(now)
    hit = None
    for st in range(cur - window, cur + window + 1):        # no early exit: constant work
        if hmac.compare_digest(code_at(secret, st), code) and st > last_step:
            hit = st
    return hit


def uri(secret, account, issuer):
    label = quote(f"{issuer}:{account}", safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


# ------------------------------------------------------------ recovery codes ----
def new_recovery_codes(n=10):
    """Human friendly single-use codes like 'k3f9-x2m7' (8 chars, no look-alikes)."""
    alpha = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["".join(secrets.choice(alpha) for _ in range(4)) + "-" + "".join(secrets.choice(alpha) for _ in range(4)) for _ in range(n)]


def norm_recovery(code):
    return "".join(ch for ch in str(code).lower() if ch.isalnum())


def hash_recovery(code):
    return hashlib.sha256(norm_recovery(code).encode()).hexdigest()
