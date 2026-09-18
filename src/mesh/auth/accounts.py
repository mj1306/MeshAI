"""
Local Mesh accounts: username/password and/or Google (`sub`) in SQLite.

Password accounts and Google accounts share the same users table and Mesh
session tokens. Google identity is keyed by `google_sub` only — never by
email auto-link (that would enable account takeover if someone registered
a password account with your email, then signed in with Google).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,32}$")
MIN_PASSWORD_LEN = 8
SESSION_DAYS = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_salt BLOB,
    password_hash BLOB,
    google_sub TEXT UNIQUE,
    email TEXT,
    picture_url TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_sessions_user ON auth_sessions(user_id);
CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub
    ON users(google_sub) WHERE google_sub IS NOT NULL;
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _migrate_users_table(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    if row is None:
        return
    sql = row[0] or ""
    # v1 created password columns as NOT NULL — rebuild for Google-only users.
    if "password_salt BLOB NOT NULL" in sql or "google_sub" not in sql:
        conn.executescript(
            """
            ALTER TABLE users RENAME TO users_legacy_migrate;
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_salt BLOB,
                password_hash BLOB,
                google_sub TEXT UNIQUE,
                email TEXT,
                picture_url TEXT,
                created_at TEXT NOT NULL
            );
            INSERT INTO users (
                id, username, display_name, password_salt, password_hash,
                google_sub, email, picture_url, created_at
            )
            SELECT
                id, username, display_name, password_salt, password_hash,
                NULL, NULL, NULL, created_at
            FROM users_legacy_migrate;
            DROP TABLE users_legacy_migrate;
            CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub
                ON users(google_sub) WHERE google_sub IS NOT NULL;
            """
        )


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or settings.accounts_db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    _migrate_users_table(conn)
    return conn


def _hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )


def _user_public(row: sqlite3.Row) -> dict:
    return {
        "signed_in": True,
        "user_id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "email": row["email"],
        "picture_url": row["picture_url"],
        "auth_provider": "google" if row["google_sub"] else "password",
    }


def anonymous_me() -> dict:
    return {
        "signed_in": False,
        "user_id": None,
        "username": None,
        "display_name": None,
        "email": None,
        "picture_url": None,
        "auth_provider": None,
    }


def _validate_credentials(
    username: str, password: str, display_name: str | None = None
) -> str | None:
    if not USERNAME_RE.match(username):
        return "Username must be 3–32 letters, numbers, or underscores."
    if len(password) < MIN_PASSWORD_LEN:
        return f"Password must be at least {MIN_PASSWORD_LEN} characters."
    if len(password) > 256:
        return "Password is too long."
    if display_name is not None:
        name = display_name.strip()
        if not name or len(name) > 64:
            return "Display name must be 1–64 characters."
    return None


def register(username: str, password: str, display_name: str) -> dict:
    username = username.strip()
    display_name = display_name.strip()
    error = _validate_credentials(username, password, display_name)
    if error:
        return {"ok": False, "error": error, "token": None, "me": anonymous_me()}

    user_id = str(uuid.uuid4())
    salt = secrets.token_bytes(16)
    password_hash = _hash_password(password, salt)
    now = _now()

    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO users "
                "(id, username, display_name, password_salt, password_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, username, display_name, salt, password_hash, _iso(now)),
            )
            token = _create_session(conn, user_id, now)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    except sqlite3.IntegrityError:
        return {
            "ok": False,
            "error": "That username is already taken.",
            "token": None,
            "me": anonymous_me(),
        }

    logger.info("mesh_account_registered", username=username)
    return {"ok": True, "error": None, "token": token, "me": _user_public(row)}


def login(username: str, password: str) -> dict:
    username = username.strip()
    error = _validate_credentials(username, password)
    if error:
        return {"ok": False, "error": error, "token": None, "me": anonymous_me()}

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
        if row is None or row["password_hash"] is None or row["password_salt"] is None:
            # Same message whether missing or Google-only — no user enumeration.
            return {
                "ok": False,
                "error": "Wrong username or password.",
                "token": None,
                "me": anonymous_me(),
            }
        expected = bytes(row["password_hash"])
        actual = _hash_password(password, bytes(row["password_salt"]))
        if not hmac.compare_digest(expected, actual):
            return {
                "ok": False,
                "error": "Wrong username or password.",
                "token": None,
                "me": anonymous_me(),
            }
        token = _create_session(conn, row["id"], _now())
        me = _user_public(row)

    logger.info("mesh_account_logged_in", username=me["username"])
    return {"ok": True, "error": None, "token": token, "me": me}


def _username_from_google(email: str | None, google_sub: str) -> str:
    base = "google"
    if email and "@" in email:
        local = re.sub(r"[^a-zA-Z0-9_]", "", email.split("@", 1)[0])[:20]
        if len(local) >= 3:
            base = local.lower()
    suffix = hashlib.sha256(google_sub.encode()).hexdigest()[:6]
    candidate = f"{base}_{suffix}"
    if not USERNAME_RE.match(candidate):
        candidate = f"g_{suffix}{secrets.token_hex(2)}"
    return candidate[:32]


def login_or_register_google(
    *,
    google_sub: str,
    email: str | None,
    display_name: str,
    picture_url: str | None,
) -> dict:
    """Upsert by google_sub only. Never link by email to a password account."""
    display_name = display_name.strip()[:64] or "Google user"
    if email is not None:
        email = email.strip()[:320] or None
    if picture_url is not None:
        picture_url = picture_url.strip()[:2048] or None

    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE google_sub = ?", (google_sub,)
        ).fetchone()
        if row is None:
            user_id = str(uuid.uuid4())
            username = _username_from_google(email, google_sub)
            # Resolve rare username collisions without touching other accounts.
            for _ in range(8):
                try:
                    conn.execute(
                        "INSERT INTO users "
                        "(id, username, display_name, google_sub, email, picture_url, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            user_id,
                            username,
                            display_name,
                            google_sub,
                            email,
                            picture_url,
                            _iso(now),
                        ),
                    )
                    break
                except sqlite3.IntegrityError:
                    username = _username_from_google(email, google_sub + secrets.token_hex(2))
            else:
                return {
                    "ok": False,
                    "error": "Couldn't create a Mesh account for this Google user.",
                    "token": None,
                    "me": anonymous_me(),
                }
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            logger.info("mesh_google_account_created", username=row["username"])
        else:
            conn.execute(
                "UPDATE users SET display_name = ?, email = ?, picture_url = ? WHERE id = ?",
                (display_name, email, picture_url, row["id"]),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            logger.info("mesh_google_account_login", username=row["username"])

        token = _create_session(conn, row["id"], now)
        return {"ok": True, "error": None, "token": token, "me": _user_public(row)}


def _create_session(conn: sqlite3.Connection, user_id: str, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    expires = now.timestamp() + SESSION_DAYS * 24 * 3600
    expires_at = datetime.fromtimestamp(expires, tz=timezone.utc)
    conn.execute(
        "INSERT INTO auth_sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token, user_id, _iso(now), _iso(expires_at)),
    )
    conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (_iso(now),))
    return token


def get_me(token: str | None) -> dict:
    if not token:
        return anonymous_me()
    now = _iso(_now())
    with _connect() as conn:
        row = conn.execute(
            "SELECT u.* FROM auth_sessions s "
            "JOIN users u ON u.id = s.user_id "
            "WHERE s.token = ? AND s.expires_at >= ?",
            (token, now),
        ).fetchone()
        if row is None:
            return anonymous_me()
        return _user_public(row)


def logout(token: str | None) -> dict:
    if token:
        with _connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE token = ?", (token,))
        logger.info("mesh_account_logged_out")
    return {"ok": True, "me": anonymous_me()}
