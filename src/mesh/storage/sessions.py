"""
Conversation persistence: one row per session (a voice conversation or a
typed chat in the console), one row per message. Plain sqlite3, one
connection per call - traffic is a single user typing or talking, and
every caller wraps these in asyncio.to_thread so the event loop never
blocks on disk.

Soft delete: DELETE from the console sets deleted_at. Sessions stay in the
trash for session_trash_retention_days and can be restored. Permanent
purge (manual or expiry) removes rows and attachment files. Active-session
APIs ignore trash entries so a mid-turn delete cannot keep writing into a
deleted chat (the next turn opens a new session instead).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mesh.config import settings

TITLE_MAX_CHARS = 60
# Cap bulk restore/purge sizes so a runaway client cannot lock the DB for long.
MAX_TRASH_BATCH = 200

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


def _parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _retention_days() -> int:
    return max(1, int(settings.session_trash_retention_days))


def _cutoff_iso() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=_retention_days())).isoformat(
        timespec="seconds"
    )


def _purge_after(deleted_at: str) -> str:
    return (_parse_iso(deleted_at) + timedelta(days=_retention_days())).isoformat(
        timespec="seconds"
    )


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or settings.sessions_db_path
    conn = sqlite3.connect(db_path, timeout=30)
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
    if "deleted_at" not in session_columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN deleted_at TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS sessions_deleted_at ON sessions(deleted_at)"
    )
    return conn


def _attachment_paths_for_sessions(conn: sqlite3.Connection, session_ids: list[str]) -> list[Path]:
    if not session_ids:
        return []
    placeholders = ",".join("?" * len(session_ids))
    rows = conn.execute(
        f"SELECT attachments FROM messages WHERE session_id IN ({placeholders}) "
        "AND attachments IS NOT NULL",
        session_ids,
    ).fetchall()
    paths: list[Path] = []
    for row in rows:
        for att in json.loads(row["attachments"] or "[]"):
            att_id = att.get("id", "")
            if not att_id:
                continue
            paths.extend(settings.uploads_dir.glob(f"{att_id}__*"))
    return paths


def _hard_delete_session_ids(conn: sqlite3.Connection, session_ids: list[str]) -> list[Path]:
    """Delete session + message rows. Returns upload paths to unlink after commit."""
    if not session_ids:
        return []
    paths = _attachment_paths_for_sessions(conn, session_ids)
    placeholders = ",".join("?" * len(session_ids))
    conn.execute(f"DELETE FROM messages WHERE session_id IN ({placeholders})", session_ids)
    conn.execute(f"DELETE FROM sessions WHERE id IN ({placeholders})", session_ids)
    return paths


def _unlink_paths(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def purge_expired_sessions(path: Path | None = None) -> int:
    """Hard-delete trash older than the retention window. Safe to call often."""
    cutoff = _cutoff_iso()
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT id FROM sessions WHERE deleted_at IS NOT NULL AND deleted_at <= ?",
            (cutoff,),
        ).fetchall()
        ids = [row["id"] for row in rows]
        paths = _hard_delete_session_ids(conn, ids)
        conn.commit()
    _unlink_paths(paths)
    return len(ids)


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
) -> bool:
    """Append a message. Returns False if the session is missing or in the trash
    (in-flight turns after delete must not mutate trash contents)."""
    now = _now()
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT deleted_at FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None or row["deleted_at"] is not None:
            conn.commit()
            return False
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
        conn.commit()
    return True


def _title_from(text: str) -> str:
    title = " ".join(text.split())
    if len(title) > TITLE_MAX_CHARS:
        title = title[: TITLE_MAX_CHARS - 1].rstrip() + "…"
    return title


def set_title(session_id: str, title: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute(
            "UPDATE sessions SET title = ?, title_auto = 1 "
            "WHERE id = ? AND deleted_at IS NULL",
            (_title_from(title), session_id),
        )


def sessions_needing_titles(limit: int = 50, path: Path | None = None) -> list[str]:
    with _connect(path) as conn:
        rows = conn.execute(
            """
            SELECT s.id FROM sessions s
            WHERE s.deleted_at IS NULL
              AND s.title_auto = 0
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
        conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ? AND deleted_at IS NULL",
            (_now(), session_id),
        )


def soft_delete_session(session_id: str, path: Path | None = None) -> bool:
    """Move a live session into the trash. Idempotent if already deleted.
    Returns True if the session exists (deleted now or already in trash)."""
    purge_expired_sessions(path)
    now = _now()
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT deleted_at FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            conn.commit()
            return False
        if row["deleted_at"] is None:
            conn.execute(
                "UPDATE sessions SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (now, session_id),
            )
        conn.commit()
    return True


