"""Snoozing a sensor: no notifications until a given time (planned work, a known problem)."""
import time

CHOICES = (1, 4, 24, 72, 168)       # hours offered in the UI
MAX_HOURS = 720


def until(hours, now=None):
    """End time for a snooze of `hours` hours (1..720)."""
    h = int(hours)
    if not 1 <= h <= MAX_HOURS:
        raise ValueError(f"snooze must be between 1 and {MAX_HOURS} hours")
    return (now or time.time()) + h * 3600


def active(snooze_until, now=None):
    return bool(snooze_until) and snooze_until > (now or time.time())


def clean_note(text):
    """One line, at most 200 characters."""
    return " ".join(str(text or "").split())[:200]
