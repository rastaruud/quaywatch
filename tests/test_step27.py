import asyncio
import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import actionlinks, db, probe, schedules  # noqa: E402


def mk(tmp_path, status="down", source="docker", ext="web"):
    db.init(str(tmp_path / "t.db"))
    d = db.x("INSERT INTO devices(name, host, source, ext_id, created) VALUES ('web','h',?,?,1)", (source, ext))
    s = db.x("INSERT INTO sensors(device_id,name,type,config,interval,status,message) VALUES (?,?,?,?,?,?,?)", (d, "Status", "docker_status", "{}", 60, status, "exited"))
    return d, s


# ------------------------------------------------------------------------ alert action links ----
def test_links_are_random_hashed_and_scoped(tmp_path):
    d, s = mk(tmp_path)
    links = actionlinks.links_for(s, "https://qw.example/", readonly=False)
    assert set(links) == {"ack", "restart"} and all(u.startswith("https://qw.example/a/") for u in links.values())
    tokens = [u.rsplit("/", 1)[1] for u in links.values()]
    assert len(set(tokens)) == 2 and all(len(t) >= 30 for t in tokens)
    stored = " ".join(r["token_hash"] for r in db.q("SELECT token_hash FROM action_links"))
    assert all(t not in stored for t in tokens)                       # only hashes are in the database
    assert actionlinks.lookup(tokens[0])["action"] == "ack" and actionlinks.lookup(tokens[1])["action"] == "restart"
    assert actionlinks.lookup("nonsense") is None and actionlinks.lookup("") is None


def test_no_links_when_pointless(tmp_path):
    d, s = mk(tmp_path, status="up")
    assert actionlinks.links_for(s, "https://x", False) == {}          # no problem
    db.x("UPDATE sensors SET status='down' WHERE id=?", (s,))
    assert actionlinks.links_for(s, "", False) == {}                     # no public address
    assert actionlinks.links_for(0, "https://x", False) == {}
    assert set(actionlinks.links_for(s, "https://x", readonly=True)) == {"ack"}         # READONLY: acknowledging only
    db.x("UPDATE devices SET source='manual', ext_id='' WHERE id=?", (d,))
    assert set(actionlinks.links_for(s, "https://x", False)) == {"ack"}                  # not a container
    db.x("UPDATE devices SET source='docker', ext_id='__host__1' WHERE id=?", (d,))
    assert set(actionlinks.links_for(s, "https://x", False)) == {"ack"}                  # a Docker host is not restartable here


def test_a_link_works_exactly_once_even_with_two_clicks(tmp_path):
    d, s = mk(tmp_path)
    tok = actionlinks.links_for(s, "https://x", False)["ack"].rsplit("/", 1)[1]
    row = actionlinks.lookup(tok)
    assert actionlinks.state(row)[0] == "ok"
    assert actionlinks.claim(row) is True
    assert actionlinks.claim(actionlinks.lookup(tok)) is False
    assert actionlinks.state(actionlinks.lookup(tok))[0] == "used"


def test_expiry_and_recovery_kill_links(tmp_path):
    d, s = mk(tmp_path)
    now = time.time()
    tok = actionlinks.links_for(s, "https://x", False, now=now - actionlinks.TTL - 5)["ack"].rsplit("/", 1)[1]
    assert actionlinks.state(actionlinks.lookup(tok))[0] == "expired" and actionlinks.claim(actionlinks.lookup(tok)) is False
    fresh = actionlinks.links_for(s, "https://x", False)["restart"].rsplit("/", 1)[1]
    actionlinks.expire_sensor(s)                                          # the problem went away
    assert actionlinks.state(actionlinks.lookup(fresh))[0] == "used"
    t3 = actionlinks.make(s, "ack")
    db.x("UPDATE sensors SET status='up' WHERE id=?", (s,))
    assert actionlinks.state(actionlinks.lookup(t3))[0] == "resolved"      # also when nobody called expire_sensor
    db.x("DELETE FROM sensors WHERE id=?", (s,))
    assert actionlinks.state(actionlinks.lookup(t3))[0] == "gone"
    actionlinks.prune(now + 10 * 86400)
    assert db.one("SELECT COUNT(*) c FROM action_links")["c"] == 0


def test_notification_text_carries_the_links():
    pytest.importorskip("httpx")
    from app import notify
    t = notify.format_text({"kind": "state", "device_name": "web", "sensor_name": "Status", "old": "up", "new": "down", "message": "exited",
                            "links": {"ack": "https://x/a/1", "restart": "https://x/a/2"}})
    assert "Acknowledge: https://x/a/1" in t and "Restart: https://x/a/2" in t
    assert "https://" not in notify.format_text({"kind": "state", "device_name": "web", "sensor_name": "Status", "old": "up", "new": "down", "message": "x"})