def delete_session(session_id: str, path: Path | None = None) -> None:
    """Backward-compatible name used by the console DELETE route → soft delete."""
    soft_delete_session(session_id, path)


def restore_sessions(session_ids: list[str], path: Path | None = None) -> dict:
    """Restore soft-deleted sessions that are still within the retention window."""
    requested = _normalize_ids(session_ids)
    restored: list[str] = []
    missing: list[str] = []
    expired: list[str] = []
    not_deleted: list[str] = []
    empty = {
        "restored": restored,
        "missing": missing,
        "expired": expired,
        "not_deleted": not_deleted,
        "retention_days": _retention_days(),
    }
    if not requested:
        return empty

    # Drop anything already past retention before we try to revive it.
    purge_expired_sessions(path)
    cutoff = _cutoff_iso()
    expired_now: list[str] = []
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for session_id in requested:
            row = conn.execute(
                "SELECT deleted_at FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None:
                missing.append(session_id)
                continue
            deleted_at = row["deleted_at"]
            if deleted_at is None:
                not_deleted.append(session_id)
                continue
            if deleted_at <= cutoff:
                expired_now.append(session_id)
                continue
            conn.execute(
                "UPDATE sessions SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                (session_id,),
            )
            if conn.execute("SELECT changes()").fetchone()[0]:
                restored.append(session_id)
            else:
                # Lost a race to a concurrent purge.
                missing.append(session_id)
        paths = _hard_delete_session_ids(conn, expired_now)
        conn.commit()
    _unlink_paths(paths)
    expired.extend(expired_now)
    return {
        "restored": restored,
        "missing": missing,
        "expired": expired,
        "not_deleted": not_deleted,
        "retention_days": _retention_days(),
    }


def purge_sessions(session_ids: list[str], path: Path | None = None) -> dict:
    """Permanently delete selected trash items (ignores live sessions)."""
    requested = _normalize_ids(session_ids)
    purged: list[str] = []
    skipped: list[str] = []
    if not requested:
        return {"purged": purged, "skipped": skipped}

    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        to_purge: list[str] = []
        for session_id in requested:
            row = conn.execute(
                "SELECT deleted_at FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None or row["deleted_at"] is None:
                skipped.append(session_id)
                continue
            to_purge.append(session_id)
        paths = _hard_delete_session_ids(conn, to_purge)
        conn.commit()
    _unlink_paths(paths)
    purged.extend(to_purge)
    return {"purged": purged, "skipped": skipped}


def _normalize_ids(session_ids: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in session_ids:
        session_id = (raw or "").strip()
        if not session_id or session_id in seen:
            continue
        seen.add(session_id)
        out.append(session_id)
        if len(out) >= MAX_TRASH_BATCH:
            break
    return out


def list_sessions(limit: int = 50, path: Path | None = None) -> list[dict]:
    """Most recently active first. Sessions with no messages yet (a chat
    that was opened and abandoned) are left out so they don't litter the
    sidebar. Soft-deleted sessions are excluded."""
    purge_expired_sessions(path)
    with _connect(path) as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.source, s.title, s.started_at, s.updated_at, s.ended_at,
                   COUNT(m.id) AS message_count
            FROM sessions s
            JOIN messages m ON m.session_id = s.id
            WHERE s.deleted_at IS NULL
            GROUP BY s.id
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_deleted_sessions(limit: int = 100, path: Path | None = None) -> list[dict]:
    """Trash contents, newest deletions first. Purges expired rows first."""
    purge_expired_sessions(path)
    with _connect(path) as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.source, s.title, s.started_at, s.updated_at, s.ended_at,
                   s.deleted_at, COUNT(m.id) AS message_count
            FROM sessions s
            LEFT JOIN messages m ON m.session_id = s.id
            WHERE s.deleted_at IS NOT NULL
            GROUP BY s.id
            ORDER BY s.deleted_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        deleted_at = item["deleted_at"]
        item["purge_after"] = _purge_after(deleted_at) if deleted_at else None
        item["retention_days"] = _retention_days()
        result.append(item)
    return result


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
    """Hard-wipe every session including trash (Settings → Delete everything)."""
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT attachments FROM messages WHERE attachments IS NOT NULL"
        ).fetchall()
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM sessions")
        conn.commit()
    paths: list[Path] = []
    for row in rows:
        for att in json.loads(row["attachments"] or "[]"):
            att_id = att.get("id", "")
            if att_id:
                paths.extend(settings.uploads_dir.glob(f"{att_id}__*"))
    _unlink_paths(paths)


def session_exists(session_id: str, path: Path | None = None) -> bool:
    """True only for live (non-trash) sessions — drives turn adoption / voice join."""
    with _connect(path) as conn:
        return (
            conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? AND deleted_at IS NULL",
                (session_id,),
            ).fetchone()
            is not None
        )
