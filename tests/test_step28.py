import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import db, drift, stats, summary  # noqa: E402


def mkdb(tmp_path):
    db.init(str(tmp_path / "t.db"))


def dev(name, grp="", source="manual"):
    return db.x("INSERT INTO devices(name, host, source, ext_id, grp, created) VALUES (?,?,?,?,?,1)", (name, "h", source, name if source == "docker" else None, grp))


def sens(did, name, status, enabled=1, msg="", since=100.0):
    return db.x("INSERT INTO sensors(device_id,name,type,config,interval,status,message,since,enabled) VALUES (?,?,?,?,?,?,?,?,?)", (did, name, "ping", "{}", 60, status, msg, since, enabled))


# ------------------------------------------------------------------------------ /api/status ----
def test_summary_counts_problems_and_groups(tmp_path):
    mkdb(tmp_path)
    a, b = dev("nas", "media"), dev("web", "proxy")
    sens(a, "ping", "up"); sens(a, "disk", "warning", msg="90 % full", since=50.0)
    sens(b, "https", "down", msg="timeout", since=10.0); sens(b, "cert", "up"); sens(b, "old", "down", enabled=0); sens(b, "new", "unknown")
    r = summary.build()
    assert (r["status"], r["text"]) == ("down", "1 down")
    assert (r["up"], r["warning"], r["down"], r["unknown"], r["paused"], r["total"]) == (2, 1, 1, 1, 1, 5)
    assert [p["sensor"] for p in r["problems"]] == ["https", "disk", "new"]                 # down first, then warning, then unknown
    assert r["problems"][0] == {"device": "web", "sensor": "https", "status": "down", "message": "timeout", "since": 10.0}
    g = {x["name"]: x for x in r["groups"]}
    assert g["media"]["total"] == 2 and g["media"]["warning"] == 1 and g["proxy"]["down"] == 1
    assert summary.build(limit=1)["problems"][0]["sensor"] == "https" and len(summary.build(limit=1)["problems"]) == 1 and summary.build(limit=0)["problems"] == []


def test_summary_filters_and_ok_state(tmp_path):
    mkdb(tmp_path)
    a, b = dev("nas", "media"), dev("web", "proxy")
    sens(a, "ping", "up"); sens(b, "https", "down")
    assert summary.build(group="MEDIA")["status"] == "ok" and summary.build(group="media")["text"] == "Everything is fine"
    assert summary.build(device="Web")["status"] == "down" and summary.build(device="web")["total"] == 1
    assert summary.build(group="nope")["matched"] is False and summary.build()["matched"] is True
    assert summary.build(group="media", device="web")["matched"] is False


def test_problem_during_maintenance_is_not_a_problem(tmp_path):
    mkdb(tmp_path)
    a = dev("nas")
    sens(a, "ping", "down"); sens(a, "disk", "up")
    db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts, enabled) VALUES ('m', ?, 'once', ?, ?, 1)", (a, time.time() - 60, time.time() + 600))
    r = summary.build()
    assert r["status"] == "ok" and r["maintenance"] == 1 and r["down"] == 0 and r["up"] == 1 and r["problems"] == []


# --------------------------------------------------------------------------------- comparing ----
def readings(sid, start, n, step, value, status="up"):
    for i in range(n):
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (sid, start + i * step, value(i), status if not callable(status) else status(i)))


def test_window_points_respect_both_ends(tmp_path):
    mkdb(tmp_path)
    sid = sens(dev("nas"), "cpu", "up")
    now = 1_800_000_000.0
    readings(sid, now - 7200, 120, 60, lambda i: float(i))               # two hours, one reading a minute, value = minute index
    pts = stats.window_points(sid, now - 3600, now - 1800, 300)
    ts = [p["t"] for p in pts]
    assert ts and min(ts) >= now - 3600 - 300 and max(ts) < now - 1800
    assert all(p["v"] is not None for p in pts)
    assert all(55 <= p["v"] <= 90 for p in pts)                              # the readings of minutes 60..89 only, not the whole series
    assert len(stats.window_points(sid, now - 7200, None, 300)) >= len(pts)


