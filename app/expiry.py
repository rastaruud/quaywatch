"""Domain registration expiry (via RDAP, the successor of whois) and the disk-full forecast.  Pure functions, easy to test."""
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne", "go"}   # co.uk, com.au ... (a rough guess)


def clean_domain(d):
    d = (d or "").strip().lower().rstrip(".")
    return d if DOMAIN_RE.match(d) else ""


def guess_domain(host):
    """'nas.example.com' -> 'example.com' (the registered part); IP addresses give ''."""
    parts = [p for p in (host or "").strip().lower().split(".") if p]
    if len(parts) < 2 or all(p.isdigit() for p in parts):
        return ""
    n = 3 if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL and len(parts[-1]) == 2 else 2
    return clean_domain(".".join(parts[-n:]))


def parse_rdap_expiry(doc):
    """Unix time of the registration expiry from an RDAP answer, or None."""
    for ev in doc.get("events", []) if isinstance(doc, dict) else []:
        if str(ev.get("eventAction", "")).lower() in ("expiration", "registration expiration"):
            try:
                d = datetime.fromisoformat(str(ev["eventDate"]).replace("Z", "+00:00"))
                return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
            except (KeyError, ValueError):
                return None
    return None


def fetch_rdap(domain, timeout=10):
    """Ask rdap.org (it redirects to the right registry). Raises OSError/ValueError with a readable text."""
    req = urllib.request.Request(f"https://rdap.org/domain/{domain}", headers={"Accept": "application/rdap+json", "User-Agent": "Quaywatch"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(400_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError(f"{domain}: not found at the registry (or this ending offers no RDAP)")
        raise OSError(f"RDAP answered {e.code}")
    except json.JSONDecodeError:
        raise ValueError("unreadable answer from the registry")


def days_left(expiry_ts, now=None):
    return (expiry_ts - (now or time.time())) / 86400.0


# ---------------------------------------------------------- disk forecast ----
def forecast_days(points, now=None, full=100.0, min_span_h=6.0, min_points=12):
    """points: [(ts, percent)].  Straight-line fit of the last values.
    Returns (days_until_full or None, slope_percent_per_day).  (None, 0.0) = not enough data;
    a flat or shrinking disk gives (None, slope)."""
    if len(points) < min_points or points[-1][0] - points[0][0] < min_span_h * 3600:
        return None, 0.0
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    den = sum((p[0] - mx) ** 2 for p in points)
    if den == 0:
        return None, 0.0
    slope = sum((p[0] - mx) * (p[1] - my) for p in points) / den * 86400      # percent per day
    last = points[-1][1]
    if slope <= 0.02:
        return None, slope
    return max(0.0, (full - last) / slope), slope
