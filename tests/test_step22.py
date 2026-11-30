import sys
import time
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import releasenotes, snooze, totp  # noqa: E402


def test_new_recovery_codes_are_long_and_old_ones_still_count():
    codes = totp.new_recovery_codes(10)
    assert len(set(codes)) == 10
    for c in codes:
        parts = c.split("-")
        assert len(parts) == 4 and all(len(p) == 5 for p in parts)
        assert not set(c.replace("-", "")) & set("ilo01")
        assert len(totp.norm_recovery(c)) in totp.CODE_LENGTHS
    assert 8 in totp.CODE_LENGTHS                                   # the short codes of older versions stay valid
    assert totp.hash_recovery("K7M2Q-X9F4A-B8W3N-E5T6V") == totp.hash_recovery("k7m2qx9f4ab8w3ne5t6v")
    assert totp.hash_recovery("ab12-cd34") == totp.hash_recovery("AB12CD34")


def test_snooze_times():
    now = 1000.0
    assert snooze.until(4, now) == now + 4 * 3600
    assert snooze.active(now + 5, now) and not snooze.active(now - 5, now) and not snooze.active(None, now)
    for bad in (0, -1, 721):
        with pytest.raises(ValueError):
            snooze.until(bad, now)
    assert snooze.clean_note("  line one\n  line   two ") == "line one line two"
    assert len(snooze.clean_note("x" * 500)) == 200 and snooze.clean_note(None) == ""


def test_release_notes_links():
    g = releasenotes.guess
    assert g("lscr.io/linuxserver/radarr:latest")["url"] == "https://github.com/linuxserver/docker-radarr/releases"
    assert g("ghcr.io/rastaruud/quaywatch:1.9.0")["url"] == "https://github.com/rastaruud/quaywatch/releases"
    assert g("jellyfin/jellyfin")["url"] == "https://hub.docker.com/r/jellyfin/jellyfin"
    assert g("nginx:1.25")["url"] == "https://hub.docker.com/_/nginx"
    assert g("registry.local:5000/team/app:1")["url"] == ""
    lab = {"org.opencontainers.image.source": "https://github.com/acme/tool.git"}
    assert g("registry.local:5000/team/app", lab) == {"url": "https://github.com/acme/tool/releases", "source": "image label"}
    assert g("x/y", {"org.opencontainers.image.source": "javascript:alert(1)"})["url"].startswith("https://hub.docker.com/")


def test_ack_and_snooze_flow(tmp_path):
    pytest.importorskip("fastapi")
    import asyncio
    from app import alerts, common, db
    db.init(str(tmp_path / "t.db"))
    did = db.x("INSERT INTO devices(name, host, source, created) VALUES (?,?,?,?)", ("nas", "", "manual", time.time()))
    sid = db.x("INSERT INTO sensors(device_id, name, type, status) VALUES (?,?,?,?)", (did, "ping", "ping", "down"))
    common.ctx.set(("alice", "127.0.0.1"))
    asyncio.run(alerts.ack_sensor(sid, alerts.AckIn(note="  ISP   maintenance ", snooze_hours=4)))
    r = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    assert r["ack_by"] == "alice" and r["ack_note"] == "ISP maintenance" and snooze.active(r["snooze_until"])
    assert not alerts._still(sid, "down", None)                     # no escalation mail while snoozed / acknowledged
    asyncio.run(alerts.unack_sensor(sid))
    r = db.one("SELECT * FROM sensors WHERE id=?", (sid,))
    assert not r["ack_by"] and r["snooze_until"] is None and alerts._still(sid, "down", None)
    db.x("UPDATE sensors SET status='up' WHERE id=?", (sid,))
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        asyncio.run(alerts.ack_sensor(sid, None))                   # a healthy sensor can only be snoozed, not acknowledged
    asyncio.run(alerts.ack_sensor(sid, alerts.AckIn(snooze_hours=1)))
    assert snooze.active(db.one("SELECT snooze_until FROM sensors WHERE id=?", (sid,))["snooze_until"])
