import os
import shutil
import subprocess
import sys
import time
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
os.environ["TZ"] = "UTC"
time.tzset()
from app import auditexport, common, db, mailer, minipdf, report, stats  # noqa: E402

T = lambda y, m, d, h=0: time.mktime((y, m, d, h, 0, 0, 0, 0, -1))  # noqa: E731


@pytest.fixture
def fresh(tmp_path):
    db.init(str(tmp_path / "t.db"))


def sensor(name="web", dname="nas", typ="http"):
    did = db.one("SELECT id FROM devices WHERE name=?", (dname,))
    did = did["id"] if did else db.x("INSERT INTO devices(name, host, source, created) VALUES (?,?,?,?)", (dname, "", "manual", 0))
    return db.x("INSERT INTO sensors(device_id, name, type, status) VALUES (?,?,?,?)", (did, name, typ, "up"))


def test_months_and_bounds():
    assert report.prev_month(T(2026, 12, 1, 8)) == "2026-11" and report.prev_month(T(2027, 1, 1, 8)) == "2026-12"
    s, e = report.bounds("2026-02")
    assert (e - s) / 86400 == 28 and report.bounds("2026-12")[1] == T(2027, 1, 1)
    assert report.label("2026-10") == "October 2026"
    for bad in ("2026-13", "26-10", "2026/10", "", "abcd-ef"):
        with pytest.raises(ValueError):
            report.parse_month(bad)


def test_fmt_minutes():
    assert [report.fmt_minutes(x) for x in (0, 0.2, 5, 65, 1500, 1441)] == ["0 min", "0 min", "5 min", "1 h 5 min", "1 d 1 h", "1 d 1 min"]


def test_collect_exact_monthly_table_plus_raw_and_approx(fresh):
    now = T(2026, 12, 1, 8)
    a = sensor("exact")
    db.x("INSERT INTO avail_monthly(sensor_id, ym, a, n) VALUES (?,?,?,?)", (a, "2026-11", 980, 1000))
    db.x("UPDATE settings SET value=? WHERE key='rollup_upto'", (str(T(2026, 11, 20)),)) if db.one("SELECT 1 FROM settings WHERE key='rollup_upto'") else db.x("INSERT INTO settings(key, value) VALUES ('rollup_upto', ?)", (str(T(2026, 11, 20)),))
    for i in range(10):                                   # raw readings after the rollup point: 9 up, 1 down
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (a, T(2026, 11, 25) + i, 1.0, "down" if i == 0 else "up"))
    db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (a, T(2026, 11, 10), 1.0, "down"))   # before the rollup point: not counted twice
    db.x("INSERT INTO events(ts, sensor_id, device_name, sensor_name, old, new, message) VALUES (?,?,?,?,?,?,?)", (T(2026, 11, 3), a, "nas", "exact", "up", "down", "x"))
    b = sensor("old")                                      # only hourly data: pessimistic
    for h in range(4):
        db.x("INSERT INTO readings_hourly(sensor_id, ts, v, vmax, r, n) VALUES (?,?,?,?,?,?)", (b, T(2026, 11, 2, h), 1.0, 1.0, 2 if h == 0 else 0, 60))
    c = sensor("none")
    sensor("cpu", typ="docker_cpu")                        # not an availability sensor: left out
    d = report.collect("2026-11", now)
    rows = {r["sensor"]: r for r in d["rows"]}
    assert set(rows) == {"exact", "old", "none"}
    assert rows["exact"]["checks"] == 1010 and rows["exact"]["avail"] == round(100 * 989 / 1010, 3) and rows["exact"]["incidents"] == 1 and rows["exact"]["source"] == "exact"
    assert rows["old"]["source"] == "approx" and rows["old"]["avail"] == 75.0
    assert rows["none"]["avail"] is None and rows["none"]["source"] == "none" and c
    s = d["summary"]
    assert s["with_data"] == 2 and s["approx"] and not s["partial"] and s["incidents"] == 1 and s["worst"][0]["sensor"] == "old"
    assert report.collect("2026-12", T(2026, 12, 10))["summary"]["partial"] is True


def test_rollup_keeps_monthly_numbers_once(fresh):
    a = sensor()
    for i in range(6):
        db.x("INSERT INTO readings(sensor_id, ts, value, status) VALUES (?,?,?,?)", (a, T(2026, 10, 31, 22) + i * 1800, 1.0, "down" if i == 0 else "up"))
    now = T(2026, 12, 15)
    assert stats.rollup(now, 30)
    r = {x["ym"]: (x["a"], x["n"]) for x in db.q("SELECT ym, a, n FROM avail_monthly WHERE sensor_id=?", (a,))}
    assert r == {"2026-10": (3, 4), "2026-11": (2, 2)}      # four October readings (one down), two on Nov 1
    assert stats.rollup(now, 30) == 0                       # same window again: nothing is added twice
    assert db.one("SELECT n FROM avail_monthly WHERE sensor_id=? AND ym='2026-10'", (a,))["n"] == 4


