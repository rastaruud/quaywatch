from app import totp

# RFC 6238 test secret "12345678901234567890" (SHA-1)
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


def test_rfc6238_vectors():
    assert totp.code_at(RFC_SECRET, 59 // 30) == "287082"
    assert totp.code_at(RFC_SECRET, 1111111109 // 30) == "081804"
    assert totp.code_at(RFC_SECRET, 1234567890 // 30) == "005924"


def test_verify_accepts_current_and_neighbouring_step():
    now = 1_700_000_000
    step = totp.now_step(now)
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step), now=now) == step
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 1), now=now) == step - 1
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step + 1), now=now) == step + 1


def test_verify_rejects_old_wrong_and_malformed_codes():
    now = 1_700_000_000
    step = totp.now_step(now)
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 5), now=now) is None
    assert totp.verify(RFC_SECRET, "000000" if totp.code_at(RFC_SECRET, step) != "000000" else "111111", now=now) is None
    assert totp.verify(RFC_SECRET, "12345", now=now) is None
    assert totp.verify(RFC_SECRET, "", now=now) is None


def test_a_code_cannot_be_used_twice():
    now = 1_700_000_000
    step = totp.now_step(now)
    code = totp.code_at(RFC_SECRET, step)
    first = totp.verify(RFC_SECRET, code, now=now)
    assert first == step
    assert totp.verify(RFC_SECRET, code, last_step=first, now=now) is None


def test_spaces_and_dashes_in_the_typed_code_are_ignored():
    now = 1_700_000_000
    code = totp.code_at(RFC_SECRET, totp.now_step(now))
    assert totp.verify(RFC_SECRET, code[:3] + " " + code[3:], now=now) is not None


def test_new_secret_is_base32_and_160_bits():
    s = totp.new_secret()
    assert len(s) == 32 and s == s.upper()
    assert len(totp._key(s)) == 20
    assert totp.new_secret() != totp.new_secret()


def test_otpauth_uri():
    u = totp.uri(RFC_SECRET, "sam@example.com", "Quay watch")
    assert u.startswith("otpauth://totp/Quay%20watch%3Asam%40example.com?")
    assert "secret=" + RFC_SECRET in u and "digits=6" in u and "period=30" in u


def test_recovery_codes():
    codes = totp.new_recovery_codes(10)
    assert len(codes) == 10 and len(set(codes)) == 10
    for c in codes:
        assert len(c) == 23 and c[5] == "-" and c.count("-") == 3
    c = codes[0]
    assert totp.hash_recovery(c) == totp.hash_recovery(c.upper()) == totp.hash_recovery(c.replace("-", " "))
    assert totp.hash_recovery(c) != totp.hash_recovery(codes[1])
