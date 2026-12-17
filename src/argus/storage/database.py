"""SQLite connection handling and schema management."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    host TEXT NOT NULL,
    cpu_percent REAL,
    load1 REAL,
    load5 REAL,
    load15 REAL,
    memory_total_bytes INTEGER,
    memory_available_bytes INTEGER,
    memory_used_bytes INTEGER,
    memory_percent REAL,
    swap_total_bytes INTEGER,
    swap_used_bytes INTEGER,
    swap_percent REAL,
    uptime_seconds REAL,
    disks TEXT NOT NULL,
    network TEXT NOT NULL,
    sensors TEXT NOT NULL,
    errors TEXT NOT NULL,
    synthetic INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_metrics_ts ON metrics (ts);
CREATE INDEX IF NOT EXISTS idx_metrics_host_ts ON metrics (host, ts);

CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    severity TEXT NOT NULL,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    recovered_at TEXT,
    description TEXT NOT NULL DEFAULT '',
    measurements TEXT NOT NULL,
    diagnostics TEXT NOT NULL,
    last_notified_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_incidents_started ON incidents (started_at);
CREATE INDEX IF NOT EXISTS idx_incidents_state ON incidents (state);

CREATE TABLE IF NOT EXISTS incident_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    severity TEXT,
    reason TEXT NOT NULL,
    measurements TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_incident ON incident_events (incident_id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON incident_events (ts);
"""


class StorageError(Exception):
    """Raised when the SQLite store cannot be opened, written, or read."""


class Database:
    """Small wrapper around SQLite with WAL and busy-timeout defaults."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        connection: sqlite3.Connection | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            return connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise StorageError(f"cannot open database {self.path}: {exc}") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            with connection:
                yield connection
        except sqlite3.DatabaseError as exc:
            raise StorageError(f"database operation failed on {self.path}: {exc}") from exc
        finally:
            connection.close()

    def initialize(self) -> None:
        try:
            with self.transaction() as connection:
                connection.executescript(SCHEMA)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except StorageError:
            raise
        except sqlite3.Error as exc:
            raise StorageError(f"cannot initialize database {self.path}: {exc}") from exc

    def integrity_check(self) -> str:
        connection = self.connect()
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            return str(row[0]) if row is not None else "unknown"
        except sqlite3.DatabaseError as exc:
            raise StorageError(f"database integrity check failed on {self.path}: {exc}") from exc
        finally:
            connection.close()
