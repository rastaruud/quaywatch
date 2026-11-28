from app import passhash


def test_roundtrip():
    h = passhash.make("correct horse", iterations=2000)
    assert h.startswith("pbkdf2_sha256$2000$")
    assert passhash.verify("correct horse", h)
    assert not passhash.verify("correct horsE", h)
    assert not passhash.verify("", h)


def test_salt_makes_every_hash_different():
    assert passhash.make("x", iterations=2000) != passhash.make("x", iterations=2000)


def test_garbage_and_foreign_hashes_are_rejected_not_crashing():
    for bad in ("", "plain", "a$b$c", "md5$1$2$3", "pbkdf2_sha256$abc$AA$AA", "pbkdf2_sha256$10$AA$AA", "pbkdf2_sha256$99999999$AA$AA"):
        assert passhash.verify("x", bad) is False


def test_tampered_hash_fails():
    h = passhash.make("secret-pass", iterations=2000)
    algo, it, salt, dk = h.split("$")
    assert not passhash.verify("secret-pass", "$".join([algo, it, salt, dk[:-4] + "AAAA"]))
