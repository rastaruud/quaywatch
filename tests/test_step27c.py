import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import db, imageskip  # noqa: E402


def test_split_and_patterns(tmp_path, monkeypatch):
    db.init(str(tmp_path / "t.db"))
    assert imageskip.split("a, B\nc;;  d ") == ["a", "b", "c", "d"] and imageskip.split(None) == []
    common = sys.modules["app.common"]
    common.kv_set("ui_image_skip", "code-server\nmy-*")
    monkeypatch.setenv("DOCKMON_IMAGE_CHECK_SKIP", "rechnix, tools?")
    assert imageskip.patterns() == ["rechnix", "tools?", "code-server", "my-*"]


def test_skip_rules():
    s = imageskip.skipped
    pats = ["code-server", "my-*", "tools?"]
    assert s("code-server", {}, False, pats) and s("Code-Server", {}, False, pats)           # names are case-insensitive
    assert s("my-app", {}, False, pats) and s("tools1", {}, False, pats)
    assert not s("code-server2", {}, False, pats) and not s("sonarr", {}, False, pats) and not s("toolsxx", {}, False, pats)
    assert s("sonarr", {}, True, pats)                                                         # built on this host
    assert not s("sonarr", {}, False, pats)
    assert s("sonarr", {"quaywatch.image-check": "false"}, False, pats) and s("sonarr", {"quaywatch.image-check": "NO"}, False, pats)
    assert not s("code-server", {"quaywatch.image-check": "true"}, True, pats)                 # the label can force a check
    assert not s("sonarr", {"quaywatch.image-check": "banana"}, False, pats)                   # unknown value: ignored
    assert not s("sonarr", None, False, [])


class FakeC:
    def __init__(self, iid, digests, boom=False):
        self.attrs = {"Image": iid}
        self._d, self._b = digests, boom
        self.name = "x"

    @property
    def image(self):
        if self._b:
            raise RuntimeError("gone")
        return types.SimpleNamespace(attrs={"RepoDigests": self._d})


def test_local_image_detection():
    sensors = pytest.importorskip("app.sensors")
    sensors._local_cache.clear()
    assert sensors._built_here(FakeC("sha256:a", [])) is True                                 # docker build: no digest
    assert sensors._built_here(FakeC("sha256:b", ["nginx@sha256:1"])) is False                # pulled
    assert sensors._built_here(FakeC("sha256:c", None)) is True
    assert sensors._built_here(FakeC("sha256:d", [], boom=True)) is False                     # cannot tell: keep the check
    assert sensors._local_cache["sha256:a"] is True


def test_discovery_removes_the_automatic_sensor_only(tmp_path):
    """The branch of discover_host that decides, run on its own."""
    import ast
    db.init(str(tmp_path / "t.db"))
    src = open(os.path.join(os.path.dirname(__file__), "..", "app", "main.py")).read()
    assert "imageskip.skipped(c[\"name\"], c[\"labels\"], c.get(\"local\"))" in src
    assert "DELETE FROM sensors WHERE device_id=? AND ext_key='docker_image' AND auto=1" in src
    did = db.x("INSERT INTO devices(name, host, source, ext_id, created) VALUES ('code-server','','docker','code-server',1)")
    db.x("INSERT INTO sensors(device_id,name,type,config,interval,auto,ext_key) VALUES (?,?,?,?,?,1,'docker_image')", (did, "Image update", "docker_image", "{}", 60))
    db.x("INSERT INTO sensors(device_id,name,type,config,interval,auto,ext_key) VALUES (?,?,?,?,?,0,NULL)", (did, "my image check", "docker_image", "{}", 60))
    db.x("DELETE FROM sensors WHERE device_id=? AND ext_key='docker_image' AND auto=1", (did,))
    assert [r["name"] for r in db.q("SELECT name FROM sensors")] == ["my image check"]          # hand-made sensors stay
