import asyncio
import json
import os
import sys
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import cfgyaml, db, deps, kuma, stackops, webpush  # noqa: E402


def test_parse_and_dump():
    assert deps.parse("3, 7,x,3;9") == [3, 7, 9]
    assert deps.parse("") == [] and deps.parse(None) == []
    assert deps.dump([3, 7]) == "3,7"


def test_parents_falls_back_to_single_parent_id():
    assert deps.parents({"parent_id": 5, "parent_ids": ""}) == [5]
    assert deps.parents({"parent_id": None, "parent_ids": ""}) == []
    assert deps.parents({"parent_id": 5, "parent_ids": "5,8"}) == [5, 8]
    assert deps.parents({"parent_id": 2, "parent_ids": "8,2"}) == [8, 2]


GRAPH = {1: [], 2: [], 3: [1, 2], 4: [3]}


def test_clean_accepts_several_parents_and_dedups():
    ids, err = deps.clean([1, 2, 1], 3, lambda i: i in GRAPH, GRAPH.get)
    assert (ids, err) == ([1, 2], None)


def test_clean_rejects_self_unknown_loop_and_too_many():
    assert deps.clean([3], 3, lambda i: True, GRAPH.get)[1] == "a device cannot depend on itself"
    assert deps.clean([99], 3, lambda i: i in GRAPH, GRAPH.get)[1] == "the device it depends on does not exist"
    # 4 already depends on 3 (through 3 -> ... -> 4): 1 may not depend on 4
    assert deps.clean([4], 1, lambda i: i in GRAPH, GRAPH.get)[1] == "that would create a loop of dependencies"
    assert deps.clean(list(range(20)), None, lambda i: True, lambda i: [])[1].startswith("a device can depend on at most")


def test_down_ancestor_checks_every_parent_and_nearest_first():
    down = {2}
    assert deps.down_ancestor([3], GRAPH.get, lambda i: i in down) == 2        # 3 depends on 1 and 2; 2 is down
    assert deps.down_ancestor([4], GRAPH.get, lambda i: i in down) == 2        # two levels up, still found
    assert deps.down_ancestor([1], GRAPH.get, lambda i: i in down) is None
    assert deps.down_ancestor([3], GRAPH.get, lambda i: i in {1, 2}) == 1      # both down: the first listed wins
    assert deps.down_ancestor([3], GRAPH.get, lambda i: False) is None


def test_down_ancestor_survives_loops_in_bad_data():
    loop = {1: [2], 2: [1]}
    assert deps.down_ancestor([1], loop.get, lambda i: False) is None


def test_stack_order_uses_all_parents():
    devs = [{"id": 1, "name": "nas", "parent_id": None, "parent_ids": ""}, {"id": 2, "name": "vpn", "parent_id": None, "parent_ids": ""},
            {"id": 3, "name": "qbit", "parent_id": 1, "parent_ids": "1,4"}, {"id": 4, "name": "mid", "parent_id": 2, "parent_ids": "2"}]
    names = [d["name"] for d in stackops.order(devs)]
    assert names.index("qbit") > names.index("mid") > names.index("vpn")      # depth 2 because of its second parent
    assert names.index("qbit") > names.index("nas")
    assert [d["name"] for d in stackops.order(devs, True)] == names[::-1]


# ------------------------------------------------------------------ Web Push ----
RFC = dict(
    plain="V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24",
    as_private="yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw", as_public="BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
    ua_private="q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94", ua_public="BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    auth="BTBZMqHH6r4Tts7J_aSIgg", salt="DGv6ra1nlYgDCS1FRnbzlw",
    body=("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml" "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
          "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"))


def test_encryption_matches_rfc8291_appendix_a():
    as_key, ua_key = webpush.load_private(RFC["as_private"]), webpush.load_private(RFC["ua_private"])
    assert webpush.b64e(webpush._public_bytes(as_key)) == RFC["as_public"]
    assert webpush.b64e(webpush._public_bytes(ua_key)) == RFC["ua_public"]
    body = webpush.encrypt(webpush.b64d(RFC["plain"]), webpush._public_bytes(ua_key), webpush.b64d(RFC["auth"]), as_private=as_key, salt=webpush.b64d(RFC["salt"]))
    assert webpush.b64e(body) == RFC["body"]
    assert webpush.decrypt(body, ua_key, webpush.b64d(RFC["auth"])) == b"When I grow up, I want to be a watermelon"


