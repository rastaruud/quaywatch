import time

from app import maint

MON_23 = time.mktime((2026, 11, 23, 23, 0, 0, 0, 0, -1))      # Monday 23:00 local time
TUE_01 = MON_23 + 2 * 3600
TUE_03 = MON_23 + 4 * 3600
MON_12 = MON_23 - 11 * 3600


def weekly(days, start, end, enabled=1):
    return {"enabled": enabled, "kind": "weekly", "days": days, "start_min": start, "end_min": end, "start_ts": None, "end_ts": None}


def test_one_time_window():
    w = {"enabled": 1, "kind": "once", "start_ts": 100, "end_ts": 200}
    assert maint.window_active(w, 150)
    assert not maint.window_active(w, 99) and not maint.window_active(w, 200)
    assert not maint.window_active({**w, "enabled": 0}, 150)


def test_weekly_window_inside_one_day():
    w = weekly("0", 600, 780)                    # Monday 10:00-13:00
    assert maint.window_active(w, MON_12)
    assert not maint.window_active(w, MON_23)
    assert not maint.window_active(weekly("1", 600, 780), MON_12)       # only Tuesdays


def test_weekly_window_across_midnight():
    w = weekly("0", 22 * 60, 2 * 60)             # Monday 22:00 - Tuesday 02:00
    assert maint.window_active(w, MON_23)
    assert maint.window_active(w, TUE_01)
    assert not maint.window_active(w, TUE_03)
    assert not maint.window_active(w, MON_12)


def test_incomplete_weekly_window_is_never_active():
    assert not maint.window_active(weekly("", 0, 60), MON_12)
    assert not maint.window_active({**weekly("0", 0, 60), "start_min": None}, MON_12)


def test_mute_covers_one_device_and_can_be_ended(db, device):
    other = db.x("INSERT INTO devices(name, host, source, created) VALUES ('other', '', 'manual', 1)")
    maint.mute(device, 3600, "muted")
    assert maint.active(device)["name"] == "muted"
    assert maint.active(other) is None
    assert device in maint.active_map()
    maint.unmute_auto(device)
    assert maint.active(device) is None


def test_global_window_covers_every_device(db, device):
    db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts) VALUES ('all', NULL, 'once', ?, ?)", (time.time() - 10, time.time() + 600))
    assert maint.active(device)["name"] == "all"


def test_old_one_time_windows_are_purged(db, device):
    now = time.time()
    db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts) VALUES ('old', ?, 'once', ?, ?)", (device, now - 3 * 86400, now - 2 * 86400))
    db.x("INSERT INTO maintenance(name, device_id, kind, start_ts, end_ts) VALUES ('new', ?, 'once', ?, ?)", (device, now - 10, now + 600))
    maint.purge_expired()
    assert [r["name"] for r in db.q("SELECT name FROM maintenance")] == ["new"]
