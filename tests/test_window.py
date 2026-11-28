import datetime
import sys
import types

import pytest

for n in ("httpx",):
    sys.modules.setdefault(n, types.ModuleType(n))
pytest.importorskip("fastapi")
from app import common, db, dockerops as d  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    db.init(str(tmp_path / "t.db"))


def at(y, m, dd, h, mi):
    return datetime.datetime(y, m, dd, h, mi)       # 2026-11-28 is a Saturday (weekday 5)


def test_default_window_is_closed_without_days():
    assert not d.in_window(at(2026, 11, 28, 3, 30))


def test_window_inside_and_outside():
    common.kv_set("upd_window_days", "5,6")
    assert d.in_window(at(2026, 11, 28, 3, 0)) and d.in_window(at(2026, 11, 28, 4, 59))
    assert not d.in_window(at(2026, 11, 28, 5, 0)) and not d.in_window(at(2026, 11, 28, 2, 59))
    assert not d.in_window(at(2026, 11, 27, 4, 0))       # Friday is not a window day


def test_window_over_midnight_belongs_to_its_start_day():
    common.kv_set("upd_window_days", "5")                 # Saturday
    common.kv_set("upd_window_start", "22:00")
    common.kv_set("upd_window_end", "02:00")
    assert d.in_window(at(2026, 11, 28, 23, 0))           # Saturday night
    assert d.in_window(at(2026, 11, 29, 1, 0))            # Sunday 01:00 is still Saturday's window
    assert not d.in_window(at(2026, 11, 29, 23, 0))


def test_due_updates_window_mode_needs_a_waiting_image_and_runs_once_a_day():
    common.kv_set("upd_window_days", "5")
    did = db.x("INSERT INTO devices(name,host,source,created,ext_id,auto_update) VALUES ('web','','docker',1,'web','window')")
    now = at(2026, 11, 28, 3, 30)
    assert d.due_updates(now) == []                       # no update waiting
    sid = db.x("INSERT INTO sensors(device_id,name,type,config,interval,status) VALUES (?,?,?,?,?,?)", (did, "Image", "docker_image", "{}", 60, "warning"))
    assert [x["name"] for x in d.due_updates(now)] == ["web"]
    assert d.due_updates(at(2026, 11, 28, 6, 0)) == []     # outside the window
    common.kv_set(f"autoupd_{did}", "2026-11-28")
    assert d.due_updates(now) == []                        # already done today
    assert sid


def test_fixed_time_still_works():
    db.x("INSERT INTO devices(name,host,source,created,ext_id,auto_update) VALUES ('db','','docker',1,'db','03:30')")
    assert d.due_updates(at(2026, 11, 28, 3, 29)) == []
    assert [x["name"] for x in d.due_updates(at(2026, 11, 28, 3, 31))] == ["db"]
