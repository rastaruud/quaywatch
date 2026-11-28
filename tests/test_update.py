from app import updatecheck as u


def test_compare():
    assert u.is_newer("1.2.10", "1.2.9")
    assert u.is_newer("1.3", "1.2.9")
    assert not u.is_newer("1.2.2", "1.2.2")
    assert not u.is_newer("1.2.1", "1.2.2")
    assert not u.is_newer("garbage", "1.2.2") and not u.is_newer(None, "1.2.2")


def test_status(monkeypatch):
    monkeypatch.setattr(u, "_fetch", lambda: "99.0.0\n")
    monkeypatch.setattr(u, "ENABLED", True)
    u._state.update(latest=None, checked=0.0, error="")
    s = u.status()
    assert s["latest"] == "99.0.0" and s["newer"] is True


def test_offline_is_not_an_error_for_the_ui(monkeypatch):
    def boom():
        raise OSError("no route")
    monkeypatch.setattr(u, "_fetch", boom)
    monkeypatch.setattr(u, "ENABLED", True)
    u._state.update(latest=None, checked=0.0, error="")
    s = u.status()
    assert s["newer"] is False and "no route" in s["error"]


def test_disabled(monkeypatch):
    monkeypatch.setattr(u, "ENABLED", False)
    assert u.status()["newer"] is False
