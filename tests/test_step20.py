import sys
import time
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import common, db, stackops, top  # noqa: E402


@pytest.fixture
def fresh(tmp_path):
    db.init(str(tmp_path / "t.db"))


def D(i, name, parent=None):
    return {"id": i, "name": name, "parent_id": parent}


def test_start_order_parents_first():
    devs = [D(3, "app", 2), D(2, "db", 1), D(1, "vpn"), D(4, "other")]
    assert [d["name"] for d in stackops.order(devs)] == ["other", "vpn", "db", "app"]
    assert [d["name"] for d in stackops.order(devs, True)] == ["app", "db", "vpn", "other"]


def test_parent_outside_stack_and_loops_do_not_hang():
    devs = [D(1, "a", 99), D(2, "b", 3), D(3, "c", 2)]
    assert len(stackops.order(devs)) == 3


def test_restart_stops_backwards_then_starts_forwards():
    devs = [D(1, "vpn"), D(2, "qb", 1)]
    steps = [(s, d["name"]) for s, d in stackops.plan("restart", devs)]
    assert steps == [("stop", "qb"), ("stop", "vpn"), ("start", "vpn"), ("start", "qb")]
    assert [s for s, _ in stackops.plan("update", devs)] == ["update", "update"]


def test_age_days():
    now = time.time()
    assert top.age_days("2026-11-19T00:00:00.123456789Z", now=time.mktime((2026, 11, 29, 0, 0, 0, 0, 0, 0)) - time.timezone) in (10, 9)
    assert top.age_days("garbage") is None


def test_top_rows_sorted_with_avg(fresh):
    now = time.time()
    for i, (n, v) in enumerate([("a", 5.0), ("b", 50.0), ("c", None)]):
        d = db.x("INSERT INTO devices(name, host, source, created) VALUES (?,?,?,?)", (n, "", "docker", now))
        sid = db.x("INSERT INTO sensors(device_id, name, type, value, unit) VALUES (?,?,?,?,?)", (d, "cpu", "docker_cpu", v, "%"))
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (sid, now - 3600, 10.0 + i, "up"))
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (sid, now - 60, 20.0 + i, "up"))
    rows = top.rows("cpu", now)
    assert [r["name"] for r in rows] == ["b", "a", "c"]
    assert rows[0]["avg"] == 16.0 and rows[0]["now"] == 50.0


def test_roles():
    pytest.importorskip("fastapi")
    from app import auth
    assert auth.required_role("POST", "/api/stacks/media/restart") == "operator"
    assert auth.required_role("POST", "/api/stacks/media/update") == "admin"
    assert auth.required_role("GET", "/api/top") == "viewer"
