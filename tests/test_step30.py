import os
import time

import pytest

from app import autoexport, db, notes, sla


def mk(tmp_path, cfg='{"sla_target": 99.5}'):
    db.init(str(tmp_path / "t.db"))
    did = db.x("INSERT INTO devices(name, source, created) VALUES ('web','manual',1)")
    return db.x("INSERT INTO sensors(device_id, name, type, config, interval, enabled) VALUES (?,?,?,?,?,1)", (did, "Ping", "ping", cfg, 60))


def test_notes_add_latest(tmp_path):
    sid = mk(tmp_path)
    assert notes.latest(sid) is None and notes.last_line(sid) == ""
    notes.add(sid, "  VPN died, restarted gluetun  ", "me")
    time.sleep(0.01)
    notes.add(sid, "second", "me")
    assert notes.latest(sid)["text"] == "second" and notes.last_line(sid).endswith(": second")
    with pytest.raises(ValueError):
        notes.add(sid, "   ", "me")
    with pytest.raises(ValueError):
        notes.add(sid, "x" * 601, "me")
    db.x("DELETE FROM sensors WHERE id=?", (sid,))
    assert db.one("SELECT COUNT(*) n FROM incident_notes")["n"] == 0


def test_sla_evaluate():
    now = time.mktime((2026, 12, 16, 12, 0, 0, 0, 0, -1))        # day 15.5 of 31
    e = sla.evaluate(99.5, 995, 1000, now)
    assert e["state"] == "ok" or e["state"] == "risk"
    assert e["minutes_allowed"] == pytest.approx(31 * 1440 * 0.005, abs=0.2)
    assert e["minutes_used"] == pytest.approx(15.5 * 1440 * 0.005, abs=1)
    assert sla.evaluate(99.5, 990, 1000, now)["state"] == "breached"
    assert sla.evaluate(99.0, 999, 1000, now)["state"] == "ok"
    assert sla.evaluate(99.0, 0, 0, now)["state"] == "nodata"
    late = time.mktime((2026, 12, 30, 12, 0, 0, 0, 0, -1))
    assert sla.evaluate(99.9, 99915, 100000, late)["state"] == "risk"


def test_sla_month_checks_and_build(tmp_path):
    sid = mk(tmp_path)
    now = time.mktime((2026, 12, 16, 12, 0, 0, 0, 0, -1))
    ym = "2026-12"
    db.x("INSERT INTO avail_monthly(sensor_id, ym, a, n) VALUES (?,?,?,?)", (sid, ym, 90, 100))
    for i, st in enumerate(["up", "up", "down", "warning"]):
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (sid, now - 100 - i, 1, st))
    db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (sid, now - 40 * 86400, 1, "down"))     # last month: ignored
    assert sla.month_checks(sid, now) == (93, 104)
    items = sla.build(now)
    assert len(items) == 1 and items[0]["sensor"] == "Ping" and items[0]["target"] == 99.5 and items[0]["state"] == "breached"
    assert sla.build(now, sid=sid + 99) == []
    db.x("UPDATE sensors SET config='{}' WHERE id=?", (sid,))
    assert sla.build(now) == []
    assert sla.target_of({"sla_target": "99,5"}) is None and sla.target_of({"sla_target": 100}) is None and sla.target_of({"sla_target": "99.9"}) == 99.9


def test_autoexport(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    mk(tmp_path)
    out = tmp_path / "exp"
    monkeypatch.setenv("DOCKMON_EXPORT_DIR", str(out))
    monkeypatch.setattr(autoexport, "_text", lambda: "a: 1\n")
    now = time.mktime((2026, 12, 16, 12, 0, 0, 0, 0, -1))
    assert autoexport.write_now(now=now) == (True, "written")
    assert (out / "quaywatch.yaml").read_text() == "a: 1\n" and (out / "quaywatch-2026-12-16.yaml").exists()
    assert autoexport.write_now(now=now) == (False, "unchanged")
    monkeypatch.setattr(autoexport, "_text", lambda: "a: 2\n")
    assert autoexport.write_now(now=now)[0] is True
    assert autoexport.write_now(force=True, now=now)[0] is True
    for d in range(1, 21):                                   # old dated copies are pruned to the last 14
        (out / f"quaywatch-2026-11-{d:02d}.yaml").write_text("x")
    autoexport.write_now(now=now + 86400)
    assert len([f for f in os.listdir(out) if f.startswith("quaywatch-")]) == 14
    assert not autoexport.enabled()
    autoexport.maybe_run(now)                                 # off: nothing happens
    assert autoexport.info()["folder"] == str(out) and autoexport.info()["exists"]
    monkeypatch.delenv("DOCKMON_EXPORT_DIR")
    assert autoexport.write_now()[1] == "EXPORT_DIR is not set"
