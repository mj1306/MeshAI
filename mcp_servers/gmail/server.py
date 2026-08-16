"""
Gmail MCP Entry
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from email.mime.text import MIMEText
from email.policy import default as strict_email_policy
from email.utils import getaddresses

import httpx
from mcp.server.mcpserver import MCPServer

from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

mcp = MCPServer("gmail")

OAUTH_CALLBACK_TIMEOUT_SECONDS = 120
DRAFT_RATE_LIMIT = 10
DRAFT_RATE_WINDOW_SECONDS = 3600

# ----------
# GUYS PLEASE READ THIS BEFORE YOU START WORKING ON THIS FILE
# ----------

# gmail.compose is the narrowest scope that allows drafts.create. Note it
# ALSO authorizes drafts.send / messages.send directly  and is a *restricted* scope, unlike the narrower but
# draft-incapable gmail.send. 
# This server never calls a send endpoint, but
# the token itself is capable of sending:
#  the draft-only guarantee is enforced here in code, 
# not by the OAuth grant. Treat gmail_token_path
# accordingly (it's a send-capable credential, not a harmless one).
SCOPES = "https://www.googleapis.com/auth/gmail.compose"

_DRAFT_EMAIL_DESCRIPTION = (
    "Create a Gmail draft for the user to review and send themselves. This "
    "does NOT send the email - the user must open Gmail and click Send."
)

NOT_CONFIGURED_MESSAGE = (
    "Gmail isn't configured. Add GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET to .env."
)

_ERROR_MESSAGES = {
    400: "Gmail rejected the request (invalid recipient or message format).",
    401: "Gmail login expired. Please try again.",
    403: "Gmail denied permission for this action.",
    429: "Gmail rate-limited this request. Try again shortly.",
}

_access_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
_token_lock = threading.Lock()
_draft_timestamps: list[float] = []


class _TokenRefreshError(Exception):
    """A transient failure (network error, 5xx) refreshing the access
    token - the caller should surface a retry message, not silently fall
    through to a fresh browser-based OAuth consent screen."""


def _credentials_missing() -> bool:
    return not settings.gmail_client_id or not settings.gmail_client_secret


def _map_gmail_error(status_code: int, body: str) -> str:
    logger.warning("gmail_api_error", status_code=status_code, body=body)
    if status_code == 401:
        # Cached token is dead - clear it so the next call refreshes
        # instead of retrying the same rejected token until natural expiry.
        _access_token_cache["expires_at"] = 0.0
    return _ERROR_MESSAGES.get(status_code, f"Gmail request failed (HTTP {status_code}).")


def _rate_limit_exceeded() -> bool:
    now = time.time()
    while _draft_timestamps and now - _draft_timestamps[0] > DRAFT_RATE_WINDOW_SECONDS:
        _draft_timestamps.pop(0)
    if len(_draft_timestamps) >= DRAFT_RATE_LIMIT:
        return True
    _draft_timestamps.append(now)
    return False


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        expected_path = self.server.callback_path  # type: ignore[attr-defined]
        if parsed.path != expected_path:
            self.send_response(404)
            self.end_headers()
            return

        params = urllib.parse.parse_qs(parsed.query)
        state = params.get("state", [None])[0]
        expected_state = self.server.expected_state  # type: ignore[attr-defined]
        if not state or not secrets.compare_digest(state, expected_state):
            # Doesn't match what we handed out in the auth URL - could be a
            # forged callback from another local process/page. Reject it
            # and keep waiting for the real one rather than accepting it.
            self.send_response(400)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>Invalid request.</body></html>")
            return

        error = params.get("error", [None])[0]
        if error:
            self.server.oauth_error = error  # type: ignore[attr-defined]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>Login cancelled. You can close this tab.</body></html>")
            return

        code = params.get("code", [None])[0]
        if not code:
            self.send_response(400)
            self.end_headers()
            return

        self.server.auth_code = code  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body>Connected. You can close this tab.</body></html>")

    def log_message(self, *args: object) -> None:
        pass


def _run_oauth_flow() -> dict | None:
    redirect_uri = settings.gmail_redirect_uri
    parsed_redirect = urllib.parse.urlparse(redirect_uri)
    if parsed_redirect.hostname not in ("127.0.0.1", "localhost"):
        logger.warning("gmail_redirect_uri_invalid", redirect_uri=redirect_uri)
        return None
    port = parsed_redirect.port or 8889

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as exc:
        logger.warning("gmail_oauth_bind_failed", port=port, error=str(exc))
        return None

    server.auth_code = None  # type: ignore[attr-defined]
    server.oauth_error = None  # type: ignore[attr-defined]
    server.callback_path = parsed_redirect.path or "/"  # type: ignore[attr-defined]
    state = secrets.token_urlsafe(32)
    server.expected_state = state  # type: ignore[attr-defined]
    verifier, challenge = _pkce_pair()

    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
        {
            "client_id": settings.gmail_client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    logger.info("gmail_oauth_flow_started")
    if not webbrowser.open(auth_url):
        print(f"Open this URL to log into Gmail: {auth_url}")

    server.timeout = 5
    deadline = time.time() + OAUTH_CALLBACK_TIMEOUT_SECONDS
    while (
        server.auth_code is None  # type: ignore[attr-defined]
        and server.oauth_error is None  # type: ignore[attr-defined]
        and time.time() < deadline
    ):
        server.handle_request()
    server.server_close()

    if server.oauth_error:  # type: ignore[attr-defined]
        logger.info("gmail_oauth_declined", error=server.oauth_error)  # type: ignore[attr-defined]
        return None
    if server.auth_code is None:  # type: ignore[attr-defined]
        return None

    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "authorization_code",
                "code": server.auth_code,  # type: ignore[attr-defined]
                "redirect_uri": redirect_uri,
                "client_id": settings.gmail_client_id,
                "client_secret": settings.gmail_client_secret,
                "code_verifier": verifier,
            },
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("gmail_token_exchange_failed", error=str(exc))
        return None

    data = response.json()
    if "access_token" not in data:
        return None
    return data


def _load_saved_token() -> dict | None:
    if not settings.gmail_token_path.exists():
        return None
    try:
        return json.loads(settings.gmail_token_path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _save_token(token_data: dict) -> None:
    path = settings.gmail_token_path
    # mkdir's mode is still subject to umask on POSIX; best-effort there,
    # a no-op on Windows (see the note on os.open below).
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    # O_EXCL refuses to open (rather than follow) a pre-existing path at
    # tmp_path, including a planted symlink; O_NOFOLLOW is belt-and-braces
    # for the same thing where the platform supports it (not Windows).
    # 0o600 restricts to owner-only on POSIX; Windows doesn't have the same
    # permission bits so this is a best-effort layer there, not a full fix -
    # a real fix would use the OS keyring or DPAPI instead of a plain file.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(tmp_path, flags, 0o600)
    except FileExistsError:
        tmp_path.unlink(missing_ok=True)
        fd = os.open(tmp_path, flags, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(token_data, f)
    os.replace(tmp_path, path)


def _refresh_user_token(refresh_token: str) -> dict | None:
    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": settings.gmail_client_id,
                "client_secret": settings.gmail_client_secret,
            },
            timeout=10,
        )
    except httpx.HTTPError as exc:
        raise _TokenRefreshError(str(exc)) from exc

    if response.status_code == 200:
        data = response.json()
        if "access_token" not in data:
            raise _TokenRefreshError("Token response missing access_token")
        data.setdefault("refresh_token", refresh_token)
        return data

    if response.status_code == 400 and "invalid_grant" in response.text:
        return None  # refresh token itself is dead - re-auth genuinely needed

    raise _TokenRefreshError(f"{response.status_code} {response.text}")


def _check_pinned_address(pinned: str | None) -> str | None:
    """
    Cheap, no-API-call check: does an explicitly configured
    GMAIL_EXPECTED_ADDRESS match what's already pinned for this token?
    """
    expected = settings.gmail_expected_address
    if expected and pinned and expected.lower() != pinned.lower():
        logger.warning("gmail_account_mismatch", expected=expected, pinned=pinned)
        return (
            f"The authorized Gmail account ({pinned}) doesn't match the "
            f"expected one ({expected}). Refusing to act."
        )
    return None


def _fetch_and_pin_address(access_token: str) -> tuple[str | None, str | None]:
    """
    Called once, right after a fresh OAuth login - trust-on-first-use:
    records which Gmail account actually authorized (rejecting immediately
    if it doesn't match an explicitly configured GMAIL_EXPECTED_ADDRESS),
    so every later call trusts a pinned value already stored alongside the
    token instead of silently trusting whatever account happened to log
    in, and without an extra API round trip per draft.
    """
    response = httpx.get(
        "https://gmail.googleapis.com/gmail/v1/users/me/profile",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    if response.status_code != 200:
        return None, _map_gmail_error(response.status_code, response.text)
    address = response.json().get("emailAddress", "")
    mismatch = _check_pinned_address(address)
    if mismatch:
        return None, mismatch
    return address, None


def _cache_access_token(token_data: dict) -> None:
    expires_in = token_data.get("expires_in", 0)
    _access_token_cache["token"] = token_data["access_token"]
    _access_token_cache["expires_at"] = time.time() + max(expires_in - 30, 0)


def _get_user_access_token() -> tuple[str | None, str | None]:
    """Returns (access_token, error_message). error_message is set when a
    transient refresh failure happened and a fresh OAuth flow was
    deliberately not triggered, to avoid popping unprompted browser consent
    screens on ordinary network hiccups."""
    with _token_lock:
        if _access_token_cache["expires_at"] > time.time():
            return _access_token_cache["token"], None  # type: ignore[return-value]

        saved = _load_saved_token()
        if saved is not None and saved.get("refresh_token"):
            try:
                refreshed = _refresh_user_token(saved["refresh_token"])
            except _TokenRefreshError as exc:
                logger.warning("gmail_token_refresh_failed", error=str(exc))
                return None, "Couldn't reach Google to refresh the Gmail login. Try again shortly."
            if refreshed is not None:
                pinned = saved.get("verified_address")
                mismatch = _check_pinned_address(pinned)
                if mismatch:
                    return None, mismatch
                refreshed["verified_address"] = pinned
                _save_token(refreshed)
                _cache_access_token(refreshed)
                return refreshed["access_token"], None
            # else: refresh token was rejected outright, fall through to re-auth

        token_data = _run_oauth_flow()
        if token_data is None:
            return None, "Gmail login didn't complete. Please try again."

        address, error = _fetch_and_pin_address(token_data["access_token"])
        if error:
            return None, error
        token_data["verified_address"] = address

        _save_token(token_data)
        _cache_access_token(token_data)
        return token_data["access_token"], None


def _validate_email_fields(to: str, subject: str) -> str | None:
    if any(c in field for field in (to, subject) for c in "\r\n"):
        return "Invalid recipient or subject: contains a line break."
    parsed = getaddresses([to])
    if len(parsed) != 1:
        return "Expected exactly one recipient address."
    _, address = parsed[0]
    if not address or address.count("@") != 1 or address.startswith("@") or address.endswith("@"):
        return f"'{to}' doesn't look like a valid email address."
    return None


def _build_raw_message(to: str, subject: str, body: str) -> str:
    # Re-validated here, not just at the draft_email call site, so any
    # future caller of this function gets the same guarantee for free.
    validation_error = _validate_email_fields(to, subject)
    if validation_error:
        raise ValueError(validation_error)
    message = MIMEText(body, _charset="utf-8", policy=strict_email_policy)
    message["to"] = to
    message["subject"] = subject
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


@mcp.tool(description=_DRAFT_EMAIL_DESCRIPTION)
def draft_email(to: str, subject: str, body: str) -> str:
    """
    Create a Gmail draft for the user to review and send themselves.

    Args:
        - to (str): recipient email address.
        - subject (str): email subject line.
        - body (str): plain-text email body.

    Returns:
        - Success / error status message (str)

    Notes:
        This creates a draft only - it never sends. Describe the intended
        recipient, subject, and body to the user before calling this. The
        first call ever may open a browser for one-time Gmail login.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _rate_limit_exceeded():
        return f"Rate limit reached ({DRAFT_RATE_LIMIT} drafts/hour). Try again later."

    validation_error = _validate_email_fields(to, subject)
    if validation_error:
        return validation_error

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Gmail login didn't complete. Please try again."

    try:
        raw = _build_raw_message(to, subject, body)
    except ValueError as exc:
        return str(exc)

    response = httpx.post(
        "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": {"raw": raw}},
        timeout=10,
    )
    if response.status_code != 200:
        return _map_gmail_error(response.status_code, response.text)

    return f"Draft created for {to}: '{subject}'. Review and send it from Gmail."


if __name__ == "__main__":
    mcp.run(transport="stdio")
