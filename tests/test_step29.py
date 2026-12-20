import asyncio
import os
import time

import pytest

from app import db, quiet, selfcheck


def at(h, m=0, wd=0):
    """A local timestamp on weekday wd (0 = Monday) at h:m."""
    base = time.mktime((2026, 12, 14 + wd, h, m, 0, 0, 0, -1))        # 2026-12-14 is a Monday
    return base


def cfg(**k):
    return {**quiet.DEFAULT, "enabled": True, **k}


def test_quiet_overnight_window():
    c = cfg(start="22:00", end="07:00")
    assert quiet.active(at(23), c) and quiet.active(at(3), c) and quiet.active(at(6, 59), c)
    assert not quiet.active(at(7), c) and not quiet.active(at(12), c) and not quiet.active(at(21, 59), c)


def test_quiet_same_day_window_and_disabled():
    assert quiet.active(at(13), cfg(start="12:00", end="14:00"))
    assert not quiet.active(at(14), cfg(start="12:00", end="14:00"))
    assert not quiet.active(at(23), {**quiet.DEFAULT, "enabled": False})


def test_quiet_days_belong_to_the_start_day():
    c = cfg(start="22:00", end="07:00", days=[4])            # Friday night only
    assert quiet.active(at(23, wd=4), c)
    assert quiet.active(at(3, wd=5), c)                        # Saturday morning is still Friday's window
    assert not quiet.active(at(3, wd=4), c)                    # Friday morning is Thursday's
    assert not quiet.active(at(23, wd=5), c)


def test_quiet_allows_only_outages(monkeypatch):
    monkeypatch.setattr(quiet, "active", lambda now=None, cfg=None: True)
    assert quiet.allows({"new": "down", "old": "up"})
    assert quiet.allows({"new": "up", "old": "down"})
    assert not quiet.allows({"new": "warning", "old": "up"})
    assert not quiet.allows({"new": "up", "old": "warning"})
    monkeypatch.setattr(quiet, "active", lambda now=None, cfg=None: False)
    assert quiet.allows({"new": "warning", "old": "up"})


def test_quiet_save_validates(tmp_path):
    db.init(str(tmp_path / "t.db"))
    c = quiet.save(True, "21:30", "06:15", [0, 1, 1, 9 - 9])
    assert c["days"] == [0, 1] and c["enabled"] and quiet.get()["start"] == "21:30"
    with pytest.raises(ValueError):
        quiet.save(True, "25:00", "06:00", [])
    with pytest.raises(ValueError):
        quiet.save(True, "08:00", "08:00", [])


def test_newest_file(tmp_path):
    sensors = pytest.importorskip("httpx") and __import__("app.sensors", fromlist=["x"])
    (tmp_path / "sub").mkdir()
    a, b = tmp_path / "old.tar.gz", tmp_path / "sub" / "new.tar.gz"
    a.write_text("a"), b.write_text("bb"), (tmp_path / "note.txt").write_text("n")
    os.utime(a, (1000, 1000)), os.utime(b, (2000, 2000)), os.utime(tmp_path / "note.txt", (3000, 3000))
    m, name, size, n = sensors.newest_file(str(tmp_path), "*.tar.gz")
    assert (m, name, size, n) == (2000, "new.tar.gz", 2, 2)
    assert sensors.newest_file(str(tmp_path), "*.zip") is None
    assert sensors.newest_file(str(a))[1] == "old.tar.gz"


def run(path, pattern="*"):
    from app import sensors
    return asyncio.run(sensors.check_file_age({"id": 1}, {"path": path, "pattern": pattern}, {}))


def test_file_age_check(tmp_path):
    pytest.importorskip("httpx")
    from app import sensors
    f = tmp_path / "b.tar.gz"
    f.write_text("x")
    os.utime(f, (time.time() - 7200, time.time() - 7200))
    r = run(str(tmp_path), "*.tar.gz")
    assert r.status == "up" and 1.9 < r.value < 2.1 and "b.tar.gz" in r.message
    assert run(str(tmp_path / "nope")).status == "down"
    assert run(str(tmp_path), "*.zip").status == "down"
    assert "file_age" in sensors.SENSOR_TYPES


def test_selfcheck_runs(tmp_path):
    db.init(str(tmp_path / "s.db"))
    res = selfcheck.run()
    ids = {i["id"] for i in res["items"]}
    assert {"db", "space", "write", "sched", "docker", "notify", "url", "tz", "auth", "hist"} <= ids
    assert res["status"] in ("ok", "warn", "fail")
    assert next(i for i in res["items"] if i["id"] == "db")["status"] == "ok"
    # an overdue sensor is noticed
    did = db.x("INSERT INTO devices(name, source, created) VALUES ('d','manual',1)")
    for n in range(6):
        db.x("INSERT INTO sensors(device_id, name, type, config, interval, enabled, last_check) VALUES (?,?,?,?,?,1,?)", (did, f"s{n}", "ping", "{}", 60, time.time() - 5000))
    assert next(i for i in selfcheck.run()["items"] if i["id"] == "sched")["status"] == "fail"