def test_summarize(tmp_path):
    pts = [{"t": 0, "v": 10.0, "vmax": 12.0, "r": 0}, {"t": 1, "v": 20.0, "vmax": 30.0, "r": 2}, {"t": 2, "v": None, "vmax": None, "r": 1}, {"t": 3, "v": 30.0, "vmax": 30.0, "r": 0}]
    s = stats.summarize(pts)
    assert s["avg"] == 20.0 and s["max"] == 30.0 and s["min"] == 10.0 and s["uptime"] == 75.0 and s["down_buckets"] == 1 and s["n"] == 4
    e = stats.summarize([])
    assert e["avg"] is None and e["uptime"] is None and e["n"] == 0
    assert stats.summarize([{"t": 0, "v": None, "vmax": None, "r": 0}])["avg"] is None


# ------------------------------------------------------------------------------------ drift ----
def cfg(**kw):
    base = {"format": "quaywatch-config", "version": 1, "settings": {"ui_name": "QW"}, "limits": {"cpu_warn": 70.0}, "devices": [], "notifications": [],
            "alert_rules": [], "maintenance": [], "schedules": [], "hosts": []}
    base.update(kw)
    return base


def dv(name, sensors=(), **kw):
    return {"name": name, "host": "h", "source": "manual", "ext_id": "", "url": "", "tags": "", "autorestart": False, "public": False, "parents": [], "sensors": list(sensors)} | kw


def sn(name, **kw):
    return {"name": name, "type": "ping", "config": {"host": "h"}, "interval": 60, "warn": None, "crit": None, "enabled": True, "ext_key": "", "runbook": "", "flap_limit": None} | kw


def test_identical_configurations_are_in_sync():
    a = cfg(devices=[dv("nas", [sn("ping")])], notifications=[{"name": "tg", "type": "telegram", "config": {"token": "********"}, "states": "down", "enabled": True}])
    b = cfg(devices=[dv("nas", [sn("ping")])], notifications=[{"name": "tg", "type": "telegram", "config": {"token": "real-secret"}, "states": "down", "enabled": True}])
    r = drift.compare(a, b)
    assert r["in_sync"] and r["total"] == 0 and r["summary"] == {"only_file": 0, "only_running": 0, "differs": 0}      # masked secrets are not compared


def test_added_removed_and_changed():
    file = cfg(devices=[dv("nas", [sn("ping"), sn("old"), sn("disk", warn=80.0)]), dv("gone")], schedules=[{"name": "nightly", "container": "x", "action": "restart", "days": "0", "time": "04:00", "enabled": True}])
    run = cfg(devices=[dv("nas", [sn("ping", interval=30), sn("disk", warn=80), sn("new")], url="http://nas"), dv("fresh")], settings={"ui_name": "Other", "ui_tagline": "t"},
              schedules=[{"name": "nightly", "container": "x", "action": "restart", "days": "0", "time": "05:00", "enabled": True}])
    r = drift.compare(file, run)
    got = {(i["area"], i["name"], i["kind"]): i["fields"] for i in r["items"]}
    assert ("devices", "gone", "only_file") in got and ("devices", "fresh", "only_running") in got
    assert ("sensors", "nas / old", "only_file") in got and ("sensors", "nas / new", "only_running") in got
    assert [f["field"] for f in got[("sensors", "nas / ping", "differs")]] == ["interval"] and got[("sensors", "nas / ping", "differs")][0] == {"field": "interval", "file": 60, "running": 30}
    assert ("sensors", "nas / disk", "differs") not in got                                       # 80.0 == 80
    assert got[("devices", "nas", "differs")] == [{"field": "url", "file": None, "running": "http://nas"}] or got[("devices", "nas", "differs")][0]["field"] == "url"
    assert got[("schedules", "nightly", "differs")][0] == {"field": "time", "file": "04:00", "running": "05:00"}
    assert ("settings", "ui_name", "differs") in got and ("settings", "ui_tagline", "only_running") in got
    assert r["summary"] == {"only_file": 2, "only_running": 3, "differs": 4} and not r["in_sync"]