def test_only_opted_in_channels_get_links(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from app import notify
    d, s = mk(tmp_path)
    db.x("INSERT INTO settings(key, value) VALUES ('base_url','https://qw.example')")
    ev = {"sensor_id": s, "new": "down", "device_name": "web", "sensor_name": "Status", "old": "up", "message": "x"}
    assert "links" not in notify.with_links({"config": {}}, ev)
    assert set(notify.with_links({"config": {"action_links": True}}, ev)["links"]) == {"ack", "restart"}
    assert "links" not in notify.with_links({"config": {"action_links": True}}, {**ev, "new": "up"})
    assert "links" not in notify.with_links({"config": {"action_links": True}}, {**ev, "kind": "info"})


# ----------------------------------------------------------------------------- schedules ----
def test_time_and_days_parsing():
    assert schedules.parse_time("04:30") == 270 and schedules.parse_time("00:00") == 0 and schedules.parse_time("23:59") == 1439
    for bad in ("24:00", "4:5", "04:60", "x", "", None, "04"):
        assert schedules.parse_time(bad) is None
    assert schedules.fmt_time(270) == "04:30"
    assert schedules.clean_days("mon,Wed, 4") == "0,2,4" and schedules.clean_days(["sun", "sat"]) == "5,6" and schedules.clean_days("0,0,1") == "0,1"
    for bad in ("", "funday", "7", "-1"):
        with pytest.raises(ValueError):
            schedules.clean_days(bad)


def at(h, m, wday=2):
    """A local timestamp on a Wednesday (2026-12-09) or the given weekday of that week."""
    return time.mktime((2026, 12, 7 + wday, h, m, 0, 0, 0, -1))


def test_due_runs_once_in_its_window():
    row = {"enabled": 1, "days": "2", "minute": 4 * 60, "last_day": ""}
    assert schedules.due(row, at(4, 0)) and schedules.due(row, at(4, 9))
    assert not schedules.due(row, at(3, 59)) and not schedules.due(row, at(4, 10))             # not early, not hours late
    assert not schedules.due(row, at(4, 0, wday=3))                                             # wrong weekday
    assert not schedules.due({**row, "last_day": schedules.today(at(4, 0))}, at(4, 5))        # already ran today
    assert not schedules.due({**row, "enabled": 0}, at(4, 0))


def test_schedule_runs_and_is_marked_before_it_runs(tmp_path):
    db.init(str(tmp_path / "s.db"))
    sid = db.x("INSERT INTO schedules(name, container, action, days, minute, created) VALUES ('nightly','gluetun','restart','2',240,1)")
    calls, infos = [], []

    async def run(ref, action):
        assert schedules.today(at(4, 1)) == db.one("SELECT last_day FROM schedules WHERE id=?", (sid,))["last_day"]
        calls.append((ref, action))
        return "running"

    async def info(*a):
        infos.append(a)
    asyncio.run(schedules.run_due(run, info, at(4, 1)))
    asyncio.run(schedules.run_due(run, info, at(4, 2)))                  # second minute: nothing
    assert calls == [("gluetun", "restart")] and not infos
    assert db.one("SELECT last_result FROM schedules")["last_result"] == "ok: running"
    last = db.one("SELECT user, action FROM audit ORDER BY id DESC LIMIT 1")
    assert last["user"] == "schedule" and last["action"] == "scheduled action"


def test_failed_schedule_is_reported_not_repeated(tmp_path):
    db.init(str(tmp_path / "s.db"))
    db.x("INSERT INTO schedules(name, container, action, days, minute, created) VALUES ('nightly','gluetun','restart','2',240,1)")
    infos = []

    async def run(ref, action):
        raise RuntimeError("daemon unreachable")

    async def info(*a):
        infos.append(a)
    for m in (1, 2, 3):
        asyncio.run(schedules.run_due(run, info, at(4, m)))
    assert len(infos) == 1 and "daemon unreachable" in infos[0][2] and db.one("SELECT last_result FROM schedules")["last_result"].startswith("failed:")


# ------------------------------------------------------------------------------ second place ----
def test_probe_auth_and_whitelist(tmp_path):
    db.init(str(tmp_path / "p.db"))
    assert not probe.authorised("Bearer x") and not probe.enabled()
    probe.enable(True)
    key = db.one("SELECT value FROM settings WHERE key='probe_secret'")["value"]
    assert probe.authorised("Bearer " + key) and probe.authorised("bearer " + key)
    assert not probe.authorised("Bearer " + key + "x") and not probe.authorised("") and not probe.authorised(None) and not probe.authorised("Bearer ")
    probe.enable(False)
    assert not probe.authorised("Bearer " + key)                                # off means off
    probe.enable(True)
    new = probe.regenerate()
    assert new != key and not probe.authorised("Bearer " + key) and probe.authorised("Bearer " + new)
    assert probe.clean_config("http", {"url": "http://a", "evil": 1, "timeout": 999}) == {"url": "http://a", "timeout": 10.0}
    assert probe.clean_config("port", {"host": "h", "port": 22, "command": "x"}) == {"host": "h", "port": 22}
    assert asyncio.run(probe.run_remote("exec", {}))["status"] == "unknown"
    probe._hits.clear()
    assert all(probe.rate_ok(100.0) for _ in range(60)) and not probe.rate_ok(100.0) and probe.rate_ok(200.0)


def test_verdict_logic():
    v = probe.verdict
    assert v([("A", "up", "ok")], "timed out")[0] == "warning" and "probably on this side" in v([("A", "up", "ok")], "timed out")[1]
    assert v([("A", "down", "no")], "timed out") == ("down", "timed out (confirmed down from A)")
    assert v([("A", None, "refused"), ("B", "down", "no")], "m")[0] == "down" and "confirmed down from B" in v([("A", None, "r"), ("B", "down", "n")], "m")[1]
    assert v([("A", None, "boom")], "m") == ("down", "m (could not ask the second place: boom)")       # cannot confirm: still tell the user
    assert v([], "m") == ("down", "m")
    assert v([("A", "down", ""), ("B", "up", "")], "m")[0] == "warning"                                  # one place that sees it is enough


def test_wanted_only_for_opted_in_basic_types():
    assert probe.wanted({"type": "http", "config": {"confirm_second": True}})
    assert not probe.wanted({"type": "http", "config": {}}) and not probe.wanted({"type": "docker_status", "config": {"confirm_second": True}})
    assert probe.target_config({"type": "ping", "config": {}}, {"host": "10.0.0.5"})["host"] == "10.0.0.5"


def test_confirm_asks_every_second_place(tmp_path, monkeypatch):
    db.init(str(tmp_path / "p.db"))
    asked = []

    async def fake(p, typ, cfg):
        asked.append((p["name"], typ, cfg))
        return p["name"], ("up" if p["name"] == "vps" else "down"), "x"
    monkeypatch.setattr(probe, "ask", fake)
    s = {"type": "port", "config": {"port": 443, "confirm_second": True}}
    assert asyncio.run(probe.confirm(s, {"host": "nas"}, "refused")) == ("down", "refused")           # none configured
    db.x("INSERT INTO probes(name,url,secret) VALUES ('vps','https://v','k'),('friend','https://f','k')")
    st, msg = asyncio.run(probe.confirm(s, {"host": "nas"}, "refused"))
    assert st == "warning" and "vps" in msg and {a[0] for a in asked} == {"vps", "friend"} and asked[0][2]["host"] == "nas"


# ------------------------------------------------------------------------------ backup ----
def test_schedules_in_the_export(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    sys.modules["app.main"] = types.SimpleNamespace(get_settings=lambda: {}, SETTING_DEFAULTS={})
    import app
    app.main = sys.modules["app.main"]
    from app import backup, cfgyaml
    db.init(str(tmp_path / "b.db"))
    db.x("INSERT INTO schedules(name, container, action, days, minute, created) VALUES ('nightly','gluetun','restart','0,2',270,1)")
    cfg = backup.export_config()
    assert cfg["schedules"] == [{"name": "nightly", "container": "gluetun", "action": "restart", "days": "0,2", "time": "04:30", "enabled": True}]
    assert "schedules" in cfgyaml.dump(cfg)
    db.x("DELETE FROM schedules")
    r = backup.import_config(cfgyaml.load(cfgyaml.dump(cfg)))
    assert r["schedules"] == 1 and db.one("SELECT minute, days FROM schedules") == {"minute": 270, "days": "0,2"}
    bad = backup.import_config({"format": backup.FORMAT, "version": 1, "schedules": [{"name": "x", "container": "c", "action": "format", "days": "1", "time": "04:00"}]})
    assert bad["schedules"] == 0 and bad["skipped"]


# ---------------------------------------------------------------- the pages behind the links ----
@pytest.fixture
def web(monkeypatch):
    try:
        import fastapi  # noqa: F401
    except ImportError:
        f, r = types.ModuleType("fastapi"), types.ModuleType("fastapi.responses")

        class HTTPException(Exception):
            def __init__(self, code, detail=""):
                self.status_code, self.detail = code, detail

        class HTMLResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.body, self.status_code, self.headers = content.encode(), status_code, headers or {}
        f.HTTPException, f.Request, r.HTMLResponse = HTTPException, object, HTMLResponse
        monkeypatch.setitem(sys.modules, "fastapi", f)
        monkeypatch.setitem(sys.modules, "fastapi.responses", r)


def text(r):
    """The body of a response as text: the real HTMLResponse keeps bytes, the stand-in used without FastAPI keeps str."""
    return r.body.decode() if isinstance(r.body, bytes) else r.body


class FakeApp:
    def __init__(self):
        self.routes = {}

    def get(self, path):
        return lambda fn: self.routes.setdefault(("GET", path), fn)

    def post(self, path):
        return lambda fn: self.routes.setdefault(("POST", path), fn)


def setup_pages(readonly=False):
    app, log = FakeApp(), []

    async def run_action(ref, action):
        log.append((ref, action))
        if ref == "broken":
            raise RuntimeError("no such container <b>")
        return "ok"

    async def ack(sid, note):
        log.append(("ack", sid, note))
    actionlinks.register(app, run_action, ack, readonly)
    req = types.SimpleNamespace(client=types.SimpleNamespace(host="1.2.3.4"), headers={})
    return app.routes[("GET", "/a/{token}")], app.routes[("POST", "/a/{token}")], log, req


def test_get_never_acts_and_post_acts_once(tmp_path, web):
    d, s = mk(tmp_path)
    links = actionlinks.links_for(s, "https://x", False)
    ack_t, restart_t = (links[k].rsplit("/", 1)[1] for k in ("ack", "restart"))
    show, act, log, req = setup_pages()
    for _ in range(3):                                                           # a link preview fetches the page again and again
        r = asyncio.run(show(restart_t))
        assert r.status_code == 200 and "<form method=post" in text(r) and "web" in text(r)
    assert log == [] and actionlinks.state(actionlinks.lookup(restart_t))[0] == "ok"
    for h in ("Cache-Control", "Referrer-Policy", "Content-Security-Policy", "X-Frame-Options"):
        assert h in r.headers
    r1 = asyncio.run(act(restart_t, req)); r2 = asyncio.run(act(restart_t, req))
    assert r1.status_code == 200 and r2.status_code == 410 and log == [("web", "restart")]
    assert asyncio.run(show(restart_t)).status_code == 410
    assert asyncio.run(act(ack_t, req)).status_code == 200 and log[-1] == ("ack", s, "via alert link")        # the other link still works, once
    assert asyncio.run(act(ack_t, req)).status_code == 410
    au = db.one("SELECT user, action, ip FROM audit ORDER BY id DESC LIMIT 1")
    assert (au["user"], au["action"], au["ip"]) == ("alert link", "restart via alert link", "1.2.3.4")


def test_garbage_tokens_and_dead_problems(tmp_path, web):
    d, s = mk(tmp_path)
    show, act, log, req = setup_pages()
    for bad in ("", "x", "A" * 40, "../../etc/passwd", "<script>"):
        assert asyncio.run(show(bad)).status_code == 404 and asyncio.run(act(bad, req)).status_code == 404
    tok = actionlinks.make(s, "restart")
    db.x("UPDATE sensors SET status='up' WHERE id=?", (s,))
    assert asyncio.run(act(tok, req)).status_code == 410 and log == []


def test_restart_refused_when_readonly_or_not_a_container(tmp_path, web):
    d, s = mk(tmp_path)
    tok = actionlinks.make(s, "restart")
    show, act, log, req = setup_pages(readonly=True)
    assert asyncio.run(show(tok)).status_code == 403 and asyncio.run(act(tok, req)).status_code == 403 and log == []
    assert actionlinks.state(actionlinks.lookup(tok))[0] == "ok"                       # refusing does not burn the link


def test_failure_burns_the_link_and_output_is_escaped(tmp_path, web):
    d, s = mk(tmp_path, ext="broken")
    tok = actionlinks.make(s, "restart")
    show, act, log, req = setup_pages()
    r = asyncio.run(act(tok, req))
    assert r.status_code == 502 and "<b>" not in text(r) and "&lt;b&gt;" in text(r)
    assert asyncio.run(act(tok, req)).status_code == 410 and log == [("broken", "restart")]
    db.x("UPDATE sensors SET message='<img src=x onerror=alert(1)>' WHERE id=?", (s,))
    t2 = actionlinks.make(s, "ack")
    assert "<img" not in text(asyncio.run(show(t2)))