def test_random_encryption_roundtrip_and_limits():
    priv, pub = webpush.generate_keys()
    ua = webpush.load_private(priv)
    auth = os.urandom(16)
    msg = json.dumps({"title": "nas / ping is DOWN", "body": "Ünïcode ✓"}).encode()
    body = webpush.encrypt(msg, webpush._public_bytes(ua), auth)
    assert webpush.decrypt(body, ua, auth) == msg and body != webpush.encrypt(msg, webpush._public_bytes(ua), auth)
    with pytest.raises(ValueError):
        webpush.encrypt(b"x" * 4000, webpush._public_bytes(ua), auth)
    with pytest.raises(ValueError):
        webpush.encrypt(b"x", b"\x04" + b"\x00" * 10, auth)


def test_vapid_header_is_a_valid_es256_jwt():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    priv, pub = webpush.generate_keys()
    h = webpush.vapid_headers(priv, pub, "https://fcm.googleapis.com/fcm/send/abc", "mailto:me@example.org", now=1_000_000)["Authorization"]
    assert h.startswith("vapid t=") and h.endswith(f", k={pub}")
    jwt = h[len("vapid t="):].split(",")[0]
    head, claims, sig = jwt.split(".")
    assert json.loads(webpush.b64d(head)) == {"typ": "JWT", "alg": "ES256"}
    assert json.loads(webpush.b64d(claims)) == {"aud": "https://fcm.googleapis.com", "exp": 1_000_000 + 12 * 3600, "sub": "mailto:me@example.org"}
    raw = webpush.b64d(sig)
    assert len(raw) == 64
    pubkey = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.b64d(pub))
    pubkey.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_endpoint_check():
    for ok in ("https://fcm.googleapis.com/fcm/send/abc", "https://web.push.apple.com/Qx", "https://updates.push.services.mozilla.com/wpush/v2/gAAA"):
        assert webpush.check_endpoint(ok) == ok
    for bad in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://10.0.0.1:8080/x", "https://localhost/x", "https://nas.local/x", "ftp://a.b/c", "", "https://[::1]/x"):
        with pytest.raises(ValueError):
            webpush.check_endpoint(bad)


def test_keys_are_made_once_and_replaced_when_broken(tmp_path):
    db.init(str(tmp_path / "k.db"))
    a = webpush.keys()
    assert webpush.keys() == a
    from app.common import kv_set
    kv_set("webpush_public", "garbage")
    assert webpush.keys() != a


def test_broadcast_removes_dead_subscriptions_and_records_errors(tmp_path, monkeypatch):
    db.init(str(tmp_path / "b.db"))
    for i in range(4):
        db.x("INSERT INTO push_subs(endpoint, p256dh, auth, label, created) VALUES (?,?,?,?,?)", (f"https://push.example.com/{i}", "k", "a", f"dev{i}", 1.0))
    codes = {"https://push.example.com/0": 201, "https://push.example.com/1": 410, "https://push.example.com/2": 500}

    async def fake(sub, payload, urgency="normal", ttl=3600):
        if sub["endpoint"].endswith("/3"):
            raise OSError("no route")
        return codes[sub["endpoint"]], "boom"
    monkeypatch.setattr(webpush, "send_one", fake)
    res = {r[1]: r for r in asyncio.run(webpush.broadcast(b"{}"))}
    assert res["dev0"][2] is True and res["dev1"][2] is False and "removed" in res["dev1"][3]
    assert "HTTP 500" in db.one("SELECT last_error FROM push_subs WHERE label='dev2'")["last_error"]
    assert "OSError" in db.one("SELECT last_error FROM push_subs WHERE label='dev3'")["last_error"]
    assert db.one("SELECT last_ok FROM push_subs WHERE label='dev0'")["last_ok"] and not db.one("SELECT 1 FROM push_subs WHERE label='dev1'")
    only = asyncio.run(webpush.broadcast(b"{}", only=db.one("SELECT id FROM push_subs WHERE label='dev0'")["id"]))
    assert len(only) == 1


def test_message_is_short_json():
    m = json.loads(webpush.message("t" * 500, "b" * 900, "/#/sensor/4", "qw-4", "down"))
    assert len(m["title"]) == 120 and len(m["body"]) == 400 and m["url"] == "/#/sensor/4" and m["state"] == "down"


