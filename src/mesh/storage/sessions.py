"""
Conversation persistence: one row per session (a voice conversation or a
typed chat in the console), one row per message. Plain sqlite3, one
connection per call - traffic is a single user typing or talking, and
every caller wraps these in asyncio.to_thread so the event loop never
blocks on disk.
"""
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from mesh.config import settings

TITLE_MAX_CHARS = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('voice', 'text')),
    title TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, seq);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or settings.sessions_db_path
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    return conn


def create_session(source: str, path: Path | None = None) -> str:
    session_id = str(uuid.uuid4())
    now = _now()
    with _connect(path) as conn:
        conn.execute(
            "INSERT INTO sessions (id, source, started_at, updated_at) VALUES (?, ?, ?, ?)",
            (session_id, source, now, now),
        )
    return session_id


def append_message(session_id: str, role: str, text: str, path: Path | None = None) -> None:
    now = _now()
    with _connect(path) as conn:
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO messages (session_id, seq, role, text, created_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, seq, role, text, now),
        )
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        # The first thing the user said becomes the title, like every chat
        # app's sidebar - no extra model call to summarize.
        if role == "user":
            conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ? AND title = ''",
                (_title_from(text), session_id),
            )


def _title_from(text: str) -> str:
    title = " ".join(text.split())
    if len(title) > TITLE_MAX_CHARS:
        title = title[: TITLE_MAX_CHARS - 1].rstrip() + "…"
    return title


def end_session(session_id: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (_now(), session_id))


def delete_session(session_id: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


def list_sessions(limit: int = 50, path: Path | None = None) -> list[dict]:
    """Most recently active first. Sessions with no messages yet (a chat
    that was opened and abandoned) are left out so they don't litter the
    sidebar."""
    with _connect(path) as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.source, s.title, s.started_at, s.updated_at, s.ended_at,
                   COUNT(m.id) AS message_count
            FROM sessions s
            JOIN messages m ON m.session_id = s.id
            GROUP BY s.id
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_messages(session_id: str, path: Path | None = None) -> list[dict]:
    with _connect(path) as conn:
        rows = conn.execute(
            "SELECT role, text, created_at FROM messages WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def session_exists(session_id: str, path: Path | None = None) -> bool:
    with _connect(path) as conn:
        return conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None
