"""
The browser half of an OAuth login: open the consent page, catch the
redirect on a loopback port, hand back the auth code. Provider-neutral;
google_oauth and spotify_oauth do the token exchange themselves.
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import time
import urllib.parse
import webbrowser
from pathlib import Path

from mesh.logging import get_logger

logger = get_logger(__name__)

CALLBACK_TIMEOUT_SECONDS = 120


def pkce_pair() -> tuple[str, str]:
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


def authorize(
    service_name: str,
    authorize_url: str,
    params: dict[str, str],
    redirect_uri: str,
    default_port: int,
) -> tuple[str, str] | None:
    """Runs the browser consent and returns (auth_code, pkce_verifier), or
    None if the user declined, the callback never came, or the loopback
    port couldn't be opened. `params` is the provider-specific part of
    the auth URL; state, redirect and PKCE are added here."""
    parsed_redirect = urllib.parse.urlparse(redirect_uri)
    if parsed_redirect.hostname not in ("127.0.0.1", "localhost"):
        logger.warning(f"{service_name}_redirect_uri_invalid", redirect_uri=redirect_uri)
        return None
    port = parsed_redirect.port or default_port

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as exc:
        logger.warning(f"{service_name}_oauth_bind_failed", port=port, error=str(exc))
        return None

    server.auth_code = None  # type: ignore[attr-defined]
    server.oauth_error = None  # type: ignore[attr-defined]
    server.callback_path = parsed_redirect.path or "/"  # type: ignore[attr-defined]
    state = secrets.token_urlsafe(32)
    server.expected_state = state  # type: ignore[attr-defined]
    verifier, challenge = pkce_pair()

    auth_url = authorize_url + "?" + urllib.parse.urlencode(
        {
            **params,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    logger.info(f"{service_name}_oauth_flow_started")
    try:
        opened = webbrowser.open(auth_url)
    except OSError as exc:
        logger.warning(f"{service_name}_browser_open_failed", error=str(exc))
        opened = False
    if not opened:
        logger.warning(f"{service_name}_oauth_manual_url", url=auth_url)

    server.timeout = 5
    deadline = time.time() + CALLBACK_TIMEOUT_SECONDS
    while (
        server.auth_code is None  # type: ignore[attr-defined]
        and server.oauth_error is None  # type: ignore[attr-defined]
        and time.time() < deadline
    ):
        server.handle_request()
    server.server_close()

    if server.oauth_error:  # type: ignore[attr-defined]
        logger.info(f"{service_name}_oauth_declined", error=server.oauth_error)  # type: ignore[attr-defined]
        return None
    if server.auth_code is None:  # type: ignore[attr-defined]
        return None
    return server.auth_code, verifier  # type: ignore[attr-defined]


def load_token(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def save_token(path: Path, token_data: dict) -> None:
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
