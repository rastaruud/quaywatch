"""Containers that get no automatic "Image update" sensor: images built on this host have no registry to compare with.

Skipped when (first match wins):
- the container has the label  quaywatch.image-check: "false"   (or "true" to force a check, even for a local-looking image),
- its name matches the list in Settings > General > Self-built containers, or in IMAGE_CHECK_SKIP (comma separated; * and ? work),
- its image has no registry digest, i.e. it was built here (docker build) or loaded from a file."""
import fnmatch
import os
import re

from . import common

LABEL = "quaywatch.image-check"
OFF = ("false", "0", "no", "off")
ON = ("true", "1", "yes", "on")


def split(text):
    return [p.strip().lower() for p in re.split(r"[,\n;]+", text or "") if p.strip()]


def patterns():
    return split(os.environ.get("DOCKMON_IMAGE_CHECK_SKIP", "")) + split(common.kv_get("ui_image_skip"))


def skipped(name, labels, local=False, pats=None):
    v = str((labels or {}).get(LABEL, "")).strip().lower()
    if v in OFF:
        return True
    if v in ON:
        return False
    low = (name or "").lower()
    if any(fnmatch.fnmatchcase(low, p) for p in (patterns() if pats is None else pats)):
        return True
    return bool(local)
