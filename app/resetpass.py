"""Emergency access: list accounts, set a new password, switch off two-step login and passkeys. Run it inside the container:

    docker exec -it quaywatch python -m app.resetpass                    list the accounts
    docker exec -it quaywatch python -m app.resetpass NAME               asks what to do for NAME
    docker exec -it quaywatch python -m app.resetpass NAME --password    new password (asked twice, not shown)
    docker exec -it quaywatch python -m app.resetpass NAME --mfa         remove authenticator app, recovery codes and passkeys
    (options can be combined; --admin also makes the account an administrator, --yes skips the question at the end)

It works on the database file directly, so nobody needs to be signed in. Everybody is signed out afterwards.
The account made by USER / PASS in the stack settings keeps its password there (see: python -m app.passhash)."""
import getpass
import os
import sqlite3
import sys
import time

from . import passhash

MIN_LEN = 10          # same rule as the web page


def connect(path=None):
    path = path or os.environ.get("DOCKMON_DB", "/data/quaywatch.db")
    if not os.path.exists(path):
        sys.exit(f"No database at {path}. Run this inside the quaywatch container.")
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def accounts(conn):
    return [dict(r) for r in conn.execute(
        "SELECT u.id, u.username, u.role, u.source, u.disabled, u.pending, u.totp_enabled, "
        "(SELECT COUNT(*) FROM passkeys p WHERE p.user_id=u.id) AS passkeys FROM users u ORDER BY u.id")]


def find(conn, name):
    return conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (name.strip(),)).fetchone()


def reset(conn, name, password=None, clear_mfa=False, admin=False):
    """Apply the changes; returns what was done. Raises ValueError with a readable message when something cannot be done."""
    u = find(conn, name)
    if u is None:
        raise ValueError(f"There is no account named '{name}'.")
    if password is not None:
        if u["source"] == "env":
            raise ValueError("This account's password comes from PASS / PASS_HASH in the stack settings. Change it there (a new hash: python -m app.passhash).")
        if u["source"] != "local":
            raise ValueError("This account signs in through single sign-on and has no password here.")
        if len(password) < MIN_LEN:
            raise ValueError(f"The password needs at least {MIN_LEN} characters.")
    done = {"account": u["username"], "source": u["source"], "password": False, "mfa": False, "passkeys": 0, "admin": False, "unlocked": bool(u["disabled"])}
    with conn:
        if password is not None:
            conn.execute("UPDATE users SET pass_hash=? WHERE id=?", (passhash.make(password), u["id"]))
            done["password"] = True
        if clear_mfa:
            done["passkeys"] = conn.execute("DELETE FROM passkeys WHERE user_id=?", (u["id"],)).rowcount
            conn.execute("UPDATE users SET totp_enabled=0, totp_secret='', totp_pending='', recovery='[]' WHERE id=?", (u["id"],))
            done["mfa"] = True
        if admin and u["source"] != "oidc":
            conn.execute("UPDATE users SET role='admin' WHERE id=?", (u["id"],))
            done["admin"] = u["role"] != "admin"
        conn.execute("UPDATE users SET disabled=0 WHERE id=? AND source!='oidc'", (u["id"],))
        conn.execute("DELETE FROM sessions")
        what = ", ".join(k for k, v in (("password", done["password"]), ("mfa and passkeys", done["mfa"]), ("administrator role", done["admin"]), ("unlocked", done["unlocked"])) if v) or "nothing changed"
        conn.execute("INSERT INTO audit(ts, user, ip, action, target, detail) VALUES (?,?,?,?,?,?)", (time.time(), "console", "", "emergency reset", u["username"], what))
    return done


def _table(rows):
    print(f"{'user':24} {'role':9} {'source':7} {'2-step':7} {'passkeys':8} state")
    for r in rows:
        state = "disabled" if r["disabled"] else ("waiting for approval" if r["pending"] else "active")
        print(f"{r['username'][:24]:24} {r['role']:9} {r['source']:7} {'on' if r['totp_enabled'] else '-':7} {r['passkeys']:<8} {state}")


def _ask(question):
    return input(question + " [y/N] ").strip().lower() in ("y", "yes", "j", "ja")


def _new_password():
    while True:
        a = getpass.getpass(f"New password (at least {MIN_LEN} characters): ")
        if len(a) < MIN_LEN:
            print(f"Too short: at least {MIN_LEN} characters.")
            continue
        if a != getpass.getpass("Repeat: "):
            print("The two entries differ, try again.")
            continue
        return a


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    flags = {a for a in args if a.startswith("--")}
    names = [a for a in args if not a.startswith("--")]
    if flags - {"--password", "--mfa", "--admin", "--yes", "--help"} or len(names) > 1 or "--help" in flags:
        print(__doc__)
        return 0 if "--help" in flags else 2
    conn = connect()
    if not names:
        rows = accounts(conn)
        _table(rows) if rows else print("There are no accounts in the database yet.")
        print("\nUse: python -m app.resetpass NAME  (or --help)")
        return 0
    u = find(conn, names[0])
    if u is None:
        print(f"There is no account named '{names[0]}'. These exist:\n")
        _table(accounts(conn))
        return 1
    _table([r for r in accounts(conn) if r["id"] == u["id"]])
    want_pw, want_mfa, want_admin = "--password" in flags, "--mfa" in flags, "--admin" in flags
    if not (want_pw or want_mfa or want_admin):
        print()
        if u["source"] == "local":
            want_pw = _ask("Set a new password?")
        else:
            print("(The password of this account is not stored here: " + ("it comes from PASS / PASS_HASH in the stack settings." if u["source"] == "env" else "it signs in through single sign-on.") + ")")
        want_mfa = _ask("Remove the authenticator app, recovery codes and passkeys?")
        want_admin = u["role"] != "admin" and _ask("Make this account an administrator?")
        if not (want_pw or want_mfa or want_admin):
            print("Nothing to do.")
            return 0
    try:
        pw = _new_password() if want_pw else None
        if "--yes" not in flags and not _ask("Apply this and sign everybody out?"):
            print("Cancelled.")
            return 1
        done = reset(conn, u["username"], pw, want_mfa, want_admin)
    except ValueError as e:
        print(str(e))
        return 1
    print(f"\nDone for '{done['account']}':")
    print("  new password set" if done["password"] else "  password unchanged")
    if done["mfa"]:
        print(f"  authenticator app and recovery codes removed, {done['passkeys']} passkey(s) removed")
    if done["admin"]:
        print("  is now an administrator")
    print("Everybody is signed out. Sign in, then set up two-step login again and keep the new recovery codes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
