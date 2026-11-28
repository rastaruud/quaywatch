import csv
import io
import json
import re
import time

from app import auditexport


def test_csv_neutralises_spreadsheet_formulas_and_has_header():
    rows = [{"ts": 1700000000, "user": "admin", "ip": "10.0.0.1", "action": "device added", "target": "=HYPERLINK(\"http://x\")", "detail": "@SUM(1)"},
            {"ts": 1700000100, "user": "-evil", "ip": None, "action": "login", "target": "ok", "detail": ""}]
    text = auditexport.to_csv(rows)
    assert text.startswith("\ufeff")
    got = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    assert got[0] == ["time", "user", "ip", "action", "target", "detail"]
    assert got[1][4].startswith("'=") and got[1][5].startswith("'@") and got[2][1] == "'-evil"
    assert re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", got[1][0])


def test_json_export_roundtrips():
    rows = [{"ts": 1700000000, "user": "ä", "ip": "1.2.3.4", "action": "a", "target": "t", "detail": "d"}]
    out = json.loads(auditexport.to_json(rows))
    assert out[0]["user"] == "ä" and out[0]["ts"] == 1700000000 and "time" in out[0]
