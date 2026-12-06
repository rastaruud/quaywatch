import asyncio
import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.modules.setdefault("httpx", types.ModuleType("httpx"))
try:
    import docker  # noqa: F401
except ImportError:                                  # the sandbox has no docker package; the checks only need its error class
    _d = types.ModuleType("docker")
    _d.errors = types.SimpleNamespace(NotFound=type("NotFound", (Exception,), {}))
    sys.modules["docker"] = _d
from app import cevents, db  # noqa: E402

sensors = pytest.importorskip("app.sensors")


def ev(action, name="web", host=None, **attrs):
    return {"Type": "container", "Action": action, "time": int(time.time()), "Actor": {"Attributes": {"name": name, **attrs}}}


def test_docker_events_are_stored_and_filtered(tmp_path):
    db.init(str(tmp_path / "e.db"))
    assert cevents.from_docker(0, ev("oom", image="x:1")) is True
    assert cevents.from_docker(0, ev("die", exitCode="137")) is True
    assert cevents.from_docker(0, ev("health_status: unhealthy")) is True
    assert cevents.from_docker(2, ev("start", name="db", image="pg")) is True
    assert cevents.from_docker(0, ev("exec_start")) is False and cevents.from_docker(0, {"Type": "image"}) is False and cevents.from_docker(0, None) is False
    assert cevents.from_docker(0, {"Type": "container", "Action": "die", "Actor": {"Attributes": {}}}) is False        # no name
    rows = {(r["host_id"], r["container"], r["action"]): r["detail"] for r in db.q("SELECT * FROM container_events")}
    assert rows[(0, "web", "die")] == "exit code 137" and (0, "web", "unhealthy") in rows and rows[(2, "db", "start")] == "pg"
    assert cevents.split("db@2") == (2, "db") and cevents.split("web") == (0, "web") and cevents.split("a@b") == (0, "a@b")


def test_since_last_prune_and_record_once(tmp_path):
    db.init(str(tmp_path / "e.db"))
    now = time.time()
    cevents.record(0, "web", "start", ts=now - 7200)
    cevents.record(0, "web", "start", ts=now - 60)
    cevents.record(0, "web", "die", "exit code 1", ts=now - 30)
    assert len(cevents.since(0, "web", 600, ["start"], now)) == 1 and len(cevents.since(0, "web", 99999, ["start", "die"], now)) == 3
    assert cevents.since(1, "web", 99999, ["start"], now) == []                                    # another host
    assert cevents.record_once(0, "web", "oom", "k") is True and cevents.record_once(0, "web", "oom", "k") is False
    cevents.record(0, "web", "image", "sha256:aaa")
    assert cevents.last(0, "web", "image")["detail"] == "sha256:aaa" and all(r["action"] != "image" for r in cevents.timeline("web"))
    cevents.record(0, "old", "start", ts=now - 40 * 86400)
    cevents.prune(now)
    assert db.one("SELECT 1 FROM container_events WHERE container='old'") is None and db.one("SELECT 1 FROM container_events WHERE container='web' LIMIT 1")


def run(cfg, facts, monkeypatch):
    monkeypatch.setattr(sensors, "_inspect_facts", lambda ref: facts)
    return asyncio.run(sensors.check_docker_event({"id": 1}, cfg, {}))


def test_oom_sensor(tmp_path, monkeypatch):
    db.init(str(tmp_path / "e.db"))
    facts = {"oom": False, "finished": "", "image_id": "sha256:" + "a" * 64, "image_ref": "x:1"}
    assert run({"container": "web", "kind": "oom"}, facts, monkeypatch).status == "up"
    cevents.record(0, "web", "oom", "x:1", ts=time.time() - 300)
    r = run({"container": "web", "kind": "oom"}, facts, monkeypatch)
    assert r.status == "down" and r.value == 1.0 and "out of memory" in r.message
    assert run({"container": "web", "kind": "oom", "minutes": 2}, facts, monkeypatch).status == "up"         # outside the window
    # missed by the stream: only inspect knows; counted once, not again on the next check
    f2 = dict(facts, oom=True, finished="2026-12-01T10:00:00.123Z")
    assert run({"container": "db", "kind": "oom"}, f2, monkeypatch).status == "down"
    assert run({"container": "db", "kind": "oom", "minutes": 1440}, f2, monkeypatch).value == 1.0
    f3 = dict(facts, oom=True, finished="0001-01-01T00:00:00Z")
    assert run({"container": "never", "kind": "oom"}, f3, monkeypatch).status == "up"


