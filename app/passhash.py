"""Password hashing for PASS_HASH (PBKDF2-SHA256, stdlib only).

Create a hash:   docker compose run --rm quaywatch python -m app.passhash
                 (or: docker exec -it quaywatch python -m app.passhash)
Put the printed value into PASS_HASH (single-quote it in YAML; it contains '$').
"""
import base64
import hashlib
import hmac
import secrets
import sys

ITER = 240_000


def make(password, iterations=ITER):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(iterations, base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify(password, stored):
    try:
        algo, it, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        it = int(it)
        if not 1000 <= it <= 5_000_000:
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), it)
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except Exception:
        return False


if __name__ == "__main__":
    import getpass
    pw = sys.argv[1] if len(sys.argv) > 1 else getpass.getpass("New password: ")
    if len(sys.argv) <= 1 and pw != getpass.getpass("Repeat: "):
        sys.exit("Passwords differ.")
    if not pw:
        sys.exit("Empty password.")
    print(make(pw))
