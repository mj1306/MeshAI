import base64
import difflib
import hashlib
import http.server
import json
import os
import platform
import secrets
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import httpx
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.launch import launch_linux, launch_windows
from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("spotify")
logger = get_logger(__name__)

mcp = MCPServer("spotify")

_app_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
_user_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
_user_token_lock = threading.Lock()

DEVICE_READY_TIMEOUT_SECONDS = 15
DEVICE_READY_POLL_INTERVAL_SECONDS = 0.5
OAUTH_CALLBACK_TIMEOUT_SECONDS = 120
FUZZY_MATCH_CUTOFF = 0.65
MUTATION_RATE_LIMIT = 20
MUTATION_RATE_WINDOW_SECONDS = 3600
USER_SCOPES = (
    "playlist-modify-public playlist-modify-private "
    "playlist-read-private user-read-private "
    "user-modify-playback-state user-read-playback-state"
)

NOT_CONFIGURED_MESSAGE = (
    "Spotify isn't configured. Add SPOTIFY_CLIENT_ID and "
    "SPOTIFY_CLIENT_SECRET to .env."
)

_ERROR_MESSAGES = {
    400: "Spotify rejected the request.",
    401: "Spotify login expired. Please try again.",
    403: "Spotify denied permission for this action (Premium may be required).",
    429: "Spotify rate-limited this request. Try again shortly.",
}

_mutation_timestamps: list[float] = []


class _TokenRefreshError(Exception):
    """A transient failure (network error, 5xx) refreshing the access
    token - the caller should surface a retry message, not silently fall
    through to a fresh browser-based OAuth consent screen."""


def _credentials_missing() -> bool:
    return not settings.spotify_client_id or not settings.spotify_client_secret


def _map_spotify_error(status_code: int, body: str) -> str:
    logger.warning("spotify_api_error", status_code=status_code, body=body)
    if status_code == 401:
        _user_token_cache["expires_at"] = 0.0
    return _ERROR_MESSAGES.get(status_code, f"Spotify request failed (HTTP {status_code}).")


def _mutation_rate_limit_exceeded() -> bool:
    now = time.time()
    while _mutation_timestamps and now - _mutation_timestamps[0] > MUTATION_RATE_WINDOW_SECONDS:
        _mutation_timestamps.pop(0)
    if len(_mutation_timestamps) >= MUTATION_RATE_LIMIT:
        return True
    _mutation_timestamps.append(now)
    return False


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def _get_app_access_token() -> str:
    if _app_token_cache["expires_at"] > time.time():
        return _app_token_cache["token"]  # type: ignore[return-value]

    response = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={"grant_type": "client_credentials"},
        auth=(settings.spotify_client_id, settings.spotify_client_secret),
        timeout=10,
    )
    response.raise_for_status()
    payload = response.json()
    _app_token_cache["token"] = payload["access_token"]
    _app_token_cache["expires_at"] = time.time() + payload["expires_in"] - 30
    return _app_token_cache["token"]  # type: ignore[return-value]


