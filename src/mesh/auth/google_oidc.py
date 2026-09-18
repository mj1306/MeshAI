"""
Mesh console Sign in with Google (OIDC).

Security model (desktop / loopback):
- Authorization code + PKCE (S256) + CSRF state + OIDC nonce
- Callback bound to 127.0.0.1 only (not 0.0.0.0 / LAN)
- Redirect URI must be http://127.0.0.1:<port>/... (not localhost — avoids
  hosts-file / DNS rebinding tricks)
- Identity comes only from a verified Google ID token (JWKS via google-auth),
  never from client-supplied profile fields
- Stable account key is Google `sub`, never email (emails change / collide)
- Require email_verified is True when an email claim is present
- Do NOT auto-link Google login to an existing password account by email
- Google access/refresh tokens are discarded after ID-token verification;
  only a Mesh session token is issued
- One in-flight login at a time (prevents overlapping state/nonce mixups)
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import threading
import time
import urllib.parse
import webbrowser

import httpx
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from mesh.auth import accounts as mesh_accounts
from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

SCOPES = "openid email profile"
DEFAULT_PORT = 8891
CALLBACK_TIMEOUT_SECONDS = 120
ALLOWED_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

_flow_lock = threading.Lock()


class GoogleLoginError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def google_login_configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def _validate_redirect_uri(redirect_uri: str) -> tuple[str, int, str]:
    parsed = urllib.parse.urlparse(redirect_uri)
    if parsed.scheme != "http":
        raise GoogleLoginError("Mesh Google login redirect URI must use http on loopback.")
    if parsed.hostname != "127.0.0.1":
        raise GoogleLoginError(
            "Mesh Google login redirect URI must use host 127.0.0.1 (not localhost)."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise GoogleLoginError("Mesh Google login redirect URI is malformed.")
    path = parsed.path or "/"
    if not path.startswith("/") or path.startswith("//"):
        raise GoogleLoginError("Mesh Google login redirect path is invalid.")
    port = parsed.port or DEFAULT_PORT
    return redirect_uri, port, path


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
            self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<html><body>Invalid request.</body></html>")
            return

        error = params.get("error", [None])[0]
        if error:
            # Do not reflect OAuth error strings into HTML or logs verbatim.
            self.server.oauth_error = "access_denied"  # type: ignore[attr-defined]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<html><body>Login cancelled. You can close this tab.</body></html>")
            return

        code = params.get("code", [None])[0]
        if not code or len(code) > 2048:
            self.send_response(400)
            self.end_headers()
            return

        self.server.auth_code = code  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<html><body>Signed in to Mesh. You can close this tab.</body></html>")

    def log_message(self, *_args: object) -> None:
        pass


def _exchange_code(*, code: str, redirect_uri: str, verifier: str) -> dict:
    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "code_verifier": verifier,
            },
            timeout=15,
        )
    except httpx.HTTPError as exc:
        logger.warning("mesh_google_token_exchange_failed", error=type(exc).__name__)
        raise GoogleLoginError("Couldn't reach Google to finish sign-in. Try again.") from exc

    if response.status_code != 200:
        logger.warning("mesh_google_token_exchange_rejected", status_code=response.status_code)
        raise GoogleLoginError("Google rejected the sign-in code. Try again.")

    data = response.json()
    if not isinstance(data, dict) or "id_token" not in data:
        raise GoogleLoginError("Google did not return an ID token.")
    return data


def _verify_id_token(raw_id_token: str, nonce: str) -> dict:
    client_id = settings.google_client_id
    if not client_id:
        raise GoogleLoginError("Google isn't configured.", status_code=503)
    try:
        claims = google_id_token.verify_oauth2_token(
            raw_id_token,
            google_requests.Request(),
            audience=client_id,
            clock_skew_in_seconds=60,
        )
    except ValueError as exc:
        logger.warning("mesh_google_id_token_invalid", error=str(exc))
        raise GoogleLoginError("Google identity token failed verification.") from exc

    if claims.get("iss") not in ALLOWED_ISSUERS:
        raise GoogleLoginError("Google identity token issuer is invalid.")

    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not secrets.compare_digest(token_nonce, nonce):
        raise GoogleLoginError("Google identity token nonce mismatch.")

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub or len(sub) > 255:
        raise GoogleLoginError("Google identity token missing subject.")

    email = claims.get("email")
    if email is not None and not isinstance(email, str):
        raise GoogleLoginError("Google identity token email is invalid.")
    if email and claims.get("email_verified") is not True:
        raise GoogleLoginError("Google email is not verified for this account.")

    name = claims.get("name")
    picture = claims.get("picture")
    if name is not None and not isinstance(name, str):
        raise GoogleLoginError("Google identity token name is invalid.")
    if picture is not None and not isinstance(picture, str):
        raise GoogleLoginError("Google identity token picture is invalid.")
    if picture and (not picture.startswith("https://") or len(picture) > 2048):
        picture = None

    display = (name or email or "Google user").strip()[:64] or "Google user"
    return {
        "sub": sub,
        "email": email,
        "display_name": display,
        "picture_url": picture,
    }


def login_with_google() -> dict:
    """Blocking browser OIDC login. Returns {ok, token, me, error[, status_code]}."""
    if not google_login_configured():
        return {
            "ok": False,
            "error": "Google isn't configured. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.",
            "token": None,
            "me": mesh_accounts.anonymous_me(),
            "status_code": 503,
        }

    if not _flow_lock.acquire(blocking=False):
        return {
            "ok": False,
            "error": "A Google sign-in is already in progress.",
            "token": None,
            "me": mesh_accounts.anonymous_me(),
            "status_code": 409,
        }

    try:
        redirect_uri, port, callback_path = _validate_redirect_uri(
            settings.mesh_google_redirect_uri
        )
        try:
            server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
        except OSError as exc:
            logger.warning("mesh_google_oauth_bind_failed", port=port, error=str(exc))
            raise GoogleLoginError(
                f"Couldn't listen on 127.0.0.1:{port} for the Google callback."
            ) from exc

        server.auth_code = None  # type: ignore[attr-defined]
        server.oauth_error = None  # type: ignore[attr-defined]
        server.callback_path = callback_path  # type: ignore[attr-defined]
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        server.expected_state = state  # type: ignore[attr-defined]
        verifier, challenge = _pkce_pair()

        auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
            {
                "client_id": settings.google_client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "scope": SCOPES,
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "prompt": "select_account",
                "access_type": "online",
            }
        )
        logger.info("mesh_google_oauth_started")
        try:
            webbrowser.open(auth_url)
        except OSError:
            logger.warning("mesh_google_browser_open_failed")

        server.timeout = 5
        deadline = time.time() + CALLBACK_TIMEOUT_SECONDS
        try:
            while (
                server.auth_code is None  # type: ignore[attr-defined]
                and server.oauth_error is None  # type: ignore[attr-defined]
                and time.time() < deadline
            ):
                server.handle_request()
        finally:
            server.server_close()

        if server.oauth_error:  # type: ignore[attr-defined]
            raise GoogleLoginError("Google sign-in was cancelled.")
        code = server.auth_code  # type: ignore[attr-defined]
        server.auth_code = None  # type: ignore[attr-defined]
        if not code:
            raise GoogleLoginError("Google sign-in timed out. Please try again.", status_code=408)

        token_response = _exchange_code(code=code, redirect_uri=redirect_uri, verifier=verifier)
        raw_id_token = token_response.get("id_token")
        token_response.clear()
        if not isinstance(raw_id_token, str):
            raise GoogleLoginError("Google did not return an ID token.")

        identity = _verify_id_token(raw_id_token, nonce)
        return mesh_accounts.login_or_register_google(
            google_sub=identity["sub"],
            email=identity.get("email"),
            display_name=identity["display_name"],
            picture_url=identity.get("picture_url"),
        )
    except GoogleLoginError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "token": None,
            "me": mesh_accounts.anonymous_me(),
            "status_code": exc.status_code,
        }
    finally:
        _flow_lock.release()