def test_keys_missing_from_an_old_file_are_not_compared():
    old_sensor = {"name": "ping", "type": "ping", "config": {"host": "h"}, "interval": 60}            # no runbook / flap_limit / enabled ...
    r = drift.compare(cfg(devices=[dv("nas", [old_sensor])]), cfg(devices=[dv("nas", [sn("ping", runbook="call me", flap_limit=3)])]))
    assert r["in_sync"]


def test_empty_values_and_types_compare_equal():
    assert drift.same(None, "") and drift.same([], None) and drift.same({}, None) and drift.same(1, 1.0) and drift.same(True, 1) and drift.same(None, False)
    assert not drift.same("a", "b") and not drift.same(0, 5) and not drift.same({"a": 1}, {"a": 2}) and not drift.same([1], [1, 2])
    assert drift.same({"a": 1, "b": None}, {"a": 1})


def test_docker_devices_are_matched_by_container_not_name():
    f = cfg(devices=[dv("renamed", source="docker", ext_id="web", sensors=[], tags="x")])
    r = cfg(devices=[dv("web", source="docker", ext_id="web", sensors=[], tags="y")])
    out = drift.compare(f, r)
    assert [(i["kind"], i["fields"][0]["field"]) for i in out["items"]] == [("differs", "tags")]


def test_truncation_and_parents_by_name():
    many = cfg(devices=[dv(f"d{i}") for i in range(600)])
    r = drift.compare(many, cfg())
    assert r["total"] == 600 and len(r["items"]) == 500 and r["truncated"]
    a = cfg(devices=[dv("nas", parents=[{"name": "switch", "source": "manual", "ext_id": ""}])])
    b = cfg(devices=[dv("nas", parents=[{"name": "router", "source": "manual", "ext_id": ""}])])
    assert drift.compare(a, b)["items"][0]["fields"][0] == {"field": "parents", "file": ["switch"], "running": ["router"]}


def test_real_export_compared_with_itself_is_in_sync(tmp_path):
    pytest.importorskip("fastapi")
    import types
    sys.modules["app.main"] = types.SimpleNamespace(get_settings=lambda: {}, SETTING_DEFAULTS={})
    import app
    app.main = sys.modules["app.main"]
    from app import backup, cfgyaml
    mkdb(tmp_path)
    d = dev("nas"); sens(d, "ping", "up")
    db.x("INSERT INTO schedules(name, container, action, days, minute, created) VALUES ('n','c','restart','0',240,1)")
    exported = cfgyaml.load(cfgyaml.dump(backup.export_config()))
    assert drift.compare(exported, backup.export_config())["in_sync"]
    db.x("UPDATE sensors SET interval=5")
    assert not drift.compare(exported, backup.export_config())["in_sync"]


# ------------------------------------------------------------------------------------- keys ----
def test_key_scope_is_carried_into_the_principal(tmp_path):
    auth = pytest.importorskip("app.auth")
    from app.common import hash_token
    mkdb(tmp_path)
    for name, tok, scope in (("ha", "dmk_aaa", "status"), ("full", "dmk_bbb", "read")):
        db.x("INSERT INTO api_keys(name, key_hash, created, scope) VALUES (?,?,?,?)", (name, hash_token(tok), time.time(), scope))
    assert auth.apikey_user("dmk_aaa", "1.1.1.1")["scope"] == "status" and auth.apikey_user("dmk_bbb", "1.1.1.1")["scope"] == "read"
    assert auth.apikey_user("dmk_zzz", "1.1.1.1") is None
    db.x("INSERT INTO api_keys(name, key_hash, created) VALUES ('old',?,?)", (hash_token("dmk_ccc"), time.time()))            # a key made before scopes existed
    assert auth.apikey_user("dmk_ccc", "1.1.1.1")["scope"] == "read"
