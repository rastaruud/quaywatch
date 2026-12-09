"""Scheduled actions: start, stop, restart or update a container at a fixed time of day (server time zone)."""
import time

ACTIONS = ("restart", "start", "stop", "update")
GRACE_MIN = 10            # a run that could not start on time (Quaywatch was down) is skipped after this many minutes, not done hours late
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_time(v):
    """'04:30' -> minute of the day, else None."""
    try:
        h, m = str(v).strip().split(":")
        h, m = int(h), int(m)
    except (ValueError, TypeError):
        return None
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 and len(str(v).strip().split(":")[1]) == 2 else None


def fmt_time(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def clean_days(v):
    """'0,2,4' / ['mon','wed'] -> '0,2' (sorted, unique); raises ValueError for junk or an empty choice."""
    items = v if isinstance(v, (list, tuple)) else str(v or "").split(",")
    out = set()
    for it in items:
        it = str(it).strip().lower()
        if it in DAYS:
            out.add(DAYS[it])
        elif it.isdigit() and 0 <= int(it) <= 6:
            out.add(int(it))
        elif it:
            raise ValueError(f"unknown day '{it}'")
    if not out:
        raise ValueError("choose at least one day")
    return ",".join(str(d) for d in sorted(out))


def due(row, now=None):
    """Should this schedule run right now? Once per day, within GRACE_MIN minutes after its time."""
    if not row["enabled"]:
        return False
    lt = time.localtime(now or time.time())
    today = time.strftime("%Y-%m-%d", lt)
    if row["last_day"] == today or str(lt.tm_wday) not in row["days"].split(","):
        return False
    cur = lt.tm_hour * 60 + lt.tm_min
    return row["minute"] <= cur < row["minute"] + GRACE_MIN


def today(now=None):
    return time.strftime("%Y-%m-%d", time.localtime(now or time.time()))


def register(app, run_action, notify_fn):
    """run_action(container_ref, action) performs it like the buttons do; notify_fn(device, title, text) sends an info message."""
    from fastapi import HTTPException
    from pydantic import BaseModel, Field
    from . import db
    from .common import audit

    class In(BaseModel):
        name: str = Field(min_length=1, max_length=60)
        container: str = Field(min_length=1, max_length=200)
        action: str = "restart"
        days: str = Field(default="0,1,2,3,4,5,6", max_length=40)
        time: str = Field(default="04:00", max_length=5)
        enabled: bool = True

    def clean(b):
        if b.action not in ACTIONS:
            raise HTTPException(400, "action must be " + ", ".join(ACTIONS))
        minute = parse_time(b.time)
        if minute is None:
            raise HTTPException(400, "time must look like 04:30 (24 hours)")
        try:
            days = clean_days(b.days)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not db.one("SELECT 1 FROM devices WHERE source='docker' AND ext_id=?", (b.container,)):
            raise HTTPException(400, "unknown container")
        return b.name.strip(), b.container, b.action, days, minute

    def out(r):
        return {"id": r["id"], "name": r["name"], "container": r["container"], "action": r["action"], "days": r["days"], "time": fmt_time(r["minute"]),
                "enabled": bool(r["enabled"]), "last_day": r["last_day"], "last_result": r["last_result"]}

    async def listing():
        return {"tz": time.strftime("%Z"), "now": time.strftime("%H:%M"), "items": [out(r) for r in db.q("SELECT * FROM schedules ORDER BY minute, name COLLATE NOCASE")]}

    async def add(b: In):
        n, c, a, d, m = clean(b)
        sid = db.x("INSERT INTO schedules(name, container, action, days, minute, enabled, created) VALUES (?,?,?,?,?,?,?)", (n, c, a, d, m, int(b.enabled), time.time()))
        audit("schedule created", n, f"{a} {c} at {fmt_time(m)}")
        return {"id": sid}

    async def edit(sid: int, b: In):
        if not db.one("SELECT 1 FROM schedules WHERE id=?", (sid,)):
            raise HTTPException(404, "not found")
        n, c, a, d, m = clean(b)
        db.x("UPDATE schedules SET name=?, container=?, action=?, days=?, minute=?, enabled=? WHERE id=?", (n, c, a, d, m, int(b.enabled), sid))
        audit("schedule edited", n, f"{a} {c} at {fmt_time(m)}")
        return {"ok": True}

    async def delete(sid: int):
        r = db.one("SELECT name FROM schedules WHERE id=?", (sid,))
        if r:
            db.x("DELETE FROM schedules WHERE id=?", (sid,))
            audit("schedule deleted", r["name"])
        return {"ok": True}

    async def run_now(sid: int):
        r = db.one("SELECT * FROM schedules WHERE id=?", (sid,))
        if not r:
            raise HTTPException(404, "not found")
        res = await execute(r, run_action, notify_fn, manual=True)
        return {"ok": True, "result": res}

    app.get("/api/schedules")(listing)
    app.post("/api/schedules")(add)
    app.put("/api/schedules/{sid}")(edit)
    app.delete("/api/schedules/{sid}")(delete)
    app.post("/api/schedules/{sid}/run")(run_now)


async def execute(row, run_action, notify_fn, manual=False, now=None):
    from . import db
    from .common import audit
    db.x("UPDATE schedules SET last_day=? WHERE id=?", (today(now), row["id"]))      # first, so a slow or failing run is never started twice
    try:
        res = str(await run_action(row["container"], row["action"]))[:200] or "done"
        ok = True
    except Exception as e:
        res = str(getattr(e, "detail", None) or e)[:200]
        ok = False
    db.x("UPDATE schedules SET last_result=? WHERE id=?", (("ok: " if ok else "failed: ") + res, row["id"]))
    audit("scheduled action" if ok else "scheduled action failed", row["name"], f"{row['action']} {row['container']}: {res}", who="manual run" if manual else "schedule", ip="")
    if not ok:
        await notify_fn(row["container"], "Scheduled " + row["action"], f"'{row['name']}' failed: {res}")
    return res


async def run_due(run_action, notify_fn, now=None):
    from . import db
    for r in db.q("SELECT * FROM schedules WHERE enabled=1"):
        if due(r, now):
            await execute(r, run_action, notify_fn, now=now)
