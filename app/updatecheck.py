"""Looks on GitHub whether a newer Quaywatch version exists (the VERSION file of the main branch).

Only one small request every few hours; nothing is sent about this installation.  Switch it off with UPDATE_CHECK=0."""
import re
import threading
import time
import urllib.request

from .common import VERSION, env

REPO = re.sub(r"[^\w./-]", "", env("UPDATE_REPO", "rastaruud/quaywatch")) or "rastaruud/quaywatch"
ENABLED = env("UPDATE_CHECK", "1").lower() not in ("0", "false", "no", "off")
TTL = 6 * 3600
URL = f"https://raw.githubusercontent.com/{REPO}/main/VERSION"
PAGE = f"https://github.com/{REPO}/releases"

_lock = threading.Lock()
_state = {"latest": None, "checked": 0.0, "error": ""}


def parse(v):
    """'1.2.10' -> (1, 2, 10); None if it is not a plain version number."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+){1,3})", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(latest, current):
    a, b = parse(latest), parse(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": f"Quaywatch/{VERSION}"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return r.read(64).decode("ascii", "replace").strip()


def status(force=False):
    """Current state; asks GitHub when the last answer is older than TTL (or when forced, at most once a minute)."""
    out = {"enabled": ENABLED, "current": VERSION, "url": PAGE, "latest": None, "newer": False, "checked": None, "error": ""}
    if not ENABLED:
        return out
    with _lock:
        age = time.time() - _state["checked"]
        if age > TTL or (force and age > 60):
            try:
                v = _fetch().strip()
                if not parse(v):
                    raise ValueError("unexpected answer from GitHub")
                _state.update(latest=v.lstrip("v"), error="")
            except Exception as e:  # offline, rate limit, repo renamed ...
                _state["error"] = str(e)[:120]
            _state["checked"] = time.time()
        out.update(latest=_state["latest"], checked=_state["checked"], error=_state["error"])
    out["newer"] = is_newer(out["latest"], VERSION)
    return out
