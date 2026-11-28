import sys
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
pytest.importorskip("fastapi")
from app import auth_routes as a  # noqa: E402


def test_views_are_cleaned_and_limited():
    raw = [{"name": " Media <b> ", "q": "x" * 200, "stack": "media", "maint": 1, "key": "evil", "dir": 5},
           {"name": "MEDIA b", "q": "dupe"}, {"name": ""}, "junk", {"name": "B", "key": "host", "dir": -1}] + [{"name": f"v{i}"} for i in range(30)]
    out = a.clean_views(raw)
    assert out[0] == {"name": "Media b", "q": "x" * 80, "stack": "media", "maint": True, "key": "status", "dir": 1}
    assert out[1]["key"] == "host" and out[1]["dir"] == -1
    assert len(out) == 10 and len({o["name"].lower() for o in out}) == 10
