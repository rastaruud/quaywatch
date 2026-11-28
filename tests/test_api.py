"""End-to-end tests through the HTTP API (sign-in, roles, devices, 2FA).  They need FastAPI, so they are skipped on a
machine that only has the standard library; the GitHub workflow installs everything and runs them."""
import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

GOOD = "a-good-long-passphrase"


@pytest.fixture(scope="module")
def app_module():
    from app import auth, db
    db.init(os.environ["DB"])
    import app.main as main
    auth.fails.clear()
    return main


def new_client(main):
    return TestClient(main.app, base_url="http://testserver")


def login(main, user, password):
    c = new_client(main)
    r = c.post("/api/login", json={"username": user, "password": password})
    return c, r


@pytest.fixture(scope="module")
def admin(app_module):
    c, r = login(app_module, "admin", os.environ["PASS"])
    assert r.status_code == 200, r.text
    return c


def test_health_needs_no_login(app_module):
    assert new_client(app_module).get("/api/health").json()["ok"] is True


def test_api_requires_login(app_module):
    assert new_client(app_module).get("/api/overview").status_code == 401


def test_wrong_password_is_refused(app_module):
    _, r = login(app_module, "admin", "wrong")
    assert r.status_code == 401


def test_admin_account_from_the_environment(admin):
    me = admin.get("/api/me").json()
    assert me["user"] == "admin" and me["role"] == "admin" and me["kind"] == "user"
    assert admin.get("/api/overview").status_code == 200


def test_cross_site_writes_are_blocked(admin):
    r = admin.post("/api/devices", json={"name": "evil"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_device_lifecycle(admin):
    r = admin.post("/api/devices", json={"name": "router", "host": "10.0.0.1", "tags": "net"})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    names = [d["name"] for d in admin.get("/api/overview").json()["devices"]]
    assert "router" in names
    assert admin.put(f"/api/devices/{did}", json={"name": "core router", "host": "10.0.0.1"}).status_code == 200
    names = [d["name"] for d in admin.get("/api/overview").json()["devices"]]
    assert "core router" in names and "router" not in names
    assert admin.delete(f"/api/devices/{did}").status_code == 200
    assert "core router" not in [d["name"] for d in admin.get("/api/overview").json()["devices"]]


def test_device_needs_a_name(admin):
    assert admin.post("/api/devices", json={"name": "", "host": "x"}).status_code == 422


def test_roles_are_enforced(app_module, admin):
    r = admin.post("/api/users", json={"username": "vera", "password": GOOD, "role": "viewer"})
    assert r.status_code == 200, r.text
    c, r = login(app_module, "vera", GOOD)
    assert r.status_code == 200
    assert c.get("/api/overview").status_code == 200                       # may look
    assert c.get("/api/users").status_code == 403                          # may not administer
    assert c.post("/api/devices", json={"name": "x"}).status_code == 403
    assert c.post("/api/containers/web/restart").status_code == 403        # viewers cannot even restart


def test_changing_the_password(app_module, admin):
    admin.post("/api/users", json={"username": "pat", "password": GOOD, "role": "viewer"})
    c, _ = login(app_module, "pat", GOOD)
    assert c.post("/api/me/password", json={"current": "wrong", "new": "another-long-passphrase"}).status_code >= 400
    assert c.post("/api/me/password", json={"current": GOOD, "new": "another-long-passphrase"}).status_code == 200
    assert login(app_module, "pat", GOOD)[1].status_code == 401
    assert login(app_module, "pat", "another-long-passphrase")[1].status_code == 200


def test_two_factor_login(app_module, admin):
    from app import auth, totp
    admin.post("/api/users", json={"username": "mia", "password": GOOD, "role": "viewer"})
    c, _ = login(app_module, "mia", GOOD)
    setup = c.post("/api/me/mfa/setup", json={"password": GOOD})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert "<svg" in setup.json()["qr_svg"]
    step = totp.now_step()
    r = c.post("/api/me/mfa/enable", json={"code": totp.code_at(secret, step)})
    assert r.status_code == 200, r.text
    recovery = r.json()["recovery_codes"]
    assert len(recovery) == 10
    auth.fails.clear()

    # the password alone is no longer enough
    c2, r = login(app_module, "mia", GOOD)
    assert r.json().get("mfa") is True and "ticket" in r.json()
    assert c2.get("/api/overview").status_code == 401
    ticket = r.json()["ticket"]
    assert c2.post("/api/login/mfa", json={"ticket": ticket, "code": "000000"}).status_code == 401
    ok = c2.post("/api/login/mfa", json={"ticket": ticket, "code": totp.code_at(secret, step + 1)})
    assert ok.status_code == 200, ok.text
    assert c2.get("/api/overview").status_code == 200

    # a recovery code works once
    c3, r = login(app_module, "mia", GOOD)
    t = r.json()["ticket"]
    assert c3.post("/api/login/mfa", json={"ticket": t, "code": recovery[0]}).status_code == 200
    c4, r = login(app_module, "mia", GOOD)
    t = r.json()["ticket"]
    assert c4.post("/api/login/mfa", json={"ticket": t, "code": recovery[0]}).status_code == 401


def test_sessions_can_be_listed_and_ended(app_module, admin):
    admin.post("/api/users", json={"username": "ben", "password": GOOD, "role": "viewer"})
    a, _ = login(app_module, "ben", GOOD)
    b, _ = login(app_module, "ben", GOOD)
    sessions = a.get("/api/me/sessions").json()
    assert len(sessions) == 2 and sum(1 for s in sessions if s["current"]) == 1
    assert a.post("/api/me/sessions-others").status_code == 200
    assert b.get("/api/overview").status_code == 401
    assert a.get("/api/overview").status_code == 200


def test_logout(app_module):
    c, _ = login(app_module, "admin", os.environ["PASS"])
    assert c.get("/api/overview").status_code == 200
    c.post("/api/logout")
    assert c.get("/api/overview").status_code == 401
