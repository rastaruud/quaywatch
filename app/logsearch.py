"""Search the logs of many containers at once."""
import calendar
import re

TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z\s?(.*)$", re.S)
ERR = re.compile(r"\b(error|err|fatal|panic|exception|crit(ical)?)\b", re.I)
WARN = re.compile(r"\b(warn(ing)?|wrn)\b", re.I)
MAX_LINE = 2000


def parse_line(raw):
    """'2026-10-17T12:00:00.123456789Z message' -> (epoch float, 'message'). No timestamp -> (None, raw)."""
    m = TS.match(raw)
    if not m:
        return None, raw
    t = calendar.timegm(__import__("time").strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    frac = float("0." + m.group(2)) if m.group(2) else 0.0
    return t + frac, m.group(3)


def level_of(line):
    return "error" if ERR.search(line) else "warning" if WARN.search(line) else "info"


def make_matcher(q, regex):
    q = (q or "").strip()
    if not q:
        return lambda line: True
    if regex:
        if len(q) > 200:
            raise ValueError("pattern too long (max 200 characters)")
        pat = re.compile(q, re.I)          # re.error is turned into a 400 by the caller
        return lambda line: bool(pat.search(line))
    low = q.lower()
    return lambda line: low in line.lower()


def filter_lines(raw_text, match, level, last_ts=None):
    out = []
    for raw in raw_text.splitlines():
        ts, line = parse_line(raw)
        line = line[:MAX_LINE]
        if not match(line):
            continue
        lv = level_of(line)
        if level == "error" and lv != "error":
            continue
        if level == "warning" and lv == "info":
            continue
        out.append({"ts": ts if ts is not None else (out[-1]["ts"] if out else 0), "level": lv, "line": line})
    return out


def count_matches(raw_text, match, level="all"):
    """-> (number of matching lines, the last matching line or '')."""
    hits = filter_lines(raw_text, match, level)
    return len(hits), (hits[-1]["line"] if hits else "")
