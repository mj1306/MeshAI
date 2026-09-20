"""
Spotify user login (PKCE + local-loopback callback), shared by the spotify
MCP server and the console's connections page.
"""

import threading
import time

import httpx

from mcp_servers._shared.oauth_loopback import authorize, load_token, save_token
from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
DEFAULT_PORT = 8888
USER_SCOPES = (
    "playlist-modify-public playlist-modify-private "
    "playlist-read-private user-read-private user-read-email "
    "user-modify-playback-state user-read-playback-state"
)


class TokenRefreshError(Exception):
    """A transient failure (network error, 5xx) refreshing the access
    token - the caller should surface a retry message, not silently fall
    through to a fresh browser-based OAuth consent screen."""


def credentials_missing() -> bool:
    return not settings.spotify_client_id or not settings.spotify_client_secret


class SpotifyOAuthClient:
    def __init__(self) -> None:
        self._access_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
        self._token_lock = threading.Lock()

    def invalidate_cache(self) -> None:
        self._access_token_cache["expires_at"] = 0.0

    def _run_oauth_flow(self) -> dict | None:
        result = authorize(
            "spotify",
            AUTHORIZE_URL,
            {"client_id": settings.spotify_client_id or "", "scope": USER_SCOPES},
            settings.spotify_redirect_uri,
            DEFAULT_PORT,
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
                    "redirect_uri": settings.spotify_redirect_uri,
                    "client_id": settings.spotify_client_id,
                    "code_verifier": verifier,
                },
                auth=(settings.spotify_client_id, settings.spotify_client_secret),
                timeout=10,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("spotify_token_exchange_failed", error=str(exc))
            return None

        data = response.json()
        if "access_token" not in data:
            return None
        return data

    def _refresh_user_token(self, refresh_token: str) -> dict | None:
        try:
            response = httpx.post(
                TOKEN_URL,
                data={"grant_type": "refresh_token", "refresh_token": refresh_token},
                auth=(settings.spotify_client_id, settings.spotify_client_secret),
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

    def _cache_access_token(self, token_data: dict) -> None:
        expires_in = token_data.get("expires_in", 0)
        self._access_token_cache["token"] = token_data["access_token"]
        self._access_token_cache["expires_at"] = time.time() + max(expires_in - 30, 0)

    @staticmethod
    def _fetch_account(access_token: str) -> str | None:
        try:
            response = httpx.get(
                "https://api.spotify.com/v1/me",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        me = response.json()
        return me.get("email") or me.get("display_name") or me.get("id")

    def get_access_token(self) -> tuple[str | None, str | None]:
        """Returns (access_token, error_message). error_message is set when a
        transient refresh failure happened and a fresh OAuth flow was
        deliberately not triggered, to avoid popping unprompted browser consent
        screens on ordinary network hiccups."""
        with self._token_lock:
            if self._access_token_cache["expires_at"] > time.time():
                return self._access_token_cache["token"], None  # type: ignore[return-value]

            saved = load_token(settings.spotify_token_path)
            if saved is not None and saved.get("refresh_token"):
                try:
                    refreshed = self._refresh_user_token(saved["refresh_token"])
                except TokenRefreshError as exc:
                    logger.warning("spotify_token_refresh_failed", error=str(exc))
                    return None, "Couldn't reach Spotify to refresh the login. Try again shortly."
                if refreshed is not None:
                    refreshed["account"] = saved.get("account")
                    save_token(settings.spotify_token_path, refreshed)
                    self._cache_access_token(refreshed)
                    return refreshed["access_token"], None
                # else: refresh token was rejected outright, fall through to re-auth

            token_data, error = self._login_locked()
            if token_data is None:
                return None, error
            return token_data["access_token"], None

    def _login_locked(self) -> tuple[dict | None, str | None]:
        token_data = self._run_oauth_flow()
        if token_data is None:
            return None, "Spotify login didn't complete. Please try again."
        token_data["account"] = self._fetch_account(token_data["access_token"])
        save_token(settings.spotify_token_path, token_data)
        self._cache_access_token(token_data)
        return token_data, None

    def login(self) -> tuple[dict | None, str | None]:
        """always goes through the browser, even with a saved login"""
        with self._token_lock:
            return self._login_locked()

    def account(self) -> str | None:
        saved = load_token(settings.spotify_token_path)
        return saved.get("account") if saved else None

    def logout(self) -> None:
        # no revoke endpoint on spotify; the user can remove the app at
        # spotify.com/account/apps
        settings.spotify_token_path.unlink(missing_ok=True)
        self.invalidate_cache()
