import json
import sqlite3


def test_schema_is_created_and_reopening_is_safe(tmp_path):
    from app import db
    p = str(tmp_path / "x.db")
    db.init(p)
    db.x("INSERT INTO devices(name, host, source, created) VALUES ('a', '', 'manual', 1)")
    db.init(p)                                                   # a second start must keep the data and not fail
    assert db.one("SELECT COUNT(*) c FROM devices")["c"] == 1


def test_deleting_a_device_deletes_its_sensors(db, device):
    db.x("INSERT INTO sensors(device_id, name, type) VALUES (?, 'ping', 'ping')", (device,))
    assert db.one("SELECT COUNT(*) c FROM sensors")["c"] == 1
    db.x("DELETE FROM devices WHERE id=?", (device,))
    assert db.one("SELECT COUNT(*) c FROM sensors")["c"] == 0


def test_parse_cfg(db, device):
    sid = db.x("INSERT INTO sensors(device_id, name, type, config) VALUES (?, 'web', 'http', ?)", (device, json.dumps({"url": "http://x"})))
    row = db.parse_cfg(dict(db.one("SELECT * FROM sensors WHERE id=?", (sid,))))
    assert row["config"] == {"url": "http://x"}


def test_backup_is_a_complete_readable_copy(db, device, tmp_path):
    target = str(tmp_path / "backup.db")
    db.backup_to(target)
    c = sqlite3.connect(target)
    assert c.execute("SELECT name FROM devices").fetchall() == [("nas",)]
    c.close()
