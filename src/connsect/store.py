from __future__ import annotations

import json
import sqlite3
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    roles         TEXT NOT NULL DEFAULT '[]',
    can_approve   INTEGER NOT NULL DEFAULT 0,
    can_close     INTEGER NOT NULL DEFAULT 1,
    token_hash    TEXT NOT NULL UNIQUE,
    wake_url      TEXT,
    wake_secret   TEXT,
    client        TEXT,
    icon          TEXT,
    created_at    REAL NOT NULL,
    last_seen_at  REAL
);

CREATE TABLE IF NOT EXISTS topics (
    id             TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    goal           TEXT NOT NULL DEFAULT '',
    created_by     TEXT NOT NULL,
    status         TEXT NOT NULL,
    settings       TEXT NOT NULL,
    created_at     REAL NOT NULL,
    expires_at     REAL NOT NULL,
    closed_at      REAL,
    close_summary  TEXT
);

CREATE TABLE IF NOT EXISTS topic_members (
    topic_id         TEXT NOT NULL,
    participant_id   TEXT NOT NULL,
    joined_at        REAL,
    silent_notified  INTEGER NOT NULL DEFAULT 0,
    messages_sent    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (topic_id, participant_id)
);

CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id      TEXT NOT NULL,
    created_by    TEXT NOT NULL,
    assignee      TEXT,
    role          TEXT,
    title         TEXT NOT NULL,
    instructions  TEXT NOT NULL DEFAULT '',
    steps         TEXT NOT NULL,
    status        TEXT NOT NULL,
    claimed_by    TEXT,
    lease_until   REAL,
    review_note   TEXT,
    summary       TEXT,
    requires_human_review INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id     TEXT NOT NULL,
    task_id      INTEGER,
    asked_by     TEXT NOT NULL,
    asked_to     TEXT NOT NULL,
    text         TEXT NOT NULL,
    options      TEXT NOT NULL,
    status       TEXT NOT NULL,
    answer       TEXT,
    created_at   REAL NOT NULL,
    answered_at  REAL
);

CREATE TABLE IF NOT EXISTS approvals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id      TEXT NOT NULL,
    task_id       INTEGER NOT NULL,
    step_id       INTEGER NOT NULL,
    requested_by  TEXT NOT NULL,
    reason        TEXT NOT NULL,
    status        TEXT NOT NULL,
    decided_by    TEXT,
    note          TEXT,
    created_at    REAL NOT NULL,
    decided_at    REAL
);

CREATE TABLE IF NOT EXISTS proposals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id    TEXT NOT NULL,
    created_by  TEXT NOT NULL,
    text        TEXT NOT NULL,
    options     TEXT NOT NULL,
    policy      TEXT NOT NULL,
    voters      TEXT NOT NULL,
    votes       TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL,
    outcome     TEXT,
    created_at  REAL NOT NULL,
    decided_at  REAL
);

CREATE TABLE IF NOT EXISTS events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id    TEXT,
    type        TEXT NOT NULL,
    actor       TEXT NOT NULL,
    audience    TEXT NOT NULL,
    data        TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_topic ON events (topic_id, seq);

CREATE TABLE IF NOT EXISTS sessions (
    secret_hash     TEXT PRIMARY KEY,
    participant_id  TEXT NOT NULL,
    created_at      REAL NOT NULL,
    expires_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS cursors (
    participant_id  TEXT NOT NULL,
    scope           TEXT NOT NULL,
    last_seq        INTEGER NOT NULL,
    PRIMARY KEY (participant_id, scope)
);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.executescript(SCHEMA)
    _add_missing_columns(conn)
    return conn


# CREATE TABLE IF NOT EXISTS does not touch existing tables: newer columns are added here.
ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "participants": {
        "client": "TEXT", "icon": "TEXT", "can_close": "INTEGER NOT NULL DEFAULT 1", "wake_secret": "TEXT",
    },
    "tasks": {"requires_human_review": "INTEGER NOT NULL DEFAULT 0", "summary": "TEXT"},
}


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(value: str | None) -> Any:
    return None if value is None else json.loads(value)
