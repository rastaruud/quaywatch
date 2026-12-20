"""SQLite storage (thread-safe, WAL mode)."""
import json
import os
import sqlite3
import threading

DB_PATH = os.environ.get("DOCKMON_DB", "data/quaywatch.db")
_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    ext_id TEXT,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sensors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    interval INTEGER NOT NULL DEFAULT 60,
    warn REAL,
    crit REAL,
    enabled INTEGER NOT NULL DEFAULT 1,
    auto INTEGER NOT NULL DEFAULT 0,
    ext_key TEXT,
    status TEXT NOT NULL DEFAULT 'unknown',
    value REAL,
    unit TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    last_check REAL,
    since REAL,
    fails INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS readings (
    sensor_id INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    value REAL,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings ON readings(sensor_id, ts);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    sensor_id INTEGER,
    device_name TEXT,
    sensor_name TEXT,
    old TEXT,
    new TEXT,
    message TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS container_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    host_id INTEGER NOT NULL DEFAULT 0,
    container TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS action_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    sensor_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    used_ts REAL,
    used_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    container TEXT NOT NULL,
    action TEXT NOT NULL,
    days TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
    minute INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_day TEXT NOT NULL DEFAULT '',
    last_result TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS probes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    secret TEXT NOT NULL,
    created REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cev_c ON container_events(container, host_id, ts);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    states TEXT NOT NULL DEFAULT 'down,warning,up',
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS agents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    device_id INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    last_seen REAL,
    report TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    ip TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS maintenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    device_id INTEGER REFERENCES devices(id) ON DELETE CASCADE,   -- NULL = everything
    kind TEXT NOT NULL DEFAULT 'once',                            -- once | weekly
    start_ts REAL,
    end_ts REAL,
    days TEXT NOT NULL DEFAULT '',                                -- weekly: "0,1,2" (Mon=0)
    start_min INTEGER,                                            -- weekly: minutes after midnight (local time)
    end_min INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    auto INTEGER NOT NULL DEFAULT 0                               -- created by Quaywatch itself (e.g. you stopped a container)
);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created REAL NOT NULL,
    last_used REAL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pass_hash TEXT NOT NULL DEFAULT '',                  -- pbkdf2_sha256$...; empty for env/SSO accounts
    role TEXT NOT NULL DEFAULT 'viewer',                 -- admin | operator | viewer
    email TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'local',                -- local | env | oidc
    oidc_id TEXT NOT NULL DEFAULT '',                    -- issuer|subject of a linked SSO identity
    disabled INTEGER NOT NULL DEFAULT 0,
    pending INTEGER NOT NULL DEFAULT 0,                  -- SSO account waiting for approval
    totp_secret TEXT NOT NULL DEFAULT '',
    totp_pending TEXT NOT NULL DEFAULT '',
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    totp_last INTEGER NOT NULL DEFAULT 0,                -- last accepted 30 s step (replay protection)
    recovery TEXT NOT NULL DEFAULT '[]',                 -- sha256 hashes of unused recovery codes
    prefs TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL DEFAULT 0,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS passkeys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cred_id TEXT NOT NULL UNIQUE,                        -- base64url credential id
    public_key TEXT NOT NULL,                            -- base64url COSE key
    sign_count INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL DEFAULT 'Passkey',
    transports TEXT NOT NULL DEFAULT '',
    synced INTEGER NOT NULL DEFAULT 0,                   -- backed up / synced by the platform (iCloud, Google, ...)
    aaguid TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL DEFAULT 0,
    last_used REAL
);
CREATE INDEX IF NOT EXISTS idx_passkeys_user ON passkeys(user_id);
CREATE TABLE IF NOT EXISTS alert_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    scope TEXT NOT NULL DEFAULT 'all',                   -- all | device | tag | stack | type
    scope_value TEXT NOT NULL DEFAULT '',
    states TEXT NOT NULL DEFAULT 'down,warning,up',
    recipients TEXT NOT NULL DEFAULT '',
    delay_min INTEGER NOT NULL DEFAULT 0,                -- only mail when the problem lasts this long
    cooldown_min INTEGER NOT NULL DEFAULT 0,             -- at most one mail per sensor in this time
    escalate_min INTEGER NOT NULL DEFAULT 0,             -- still down + not acknowledged after this long: mail escalate_to
    escalate_to TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS hosts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'tcp',                    -- tcp (TLS) | ssh
    address TEXT NOT NULL DEFAULT '',
    tls INTEGER NOT NULL DEFAULT 1,
    ssh_user TEXT NOT NULL DEFAULT 'root',
    ssh_port INTEGER NOT NULL DEFAULT 22,
    ssh_proxy TEXT NOT NULL DEFAULT '',                  -- host:port of a TLS 1.3 front for SSH (optional)
    ssh_sni TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS hooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    container TEXT NOT NULL,
    host_id INTEGER,
    action TEXT NOT NULL DEFAULT 'restart',
    created REAL NOT NULL DEFAULT 0,
    last_used REAL
);
CREATE TABLE IF NOT EXISTS push_subs (                 -- browsers/phones that get alerts through Web Push
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    ua TEXT NOT NULL DEFAULT '',
    who TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    last_ok REAL,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS heartbeats (
    sensor_id INTEGER PRIMARY KEY REFERENCES sensors(id) ON DELETE CASCADE,
    last_ts REAL NOT NULL,
    fail INTEGER NOT NULL DEFAULT 0,
    msg TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS incident_notes (          -- what happened and what fixed it, per sensor
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor_id INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    who TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes ON incident_notes(sensor_id, ts);
CREATE TABLE IF NOT EXISTS avail_monthly (          -- availability per sensor and month, kept when the raw readings are purged
    sensor_id INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ym TEXT NOT NULL,                                    -- 'YYYY-MM' in local time
    a INTEGER NOT NULL DEFAULT 0,                        -- checks that were not 'down'
    n INTEGER NOT NULL DEFAULT 0,                        -- all checks
    PRIMARY KEY (sensor_id, ym)
);
CREATE TABLE IF NOT EXISTS readings_hourly (
    sensor_id INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    v REAL, vmax REAL, v2 REAL, r INTEGER NOT NULL DEFAULT 0, n INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (sensor_id, ts)
);
"""


def _cols(table):
    return {r["name"] for r in _conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate():
    """Add columns introduced after the first release (keeps existing data)."""
    if "url" not in _cols("devices"):
        _conn.execute("ALTER TABLE devices ADD COLUMN url TEXT NOT NULL DEFAULT ''")
    if "url_auto" not in _cols("devices"):
        _conn.execute("ALTER TABLE devices ADD COLUMN url_auto INTEGER NOT NULL DEFAULT 1")
    for col, ddl in (("tags", "TEXT NOT NULL DEFAULT ''"), ("grp", "TEXT NOT NULL DEFAULT ''"),
                     ("autorestart", "INTEGER NOT NULL DEFAULT 0"), ("ar_max", "INTEGER NOT NULL DEFAULT 3"),
                     ("ar_delay", "INTEGER NOT NULL DEFAULT 60")):
        if col not in _cols("devices"):
            _conn.execute(f"ALTER TABLE devices ADD COLUMN {col} {ddl}")
    if "value2" not in _cols("readings"):
        _conn.execute("ALTER TABLE readings ADD COLUMN value2 REAL")
    for col, ddl in (("host_id", "INTEGER"), ("parent_id", "INTEGER"), ("public", "INTEGER NOT NULL DEFAULT 0"),
                     ("auto_update", "TEXT NOT NULL DEFAULT ''"),
                     ("parent_ids", "TEXT NOT NULL DEFAULT ''")):
        if col not in _cols("devices"):
            _conn.execute(f"ALTER TABLE devices ADD COLUMN {col} {ddl}")
    for col, ddl in (("ack_by", "TEXT NOT NULL DEFAULT ''"), ("ack_ts", "REAL"), ("ack_note", "TEXT NOT NULL DEFAULT ''"), ("snooze_until", "REAL"),
                     ("runbook", "TEXT NOT NULL DEFAULT ''"), ("flap_limit", "INTEGER")):
        if col not in _cols("sensors"):
            _conn.execute(f"ALTER TABLE sensors ADD COLUMN {col} {ddl}")
    for col, ddl in (("user_id", "INTEGER"), ("ua", "TEXT NOT NULL DEFAULT ''"), ("last_seen", "REAL")):
        if col not in _cols("sessions"):
            _conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} {ddl}")
    if "token_enc" not in _cols("agents"):
        _conn.execute("ALTER TABLE agents ADD COLUMN token_enc TEXT NOT NULL DEFAULT ''")
    for col, ddl in (("expires", "REAL"), ("ip_allow", "TEXT NOT NULL DEFAULT ''"), ("scope", "TEXT NOT NULL DEFAULT 'read'")):
        if col not in _cols("api_keys"):
            _conn.execute(f"ALTER TABLE api_keys ADD COLUMN {col} {ddl}")


def init(path=None):
    global _conn, DB_PATH
    if path:
        DB_PATH = path
    d = os.path.dirname(DB_PATH)
    if d:
        os.makedirs(d, exist_ok=True)
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        _migrate()


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, args).fetchall()]


def one(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        cur = _conn.execute(sql, args)
        return cur.lastrowid


def parse_cfg(row):
    if row is None:
        return None
    try:
        row["config"] = json.loads(row.get("config") or "{}")
    except ValueError:
        row["config"] = {}
    return row


def backup_to(path):
    """Consistent copy of the live database (SQLite online backup API)."""
    with _lock:
        dest = sqlite3.connect(path)
        try:
            _conn.backup(dest)
        finally:
            dest.close()
