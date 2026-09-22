"""
Conversation persistence: one row per session (a voice conversation or a
typed chat in the console), one row per message. Plain sqlite3, one
connection per call - traffic is a single user typing or talking, and
every caller wraps these in asyncio.to_thread so the event loop never
blocks on disk.
"""
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from mesh.config import settings
from mesh.paths import ensure_dir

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
    ensure_dir(db_path.parent)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    if "attachments" not in columns:
        conn.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
    session_columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    if "title_auto" not in session_columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN title_auto INTEGER NOT NULL DEFAULT 0")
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


def append_message(
    session_id: str,
    role: str,
    text: str,
    path: Path | None = None,
    attachments: list[dict] | None = None,
) -> None:
    now = _now()
    with _connect(path) as conn:
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO messages (session_id, seq, role, text, created_at, attachments)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, seq, role, text, now, json.dumps(attachments) if attachments else None),
        )
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        # The first thing the user said becomes the title, like every chat
        # app's sidebar - no extra model call to summarize.
        if role == "user":
            title = text or ", ".join(a["name"] for a in attachments or [])
            conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ? AND title = ''",
                (_title_from(title), session_id),
            )


def _title_from(text: str) -> str:
    title = " ".join(text.split())
    if len(title) > TITLE_MAX_CHARS:
        title = title[: TITLE_MAX_CHARS - 1].rstrip() + "…"
    return title


def set_title(session_id: str, title: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute(
            "UPDATE sessions SET title = ?, title_auto = 1 WHERE id = ?",
            (_title_from(title), session_id),
        )


def sessions_needing_titles(limit: int = 50, path: Path | None = None) -> list[str]:
    with _connect(path) as conn:
        rows = conn.execute(
            """
            SELECT s.id FROM sessions s
            WHERE s.title_auto = 0
              AND (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role = 'assistant') >= 1
              AND (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role = 'user') >= 1
            ORDER BY s.updated_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [row["id"] for row in rows]


def first_exchange(session_id: str, path: Path | None = None) -> tuple[str, str] | None:
    with _connect(path) as conn:
        user = conn.execute(
            "SELECT text FROM messages WHERE session_id = ? AND role = 'user' ORDER BY seq LIMIT 1",
            (session_id,),
        ).fetchone()
        assistant = conn.execute(
            "SELECT text FROM messages WHERE session_id = ? AND role = 'assistant' ORDER BY seq LIMIT 1",
            (session_id,),
        ).fetchone()
    if user is None or assistant is None:
        return None
    return user["text"], assistant["text"]


def has_auto_title(session_id: str, path: Path | None = None) -> bool:
    with _connect(path) as conn:
        row = conn.execute("SELECT title_auto FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return bool(row and row["title_auto"])


def end_session(session_id: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (_now(), session_id))


def delete_session(session_id: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        rows = conn.execute(
            "SELECT attachments FROM messages WHERE session_id = ? AND attachments IS NOT NULL", (session_id,)
        ).fetchall()
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    for row in rows:
        for att in json.loads(row["attachments"] or "[]"):
            for f in settings.uploads_dir.glob(f"{att.get('id', '')}__*"):
                f.unlink(missing_ok=True)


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
            "SELECT role, text, created_at, attachments FROM messages WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
    return [
        {**dict(row), "attachments": json.loads(row["attachments"]) if row["attachments"] else []}
        for row in rows
    ]


def wipe(path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM sessions")


def session_exists(session_id: str, path: Path | None = None) -> bool:
    with _connect(path) as conn:
        return conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None
