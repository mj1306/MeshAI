"""
Accounts for the console's connections page. Writes the same token files
the MCP servers read, so a sign-in here works on the next tool call.
"""

import threading
from dataclasses import asdict, dataclass

from mcp_servers._shared import spotify_oauth
from mcp_servers._shared.google_oauth import (
    CALENDAR_SCOPES,
    GMAIL_SCOPES,
    GoogleOAuthClient,
    GoogleOAuthConfig,
)
from mcp_servers._shared.oauth_loopback import load_token, save_token
from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)


class Busy(Exception):
    """a sign-in is already waiting on the browser"""


@dataclass(frozen=True)
class Connection:
    name: str
    label: str
    services: list[str]
    # client id/secret set (Settings page, or .env by hand)
    configured: bool
    signed_in: bool
    # None when signed out, or unknown (older token files)
    account: str | None
    setup_hint: str


# .env is out of reach in a packaged app, so point at the Settings page
GOOGLE_SETUP_HINT = "Add a Google client ID and secret in Settings, under Connections."
SPOTIFY_SETUP_HINT = "Add a Spotify client ID and secret in Settings, under Connections."

# one browser flow at a time, they'd fight over the loopback port
_login_lock = threading.Lock()

# which MCP servers act on which account
SERVERS = {
    "google": ["gmail", "calendar"],
    "spotify": ["spotify"],
}

# scopes in plain words, unlisted ones show raw
SCOPE_LABELS = {
    "https://www.googleapis.com/auth/gmail.compose": "Create Gmail drafts",
    "https://www.googleapis.com/auth/gmail.readonly": "Read your Gmail",
    "https://www.googleapis.com/auth/calendar.events": "See and edit calendar events",
    "https://www.googleapis.com/auth/calendar.readonly": "See your calendars",
    "https://www.googleapis.com/auth/calendar": "Full access to your calendars",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly": "See your list of calendars",
    "https://www.googleapis.com/auth/calendar.events.freebusy": "See when you're busy",
    "https://www.googleapis.com/auth/calendar.events.readonly": "See calendar events",
    "playlist-modify-public": "Edit your public playlists",
    "playlist-modify-private": "Edit your private playlists",
    "playlist-read-private": "See your private playlists",
    "user-read-private": "See your account details",
    "user-read-email": "See your email address",
    "user-modify-playback-state": "Control playback",
    "user-read-playback-state": "See what's playing",
}


def _granted_scopes(name: str) -> list[str]:
    paths = {
        "google": (settings.gmail_token_path, settings.calendar_token_path),
        "spotify": (settings.spotify_token_path,),
    }.get(name, ())
    scopes: list[str] = []
    for path in paths:
        saved = load_token(path)
        for scope in (saved or {}).get("scope", "").split():
            if scope not in scopes:
                scopes.append(scope)
    return scopes


def detail(name: str, servers: list[dict]) -> dict | None:
    """listing entry + granted scopes + this account's servers from the mcp report"""
    entry = next((c for c in listing() if c.name == name), None)
    if entry is None:
        return None
    mine = set(SERVERS.get(name, []))
    return {
        **asdict(entry),
        "permissions": [
            {"scope": s, "label": SCOPE_LABELS.get(s, s)} for s in _granted_scopes(name)
        ],
        "servers": [s for s in servers if s["name"] in mine],
    }


def _google_client() -> GoogleOAuthClient:
    # one login for gmail and calendar: both scope sets, verified via the
    # gmail profile, then the calendar server gets a copy of the token
    return GoogleOAuthClient(
        GoogleOAuthConfig(
            service_name="google",
            redirect_uri=settings.gmail_redirect_uri,
            default_port=8889,
            token_path=settings.gmail_token_path,
            scopes=f"{GMAIL_SCOPES} {CALENDAR_SCOPES}",
            expected_address=settings.gmail_expected_address,
            verify_url="https://gmail.googleapis.com/gmail/v1/users/me/profile",
            verify_field="emailAddress",
        )
    )


def _google_account() -> str | None:
    for path in (settings.gmail_token_path, settings.calendar_token_path):
        saved = load_token(path)
        if saved and saved.get("verified_address"):
            return saved["verified_address"]
    return None


def _google_configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def listing() -> list[Connection]:
    return [
        Connection(
            name="google",
            label="Google",
            services=["Gmail", "Calendar"],
            configured=_google_configured(),
            signed_in=settings.gmail_token_path.is_file() or settings.calendar_token_path.is_file(),
            account=_google_account(),
            setup_hint=GOOGLE_SETUP_HINT,
        ),
        Connection(
            name="spotify",
            label="Spotify",
            services=["Playback", "Playlists"],
            configured=not spotify_oauth.credentials_missing(),
            signed_in=settings.spotify_token_path.is_file(),
            account=spotify_oauth.SpotifyOAuthClient().account(),
            setup_hint=SPOTIFY_SETUP_HINT,
        ),
    ]


def connect(name: str) -> tuple[str | None, str | None]:
    """returns (account, error). blocks up to two minutes, call off the loop"""
    if not _login_lock.acquire(blocking=False):
        raise Busy
    try:
        if name == "google":
            if not _google_configured():
                return None, f"Google isn't configured. {GOOGLE_SETUP_HINT}"
            client = _google_client()
            token, error = client.login()
            if token is None:
                return None, error
            if settings.calendar_expected_address and (
                settings.calendar_expected_address.lower() != (token["verified_address"] or "").lower()
            ):
                client.logout()
                return None, (
                    f"Signed in as {token['verified_address']}, but CALENDAR_EXPECTED_ADDRESS "
                    f"is {settings.calendar_expected_address}."
                )
            save_token(settings.calendar_token_path, dict(token))
            logger.info("connection_signed_in", connection="google")
            return token["verified_address"], None
        if name == "spotify":
            if spotify_oauth.credentials_missing():
                return None, f"Spotify isn't configured. {SPOTIFY_SETUP_HINT}"
            token, error = spotify_oauth.SpotifyOAuthClient().login()
            if token is None:
                return None, error
            logger.info("connection_signed_in", connection="spotify")
            return token.get("account"), None
        return None, f"Unknown connection '{name}'."
    finally:
        _login_lock.release()


def disconnect(name: str) -> None:
    if name == "google":
        _google_client().logout()
        settings.calendar_token_path.unlink(missing_ok=True)
    elif name == "spotify":
        spotify_oauth.SpotifyOAuthClient().logout()
    else:
        raise ValueError(f"Unknown connection '{name}'.")
    logger.info("connection_signed_out", connection=name)
