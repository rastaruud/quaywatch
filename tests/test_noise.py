import asyncio
import sys
import types

import pytest

from app import common, db, noise


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    db.init(str(tmp_path / "t.db"))
    noise._changes.clear()
    noise._flapping.clear()
    noise._buf.update(problem=[], recovery=[])
    noise._timer.clear()
    yield


def test_flapping_starts_after_enough_changes_and_then_stays_quiet():
    t = 1000.0
    results = [noise.note_change(1, "HTTP", t + i * 60) for i in range(8)]
    assert results[:5] == [""] * 5
    assert results[5] == "start"
    assert results[6:] == ["quiet", "quiet"]
    assert noise.is_flapping(1)


def test_slow_changes_are_not_flapping():
    for i in range(10):
        assert noise.note_change(2, "x", 1000.0 + i * 3600) == ""


def test_flapping_ends_after_quiet_time():
    for i in range(6):
        noise.note_change(3, "x", 1000.0 + i)
    assert noise.stable_now(1000.0 + 60) == []
    done = noise.stable_now(1000.0 + noise.STABLE_MIN * 60 + 10)
    assert [sid for sid, _ in done] == [3] and not noise.is_flapping(3)


def test_detection_can_be_switched_off():
    common.kv_set("ui_flap_changes", "0")
    for i in range(20):
        assert noise.note_change(4, "x", 1000.0 + i) == ""


def stub(monkeypatch, dispatch, on_change):
    mods = {"notify": types.SimpleNamespace(dispatch=dispatch), "alerts": types.SimpleNamespace(on_change=on_change, rules_for=lambda d, s: [], _last_sent={}, _problem_mailed=set()),
            "mailer": types.SimpleNamespace(configured=lambda: False)}
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, "app." + k, v)


def _item(i, new="down"):
    return ({"sensor_id": i, "device_name": f"dev{i}", "sensor_name": "Status", "new": new, "old": "up", "message": ""}, {"id": i}, {"type": "x"})


def test_few_alerts_go_out_one_by_one_many_become_one_summary(monkeypatch):
    sent, summaries = [], []

    async def dispatch(ev):
        (summaries if ev["sensor_id"] == 0 else sent).append(ev)

    async def on_change(ev, d, s):
        pass

    stub(monkeypatch, dispatch, on_change)
    asyncio.run(noise.flush([_item(1), _item(2)], "problem"))
    assert len(sent) == 2 and not summaries
    sent.clear()
    asyncio.run(noise.flush([_item(i) for i in range(1, 6)], "problem"))
    assert not sent and len(summaries) == 1
    assert "5 sensors have a problem" in summaries[0]["sensor_name"] and summaries[0]["new"] == "down"


def test_grouping_can_be_switched_off(monkeypatch):
    sent = []

    async def dispatch(ev):
        sent.append(ev)

    async def on_change(ev, d, s):
        pass

    stub(monkeypatch, dispatch, on_change)
    common.kv_set("ui_group_min", "0")
    asyncio.run(noise.submit(*_item(1)))
    assert len(sent) == 1
