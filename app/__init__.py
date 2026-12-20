"""Quaywatch.

Settings are written without a prefix in docker-compose.yml (NAME, USER, PASS, EXCLUDE ...).  Internally the code reads
them as DOCKMON_<NAME> (the spelling of older setups, which still works); the plain name wins if both are set.
Only the names listed below are read from the plain environment, so unrelated variables (PATH, HOME, HOSTNAME ...)
can never change a setting.  This file runs first because it is the package's __init__.
"""
import os

PLAIN = (
    "NAME", "TAGLINE", "ACCENT", "LOGO_URL", "USER", "PASS", "PASS_HASH", "EXCLUDE", "RETENTION_DAYS", "HISTORY_DAYS",
    "AUTODISCOVER", "IMAGE_CHECK", "IMAGE_CHECK_SKIP", "CONFIG_FILE", "EXPORT_DIR", "DOCKER_EVENTS", "EXEC", "READONLY", "TRUSTED_PROXIES", "AGENT_MTLS",
    "MAIL_MAX_PER_HOUR", "SESSION_HOURS", "FAIL_RETRIES", "INTERVAL", "DISKS", "EXTRAS",
    "TLS_CERT", "TLS_KEY", "TLS_CLIENT_CA", "TLS_MIN", "DB", "UPDATE_CHECK", "UPDATE_REPO",
)

for _k in PLAIN:                                   # plain name -> the spelling the code reads
    if os.environ.get(_k):
        os.environ["DOCKMON_" + _k] = os.environ[_k]
