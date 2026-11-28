import pytest

from app import common, db


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    db.init(str(tmp_path / "t.db"))
    yield


def test_defaults_come_from_environment_values():
    assert common.name() == common.NAME
    assert common.retention_days() == common._days("-", "RETENTION_DAYS", 30)


def test_database_override_wins_and_empty_resets():
    common.kv_set("ui_name", "Homelab Watch")
    common.kv_set("ui_accent", "#2A9DB0")
    common.kv_set("ui_retention_days", "45")
    assert common.name() == "Homelab Watch"
    assert common.accent() == "#2A9DB0"
    assert common.retention_days() == 45
    common.kv_set("ui_name", "")
    common.kv_set("ui_retention_days", "")
    assert common.name() == common.NAME
    assert common.retention_days() == common._days("-", "RETENTION_DAYS", 30)


def test_garbage_in_the_database_is_ignored():
    common.kv_set("ui_accent", "red")
    common.kv_set("ui_retention_days", "abc")
    common.kv_set("ui_name", "<b>x</b>")
    assert common.accent() == common.ACCENT
    assert common.retention_days() > 0
    assert "<" not in common.name()
