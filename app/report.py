"""Monthly availability report: numbers per sensor for one calendar month, as CSV, PDF and a short mail text."""
import calendar
import html as _html
import time

from . import auditexport, common, db, minipdf, stats
from .common import kv_get

SEND_HOUR = 7                 # local time, on the 1st (or later in the first week when Quaywatch was not running)
CATCH_UP_DAYS = 7


def month_key(t):
    return time.strftime("%Y-%m", time.localtime(t))


def prev_month(now=None):
    tm = time.localtime(now or time.time())
    y, m = (tm.tm_year - 1, 12) if tm.tm_mon == 1 else (tm.tm_year, tm.tm_mon - 1)
    return f"{y:04d}-{m:02d}"


def parse_month(ym):
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        if len(ym) != 7 or ym[4] != "-" or not 1 <= m <= 12 or not 2000 <= y <= 2100:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("month must look like 2026-10")
    return y, m


def bounds(ym):
    """(start, end) as unix times of the local month."""
    y, m = parse_month(ym)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return time.mktime((y, m, 1, 0, 0, 0, 0, 0, -1)), time.mktime((ny, nm, 1, 0, 0, 0, 0, 0, -1))


def label(ym):
    y, m = parse_month(ym)
    return f"{calendar.month_name[m]} {y}"


def fmt_minutes(mins):
    mins = int(round(mins))
    if mins <= 0:
        return "0 min"
    h, m = divmod(mins, 60)
    d, h = divmod(h, 24)
    return " ".join(x for x in ((f"{d} d" if d else ""), (f"{h} h" if h else ""), (f"{m} min" if m or not (d or h) else "")) if x)


def collect(ym, now=None):
    """-> {"month", "label", "rows": [...], "summary": {...}}; each row: device, sensor, avail %, checks, downtime_min, incidents, source."""
    now = now or time.time()
    start, end = bounds(ym)
    minutes = (min(end, now) - start) / 60.0
    upto = float(kv_get("rollup_upto", "0") or 0)
    ph = ",".join("?" * len(stats.AVAIL_TYPES))
    sensors = db.q("SELECT s.id, s.name, s.type, d.name AS dname FROM sensors s JOIN devices d ON d.id=s.device_id "
                   f"WHERE s.type IN ({ph}) ORDER BY d.name COLLATE NOCASE, s.name COLLATE NOCASE", stats.AVAIL_TYPES)
    inc = {r["sensor_id"]: r["c"] for r in db.q("SELECT sensor_id, COUNT(*) c FROM events WHERE ts>=? AND ts<? AND new='down' GROUP BY sensor_id", (start, end))}
    rows = []
    for s in sensors:
        a = n = 0
        src = "exact"
        t = db.one("SELECT a, n FROM avail_monthly WHERE sensor_id=? AND ym=?", (s["id"], ym))
        if t:
            a, n = t["a"] or 0, t["n"] or 0
        lo = max(start, upto)
        if lo < min(end, now):
            r = db.one("SELECT SUM(status!='down') a, COUNT(*) n FROM readings WHERE sensor_id=? AND ts>=? AND ts<? AND status IN ('up','warning','down')",
                       (s["id"], lo, min(end, now)))
            a += r["a"] or 0
            n += r["n"] or 0
        if not n:                       # rolled up before monthly numbers existed: an hour with any failure counts as down (pessimistic)
            h = db.one("SELECT SUM(CASE WHEN r<2 THEN n ELSE 0 END) a, SUM(n) n FROM readings_hourly WHERE sensor_id=? AND ts>=? AND ts<?", (s["id"], start, end))
            a, n = (h["a"] or 0), (h["n"] or 0)
            src = "approx" if n else "none"
        pct = round(100.0 * a / n, 3) if n else None
        rows.append({"device": s["dname"], "sensor": s["name"], "avail": pct, "checks": n,
                     "downtime_min": round((1 - a / n) * minutes, 1) if n else None, "incidents": inc.get(s["id"], 0), "source": src})
    have = [r for r in rows if r["avail"] is not None]
    tot_n = sum(r["checks"] for r in have)
    tot_a = sum(r["avail"] / 100.0 * r["checks"] for r in have)
    summary = {"sensors": len(rows), "with_data": len(have), "overall": round(100.0 * tot_a / tot_n, 3) if tot_n else None,
               "incidents": sum(r["incidents"] for r in rows), "perfect": sum(1 for r in have if r["avail"] >= 100.0),
               "worst": [r for r in sorted(have, key=lambda r: r["avail"])[:5] if r["avail"] < 100.0],
               "approx": any(r["source"] == "approx" for r in rows), "partial": end > now}
    return {"month": ym, "label": label(ym), "rows": rows, "summary": summary}


