"""Shared test setup. Run from the repository root:  pip install pytest && pytest"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# The settings are read when the app modules are imported, so they are set first.
_TMP = tempfile.mkdtemp(prefix="quaywatch-test-")
os.environ["DB"] = os.path.join(_TMP, "app.db")
os.environ["USER"] = "admin"
os.environ["PASS"] = "correct-horse-battery"
os.environ["EXCLUDE"] = "quaywatch"

import pytest  # noqa: E402


@pytest.fixture()
def db(tmp_path):
    """An empty database for one test."""
    from app import db as database
    database.init(str(tmp_path / "t.db"))
    return database


@pytest.fixture()
def device(db):
    did = db.x("INSERT INTO devices(name, host, source, created) VALUES ('nas', '10.0.0.5', 'manual', 1)")
    return did


@pytest.fixture()
def user(db):
    uid = db.x("INSERT INTO users(username, role, source, created) VALUES ('sam', 'operator', 'local', 1)")
    return db.one("SELECT * FROM users WHERE id=?", (uid,))
