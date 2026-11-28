import pytest

from app import qr


def test_short_text_is_a_version_1_symbol():
    m = qr.encode("hello")
    assert len(m) == 21 and all(len(r) == 21 for r in m)


def test_finder_patterns_in_three_corners():
    m = qr.encode("otpauth://totp/x?secret=ABC")
    n = len(m)
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        assert all(m[r0][c0 + i] for i in range(7))              # top row of the finder pattern
        assert all(m[r0 + 6][c0 + i] for i in range(7))          # bottom row
        assert not m[r0 + 1][c0 + 1] and m[r0 + 2][c0 + 2]       # light ring, dark centre block


def test_longer_text_gets_a_bigger_symbol():
    assert len(qr.encode("x" * 100)) > len(qr.encode("x" * 5))


def test_too_long_text_is_refused():
    with pytest.raises(ValueError):
        qr.encode("x" * 5000)


def test_svg_output():
    s = qr.svg("hello")
    assert s.startswith("<svg") and 'role="img"' in s and "<path" in s and s.endswith("</svg>")
