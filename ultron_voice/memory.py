"""Persistent conversation memory for Ultron Voice.

SQLite in WAL mode at a shared runtime path so Hermes, Ultron and the voice
console can read the same history. No credentials, audio or secrets are stored
here: only text turns and bounded metadata.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

ROLES = ("system", "user", "assistant", "tool")
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_DB = Path(os.environ.get(
    "ULTRON_VOICE_MEMORY_DB",
    r"E:\IA LOCAL\workspace\runtime\ultron_voice\memory.sqlite3",
))


class MemoryError(RuntimeError):
    pass


def default_db_path() -> Path:
    return DEFAULT_DB


class ConversationStore:
    """Thread-safe, process-safe store; every write is committed atomically."""

    def __init__(self, path: str | os.PathLike[str] | None = None, *, max_content: int = 20000):
        self.path = Path(path) if path is not None else default_db_path()
        self.max_content = max_content
        self._lock = threading.Lock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(self.path), timeout=10, check_same_thread=False)
        except (OSError, sqlite3.Error) as exc:
            raise MemoryError("MEMORY_STORAGE_UNAVAILABLE") from exc
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions(
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    meta TEXT
                );
                CREATE TABLE IF NOT EXISTS messages(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    model TEXT,
                    latency_ms REAL,
                    created_at TEXT NOT NULL,
                    meta TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON messages(session_id, id);
                CREATE INDEX IF NOT EXISTS idx_sessions_updated
                    ON sessions(updated_at DESC);
                """
            )
            self._db.commit()
        except sqlite3.Error as exc:
            self._db.close()
            raise MemoryError("MEMORY_SCHEMA_FAILED") from exc

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @staticmethod
    def _now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _check_session(self, session_id: str) -> None:
        if not isinstance(session_id, str) or not _SESSION_ID.match(session_id):
            raise ValueError("MEMORY_INVALID_SESSION_ID")

    def new_session(self, title: str | None = None, *, meta: dict | None = None,
                    session_id: str | None = None) -> str:
        sid = session_id or uuid.uuid4().hex
        self._check_session(sid)
        if title is not None and (not isinstance(title, str) or len(title) > 200):
            raise ValueError("MEMORY_INVALID_TITLE")
        now = self._now()
        with self._lock:
            try:
                self._db.execute(
                    "INSERT INTO sessions(id,title,created_at,updated_at,meta) VALUES(?,?,?,?,?)",
                    (sid, title, now, now, _dump_meta(meta)),
                )
                self._db.commit()
            except sqlite3.IntegrityError as exc:
                raise MemoryError("MEMORY_SESSION_EXISTS") from exc
            except sqlite3.Error as exc:
                raise MemoryError("MEMORY_WRITE_FAILED") from exc
        return sid

    def append(self, session_id: str, role: str, content: str, *,
               model: str | None = None, latency_ms: float | None = None,
               meta: dict | None = None) -> int:
        self._check_session(session_id)
        if role not in ROLES:
            raise ValueError("MEMORY_INVALID_ROLE")
        if not isinstance(content, str) or not content.strip() or len(content) > self.max_content:
            raise ValueError("MEMORY_INVALID_CONTENT")
        if model is not None and (not isinstance(model, str) or len(model) > 120):
            raise ValueError("MEMORY_INVALID_MODEL")
        if latency_ms is not None and (not isinstance(latency_ms, (int, float)) or latency_ms < 0):
            raise ValueError("MEMORY_INVALID_LATENCY")
        now = self._now()
        with self._lock:
            try:
                cur = self._db.execute(
                    "INSERT INTO messages(session_id,role,content,model,latency_ms,created_at,meta)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (session_id, role, content, model, latency_ms, now, _dump_meta(meta)),
                )
                self._db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))
                self._db.commit()
            except sqlite3.IntegrityError as exc:
                raise MemoryError("MEMORY_UNKNOWN_SESSION") from exc
            except sqlite3.Error as exc:
                raise MemoryError("MEMORY_WRITE_FAILED") from exc
            return int(cur.lastrowid)

    def history(self, session_id: str, *, limit: int = 20,
                max_chars: int = 6000, roles: tuple[str, ...] | None = None) -> list[dict]:
        self._check_session(session_id)
        if not 1 <= limit <= 200 or not 1 <= max_chars <= 5_000_000:
            raise ValueError("MEMORY_INVALID_LIMIT")
        if roles and any(r not in ROLES for r in roles):
            raise ValueError("MEMORY_INVALID_ROLE")
        sql = ("SELECT id,role,content,model,latency_ms,created_at,meta FROM messages"
               " WHERE session_id=?")
        params: list = [session_id]
        if roles:
            sql += " AND role IN (" + ",".join("?" for _ in roles) + ")"
            params.extend(roles)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            try:
                rows = self._db.execute(sql, params).fetchall()
            except sqlite3.Error as exc:
                raise MemoryError("MEMORY_READ_FAILED") from exc
        chosen: list[dict] = []
        total = 0
        for row in rows:  # newest first, keep the most recent that fits
            content = row["content"]
            if total + len(content) > max_chars and chosen:
                break
            chosen.append({
                "id": row["id"], "role": row["role"], "content": content[:max_chars],
                "model": row["model"], "latency_ms": row["latency_ms"],
                "created_at": row["created_at"],
                "meta": json.loads(row["meta"]) if row["meta"] else None,
            })
            total += len(content)
        return list(reversed(chosen))

    def messages(self, session_id: str, *, limit: int = 200) -> list[dict]:
        return self.history(session_id, limit=limit, max_chars=5_000_000)

    def session_exists(self, session_id: str) -> bool:
        self._check_session(session_id)
        with self._lock:
            row = self._db.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone()
        return row is not None

    def sessions(self, *, limit: int = 50) -> list[dict]:
        if not 1 <= limit <= 500:
            raise ValueError("MEMORY_INVALID_LIMIT")
        with self._lock:
            try:
                rows = self._db.execute(
                    "SELECT s.id,s.title,s.created_at,s.updated_at,"
                    " (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS turns"
                    " FROM sessions s ORDER BY s.updated_at DESC LIMIT ?", (limit,),
                ).fetchall()
            except sqlite3.Error as exc:
                raise MemoryError("MEMORY_READ_FAILED") from exc
        return [dict(row) for row in rows]

    def delete_session(self, session_id: str) -> bool:
        self._check_session(session_id)
        with self._lock:
            cur = self._db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._db.commit()
            return cur.rowcount > 0


def _dump_meta(meta: dict | None) -> str | None:
    if meta is None:
        return None
    if not isinstance(meta, dict):
        raise ValueError("MEMORY_INVALID_META")
    text = json.dumps(meta, ensure_ascii=False, sort_keys=True)
    if len(text) > 4000:
        raise ValueError("MEMORY_META_TOO_LARGE")
    return text


__all__ = ["ConversationStore", "MemoryError", "ROLES", "default_db_path"]
