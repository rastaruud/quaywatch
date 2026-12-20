"""Incident notes: a short "what happened / what fixed it" per sensor, shown on the sensor page and in the next alert."""
import time

from . import db
from .common import audit

MAX = 600


def add(sid, text, who):
    text = (text or "").strip()
    if not text:
        raise ValueError("write a few words")
    if len(text) > MAX:
        raise ValueError(f"at most {MAX} characters")
    return db.x("INSERT INTO incident_notes(sensor_id, ts, who, text) VALUES (?,?,?,?)", (sid, time.time(), who or "", text))


def latest(sid):
    r = db.one("SELECT ts, text FROM incident_notes WHERE sensor_id=? ORDER BY ts DESC, id DESC LIMIT 1", (sid,))
    return {"ts": r["ts"], "text": r["text"]} if r else None


def last_line(sid):
    n = latest(sid)
    return f"{time.strftime('%Y-%m-%d', time.localtime(n['ts']))}: {n['text']}" if n else ""


def register(app):
    from fastapi import HTTPException, Request
    from pydantic import BaseModel, Field

    class NoteIn(BaseModel):
        text: str = Field(min_length=1, max_length=MAX)

    def me(request):
        u = getattr(request.state, "user", None)
        return (u.get("name") or u.get("username") or "") if isinstance(u, dict) else ""

    @app.get("/api/sensors/{sid}/notes")
    async def list_notes(sid: int):
        return db.q("SELECT id, ts, who, text FROM incident_notes WHERE sensor_id=? ORDER BY ts DESC, id DESC LIMIT 100", (sid,))

    @app.post("/api/sensors/{sid}/notes")
    async def add_note(sid: int, b: NoteIn, request: Request):
        s = db.one("SELECT name FROM sensors WHERE id=?", (sid,))
        if not s:
            raise HTTPException(404, "no such sensor")
        try:
            nid = add(sid, b.text, me(request))
        except ValueError as e:
            raise HTTPException(400, str(e))
        audit("incident note added", s["name"], b.text[:80])
        return {"id": nid}

    @app.delete("/api/notes/{nid}")
    async def del_note(nid: int):
        r = db.one("SELECT sensor_id FROM incident_notes WHERE id=?", (nid,))
        if r:
            db.x("DELETE FROM incident_notes WHERE id=?", (nid,))
            audit("incident note deleted", str(r["sensor_id"]))
        return {"ok": True}
