"""
Shared Google OAuth2 (PKCE + local-loopback callback) flow, used by any MCP
server that acts as the user on their own Google account (Gmail, Calendar,
...).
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
from dataclasses import dataclass
from pathlib import Path

import httpx

from mesh.logging import get_logger

logger = get_logger(__name__)

OAUTH_CALLBACK_TIMEOUT_SECONDS = 120


class TokenRefreshError(Exception):
    pass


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


@dataclass
class GoogleOAuthConfig:
    service_name: str
    client_id: str | None
    client_secret: str | None
    redirect_uri: str
    default_port: int
    token_path: Path
    scopes: str
    expected_address: str | None
    verify_url: str
    verify_field: str


class GoogleOAuthClient:
    def __init__(self, config: GoogleOAuthConfig) -> None:
        self._config = config
        self._access_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
        self._token_lock = threading.Lock()

    def credentials_missing(self) -> bool:
        return not self._config.client_id or not self._config.client_secret

    def invalidate_cache(self) -> None:
        self._access_token_cache["expires_at"] = 0.0

    def _run_oauth_flow(self) -> dict | None:
        c = self._config
        redirect_uri = c.redirect_uri
        parsed_redirect = urllib.parse.urlparse(redirect_uri)
        if parsed_redirect.hostname not in ("127.0.0.1", "localhost"):
            logger.warning(f"{c.service_name}_redirect_uri_invalid", redirect_uri=redirect_uri)
            return None
        port = parsed_redirect.port or c.default_port

        try:
            server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
        except OSError as exc:
            logger.warning(f"{c.service_name}_oauth_bind_failed", port=port, error=str(exc))
            return None

        server.auth_code = None  # type: ignore[attr-defined]
        server.oauth_error = None  # type: ignore[attr-defined]
        server.callback_path = parsed_redirect.path or "/"  # type: ignore[attr-defined]
        state = secrets.token_urlsafe(32)
        server.expected_state = state  # type: ignore[attr-defined]
        verifier, challenge = _pkce_pair()

        auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
            {
                "client_id": c.client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "scope": c.scopes,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        logger.info(f"{c.service_name}_oauth_flow_started")
        try:
            opened = webbrowser.open(auth_url)
        except OSError as exc:
            logger.warning(f"{c.service_name}_browser_open_failed", error=str(exc))
            opened = False
        if not opened:
            logger.warning(f"{c.service_name}_oauth_manual_url", url=auth_url)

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
            logger.info(f"{c.service_name}_oauth_declined", error=server.oauth_error)  # type: ignore[attr-defined]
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
                    "client_id": c.client_id,
                    "client_secret": c.client_secret,
                    "code_verifier": verifier,
                },
                timeout=10,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning(f"{c.service_name}_token_exchange_failed", error=str(exc))
            return None

        data = response.json()
        if "access_token" not in data:
            return None
        return data

    def _load_saved_token(self) -> dict | None:
        if not self._config.token_path.exists():
            return None
        try:
            return json.loads(self._config.token_path.read_text())
        except (json.JSONDecodeError, OSError):
            return None

    def _save_token(self, token_data: dict) -> None:
        path = self._config.token_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp_path = path.with_name(path.name + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(tmp_path, flags, 0o600)
        except FileExistsError:
            tmp_path.unlink(missing_ok=True)
            fd = os.open(tmp_path, flags, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(token_data, f)
        os.replace(tmp_path, path)

    def _refresh_user_token(self, refresh_token: str) -> dict | None:
        c = self._config
        try:
            response = httpx.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": c.client_id,
                    "client_secret": c.client_secret,
                },
                timeout=10,
            )
        except httpx.HTTPError as exc:
            raise TokenRefreshError(str(exc)) from exc

        if response.status_code == 200:
            data = response.json()
            if "access_token" not in data:
                raise TokenRefreshError("Token response missing access_token")
            data.setdefault("refresh_token", refresh_token)
            return data

        if response.status_code == 400 and "invalid_grant" in response.text:
            return None  # refresh token itself is dead - re-auth genuinely needed

        raise TokenRefreshError(f"{response.status_code} {response.text}")

    def _check_pinned_address(self, pinned: str | None) -> str | None:
        expected = self._config.expected_address
        if expected and pinned and expected.lower() != pinned.lower():
            logger.warning(
                f"{self._config.service_name}_account_mismatch", expected=expected, pinned=pinned
            )
            return (
                f"The authorized {self._config.service_name} account ({pinned}) doesn't match "
                f"the expected one ({expected}). Refusing to act."
            )
        return None

    def _fetch_and_pin_address(self, access_token: str) -> tuple[str | None, str | None]:
        c = self._config
        response = httpx.get(
            c.verify_url, headers={"Authorization": f"Bearer {access_token}"}, timeout=10
        )
        if response.status_code != 200:
            logger.warning(
                f"{c.service_name}_pin_address_failed",
                status_code=response.status_code,
                body=response.text,
            )
            return None, f"{c.service_name} request failed (HTTP {response.status_code})."
        address = response.json().get(c.verify_field, "")
        mismatch = self._check_pinned_address(address)
        if mismatch:
            return None, mismatch
        return address, None

    def _cache_access_token(self, token_data: dict) -> None:
        expires_in = token_data.get("expires_in", 0)
        self._access_token_cache["token"] = token_data["access_token"]
        self._access_token_cache["expires_at"] = time.time() + max(expires_in - 30, 0)

    def get_access_token(self) -> tuple[str | None, str | None]:
        c = self._config
        with self._token_lock:
            if self._access_token_cache["expires_at"] > time.time():
                return self._access_token_cache["token"], None  # type: ignore[return-value]

            saved = self._load_saved_token()
            if saved is not None and saved.get("refresh_token"):
                try:
                    refreshed = self._refresh_user_token(saved["refresh_token"])
                except TokenRefreshError as exc:
                    logger.warning(f"{c.service_name}_token_refresh_failed", error=str(exc))
                    return None, f"Couldn't reach Google to refresh the {c.service_name} login. Try again shortly."
                if refreshed is not None:
                    pinned = saved.get("verified_address")
                    mismatch = self._check_pinned_address(pinned)
                    if mismatch:
                        return None, mismatch
                    refreshed["verified_address"] = pinned
                    self._save_token(refreshed)
                    self._cache_access_token(refreshed)
                    return refreshed["access_token"], None
                # else: refresh token was rejected outright, fall through to re-auth

            token_data = self._run_oauth_flow()
            if token_data is None:
                return None, f"{c.service_name} login didn't complete. Please try again."

            address, error = self._fetch_and_pin_address(token_data["access_token"])
            if error:
                return None, error
            token_data["verified_address"] = address

            self._save_token(token_data)
            self._cache_access_token(token_data)
            return token_data["access_token"], None
