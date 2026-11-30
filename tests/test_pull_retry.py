import sys
import types

import pytest

pytest.importorskip("fastapi")
sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import dockerops as d  # noqa: E402


class Err(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.status_code = code


def test_retries_rate_limit_then_succeeds():
    calls, naps = [], []

    def pull(ref):
        calls.append(ref)
        if len(calls) < 3:
            raise Err('429 Client Error: Too Many Requests ("toomanyrequests: retry-after")', 429)
        return "img"
    assert d.pull_with_retry(pull, "x/y", sleep=naps.append) == "img"
    assert len(calls) == 3 and naps == [5, 15]


def test_gives_up_with_clear_message_and_does_not_retry_other_errors():
    def always(ref):
        raise Err("toomanyrequests: slow down")
    naps = []
    with pytest.raises(d.UpdateError, match="too many requests"):
        d.pull_with_retry(always, "x/y", sleep=naps.append)
    assert naps == [5, 15, 40]
    n = []

    def other(ref):
        n.append(1)
        raise Err("manifest unknown", 404)
    with pytest.raises(Err):
        d.pull_with_retry(other, "x/y", sleep=lambda s: None)
    assert len(n) == 1