def _search_track(query: str) -> tuple[str, str, str] | None:
    token = _get_app_access_token()
    response = httpx.get(
        "https://api.spotify.com/v1/search",
        params={"q": query, "type": "track", "limit": 1},
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    response.raise_for_status()
    items = response.json()["tracks"]["items"]
    if not items:
        return None
    track = items[0]
    artist = ", ".join(a["name"] for a in track["artists"])
    return track["id"], track["name"], artist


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
    redirect_uri = settings.spotify_redirect_uri
    parsed_redirect = urllib.parse.urlparse(redirect_uri)
    if parsed_redirect.hostname not in ("127.0.0.1", "localhost"):
        logger.warning("spotify_redirect_uri_invalid", redirect_uri=redirect_uri)
        return None
    port = parsed_redirect.port or 8888

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as exc:
        logger.warning("spotify_oauth_bind_failed", port=port, error=str(exc))
        return None

    server.auth_code = None  # type: ignore[attr-defined]
    server.oauth_error = None  # type: ignore[attr-defined]
    server.callback_path = parsed_redirect.path or "/"  # type: ignore[attr-defined]
    state = secrets.token_urlsafe(32)
    server.expected_state = state  # type: ignore[attr-defined]
    verifier, challenge = _pkce_pair()

    auth_url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {
            "client_id": settings.spotify_client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": USER_SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    logger.info("spotify_oauth_flow_started")
    try:
        opened = webbrowser.open(auth_url)
    except OSError as exc:
        logger.warning("spotify_browser_open_failed", error=str(exc))
        opened = False
    if not opened:
        logger.warning("spotify_oauth_manual_url", url=auth_url)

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
        logger.info("spotify_oauth_declined", error=server.oauth_error)  # type: ignore[attr-defined]
        return None
    if server.auth_code is None:  # type: ignore[attr-defined]
        return None

    try:
        response = httpx.post(
            "https://accounts.spotify.com/api/token",
            data={
                "grant_type": "authorization_code",
                "code": server.auth_code,  # type: ignore[attr-defined]
                "redirect_uri": redirect_uri,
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


def _load_saved_token() -> dict | None:
    if not settings.spotify_token_path.exists():
        return None
    try:
        return json.loads(settings.spotify_token_path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _save_token(token_data: dict) -> None:
    path = settings.spotify_token_path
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
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            auth=(settings.spotify_client_id, settings.spotify_client_secret),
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


def _cache_user_access_token(token_data: dict) -> None:
    expires_in = token_data.get("expires_in", 0)
    _user_token_cache["token"] = token_data["access_token"]
    _user_token_cache["expires_at"] = time.time() + max(expires_in - 30, 0)


def _get_user_access_token() -> tuple[str | None, str | None]:
    """Returns (access_token, error_message). error_message is set when a
    transient refresh failure happened and a fresh OAuth flow was
    deliberately not triggered, to avoid popping unprompted browser consent
    screens on ordinary network hiccups."""
    with _user_token_lock:
        if _user_token_cache["expires_at"] > time.time():
            return _user_token_cache["token"], None  # type: ignore[return-value]

        saved = _load_saved_token()
        if saved is not None and saved.get("refresh_token"):
            try:
                refreshed = _refresh_user_token(saved["refresh_token"])
            except _TokenRefreshError as exc:
                logger.warning("spotify_token_refresh_failed", error=str(exc))
                return None, "Couldn't reach Spotify to refresh the login. Try again shortly."
            if refreshed is not None:
                _save_token(refreshed)
                _cache_user_access_token(refreshed)
                return refreshed["access_token"], None
            # else: refresh token was rejected outright, fall through to re-auth

        token_data = _run_oauth_flow()
        if token_data is None:
            return None, "Spotify login didn't complete. Please try again."
        _save_token(token_data)
        _cache_user_access_token(token_data)
        return token_data["access_token"], None


def _find_playlist(access_token: str, name: str) -> str | None:
    response = httpx.get(
        "https://api.spotify.com/v1/me/playlists",
        headers={"Authorization": f"Bearer {access_token}"},
        params={"limit": 50},
        timeout=10,
    )
    response.raise_for_status()
    playlists = {p["name"]: p["id"] for p in response.json()["items"]}

    query = name.lower().strip()
    for playlist_name, playlist_id in playlists.items():
        if playlist_name.lower() == query:
            return playlist_id

    lowered = {n.lower(): n for n in playlists}
    for lowered_name, playlist_id in ((n, playlists[orig]) for n, orig in lowered.items()):
        if query in lowered_name:
            return playlist_id
    matches = difflib.get_close_matches(query, lowered.keys(), n=1, cutoff=FUZZY_MATCH_CUTOFF)
    if matches:
        return playlists[lowered[matches[0]]]
    return None


def _add_track_to_playlist(access_token: str, playlist_id: str, track_id: str) -> None:
    response = httpx.post(
        f"https://api.spotify.com/v1/playlists/{playlist_id}/items",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"uris": [f"spotify:track:{track_id}"]},
        timeout=10,
    )
    response.raise_for_status()


def _get_current_track(access_token: str) -> tuple[str, str, str] | None:
    """Reads what's currently playing via the Player API. Cross-platform
    by construction since it's pure HTTP, no local D-Bus/MPRIS dependency."""
    response = httpx.get(
        "https://api.spotify.com/v1/me/player/currently-playing",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    if response.status_code != 200:
        return None
    item = response.json().get("item")
    if item is None:
        return None
    artist = ", ".join(a["name"] for a in item["artists"])
    return item["id"], item["name"], artist


def _spotify_running() -> bool:
    return (
        subprocess.run(["pgrep", "-x", "spotify"], stdout=subprocess.DEVNULL).returncode
        == 0
    )


def _spotify_running_windows() -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq Spotify.exe"],
        capture_output=True,
        text=True,
    )
    return "Spotify.exe" in result.stdout


def _launch_spotify_windows() -> bool:
    spotify_path = Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe"
    if not spotify_path.exists():
        return False
    launch_windows(spotify_path)
    return True


def _wait_for_available_device(access_token: str) -> str | None:
    """Polls until Spotify shows up in the device list and returns its
    device_id. Confirmed by testing: a freshly launched Spotify appears
    here, available but not active, well before /v1/me/player (the
    active-device-only endpoint) reports anything. Explicitly targeting
    this device_id on the play call is what actually activates it,
    rather than waiting for it to become active on its own."""
    deadline = time.time() + DEVICE_READY_TIMEOUT_SECONDS
    while time.time() < deadline:
        response = httpx.get(
            "https://api.spotify.com/v1/me/player/devices",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        if response.status_code == 200:
            devices = [
                d
                for d in response.json().get("devices", [])
                if d.get("type") == "Computer"
            ]
            if devices:
                return devices[0]["id"]
        time.sleep(DEVICE_READY_POLL_INTERVAL_SECONDS)
    return None


_PLAY_SPOTIFY_SONG_DESCRIPTION = (
    "Search Spotify for a song and play it in the Spotify app. Launches "
    "Spotify automatically if it isn't already running. Do not call a "
    "separate app-launch tool for Spotify before this one. The first "
    "call ever may open a browser for one-time Spotify login."
)


@mcp.tool(description=_PLAY_SPOTIFY_SONG_DESCRIPTION)
def play_spotify_song(query: str) -> str:
    """
    Search Spotify for a song and play it in the Spotify app.

    Args:
        - query (str): what to search for (e.g. "Stairway to Heaven").

    Returns:
        - Success / error status message (str)

    Notes:
        Launches Spotify automatically if it isn't already running. Do
        not call a separate app-launch tool for Spotify before this one.
        The first call ever may open a browser for one-time Spotify login.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    try:
        result = _search_track(query)
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API."

    if result is None:
        return f"Could not find a Spotify track matching '{query}'."
    track_id, title, artist = result

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Spotify login didn't complete. Please try again."

    if platform.system() == "Windows":
        if not _spotify_running_windows():
            if not _launch_spotify_windows():
                return "Could not find Spotify installed on this machine."
    else:
        if not _spotify_running() and not launch_linux("spotify"):
            return "gtk-launch is not available on this system."

    device_id = _wait_for_available_device(token)
    if device_id is None:
        return "Spotify didn't finish starting up in time. Try again."

    try:
        response = httpx.put(
            "https://api.spotify.com/v1/me/player/play",
            headers={"Authorization": f"Bearer {token}"},
            params={"device_id": device_id},
            json={"uris": [f"spotify:track:{track_id}"]},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to start playback."

    return f"Playing '{title}' by {artist} on Spotify."


_SKIP_SPOTIFY_SONG_DESCRIPTION = "Skip to the next song in Spotify's current queue."

SKIP_CONFIRM_TIMEOUT_SECONDS = 5
SKIP_CONFIRM_POLL_INTERVAL_SECONDS = 0.2


@mcp.tool(description=_SKIP_SPOTIFY_SONG_DESCRIPTION)
def skip_spotify_song() -> str:
    """
    Skip to the next song in Spotify's current queue.

    Returns:
        - Success / error status message (str)
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Spotify login didn't complete. Please try again."

    previous = _get_current_track(token)
    previous_track_id = previous[0] if previous else None

    try:
        response = httpx.post(
            "https://api.spotify.com/v1/me/player/next",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to skip the song."

    deadline = time.time() + SKIP_CONFIRM_TIMEOUT_SECONDS
    current = _get_current_track(token)
    while (
        current is not None
        and current[0] == previous_track_id
        and time.time() < deadline
    ):
        time.sleep(SKIP_CONFIRM_POLL_INTERVAL_SECONDS)
        current = _get_current_track(token)

    if current is None:
        return "Skipped to the next song."
    _, title, artist = current
    return f"Skipped to '{title}' by {artist}."


_CREATE_SPOTIFY_PLAYLIST_DESCRIPTION = (
    "Create a new Spotify playlist under the user's account. This "
    "creates persistent state on the user's real account, so confirm "
    "with the user before calling it, don't call it immediately. The "
    "user must also say whether it should be public or private; if "
    "their request doesn't make that clear, ask them instead of "
    "guessing. The first call ever may open a browser for one-time "
    "Spotify login; later calls reuse the saved session."
)


@mcp.tool(description=_CREATE_SPOTIFY_PLAYLIST_DESCRIPTION)
def create_spotify_playlist(name: str, public: bool) -> str:
    """
    Create a new Spotify playlist under the user's account.

    Args:
        - name (str): the playlist name.
        - public (bool): whether the playlist should be public or private.

    Returns:
        - Success / error status message (str)

    Notes:
        Creates persistent state on the user's real account. Confirm
        with user before calling it, don't call it immediately.
        If the request doesn't make public/private clear, ask instead of
        guessing. The first call ever may open a browser for one-time
        Spotify login; later calls reuse the saved session.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _mutation_rate_limit_exceeded():
        return f"Rate limit reached ({MUTATION_RATE_LIMIT}/hour for playlist changes). Try again later."

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Spotify login didn't complete. Please try again."

    try:
        response = httpx.post(
            "https://api.spotify.com/v1/me/playlists",
            headers={"Authorization": f"Bearer {token}"},
            json={"name": name, "public": public},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to create the playlist."

    visibility = "public" if public else "private"
    return f"Created {visibility} playlist '{name}'."


_ADD_SONG_TO_PLAYLIST_DESCRIPTION = (
    "Search for a song and add it to an existing Spotify playlist by "
    "name. This modifies persistent state on the user's real account, "
    "so confirm with the user before calling it, don't call it "
    "immediately. The first call ever may open a browser for one-time "
    "Spotify login; later calls reuse the saved session."
)


@mcp.tool(description=_ADD_SONG_TO_PLAYLIST_DESCRIPTION)
def add_song_to_playlist(playlist_name: str, song_query: str) -> str:
    """
    Search for a song and add it to an existing Spotify playlist by name.

    Args:
        - playlist_name (str): the existing playlist to add to.
        - song_query (str): what to search for.

    Returns:
        - Success / error status message (str)

    Notes:
        This modifies persistent state on the user's real account.
        Confirm with the user before calling it, don't call it
        immediately. The first call ever may open a browser for
        one-time Spotify login; later calls reuse the saved session.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _mutation_rate_limit_exceeded():
        return f"Rate limit reached ({MUTATION_RATE_LIMIT}/hour for playlist changes). Try again later."

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Spotify login didn't complete. Please try again."

    try:
        playlist_id = _find_playlist(token, playlist_name)
    except httpx.HTTPError:
        return "Could not read your Spotify playlists."
    if playlist_id is None:
        return f"Could not find a playlist matching '{playlist_name}'."

    try:
        track = _search_track(song_query)
    except httpx.HTTPError:
        return "Could not reach Spotify's API."
    if track is None:
        return f"Could not find a Spotify track matching '{song_query}'."
    track_id, title, artist = track

    try:
        _add_track_to_playlist(token, playlist_id, track_id)
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to add the song."

    return f"Added '{title}' by {artist} to '{playlist_name}'."


_ADD_CURRENT_SONG_TO_PLAYLIST_DESCRIPTION = (
    "Add the song currently loaded in Spotify to an existing playlist by "
    "name. This modifies persistent state on the user's real account, "
    "so confirm with the user before calling it, don't call it "
    "immediately. The first call ever may open a browser for one-time "
    "Spotify login; later calls reuse the saved session."
)


@mcp.tool(description=_ADD_CURRENT_SONG_TO_PLAYLIST_DESCRIPTION)
def add_current_song_to_playlist(playlist_name: str) -> str:
    """
    Add the song currently loaded in Spotify to an existing playlist by name.

    Args:
        - playlist_name (str): the existing playlist to add to.

    Returns:
        - Success / error status message (str)

    Notes:
        This modifies persistent state on the user's real account.
        Confirm with the user before calling it, don't call it
        immediately. The first call ever may open a browser for
        one-time Spotify login; later calls reuse the saved session.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _mutation_rate_limit_exceeded():
        return f"Rate limit reached ({MUTATION_RATE_LIMIT}/hour for playlist changes). Try again later."

    token, error = _get_user_access_token()
    if error:
        return error
    if token is None:
        return "Spotify login didn't complete. Please try again."

    current = _get_current_track(token)
    if current is None:
        return "Nothing appears to be playing in Spotify right now."
    track_id, title, artist = current

    try:
        playlist_id = _find_playlist(token, playlist_name)
    except httpx.HTTPError:
        return "Could not read your Spotify playlists."
    if playlist_id is None:
        return f"Could not find a playlist matching '{playlist_name}'."

    try:
        _add_track_to_playlist(token, playlist_id, track_id)
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to add the song."

    return f"Added '{title}' by {artist} to '{playlist_name}'."


if __name__ == "__main__":
    mcp.run(transport="stdio")
