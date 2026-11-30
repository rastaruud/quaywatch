"""SMTP settings (one shared mail server) and sending."""
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import common
from .common import kv_get, kv_set

KEYS = ("host", "port", "security", "user", "password", "from_addr", "verify")
EMAIL_RE = re.compile(r"^[^\s@<>\",;]+@[^\s@<>\",;]+\.[^\s@<>\",;]+$")
_sent = []                                  # timestamps of recent mails (storm brake)
MAX_PER_HOUR = int(__import__("os").environ.get("DOCKMON_MAIL_MAX_PER_HOUR", "120"))


def get_smtp(mask=True):
    cfg = {"host": kv_get("smtp_host"), "port": int(kv_get("smtp_port", "587") or 587), "security": kv_get("smtp_security", "starttls"),
           "user": kv_get("smtp_user"), "password": kv_get("smtp_password"), "from_addr": kv_get("smtp_from"),
           "verify": kv_get("smtp_verify", "1") != "0"}
    if mask and cfg["password"]:
        cfg["password"] = "********"
    return cfg


def configured():
    c = get_smtp(mask=False)
    return bool(c["host"] and c["from_addr"])


def save_smtp(body):
    cur = get_smtp(mask=False)
    host = str(body.get("host", cur["host"]) or "").strip()
    if host and not re.match(r"^[A-Za-z0-9.:-]+$", host):
        raise ValueError("SMTP host: letters, digits, dots and dashes only")
    try:
        port = int(body.get("port", cur["port"]) or 587)
        assert 0 < port < 65536
    except Exception:
        raise ValueError("port must be between 1 and 65535")
    sec = body.get("security", cur["security"])
    if sec not in ("starttls", "ssl", "none"):
        raise ValueError("security must be starttls, ssl or none")
    frm = str(body.get("from_addr", cur["from_addr"]) or "").strip()
    if frm and not EMAIL_RE.match(frm.split("<")[-1].rstrip(">").strip() or frm):
        raise ValueError("the sender address is not valid")
    pw = body.get("password", "********")
    if pw == "********":
        pw = cur["password"]
    kv_set("smtp_host", host)
    kv_set("smtp_port", port)
    kv_set("smtp_security", sec)
    kv_set("smtp_user", str(body.get("user", cur["user"]) or "").strip())
    kv_set("smtp_password", pw or "")
    kv_set("smtp_from", frm)
    kv_set("smtp_verify", "1" if body.get("verify", cur["verify"]) not in (False, "0", 0) else "0")


def split_recipients(spec, limit=20):
    out = []
    for part in re.split(r"[,;\s]+", spec or ""):
        part = part.strip()
        if part and part.lower() not in [x.lower() for x in out]:
            out.append(part)
    return out[:limit]


def check_recipients(spec):
    rec = split_recipients(spec)
    bad = [r for r in rec if not EMAIL_RE.match(r)]
    if bad:
        raise ValueError("not an e-mail address: " + ", ".join(bad[:3]))
    return rec


def _clean_header(s):
    return re.sub(r"[\r\n]+", " ", str(s)).strip()[:300]


def send_mail(to, subject, text, html=None, cfg=None, attachments=None):
    """Blocking send (call from a thread). Raises on failure."""
    cfg = cfg or get_smtp(mask=False)
    to = [t for t in (to if isinstance(to, list) else split_recipients(to)) if EMAIL_RE.match(t)]
    if not cfg["host"] or not cfg["from_addr"]:
        raise ValueError("no mail server is set up (Settings > Mail)")
    if not to:
        raise ValueError("no valid recipient")
    now = time.time()
    _sent[:] = [t for t in _sent if t > now - 3600]
    if len(_sent) >= MAX_PER_HOUR:
        raise RuntimeError(f"mail limit reached ({MAX_PER_HOUR} per hour) - possible alert storm")
    _sent.append(now)
    msg = EmailMessage()
    msg["Subject"] = _clean_header(subject)
    msg["From"] = _clean_header(cfg["from_addr"])
    msg["To"] = ", ".join(to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(cfg["from_addr"].split("@")[-1].strip(">") or "quaywatch.local"))
    msg["X-Auto-Response-Suppress"] = "All"
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data, mime in attachments or []:
        main, _, sub = mime.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=_clean_header(name))
    ctx = ssl.create_default_context()
    if not cfg["verify"]:
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    port = int(cfg["port"])
    s = smtplib.SMTP_SSL(cfg["host"], port, timeout=20, context=ctx) if cfg["security"] == "ssl" else smtplib.SMTP(cfg["host"], port, timeout=20)
    try:
        if cfg["security"] == "starttls":
            s.starttls(context=ctx)
        if cfg["user"]:
            s.login(cfg["user"], cfg["password"])
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass


def sample_subject():
    return f"[{common.NAME}] test mail"