# ------------------------------------------------------------------- YAML ----
SAMPLE = {"format": "quaywatch-config", "version": 1, "exported": 123.0, "app_version": "1.9.24", "app": "Quaywatch",
          "devices": [{"name": "b", "source": "manual", "ext_id": ""}, {"name": "A", "source": "manual", "ext_id": ""}, {"name": "c", "source": "docker", "ext_id": "x"}],
          "notifications": [{"name": "z", "type": "ntfy", "config": {"topic": "t", "token": "********"}}, {"name": "Y", "type": "webhook", "config": {}}],
          "alert_rules": [{"name": "r", "body": "line one\nline two\n"}], "settings": {"b": "1", "a": "no"}, "limits": {}, "maintenance": [], "hosts": []}


def test_yaml_is_stable_readable_and_roundtrips():
    text = cfgyaml.dump(SAMPLE)
    assert text == cfgyaml.dump({**SAMPLE, "exported": 999.0, "app_version": "2.0"}), "export time and version must not change the file"
    assert "exported" not in text and "app_version" not in text and text.startswith("# Quaywatch configuration")
    assert text.index("- name: c") < text.index("- name: A") < text.index("- name: b")                  # sorted by source (docker, manual), then name
    assert text.index("a: 'no'") < text.index("b: '1'")                                                    # settings sorted; 'no' stays a string
    assert "|" in text                                                                                    # the multi-line rule body is a readable block
    back = cfgyaml.load(text)
    assert back == json.loads(json.dumps(cfgyaml.normalize(SAMPLE)))
    assert back["settings"]["a"] == "no" and back["alert_rules"][0]["body"] == "line one\nline two\n"


def test_yaml_refuses_aliases_garbage_and_non_mappings():
    for bad, word in (("a: &x [1]\nb: *x\n", "alias"), ("- 1\n- 2\n", "mapping"), ("just text", "mapping"), ("a: [1,2", "YAML")):
        with pytest.raises(ValueError, match=word):
            cfgyaml.load(bad)


def test_yaml_turns_dates_into_plain_values():
    assert isinstance(cfgyaml.load("when: 2026-11-30\n")["when"], str)


# --------------------------------------------------------------- Uptime Kuma ----
def kbackup():
    return {"version": "1.23.16", "notificationList": [
        {"id": 1, "name": "Tele", "active": True, "config": json.dumps({"type": "telegram", "telegramBotToken": "1:a", "telegramChatID": "4"})},
        {"id": 2, "name": "Mail", "config": json.dumps({"type": "smtp"})},
        {"id": 3, "name": "N", "config": json.dumps({"type": "ntfy", "ntfyserverurl": "https://ntfy.example.com", "ntfytopic": "t", "ntfyAuthenticationMethod": "accessToken", "ntfyaccesstoken": "tk_1"})},
        {"id": 4, "name": "N2", "config": json.dumps({"type": "ntfy", "ntfytopic": "t", "ntfyAuthenticationMethod": "usernamePassword"})},
        {"id": 5, "name": "P", "config": json.dumps({"type": "pushover", "pushoverapptoken": "a", "pushoveruserkey": "u"})},
        {"id": 6, "name": "G", "config": json.dumps({"type": "gotify", "gotifyserverurl": "https://g.example.com", "gotifyapplicationToken": "t"})},
        {"id": 7, "name": "D", "config": json.dumps({"type": "discord", "discordWebhookUrl": "https://discord.com/api/webhooks/1/x"})},
        {"id": 8, "name": "W", "config": json.dumps({"type": "webhook", "webhookURL": "https://h.example.com/x"})}],
        "monitorList": [
        {"id": 1, "name": "Media", "type": "group"},
        {"id": 2, "name": "Plex", "type": "http", "url": "https://plex.example.com/", "interval": 60, "parent": 1, "accepted_statuscodes": ["200-299"], "expiryNotification": True, "ignoreTls": True, "maxredirects": 0, "tags": [{"name": "media", "value": ""}]},
        {"id": 3, "name": "API", "type": "keyword", "url": "http://api.local:8080/health", "keyword": "ok", "accepted_statuscodes": ["204"], "interval": 20},
        {"id": 4, "name": "NAS", "type": "ping", "hostname": "10.0.0.5", "interval": 30, "active": False},
        {"id": 5, "name": "SSH", "type": "port", "hostname": "10.0.0.5", "port": 22},
        {"id": 6, "name": "Cron", "type": "push", "interval": 3600},
        {"id": 7, "name": "Ctr", "type": "docker"}, {"id": 8, "name": "Odd", "type": "mqtt"},
        {"id": 9, "name": "Flip", "type": "http", "url": "https://x.example.com", "upsideDown": True},
        {"id": 10, "name": "DNS", "type": "dns", "hostname": "example.com", "dns_resolve_type": "A", "dns_resolve_server": "1.1.1.1"},
        {"id": 11, "name": "MX", "type": "dns", "hostname": "example.com", "dns_resolve_type": "MX"},
        {"id": 12, "name": "Json", "type": "json-query", "url": "https://x.example.com"},
        {"id": 13, "name": "", "type": "ping", "hostname": "1.1.1.1"}]}


