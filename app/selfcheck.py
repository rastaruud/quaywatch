"""Self-check: is Quaywatch itself healthy?  Each check returns {id, label, status ok|warn|fail, detail}."""
import os
import shutil
import time

from . import common, db, mailer


def _c(id_, label, status, detail):
    return {"id": id_, "label": label, "status": status, "detail": detail}


def database(now):
    path = db.DB_PATH
    d = os.path.dirname(os.path.abspath(path))
    out = []
    try:
        size = os.path.getsize(path)
        wal = os.path.getsize(path + "-wal") if os.path.exists(path + "-wal") else 0
        db.one("SELECT 1")
        out.append(_c("db", "Database", "ok", f"{(size + wal) / 1e6:.1f} MB, answers"))
    except Exception as e:
        out.append(_c("db", "Database", "fail", str(e)[:150]))
    try:
        du = shutil.disk_usage(d)
        free_gb, pct = du.free / 1e9, du.free / du.total * 100
        st = "fail" if free_gb < 0.2 or pct < 2 else "warn" if free_gb < 1 or pct < 10 else "ok"
        out.append(_c("space", "Free space for the data folder", st, f"{free_gb:.1f} GB free ({pct:.0f} %)"))
    except Exception as e:
        out.append(_c("space", "Free space for the data folder", "warn", str(e)[:150]))
    try:
        test = os.path.join(d, ".qw-write-test")
        with open(test, "w") as f:
            f.write("x")
        os.remove(test)
        out.append(_c("write", "Data folder is writable", "ok", d))
    except Exception as e:
        out.append(_c("write", "Data folder is writable", "fail", str(e)[:150]))
    return out


def scheduler(now):
    rows = db.q("SELECT id, name, interval, last_check FROM sensors WHERE enabled=1")
    if not rows:
        return _c("sched", "Checks are running", "ok", "no sensors yet")
    late = [r for r in rows if r["last_check"] is not None and now - r["last_check"] > max(120, 4 * r["interval"])]
    never = [r for r in rows if r["last_check"] is None]
    if len(late) > max(3, len(rows) // 3):
        return _c("sched", "Checks are running", "fail", f"{len(late)} of {len(rows)} sensors have not been checked for a long time")
    if late:
        return _c("sched", "Checks are running", "warn", f"{len(late)} sensor(s) are overdue, for example {late[0]['name']}")
    return _c("sched", "Checks are running", "ok", f"{len(rows)} sensors, {len(never)} waiting for the first check")


def docker_engine():
    try:
        from . import hosts
        cl = hosts.make_client(0, timeout=4)
        v = cl.version()
        return _c("docker", "Docker engine", "ok", f"version {v.get('Version', '?')}")
    except Exception as e:
        return _c("docker", "Docker engine", "warn", f"not reachable ({str(e)[:100]}). Fine if you only use agents or ping/web checks.")


def hosts_remote():
    bad = db.q("SELECT name, last_error FROM hosts WHERE enabled=1 AND last_error IS NOT NULL AND last_error != ''")
    if not db.one("SELECT 1 FROM hosts WHERE enabled=1"):
        return None
    if bad:
        return _c("hosts", "Remote Docker hosts", "warn", "; ".join(f"{h['name']}: {h['last_error'][:60]}" for h in bad[:3]))
    return _c("hosts", "Remote Docker hosts", "ok", "all answer")


def notifications():
    chans = db.q("SELECT name FROM notifications WHERE enabled=1")
    if not chans and not mailer.configured():
        return _c("notify", "Notifications", "warn", "no channel and no e-mail is set up: nobody hears about a problem")
    bits = [f"{len(chans)} channel(s)"] + (["e-mail"] if mailer.configured() else [])
    return _c("notify", "Notifications", "ok", ", ".join(bits))


def base_url():
    u = common.kv_get("base_url") or common.kv_get("oidc_public_url")
    if u:
        return _c("url", "Public address (links in messages)", "ok", u)
    return _c("url", "Public address (links in messages)", "warn", "not set: links in notifications cannot be built (Settings > General)")


def timezone(now):
    tz = os.environ.get("TZ", "")
    offset = -time.timezone if not time.localtime(now).tm_isdst else -time.altzone
    sign = "+" if offset >= 0 else "-"
    txt = f"{time.strftime('%Z') or 'UTC'} (UTC{sign}{abs(offset) // 3600:02d}:{abs(offset) % 3600 // 60:02d}), now {time.strftime('%Y-%m-%d %H:%M', time.localtime(now))}"
    if not tz and offset == 0:
        return _c("tz", "Time zone", "warn", txt + ". Set TZ (e.g. Europe/Zurich) so quiet hours and reports use your local time.")
    return _c("tz", "Time zone", "ok", txt)


def access():
    from . import auth
    if not auth.auth_enabled():
        return _c("auth", "Sign-in", "fail", "no account exists: the dashboard is open to everybody")
    n = db.one("SELECT COUNT(*) AS n FROM api_keys WHERE expires IS NULL")
    return _c("auth", "Sign-in", "ok", "accounts exist" + (f"; {n['n']} API key(s) never expire" if n and n["n"] else ""))


def history(now):
    row = db.one("SELECT MAX(ts) AS t FROM readings")
    if not row or row["t"] is None:
        return _c("hist", "History is written", "warn", "no readings yet")
    age = now - row["t"]
    return _c("hist", "History is written", "ok" if age < 600 else "warn", f"newest reading {int(age)} s ago")


def run(now=None):
    now = now or time.time()
    items = database(now) + [scheduler(now), docker_engine(), hosts_remote(), notifications(), base_url(), timezone(now), access(), history(now)]
    items = [i for i in items if i]
    worst = "fail" if any(i["status"] == "fail" for i in items) else "warn" if any(i["status"] == "warn" for i in items) else "ok"
    return {"status": worst, "items": items, "time": now}


def register(app):
    @app.get("/api/selfcheck")
    def selfcheck():
        return run()
