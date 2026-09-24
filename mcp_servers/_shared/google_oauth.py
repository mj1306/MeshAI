"""
Shared Google OAuth2 (PKCE + local-loopback callback) flow, used by any MCP
server that acts as the user on their own Google account (Gmail, Calendar,
...).
"""

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from mcp_servers._shared.oauth_loopback import authorize, load_token, save_token
from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

# gmail.compose is the narrowest scope that allows drafts.create, but it
# also allows sending. the draft-only guarantee is enforced in the gmail
# server's code, not by the grant - treat the token file accordingly.
GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.compose "
    "https://www.googleapis.com/auth/gmail.readonly"
)
CALENDAR_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "https://www.googleapis.com/auth/calendar.readonly"
)


class TokenRefreshError(Exception):
    pass


@dataclass
class GoogleOAuthConfig:
    # No client id/secret here: they're read off settings on every use, so a
    # key saved from the console's Settings page reaches servers that were
    # imported (and built this config) before it existed.
    service_name: str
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
        return not settings.google_client_id or not settings.google_client_secret

    def invalidate_cache(self) -> None:
        self._access_token_cache["expires_at"] = 0.0

    def _run_oauth_flow(self) -> dict | None:
        c = self._config
        result = authorize(
            c.service_name,
            AUTHORIZE_URL,
            {
                "client_id": settings.google_client_id or "",
                "scope": c.scopes,
                "access_type": "offline",
                "prompt": "consent",
            },
            c.redirect_uri,
            c.default_port,
        )
        if result is None:
            return None
        code, verifier = result

        try:
            response = httpx.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": c.redirect_uri,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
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
        return load_token(self._config.token_path)

    def _save_token(self, token_data: dict) -> None:
        save_token(self._config.token_path, token_data)

    def _refresh_user_token(self, refresh_token: str) -> dict | None:
        try:
            response = httpx.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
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

            token_data, error = self._login_locked()
            if token_data is None:
                return None, error
            return token_data["access_token"], None

    def _login_locked(self) -> tuple[dict | None, str | None]:
        c = self._config
        token_data = self._run_oauth_flow()
        if token_data is None:
            return None, f"{c.service_name} login didn't complete. Please try again."

        address, error = self._fetch_and_pin_address(token_data["access_token"])
        if error:
            return None, error
        token_data["verified_address"] = address

        self._save_token(token_data)
        self._cache_access_token(token_data)
        return token_data, None

    def login(self) -> tuple[dict | None, str | None]:
        """always goes through the browser, even with a saved login"""
        with self._token_lock:
            return self._login_locked()

    def account(self) -> str | None:
        """address of the saved login, no network"""
        saved = self._load_saved_token()
        return saved.get("verified_address") if saved else None

    def logout(self) -> None:
        """drops the saved login and asks google to revoke it (best effort)"""
        saved = self._load_saved_token()
        token = (saved or {}).get("refresh_token") or (saved or {}).get("access_token")
        if token:
            try:
                httpx.post(REVOKE_URL, data={"token": token}, timeout=10)
            except httpx.HTTPError as exc:
                logger.warning(f"{self._config.service_name}_revoke_failed", error=str(exc))
        self._config.token_path.unlink(missing_ok=True)
        self.invalidate_cache()