def test_kuma_detection():
    assert kuma.is_backup(kbackup()) and not kuma.is_backup({"format": "quaywatch-config"}) and not kuma.is_backup([])


def test_kuma_monitors_become_sensors():
    cfg, skipped, notes = kuma.convert(kbackup())
    dev = {d["name"]: d for d in cfg["devices"]}
    assert set(dev) == {"Plex", "API", "NAS", "SSH", "Cron", "DNS"}
    plex = dev["Plex"]
    assert plex["tags"] == "media,Media" and plex["url"] == "https://plex.example.com/" and plex["host"] == "plex.example.com"
    http, cert = plex["sensors"]
    assert http["config"] == {"url": "https://plex.example.com/", "verify_tls": False, "follow_redirects": False}      # 200-299 is the default here
    assert cert["type"] == "ssl_cert" and (cert["warn"], cert["crit"]) == (21, 7) and cert["config"]["host"] == "plex.example.com"
    api = dev["API"]["sensors"][0]
    assert api["type"] == "http" and api["config"]["keyword"] == "ok" and api["config"]["expect_status"] == 204 and api["interval"] == 20
    assert dev["NAS"]["sensors"][0]["enabled"] is False and dev["NAS"]["sensors"][0]["config"] == {"host": "10.0.0.5"}
    assert dev["SSH"]["sensors"][0]["config"] == {"host": "10.0.0.5", "port": 22}
    assert dev["Cron"]["sensors"][0]["config"] == {"every": 60, "grace": 5}
    assert dev["DNS"]["sensors"][0]["config"] == {"name": "example.com", "rtype": "A", "server": "1.1.1.1"}
    why = " | ".join(skipped)
    for word in ("Ctr", "Odd", "Flip", "MX", "Json", "Mail", "N2"):
        assert word in why, word
    assert "heartbeat" in " ".join(notes) and "groups became tags" in " ".join(notes)
    assert not any(s.startswith("Media") for s in skipped), "groups are not an error"


def test_kuma_notifications_are_mapped_with_their_secrets():
    cfg, _, _ = kuma.convert(kbackup())
    ch = {n["name"]: n for n in cfg["notifications"]}
    assert set(ch) == {"Tele", "N", "P", "G", "D", "W"}
    assert ch["Tele"]["config"] == {"token": "1:a", "chat_id": "4"} and ch["N"]["config"] == {"server": "https://ntfy.example.com", "topic": "t", "token": "tk_1"}
    assert ch["P"]["config"] == {"token": "a", "user_key": "u"} and ch["G"]["config"] == {"url": "https://g.example.com", "token": "t"}
    assert ch["D"]["config"] == {"webhook_url": "https://discord.com/api/webhooks/1/x"} and ch["W"]["config"] == {"url": "https://h.example.com/x"}
    assert all(n["states"] == "down,warning,up" for n in cfg["notifications"])


def test_kuma_odd_input_does_not_crash():
    cfg, skipped, _ = kuma.convert({"monitorList": [None, 5, {"type": "port", "name": "p", "hostname": "h"}, {"type": "http", "name": "h", "url": "ftp://x"}], "notificationList": ["x", {"config": "{bad"}]})
    assert cfg["devices"] == [] and len(skipped) >= 3


