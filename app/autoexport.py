"""Automatic YAML export: writes quaywatch.yaml into a mounted folder (EXPORT_DIR) whenever the configuration changed,
plus one dated copy per day (the last 14 are kept). Put the folder in Git and you have a history of every change."""
import hashlib
import os
import time

from . import cfgyaml
from .common import audit, kv_get, kv_set

FILE = "quaywatch.yaml"
KEEP = 14
EVERY = 600


def folder():
    return os.environ.get("DOCKMON_EXPORT_DIR", "").strip()


def enabled():
    return kv_get("auto_export", "0") == "1"


def _text():
    from . import backup
    return cfgyaml.dump(backup.export_config())


def write_now(force=False, now=None):
    """Write the file when the configuration changed (or force). Returns (written, message)."""
    d = folder()
    if not d:
        return False, "EXPORT_DIR is not set"
    now = now or time.time()
    try:
        os.makedirs(d, exist_ok=True)
        text = _text()
        digest = hashlib.sha256(text.encode()).hexdigest()
        path = os.path.join(d, FILE)
        changed = force or digest != kv_get("auto_export_hash") or not os.path.exists(path)
        if changed:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
            kv_set("auto_export_hash", digest)
            kv_set("auto_export_ts", str(now))
        day = os.path.join(d, f"quaywatch-{time.strftime('%Y-%m-%d', time.localtime(now))}.yaml")
        if not os.path.exists(day):
            with open(day, "w", encoding="utf-8") as f:
                f.write(text)
            old = sorted(x for x in os.listdir(d) if x.startswith("quaywatch-") and x.endswith(".yaml"))
            for x in old[:-KEEP]:
                os.remove(os.path.join(d, x))
        kv_set("auto_export_error", "")
        return changed, "written" if changed else "unchanged"
    except Exception as e:
        kv_set("auto_export_error", str(e)[:200])
        return False, str(e)[:200]


def maybe_run(now=None):
    now = now or time.time()
    if not enabled() or not folder() or now - float(kv_get("auto_export_try", "0") or 0) < EVERY:
        return
    kv_set("auto_export_try", str(now))
    write_now(now=now)


def info():
    d = folder()
    path = os.path.join(d, FILE) if d else ""
    exists = bool(path) and os.path.exists(path)
    return {"folder": d, "enabled": enabled(), "file": path, "exists": exists, "size": os.path.getsize(path) if exists else 0,
            "last": float(kv_get("auto_export_ts", "0") or 0) or None, "error": kv_get("auto_export_error"), "keep": KEEP}


def register(app):
    from fastapi import HTTPException
    from pydantic import BaseModel

    class OnIn(BaseModel):
        enabled: bool

    @app.get("/api/auto-export")
    async def get_info():
        return info()

    @app.put("/api/auto-export")
    async def put_info(b: OnIn):
        if b.enabled and not folder():
            raise HTTPException(400, "set EXPORT_DIR in the stack first (a folder inside the container, mounted from the host)")
        kv_set("auto_export", "1" if b.enabled else "0")
        audit("automatic export " + ("on" if b.enabled else "off"))
        return info()

    @app.post("/api/auto-export/run")
    async def run_now():
        import asyncio
        ok, msg = await asyncio.to_thread(write_now, True)
        if not ok:
            raise HTTPException(500, msg)
        audit("configuration exported", "", "to " + folder())
        return info()
