"""Settings and download endpoints of the monthly availability report."""
import asyncio
import time
from typing import Optional

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from . import common, mailer, report
from .common import audit, kv_get, kv_set


def _recipients():
    return kv_get("report_to", "") or kv_get("digest_to", "")


def state():
    return {"mode": kv_get("report_mode", "off"), "to": kv_get("report_to", ""), "fallback_to": kv_get("digest_to", ""),
            "csv": kv_get("report_csv", "1") != "0", "pdf": kv_get("report_pdf", "1") != "0", "last": kv_get("report_last", ""),
            "next_month": report.prev_month(), "mail_ready": mailer.configured(), "hour": report.SEND_HOUR}


class ReportIn(BaseModel):
    mode: str = "off"
    to: str = Field(default="", max_length=300)
    csv: bool = True
    pdf: bool = True


class SendIn(BaseModel):
    month: Optional[str] = None


async def get_report():
    return state()


async def put_report(b: ReportIn):
    if b.mode not in ("off", "monthly"):
        raise HTTPException(400, "mode must be off or monthly")
    if not (b.csv or b.pdf):
        raise HTTPException(400, "choose CSV, PDF or both")
    try:
        mailer.check_recipients(b.to)
    except ValueError as e:
        raise HTTPException(400, str(e))
    kv_set("report_mode", b.mode)
    kv_set("report_to", b.to.strip())
    kv_set("report_csv", "1" if b.csv else "0")
    kv_set("report_pdf", "1" if b.pdf else "0")
    audit("settings changed", "monthly report", b.mode)
    return state()


async def download(month: str = "", format: str = "pdf"):
    if format not in ("csv", "pdf"):
        raise HTTPException(400, "format must be csv or pdf")
    try:
        ym = month or report.prev_month()
        data = await asyncio.to_thread(report.collect, ym)
    except ValueError as e:
        raise HTTPException(400, str(e))
    name, body, mime = report.attachments(data, format == "csv", format == "pdf")[0]
    audit("availability report downloaded", ym, format)
    return Response(body, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


async def send_report(b: Optional[SendIn] = None):
    """Mails the report right now (default: last month), to the report recipients."""
    to = _recipients()
    if not mailer.configured():
        raise HTTPException(400, "set up the mail server first (Settings > E-mail)")
    try:
        rec = mailer.check_recipients(to)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not rec:
        raise HTTPException(400, "no recipient: add an address here or under the summary mail")
    try:
        data = await asyncio.to_thread(report.collect, (b.month if b and b.month else report.prev_month()))
    except ValueError as e:
        raise HTTPException(400, str(e))
    s = state()
    try:
        await asyncio.to_thread(mailer.send_mail, rec, f"[{common.name()}] Availability {data['label']}", report.to_text(data), report.to_html(data),
                                None, report.attachments(data, s["csv"], s["pdf"]))
    except Exception as e:
        raise HTTPException(502, f"could not send: {e}")
    audit("availability report sent", data["month"], ", ".join(rec))
    return {"sent": True, "month": data["month"], "to": rec}


async def maybe_send(now=None):
    """Called every minute by the scheduler: sends last month's report once when it is due."""
    if not report.due(now) or not mailer.configured():
        return False
    rec = mailer.split_recipients(_recipients())
    if not rec:
        return False
    ym = report.prev_month(now)
    kv_set("report_last", ym)                          # mark first: never twice
    s = state()
    try:
        data = await asyncio.to_thread(report.collect, ym)
        await asyncio.to_thread(mailer.send_mail, rec, f"[{common.name()}] Availability {data['label']}", report.to_text(data), report.to_html(data),
                                None, report.attachments(data, s["csv"], s["pdf"]))
    except Exception as e:
        kv_set("report_last", "")                      # try again at the next minute
        print(f"[report] monthly report failed: {e}", flush=True)
        return False
    audit("availability report sent", ym, ", ".join(rec), who="system", ip="")
    return True


def register(app):
    app.get("/api/report")(get_report)
    app.put("/api/report")(put_report)
    app.get("/api/report/download")(download)
    app.post("/api/report/send")(send_report)