def pct(v):
    return "–" if v is None else f"{v:.3f} %"


def to_csv(data):
    rows = [["Device", "Sensor", "Availability %", "Checks", "Estimated downtime (min)", "Incidents", "Data"]]
    for r in data["rows"]:
        rows.append([r["device"], r["sensor"], "" if r["avail"] is None else f"{r['avail']:.3f}", r["checks"],
                     "" if r["downtime_min"] is None else f"{r['downtime_min']:.1f}", r["incidents"], r["source"]])
    return auditexport.to_csv_rows(rows)


def intro_lines(data):
    s = data["summary"]
    ln = [f"Overall availability: {pct(s['overall'])} over {s['with_data']} sensors, {s['incidents']} incidents, {s['perfect']} sensors without a failure."]
    if s["partial"]:
        ln.append("This month is not over yet: the numbers cover the time until now.")
    if s["approx"]:
        ln.append("Some sensors only have hourly data for this month; their availability is a pessimistic estimate (marked ~).")
    return ln


def to_text(data):
    out = [f"{common.name()} - availability report {data['label']}", "", *intro_lines(data), ""]
    if data["summary"]["worst"]:
        out.append("Lowest availability:")
        out += [f"  {r['device']} / {r['sensor']}: {pct(r['avail'])}, {r['incidents']} incidents" for r in data["summary"]["worst"]]
    out += ["", "The full list is attached."]
    return "\n".join(out)


def to_html(data):
    e = _html.escape
    s = data["summary"]
    worst = "".join(f"<tr><td>{e(r['device'])} / {e(r['sensor'])}</td><td style='text-align:right'>{e(pct(r['avail']))}</td><td style='text-align:right'>{r['incidents']}</td></tr>" for r in s["worst"])
    return (f"<h2 style='font-family:sans-serif'>{e(common.name())}: availability {e(data['label'])}</h2>"
            + "".join(f"<p style='font-family:sans-serif'>{e(l)}</p>" for l in intro_lines(data))
            + (f"<table style='font-family:sans-serif;border-collapse:collapse' cellpadding='4'><tr><th align='left'>Lowest availability</th><th>Availability</th><th>Incidents</th></tr>{worst}</table>" if worst else "")
            + "<p style='font-family:sans-serif'>The full list is attached.</p>")


def to_pdf(data):
    rows = [[r["device"], r["sensor"], ("~" if r["source"] == "approx" else "") + pct(r["avail"]),
             "–" if r["downtime_min"] is None else fmt_minutes(r["downtime_min"]), str(r["incidents"]), str(r["checks"])] for r in data["rows"]]
    return minipdf.build(f"{common.name()} - availability report", data["label"], ["Device", "Sensor", "Availability", "Est. downtime", "Incidents", "Checks"], rows,
                         [150, 115, 70, 80, 50, 50], ["l", "l", "r", "r", "r", "r"], footer=f"{common.name()} {common.VERSION} - generated {time.strftime('%Y-%m-%d %H:%M')}",
                         lines=intro_lines(data))


def due(now=None):
    """Is the report for last month to be sent now?  On the 1st from 07:00 (local time); a missed day is caught up until the 7th."""
    now = now or time.time()
    if kv_get("report_mode", "off") != "monthly":
        return False
    tm = time.localtime(now)
    if tm.tm_mday > CATCH_UP_DAYS or (tm.tm_mday == 1 and tm.tm_hour < SEND_HOUR):
        return False
    return kv_get("report_last", "") != prev_month(now)


def attachments(data, csv_on=True, pdf_on=True):
    stem = f"{common.name().lower().replace(' ', '-')}-availability-{data['month']}"
    out = []
    if csv_on:
        out.append((f"{stem}.csv", to_csv(data).encode("utf-8"), "text/csv"))
    if pdf_on:
        out.append((f"{stem}.pdf", to_pdf(data), "application/pdf"))
    return out
