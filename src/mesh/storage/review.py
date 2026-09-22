import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from mesh.config import settings
from mesh.storage import pdf
from mesh.paths import ensure_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    session_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'discarded', 'superseded')),
    "to" TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    attachments TEXT NOT NULL DEFAULT '[]',
    result TEXT,
    supersedes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    session_id TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('document', 'note')),
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'discarded')),
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    content TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    parent_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

PROPOSAL_COLUMNS = (
    'id, seq, session_id, status, "to", subject, body, note, attachments, result, supersedes, '
    "created_at, updated_at"
)
ARTIFACT_META = "id, seq, session_id, kind, status, title, filename, note, parent_id, created_at, updated_at"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or settings.sessions_db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    _migrate_kinds(conn)
    return conn


def _migrate_kinds(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'artifacts'").fetchone()
    if row and "'resume'" in row["sql"]:
        conn.executescript(
            "ALTER TABLE artifacts RENAME TO artifacts_old;" + _SCHEMA +
            "INSERT INTO artifacts SELECT id, seq, session_id, "
            "CASE kind WHEN 'resume' THEN 'document' ELSE kind END, status, title, filename, content, "
            "note, parent_id, created_at, updated_at FROM artifacts_old; DROP TABLE artifacts_old;"
        )


def _next_seq(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()[0]


def _proposal(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["attachments"] = json.loads(d["attachments"] or "[]")
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d



def add_proposal(
    session_id: str | None,
    to: str,
    subject: str,
    body: str,
    note: str = "",
    attachments: list[str] | None = None,
    supersedes: str | None = None,
    path: Path | None = None,
) -> dict:
    now = _now()
    pid = uuid.uuid4().hex
    with _connect(path) as conn:
        seq = _next_seq(conn, "proposals")
        conn.execute(
            f"INSERT INTO proposals ({PROPOSAL_COLUMNS}) VALUES (?, ?, ?, 'proposed', ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            (pid, seq, session_id, to, subject, body, note, json.dumps(attachments or []), supersedes, now, now),
        )
        if supersedes:
            conn.execute(
                "UPDATE proposals SET status = 'superseded', updated_at = ? WHERE id = ? AND status = 'proposed'",
                (now, supersedes),
            )
        row = conn.execute(f"SELECT {PROPOSAL_COLUMNS} FROM proposals WHERE id = ?", (pid,)).fetchone()
    return _proposal(row)


def get_proposal(pid: str, path: Path | None = None) -> dict | None:
    with _connect(path) as conn:
        row = conn.execute(f"SELECT {PROPOSAL_COLUMNS} FROM proposals WHERE id = ?", (pid,)).fetchone()
    return _proposal(row) if row else None


def list_proposals(limit: int = 200, path: Path | None = None) -> list[dict]:
    with _connect(path) as conn:
        rows = conn.execute(
            f"SELECT {PROPOSAL_COLUMNS} FROM proposals ORDER BY seq DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_proposal(r) for r in rows]


def update_proposal(pid: str, fields: dict, path: Path | None = None) -> dict | None:
    allowed = {"to", "subject", "body", "note", "attachments", "status", "result"}
    sets, values = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key in ("attachments", "result"):
            value = json.dumps(value)
        sets.append(f'"{key}" = ?')
        values.append(value)
    if not sets:
        return get_proposal(pid, path)
    sets.append("updated_at = ?")
    values.append(_now())
    values.append(pid)
    with _connect(path) as conn:
        conn.execute(f"UPDATE proposals SET {', '.join(sets)} WHERE id = ?", values)
    return get_proposal(pid, path)



def _safe_filename(name: str, fallback: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(name).name).strip() or fallback
    return name[:120]


def add_artifact(
    session_id: str | None,
    kind: str,
    title: str,
    filename: str,
    content: str,
    note: str = "",
    parent_id: str | None = None,
    status: str | None = None,
    path: Path | None = None,
) -> dict:
    now = _now()
    aid = uuid.uuid4().hex
    status = status or ("approved" if kind == "note" else "proposed")
    if kind not in ("document", "note"):
        raise ValueError("kind must be document or note")
    filename = _safe_filename(filename, "artifact.txt")
    with _connect(path) as conn:
        seq = _next_seq(conn, "artifacts")
        conn.execute(
            "INSERT INTO artifacts (id, seq, session_id, kind, status, title, filename, content, note, parent_id,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, seq, session_id, kind, status, title, filename, content, note, parent_id, now, now),
        )
    _write_file(aid, filename, content)
    return get_artifact(aid, path)


def _write_file(aid: str, filename: str, content: str) -> Path:
    d = settings.artifacts_dir
    ensure_dir(d)
    p = d / f"{aid}__{filename}"
    p.write_text(content, encoding="utf-8")
    return p


def artifact_path(artifact: dict) -> Path:
    p = settings.artifacts_dir / f"{artifact['id']}__{artifact['filename']}"
    if not p.exists():
        _write_file(artifact["id"], artifact["filename"], artifact["content"])
    return p


def is_tex(artifact: dict) -> bool:
    return artifact["filename"].lower().endswith(".tex")


def pdf_path(artifact: dict) -> Path:
    return settings.artifacts_dir / f"{artifact['id']}__{Path(artifact['filename']).stem}.pdf"


def ensure_pdf(artifact: dict) -> tuple[Path | None, str | None]:
    if not is_tex(artifact):
        return None, "not a LaTeX file"
    src = artifact_path(artifact)
    out = pdf_path(artifact)
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out, None
    err = pdf.compile_tex(artifact["content"], out)
    return (None, err) if err else (out, None)


def attachment_path(artifact: dict) -> tuple[Path | None, str | None]:
    if is_tex(artifact):
        return ensure_pdf(artifact)
    return artifact_path(artifact), None


def pdf_ready(artifact: dict) -> bool:
    if not is_tex(artifact):
        return False
    out = pdf_path(artifact)
    return out.exists() and out.stat().st_mtime >= artifact_path(artifact).stat().st_mtime


def get_artifact(aid: str, path: Path | None = None) -> dict | None:
    with _connect(path) as conn:
        row = conn.execute(f"SELECT {ARTIFACT_META}, content FROM artifacts WHERE id = ?", (aid,)).fetchone()
    return dict(row) if row else None


def list_artifacts(limit: int = 200, path: Path | None = None) -> list[dict]:
    with _connect(path) as conn:
        rows = conn.execute(f"SELECT {ARTIFACT_META} FROM artifacts ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def update_artifact(aid: str, fields: dict, path: Path | None = None) -> dict | None:
    allowed = {"title", "content", "note", "status"}
    sets, values = [], []
    for key, value in fields.items():
        if key in allowed:
            sets.append(f"{key} = ?")
            values.append(value)
    if not sets:
        return get_artifact(aid, path)
    sets.append("updated_at = ?")
    values.append(_now())
    values.append(aid)
    with _connect(path) as conn:
        conn.execute(f"UPDATE artifacts SET {', '.join(sets)} WHERE id = ?", values)
    artifact = get_artifact(aid, path)
    if artifact and "content" in fields:
        _write_file(aid, artifact["filename"], artifact["content"])
        pdf_path(artifact).unlink(missing_ok=True)
    return artifact


def delete_proposal(pid: str, path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("DELETE FROM proposals WHERE id = ?", (pid,))


def delete_artifact(aid: str, path: Path | None = None) -> None:
    a = get_artifact(aid, path)
    with _connect(path) as conn:
        conn.execute("UPDATE artifacts SET parent_id = NULL WHERE parent_id = ?", (aid,))
        conn.execute("DELETE FROM artifacts WHERE id = ?", (aid,))
    if a:
        for f in settings.artifacts_dir.glob(f"{aid}__*"):
            f.unlink(missing_ok=True)


def wipe(path: Path | None = None) -> None:
    with _connect(path) as conn:
        conn.execute("DELETE FROM proposals")
        conn.execute("DELETE FROM artifacts")
    if settings.artifacts_dir.exists():
        for f in settings.artifacts_dir.iterdir():
            f.unlink(missing_ok=True)


def counts(path: Path | None = None) -> dict:
    with _connect(path) as conn:
        emails = conn.execute("SELECT COUNT(*) FROM proposals WHERE status = 'proposed'").fetchone()[0]
        artifacts = conn.execute("SELECT COUNT(*) FROM artifacts WHERE status = 'proposed'").fetchone()[0]
    return {"emails": emails, "artifacts": artifacts}
