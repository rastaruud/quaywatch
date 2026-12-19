import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import db, labelmaint, maint, noise  # noqa: E402


# ------------------------------------------------------- maintenance from a container label ----
def test_label_parse_accepts_days_groups_and_overnight():
    assert labelmaint.parse("sun 03:00-04:00") == [("6", 180, 240)]
    assert labelmaint.parse("Mon,Thu 22:30-23:15; daily 2:00-2:30") == [("0,3", 1350, 1395), ("0,1,2,3,4,5,6", 120, 150)]
    assert labelmaint.parse("weekdays 23:30-00:30") == [("0,1,2,3,4", 1410, 30)]
    assert labelmaint.parse("saturday,sunday 04:00-05:00") == [("5,6", 240, 300)]
    assert labelmaint.parse("weekend 01:00-02:00") == [("5,6", 60, 120)]
    assert labelmaint.parse("") == [] and labelmaint.parse(None) == [] and labelmaint.parse(" ; ") == []
    assert labelmaint.parse("sun 03:00-04:00; sun 03:00-04:00") == [("6", 180, 240)]          # a repeated window counts once


@pytest.mark.parametrize("bad", ["sun", "03:00-04:00", "funday 03:00-04:00", "sun 25:00-26:00", "sun 03:00-03:00", "sun 03:60-04:00", "sun 3-4", "sun 03:00-04:00-05:00",
                                 ";".join(["sun 01:00-02:00", "mon 01:00-02:00", "tue 01:00-02:00", "wed 01:00-02:00", "thu 01:00-02:00", "fri 01:00-02:00", "sat 01:00-02:00", "sun 05:00-06:00"])])
def test_label_parse_rejects_nonsense(bad):
    with pytest.raises(ValueError):
        labelmaint.parse(bad)


def test_label_sync_creates_replaces_and_removes(tmp_path):
    db.init(str(tmp_path / "m.db"))
    a = db.x("INSERT INTO devices(name, host, source, created) VALUES ('a','','docker',1)")
    b = db.x("INSERT INTO devices(name, host, source, created) VALUES ('b','','docker',1)")
    manual = db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts, auto) VALUES ('by hand', ?, 'once', 1, 2, 0)", (a,))
    stopped = maint.mute(a, 600, "Stopped via Quaywatch")                                       # auto=1 must stay untouched
    rows = lambda d: sorted((w["days"], w["start_min"], w["end_min"]) for w in db.q("SELECT * FROM maintenance WHERE device_id=? AND auto=2", (d,)))
    assert labelmaint.sync(a, "sun 03:00-04:00") is True and rows(a) == [("6", 180, 240)] and rows(b) == []
    assert labelmaint.sync(a, "sun 03:00-04:00") is False                                     # nothing to do on every discovery run
    assert labelmaint.sync(a, "sun 03:00-04:00; mon 01:00-02:00") is True and len(rows(a)) == 2
    assert labelmaint.sync(a, "sun 03:00-04:00; mon 01:00-02:00; bogus") is False and len(rows(a)) == 2   # unreadable label: keep what works
    assert labelmaint.sync(a, "") is True and rows(a) == []
    assert db.one("SELECT 1 FROM maintenance WHERE id=?", (manual,)) and db.one("SELECT 1 FROM maintenance WHERE id=?", (stopped,))


def test_label_window_really_mutes_at_the_right_time(tmp_path):
    db.init(str(tmp_path / "w.db"))
    d = db.x("INSERT INTO devices(name, host, source, created) VALUES ('a','','docker',1)")
    labelmaint.sync(d, "weekdays 23:30-00:30")
    mon_2345 = time.mktime((2026, 12, 7, 23, 45, 0, 0, 0, -1))       # Monday
    tue_0015 = time.mktime((2026, 12, 8, 0, 15, 0, 0, 0, -1))        # after midnight, still Monday's window
    sat_2345 = time.mktime((2026, 12, 12, 23, 45, 0, 0, 0, -1))
    mon_1200 = time.mktime((2026, 12, 7, 12, 0, 0, 0, 0, -1))
    assert maint.active(d, mon_2345) and maint.active(d, tue_0015) and not maint.active(d, sat_2345) and not maint.active(d, mon_1200)


# -------------------------------------------------------------------- flapping per sensor ----
def test_flap_limit_per_sensor():
    noise._changes.clear(); noise._flapping.clear()
    t = 1_000_000.0
    res = [noise.note_change(1, "x", t + i, limit=3) for i in range(4)]
    assert res == ["", "", "start", "quiet"]                                             # this sensor flaps after 3 changes (the general limit is 6)
    assert [noise.note_change(2, "y", t + i, limit=0) for i in range(10)] == [""] * 10      # 0 = never
    assert not noise.is_flapping(2)
    assert [noise.note_change(3, "z", t + i) for i in range(6)][-1] == "start"           # None = general setting (6 changes)


# ------------------------------------------------------------------------- runbook text ----
def test_runbook_in_notification_text_only_for_problems():
    from app import notify
    ev = {"device_name": "qbit", "sensor_name": "Container", "old": "up", "new": "down", "message": "exited", "runbook": "Check the VPN first.\nThen restart gluetun."}
    assert notify.format_text(ev).endswith("What to do: Check the VPN first.\nThen restart gluetun.")
    assert "What to do" not in notify.format_text({**ev, "old": "down", "new": "up"})
    assert "What to do" in notify.format_text({**ev, "new": "warning"})
    assert "What to do" not in notify.format_text({**ev, "runbook": ""})


def test_runbook_variable_in_alert_rule_templates(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("pydantic")
    from app import alerts
    db.init(str(tmp_path / "a.db"))
    ev = {"ts": 1.0, "sensor_id": 4, "device_name": "d", "sensor_name": "s", "old": "up", "new": "down", "message": "m"}
    v = alerts.values_for(ev, {"grp": ""}, {"runbook": "Restart it", "since": None})
    assert v["runbook"] == "Restart it" and v["runbook_line"] == "What to do: Restart it\n"
    body = alerts.render(alerts.DEFAULT_BODY, v)
    assert "What to do: Restart it" in body and "{runbook_line}" not in body
    v = alerts.values_for({**ev, "new": "up"}, {"grp": ""}, {"runbook": "Restart it", "since": None})
    assert v["runbook_line"] == "" and v["runbook"] == "Restart it"                         # no advice on a recovery mail
    assert alerts.values_for(ev, {"grp": ""}, None)["runbook_line"] == ""


def test_sensor_columns_exist_and_default(tmp_path):
    db.init(str(tmp_path / "c.db"))
    d = db.x("INSERT INTO devices(name, host, source, created) VALUES ('a','','manual',1)")
    s = db.x("INSERT INTO sensors(device_id, name, type, config, interval) VALUES (?, 's', 'ping', '{}', 60)", (d,))
    row = db.one("SELECT runbook, flap_limit FROM sensors WHERE id=?", (s,))
    assert row["runbook"] == "" and row["flap_limit"] is None


def test_version_with_letter_suffix_is_read(tmp_path, monkeypatch):
    """1.9.24b / 1.9.27d are valid versions; they showed up as 0.0.0 once."""
    from app import common
    from pathlib import Path
    for v, want in (("1.9.27d\n", "1.9.27d"), ("1.9.27", "1.9.27"), ("0.0", "0.0"), ("1.9.x", "0.0.0"), ("1.9.27dd", "0.0.0"), ("", "0.0.0")):
        (tmp_path / "VERSION").write_text(v)
        monkeypatch.setattr(Path, "resolve", lambda self, p=tmp_path: p / "app" / "common.py")
        assert common._read_version() == want, v
