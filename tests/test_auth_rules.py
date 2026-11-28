import time

import pytest

from app import auth


@pytest.mark.parametrize("method,path,role", [
    ("GET", "/api/overview", "viewer"),
    ("GET", "/api/events", "viewer"),
    ("GET", "/api/containers/web/info", "viewer"),
    ("GET", "/api/containers/web/logs", "operator"),
    ("GET", "/api/logsearch", "operator"),
    ("GET", "/api/users", "admin"),
    ("GET", "/api/keys", "admin"),
    ("GET", "/api/backup", "admin"),
    ("GET", "/api/heartbeat-info/3", "admin"),
    ("POST", "/api/containers/web/restart", "operator"),
    ("POST", "/api/containers/web/update", "admin"),
    ("POST", "/api/containers/web/exec", "admin"),
    ("POST", "/api/sensors/4/check", "operator"),
    ("POST", "/api/sensors/4/ack", "operator"),
    ("POST", "/api/devices/2/mute", "operator"),
    ("POST", "/api/devices", "admin"),
    ("PUT", "/api/devices/2", "admin"),
    ("DELETE", "/api/devices/2", "admin"),
    ("DELETE", "/api/sensors/4", "admin"),
    ("POST", "/api/me/password", "viewer"),
    ("DELETE", "/api/me/sessions/abc", "viewer"),
])
def test_required_role(method, path, role):
    assert auth.required_role(method, path) == role


def test_password_rules():
    assert auth.validate_new_password("short") != ""
    assert auth.validate_new_password("a" * 201) != ""
    assert auth.validate_new_password("aaaaaaaaaaaa") != ""            # too few different characters
    assert auth.validate_new_password("password123") != ""
    assert auth.validate_new_password("a-good-long-passphrase") == ""


def test_sessions(db, user):
    token, ttl = auth.create_session(user, "10.0.0.9", "Mozilla Chrome")
    assert ttl > 0
    p = auth.session_user(token)
    assert p and p["name"] == "sam" and p["role"] == "operator" and p["kind"] == "user"
    assert auth.session_user("not-a-token") is None
    sessions = auth.list_sessions(user["id"], p["sid"])
    assert len(sessions) == 1 and sessions[0]["current"] and sessions[0]["ip"] == "10.0.0.9"


def test_remember_me_lasts_longer(db, user):
    _, short = auth.create_session(user, "1.1.1.1")
    _, long_ = auth.create_session(user, "1.1.1.1", remember=True)
    assert long_ > short


def test_expired_disabled_and_revoked_sessions_are_refused(db, user):
    token, _ = auth.create_session(user, "1.1.1.1")
    db.x("UPDATE sessions SET expires=?", (time.time() - 1,))
    assert auth.session_user(token) is None

    token, _ = auth.create_session(user, "1.1.1.1")
    db.x("UPDATE users SET disabled=1 WHERE id=?", (user["id"],))
    assert auth.session_user(token) is None
    db.x("UPDATE users SET disabled=0 WHERE id=?", (user["id"],))

    token, _ = auth.create_session(user, "1.1.1.1")
    sid = auth.session_user(token)["sid"]
    assert auth.session_user(token)
    auth.revoke_session(user["id"], sid)
    assert auth.session_user(token) is None


def test_revoke_others_keeps_the_current_session(db, user):
    a, _ = auth.create_session(user, "1.1.1.1")
    b, _ = auth.create_session(user, "2.2.2.2")
    keep = auth.session_user(a)["sid"]
    auth.revoke_others(user["id"], keep)
    assert auth.session_user(a) and auth.session_user(b) is None


def test_local_password_login(db):
    from app import passhash
    db.x("INSERT INTO users(username, role, source, pass_hash, created) VALUES (?,?,?,?,?)",
         ("lena", "viewer", "local", passhash.make("a-good-long-passphrase", iterations=2000), 1))
    assert auth.verify_login("lena", "a-good-long-passphrase")["username"] == "lena"
    assert auth.verify_login("LENA", "a-good-long-passphrase")                 # user names ignore case
    assert auth.verify_login("lena", "wrong") is None
    assert auth.verify_login("nobody", "x") is None


def test_disabled_and_pending_accounts_cannot_sign_in(db):
    from app import passhash
    h = passhash.make("a-good-long-passphrase", iterations=2000)
    db.x("INSERT INTO users(username, role, source, pass_hash, disabled, created) VALUES ('off', 'viewer', 'local', ?, 1, 1)", (h,))
    db.x("INSERT INTO users(username, role, source, pass_hash, pending, created) VALUES ('wait', 'viewer', 'local', ?, 1, 1)", (h,))
    assert auth.verify_login("off", "a-good-long-passphrase") is None
    assert auth.verify_login("wait", "a-good-long-passphrase") is None


def test_the_last_admin_is_counted(db):
    assert auth.admins_left() == 0
    a = db.x("INSERT INTO users(username, role, source, created) VALUES ('a', 'admin', 'local', 1)")
    db.x("INSERT INTO users(username, role, source, created) VALUES ('b', 'admin', 'local', 1)")
    db.x("INSERT INTO users(username, role, source, disabled, created) VALUES ('c', 'admin', 'local', 1, 1)")
    assert auth.admins_left() == 2
    assert auth.admins_left(excluding=a) == 1


def test_lockout_after_repeated_failures():
    auth.fails.clear()
    for _ in range(5):
        auth.record_fail("9.9.9.9", 5, 60)
    assert auth.lock_left("9.9.9.9") > 0
    assert auth.lock_left("8.8.8.8") == 0
    auth.fails.clear()