def test_due_schedule(fresh):
    common.kv_set("report_mode", "monthly")
    assert not report.due(T(2026, 12, 1, 6))                # before 07:00 on the 1st
    assert report.due(T(2026, 12, 1, 7)) and report.due(T(2026, 12, 4, 15))      # catch-up in the first week
    assert not report.due(T(2026, 12, 8, 9))
    common.kv_set("report_last", "2026-11")
    assert not report.due(T(2026, 12, 2, 9))                # already sent for November
    assert report.due(T(2027, 1, 1, 8))                     # December report on 1 January
    common.kv_set("report_mode", "off")
    assert not report.due(T(2027, 1, 1, 8))


def test_csv_is_safe_and_complete(fresh):
    sensor("=HYPERLINK(\"http://x\")", dname="+evil")
    d = report.collect("2026-11", T(2026, 12, 1, 8))
    csv = report.to_csv(d)
    assert csv.startswith("\ufeff") and "'=HYPERLINK" in csv and "'+evil" in csv and csv.count("\r\n") == 2
    assert "Availability %" in csv.splitlines()[0]
    assert "<script>" not in report.to_html({**d, "label": "<script>"}) and "&lt;script&gt;" in report.to_html({**d, "label": "<script>"})


def test_pdf_is_valid(fresh, tmp_path):
    for i in range(80):
        sensor(f"sensor {i} (ä€)", dname=f"device {i // 3}")
    d = report.collect("2026-11", T(2026, 12, 1, 8))
    pdf = report.to_pdf(d)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    f = tmp_path / "r.pdf"
    f.write_bytes(pdf)
    if shutil.which("qpdf"):
        r = subprocess.run(["qpdf", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    if shutil.which("pdftotext"):
        txt = subprocess.run(["pdftotext", "-layout", str(f), "-"], capture_output=True, text=True).stdout
        assert "availability report" in txt and "November 2026" in txt and "device 0" in txt and txt.count("\f") >= 2
    assert minipdf.fit("x" * 200, 50, 9).endswith("...") and minipdf.text_width("1", 10) > 5


def test_mail_attachments(monkeypatch, fresh):
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)
        def quit(self): pass
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    cfg = {"host": "mail", "port": 25, "security": "none", "user": "", "password": "", "from_addr": "qw@example.com", "verify": True}
    d = report.collect("2026-11", T(2026, 12, 1, 8))
    mailer.send_mail(["a@example.com"], "Report", report.to_text(d), report.to_html(d), cfg, report.attachments(d))
    msg = sent[0]
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert names == ["quaywatch-availability-2026-11.csv", "quaywatch-availability-2026-11.pdf"]
    assert [p.get_content_type() for p in msg.iter_attachments()] == ["text/csv", "application/pdf"]
    assert msg.get_body(("html",)) is not None
    assert [a[0] for a in report.attachments(d, csv_on=False)] == ["quaywatch-availability-2026-11.pdf"]


def test_cert_discovery(fresh):
    from app import certdisc
    assert certdisc.target("https://Nas.Example.com:8443/x?y=1") == ("nas.example.com", 8443)
    assert certdisc.target("https://example.com.") == ("example.com", 443)
    for bad in ("http://example.com", "", "ftp://x", "https://", "https://exa mple.com", "https://x:99999", "not a url"):
        assert certdisc.target(bad) is None
    def dev(name, url, host=""):
        return db.x("INSERT INTO devices(name, host, source, created, url) VALUES (?,?,?,?,?)", (name, host, "docker", 0, url))
    a = dev("sonarr", "https://sonarr.home.example.com")
    b = dev("radarr", "https://radarr.home.example.com")
    c = dev("plain", "http://plain.home")
    dev("zz-copy", "https://sonarr.home.example.com")            # same address as sonarr: offered once
    d = dev("nas", "https://nas.lan:5001", host="nas.lan")
    db.x("INSERT INTO sensors(device_id, name, type, config) VALUES (?,?,?,?)", (b, "SSL", "ssl_cert", '{"host": "radarr.home.example.com"}'))   # already watched
    db.x("INSERT INTO sensors(device_id, name, type, config) VALUES (?,?,?,?)", (d, "SSL", "ssl_cert", '{"port": 5001}'))                         # uses the device host
    got = certdisc.candidates()
    assert [(x["device"], x["host"], x["port"]) for x in got] == [("sonarr", "sonarr.home.example.com", 443)] and a and c
