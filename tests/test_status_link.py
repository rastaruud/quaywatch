import sys
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
pytest.importorskip("fastapi")
from app import common, db, statuspage as sp  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    db.init(str(tmp_path / "t.db"))


def test_open_mode_needs_no_key():
    assert sp.key_ok("") and sp.key_ok("anything")


def test_link_mode_needs_the_exact_key():
    common.kv_set("status_access", "link")
    assert not sp.key_ok("") and not sp.key_ok("x")           # no key stored yet: nobody gets in
    common.kv_set("status_key", "s3cret")
    assert sp.key_ok("s3cret") and not sp.key_ok("s3cre") and not sp.key_ok("S3CRET") and not sp.key_ok("")
