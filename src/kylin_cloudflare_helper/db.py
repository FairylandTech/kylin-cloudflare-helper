import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id        TEXT PRIMARY KEY,
    cf_token_id    TEXT,
    cf_token_value TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS domains (
    domain       TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(user_id),
    zone_id      TEXT NOT NULL UNIQUE,
    status       TEXT,
    name_servers TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_domains_user ON domains(user_id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _domain_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["name_servers"] = json.loads(d["name_servers"]) if d["name_servers"] else []
    return d


class Database:
    """Thin synchronous SQLite store. All access is serialized with a lock."""

    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- users -------------------------------------------------------------

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def ensure_user(self, user_id: str) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO users (user_id, created_at, updated_at) VALUES (?, ?, ?)",
                (user_id, now, now),
            )

    def set_user_token(self, user_id: str, token_id: str | None, token_value: str | None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE users SET cf_token_id = ?, cf_token_value = ?, updated_at = ? WHERE user_id = ?",
                (token_id, token_value, _now(), user_id),
            )

    # ---- domains -----------------------------------------------------------

    def list_domains(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM domains WHERE user_id = ? ORDER BY created_at, domain", (user_id,)
            ).fetchall()
        return [_domain_row(r) for r in rows]

    def get_domain(self, domain: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM domains WHERE domain = ?", (domain,)).fetchone()
        return _domain_row(row) if row else None

    def add_domain(self, user_id: str, domain: str, zone_id: str, status: str | None, name_servers: list[str]) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO domains (domain, user_id, zone_id, status, name_servers, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (domain, user_id, zone_id, status, json.dumps(name_servers), now, now),
            )

    def update_domain(self, domain: str, status: str | None, name_servers: list[str]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE domains SET status = ?, name_servers = ?, updated_at = ? WHERE domain = ?",
                (status, json.dumps(name_servers), _now(), domain),
            )

    def delete_domain(self, domain: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM domains WHERE domain = ?", (domain,))
