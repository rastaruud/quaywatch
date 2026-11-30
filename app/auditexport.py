"""Download of the audit log as CSV or JSON (for a spreadsheet, a SIEM or your own records)."""
import csv
import io
import json
import time

COLUMNS = ("time", "user", "ip", "action", "target", "detail")


def _safe(v):
    """A spreadsheet runs text that starts with = + - @ as a formula: prefix it so a hostile name stays plain text."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def to_csv(rows):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])), _safe(r.get("user")), _safe(r.get("ip")),
                    _safe(r.get("action")), _safe(r.get("target")), _safe(r.get("detail"))])
    return "﻿" + out.getvalue()          # BOM: Excel opens it as UTF-8


def to_csv_rows(rows):
    """Any table (list of lists) as CSV with a BOM; text cells that a spreadsheet would run as a formula are neutralised."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    for r in rows:
        w.writerow([_safe(c) if isinstance(c, str) else c for c in r])
    return "\ufeff" + out.getvalue()


def to_json(rows):
    return json.dumps([{"ts": r["ts"], "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(r["ts"])), "user": r.get("user"),
                        "ip": r.get("ip"), "action": r.get("action"), "target": r.get("target"), "detail": r.get("detail")} for r in rows],
                      ensure_ascii=False, indent=1)