def test_restart_loop_sensor(tmp_path, monkeypatch):
    db.init(str(tmp_path / "e.db"))
    facts = {"oom": False, "finished": "", "image_id": "sha256:" + "a" * 64, "image_ref": "x"}
    cfg = {"container": "web", "kind": "restarts", "limit": 3}
    assert run(cfg, facts, monkeypatch).status == "up"
    for i in range(3):
        cevents.record(0, "web", "start", ts=time.time() - 30 * i)
    r = run(cfg, facts, monkeypatch)
    assert r.status == "warning" and r.value == 3.0
    for i in range(3):
        cevents.record(0, "web", "start", ts=time.time() - 10 - i)
    assert run(cfg, facts, monkeypatch).status == "down"
    assert run(dict(cfg, limit=10), facts, monkeypatch).status == "up"


def test_image_changed_sensor(tmp_path, monkeypatch):
    db.init(str(tmp_path / "e.db"))
    a, b = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    cfg = {"container": "web", "kind": "image"}
    mk = lambda i: {"oom": False, "finished": "", "image_id": i, "image_ref": "nginx:latest"}
    assert run(cfg, mk(a), monkeypatch).status == "up"                  # first look = baseline, no alarm
    assert run(cfg, mk(a), monkeypatch).status == "up"
    r = run(cfg, mk(b), monkeypatch)
    assert r.status == "warning" and "aaaaaaaaaaaa → bbbbbbbbbbbb" in r.message
    assert run(cfg, mk(b), monkeypatch).status == "warning"             # stays visible for the whole window
    assert cevents.last(0, "web", "image")["detail"] == b
    assert [e["action"] for e in cevents.timeline("web")] == ["image_changed"]


def test_volume_sensor(monkeypatch):
    monkeypatch.setattr(sensors, "_volume_sizes", lambda host: {"data": 2_500_000_000, "small": 40_000_000, "nosize": -1} if not host else {"other": 5_000_000})
    chk = lambda cfg: asyncio.run(sensors.check_docker_volume({"id": 1}, cfg, {}))
    r = chk({"volume": "data"})
    assert r.status == "up" and r.value == 2.5 and "2.50 GB" in r.message
    assert "40 MB" in chk({"volume": "small"}).message
    assert chk({"volume": "nope"}).status == "unknown" and chk({"volume": "nosize"}).status == "unknown"
    assert chk({"volume": "other@3"}).value == 0.005
    assert chk({"volume": ""}).status == "down"
    monkeypatch.setattr(sensors, "_volume_sizes", lambda host: (_ for _ in ()).throw(RuntimeError("boom")))
    assert chk({"volume": "data"}).status == "unknown"


def test_volume_sizes_are_cached(monkeypatch):
    calls = []
    class Api:
        def _url(self, p): return p
        def _get(self, u, params=None): calls.append(params); return None
        def _result(self, r, js): return {"Volumes": [{"Name": "v", "UsageData": {"Size": 10}}, {"Name": "w", "UsageData": {"Size": -1}}, {"Name": "x"}]}
    client = types.SimpleNamespace(api=Api(), close=lambda: None)
    monkeypatch.setattr(sensors, "docker_action_client", lambda h, t=60: client)
    sensors._vol_cache.clear()
    assert sensors._volume_sizes(0) == {"v": 10, "w": -1, "x": -1}
    sensors._volume_sizes(0)
    assert len(calls) == 1 and calls[0] == {"type": "volume"}


def test_types_registered():
    assert "docker_event" in sensors.CHECKS and "docker_volume" in sensors.CHECKS
    assert sensors.SENSOR_TYPES["docker_volume"][1] == "GB" and sensors.SENSOR_TYPES["docker_event"][2] is True
