"""Maintenance windows from a container label, so they live next to the container in its compose file:

    labels:
      quaywatch.maintenance: "sun 03:00-04:00; mon,thu 22:30-23:15"

Several windows are separated by ';'. Days: mon tue wed thu fri sat sun (comma separated), or daily / weekdays / weekend.
Times are 24 hour, local time of the server; a window may cross midnight (23:30-00:30 belongs to the day it starts on)."""
import re

from . import db

LABEL = "quaywatch.maintenance"
MAX_WINDOWS = 7
AUTO_KIND = 2                        # maintenance.auto: 0 = made by a person, 1 = made by Quaywatch (stopped/restarting container), 2 = from this label
NAME = "Label quaywatch.maintenance"
_DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_GROUPS = {"daily": range(7), "everyday": range(7), "weekdays": range(5), "weekend": range(5, 7), "weekends": range(5, 7)}
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_logged = {}


def _minutes(text):
    m = _TIME.fullmatch(text.strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"'{text.strip()}' is not a time (use 24 hour HH:MM)")
    return int(m.group(1)) * 60 + int(m.group(2))


def _days(text):
    word = text.strip().lower()
    if word in _GROUPS:
        return sorted(_GROUPS[word])
    out = set()
    for part in word.split(","):
        key = part.strip()[:3]
        if key not in _DAYS or not part.strip().isalpha() or len(part.strip()) > 9:
            raise ValueError(f"'{part.strip()}' is not a weekday (mon, tue, wed, thu, fri, sat, sun, daily, weekdays, weekend)")
        out.add(_DAYS[key])
    return sorted(out)


def parse(value):
    """'sun 03:00-04:00; daily 02:00-02:30' -> [(days 'x,y', start_min, end_min)]. Raises ValueError with a readable message."""
    out = []
    for seg in [s for s in str(value or "").split(";") if s.strip()]:
        m = re.fullmatch(r"\s*([A-Za-z, ]+?)\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*", seg)
        if not m:
            raise ValueError(f"cannot read '{seg.strip()}' (example: sun 03:00-04:00)")
        a, b = _minutes(m.group(2)), _minutes(m.group(3))
        if a == b:
            raise ValueError(f"'{seg.strip()}' starts and ends at the same time")
        out.append((",".join(str(d) for d in _days(m.group(1))), a, b))
    if len(out) > MAX_WINDOWS:
        raise ValueError(f"at most {MAX_WINDOWS} windows per container")
    return list(dict.fromkeys(out))


def sync(device_id, value):
    """Make the label windows of this device equal to the label. An empty label removes them; an unreadable label changes nothing
    (the problem is printed once). Returns True when something changed."""
    try:
        want = set(parse(value))
        _logged.pop(device_id, None)
    except ValueError as e:
        if _logged.get(device_id) != str(e):
            _logged[device_id] = str(e)
            print(f"[maintenance label] device {device_id}: {e}", flush=True)
        return False
    have = {(w["days"], w["start_min"], w["end_min"]) for w in db.q("SELECT days, start_min, end_min FROM maintenance WHERE device_id=? AND auto=?", (device_id, AUTO_KIND))}
    if have == want:
        return False
    db.x("DELETE FROM maintenance WHERE device_id=? AND auto=?", (device_id, AUTO_KIND))
    for days, a, b in sorted(want):
        db.x("INSERT INTO maintenance(name, device_id, kind, days, start_min, end_min, auto) VALUES (?,?,?,?,?,?,?)", (NAME, device_id, "weekly", days, a, b, AUTO_KIND))
    return True