# ------------------------------------------- import through the real code (needs FastAPI, so only in CI) ----
def test_upload_parsing_and_import_roundtrip(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from app import backup
    db.init(str(tmp_path / "i.db"))
    a = db.x("INSERT INTO devices(name, host, source, created) VALUES ('nas','10.0.0.5','manual',1)")
    b = db.x("INSERT INTO devices(name, host, source, created) VALUES ('vpn','10.0.0.6','manual',1)")
    db.x("INSERT INTO devices(name, host, source, created, parent_id, parent_ids) VALUES ('qbit','10.0.0.7','manual',1,?,?)", (a, f"{a},{b}"))
    data = backup.export_config()
    q = [d for d in data["devices"] if d["name"] == "qbit"][0]
    assert [p["name"] for p in q["parents"]] == ["nas", "vpn"] and q["parent"]["name"] == "nas"
    text = cfgyaml.dump(data)
    db.x("DELETE FROM devices")
    cfg, skipped, notes, origin = backup.parse_upload(text.encode())
    assert origin == "quaywatch" and not skipped
    backup.import_config(cfg)
    rows = {d["name"]: d for d in db.q("SELECT * FROM devices")}
    assert deps.parents(rows["qbit"]) == [rows["nas"]["id"], rows["vpn"]["id"]] and rows["qbit"]["parent_id"] == rows["nas"]["id"]
    cfg, skipped, notes, origin = backup.parse_upload(json.dumps(kbackup()).encode())
    assert origin == "kuma" and skipped
    dry = backup.import_config(cfg, dry=True)
    assert dry["devices_added"] == 6 and dry["notifications"] == 6
    assert not db.one("SELECT 1 FROM devices WHERE name='Plex'")
    backup.import_config(cfg)
    assert db.one("SELECT 1 FROM devices WHERE name='Plex'") and db.one("SELECT 1 FROM notifications WHERE name='Tele'")
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        backup.parse_upload(b"a: &x [1]\nb: *x\n")


# ------------------------------------------------------------ emergency reset tool (step 25) ----
def test_resetpass(tmp_path, monkeypatch):
    import sqlite3
    from app import passhash, resetpass
    path = str(tmp_path / "r.db")
    db.init(path)
    db.x("INSERT INTO users(username, role, source, created, pass_hash, totp_enabled, totp_secret, recovery, disabled) VALUES ('Anna','viewer','local',1,?,1,'S','[\"h\"]',1)", (passhash.make("old-password-1"),))
    db.x("INSERT INTO users(username, role, source, created) VALUES ('envadmin','admin','env',1)")
    db.x("INSERT INTO users(username, role, source, created, oidc_id) VALUES ('sso','viewer','oidc',1,'x|y')")
    uid = db.one("SELECT id FROM users WHERE username='Anna'")["id"]
    db.x("INSERT INTO passkeys(user_id, cred_id, public_key, created) VALUES (?, 'c1', 'k', 1)", (uid,))
    db.x("INSERT INTO sessions(token_hash, created, expires) VALUES ('t', 1, 9999999999)")
    conn = resetpass.connect(path)
    rows = {r["username"]: r for r in resetpass.accounts(conn)}
    assert rows["Anna"]["passkeys"] == 1 and rows["Anna"]["totp_enabled"] == 1 and rows["envadmin"]["source"] == "env"
    for bad, word in (({"name": "nobody"}, "no account"), ({"name": "anna", "password": "short"}, "at least 10"),
                      ({"name": "envadmin", "password": "long-enough-pass"}, "PASS"), ({"name": "sso", "password": "long-enough-pass"}, "single sign-on")):
        with pytest.raises(ValueError, match=word):
            resetpass.reset(conn, **bad)
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1            # failed attempts change nothing
    done = resetpass.reset(conn, "anna", password="a-brand-new-pass", clear_mfa=True, admin=True)         # name matching ignores case
    assert done["password"] and done["mfa"] and done["passkeys"] == 1 and done["admin"] and done["unlocked"]
    r = conn.execute("SELECT * FROM users WHERE username='Anna'").fetchone()
    assert passhash.verify("a-brand-new-pass", r["pass_hash"]) and not passhash.verify("old-password-1", r["pass_hash"])
    assert (r["totp_enabled"], r["totp_secret"], r["recovery"], r["disabled"], r["role"]) == (0, "", "[]", 0, "admin")
    assert conn.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    a = conn.execute("SELECT * FROM audit ORDER BY id DESC").fetchone()
    assert a["user"] == "console" and a["target"] == "Anna" and "password" in a["detail"]
    # MFA only, on the account made from the stack settings
    db.x("UPDATE users SET totp_enabled=1, totp_secret='S' WHERE username='envadmin'")
    assert resetpass.reset(conn, "envadmin", clear_mfa=True)["mfa"] and conn.execute("SELECT totp_enabled FROM users WHERE username='envadmin'").fetchone()[0] == 0
    monkeypatch.setattr("builtins.input", lambda q="": "y")
    monkeypatch.setattr("getpass.getpass", lambda p="": "interactive-pass-1")
    monkeypatch.setenv("DOCKMON_DB", path)
    assert resetpass.main(["Anna"]) == 0
    assert passhash.verify("interactive-pass-1", sqlite3.connect(path).execute("SELECT pass_hash FROM users WHERE username='Anna'").fetchone()[0])
    assert resetpass.main([]) == 0 and resetpass.main(["nobody"]) == 1 and resetpass.main(["--bogus"]) == 2
