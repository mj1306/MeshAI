"""
Spotify MCP Entry

This one is excruciatingly long and idk how much more of this I can do myself.

TODO:
    Complete spotiufy Windows intgr
"""

import difflib
import http.server
import json
import subprocess
import time
import urllib.parse
import webbrowser

import httpx
from mcp.server.mcpserver import MCPServer

from mesh.config import settings

mcp = MCPServer("spotify")

_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}

MPRIS_READY_TIMEOUT_SECONDS = 15
MPRIS_POLL_INTERVAL_SECONDS = 0.5
OAUTH_CALLBACK_TIMEOUT_SECONDS = 120
USER_SCOPES = (
    "playlist-modify-public playlist-modify-private "
    "playlist-read-private user-read-private"
)

NOT_CONFIGURED_MESSAGE = (
    "Spotify isn't configured. Add SPOTIFY_CLIENT_ID and "
    "SPOTIFY_CLIENT_SECRET to .env."
)


def _credentials_missing() -> bool:
    return not settings.spotify_client_id or not settings.spotify_client_secret


def _get_app_access_token() -> str:
    if _token_cache["expires_at"] > time.time():
        return _token_cache["token"]  # type: ignore[return-value]

    response = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={"grant_type": "client_credentials"},
        auth=(settings.spotify_client_id, settings.spotify_client_secret),
        timeout=10,
    )
    response.raise_for_status()
    payload = response.json()
    _token_cache["token"] = payload["access_token"]
    _token_cache["expires_at"] = time.time() + payload["expires_in"] - 30
    return _token_cache["token"]  # type: ignore[return-value]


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
        query = urllib.parse.urlparse(self.path).query
        code = urllib.parse.parse_qs(query).get("code", [None])[0]
        self.server.auth_code = code  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        message = "Connected. You can close this tab." if code else "Login failed."
        self.wfile.write(f"<html><body>{message}</body></html>".encode())

    def log_message(self, *args: object) -> None:
        pass


def _run_oauth_flow() -> dict | None:
    redirect_uri = settings.spotify_redirect_uri
    port = urllib.parse.urlparse(redirect_uri).port or 8888

    server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
    server.auth_code = None  # type: ignore[attr-defined]

    auth_url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {
            "client_id": settings.spotify_client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": USER_SCOPES,
        }
    )
    webbrowser.open(auth_url)

    server.timeout = 5
    deadline = time.time() + OAUTH_CALLBACK_TIMEOUT_SECONDS
    while server.auth_code is None and time.time() < deadline:  # type: ignore[attr-defined]
        server.handle_request()
    server.server_close()

    if server.auth_code is None:  # type: ignore[attr-defined]
        return None

    response = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "authorization_code",
            "code": server.auth_code,  # type: ignore[attr-defined]
            "redirect_uri": redirect_uri,
        },
        auth=(settings.spotify_client_id, settings.spotify_client_secret),
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def _load_saved_token() -> dict | None:
    if not settings.spotify_token_path.exists():
        return None
    try:
        return json.loads(settings.spotify_token_path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _save_token(token_data: dict) -> None:
    settings.spotify_token_path.write_text(json.dumps(token_data))


def _refresh_user_token(refresh_token: str) -> dict | None:
    response = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        auth=(settings.spotify_client_id, settings.spotify_client_secret),
        timeout=10,
    )
    if response.status_code != 200:
        return None
    data = response.json()
    data.setdefault("refresh_token", refresh_token)
    return data


def _get_user_access_token() -> str | None:
    saved = _load_saved_token()
    if saved is not None:
        refreshed = _refresh_user_token(saved["refresh_token"])
        if refreshed is not None:
            _save_token(refreshed)
            return refreshed["access_token"]

    token_data = _run_oauth_flow()
    if token_data is None:
        return None
    _save_token(token_data)
    return token_data["access_token"]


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
    matches = difflib.get_close_matches(query, lowered.keys(), n=1, cutoff=0.5)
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


def _get_current_track() -> tuple[str, str, str] | None:
    """
    Reads the track Spotify has loaded right now, straight from MPRIS.

    The alternative is Spotify's own "currently playing" API call,
    which needs an extra OAuth scope. 
    MPRIS is local and needs nothing but the API call might be the right
    move for scalability.

    TODO: 
    Look into the feasability of refactoring to the API call.
    """
    trackid = subprocess.run(
        ["playerctl", "-p", "spotify", "metadata", "mpris:trackid"],
        capture_output=True,
        text=True,
    )
    if trackid.returncode != 0 or not trackid.stdout.strip():
        return None
    track_id = trackid.stdout.strip().rsplit("/", 1)[-1]

    title = subprocess.run(
        ["playerctl", "-p", "spotify", "metadata", "xesam:title"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    artist = subprocess.run(
        ["playerctl", "-p", "spotify", "metadata", "xesam:artist"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    return track_id, title, artist


def _spotify_running() -> bool:
    return (
        subprocess.run(["pgrep", "-x", "spotify"], stdout=subprocess.DEVNULL).returncode
        == 0
    )


def _wait_for_mpris_ready() -> bool:
    """
    Polls until Spotify's MPRIS interface actually responds.

    Checking that the process exists isn't enough. 
    Spotify forks fast but takes a few seconds longer to 
    register on D-Bus, and a command sent before that point gets silently dropped.

    TODO:
    Implement for Windows
    
    """
    deadline = time.time() + MPRIS_READY_TIMEOUT_SECONDS
    while time.time() < deadline:
        result = subprocess.run(
            ["playerctl", "-p", "spotify", "status"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            return True
        time.sleep(MPRIS_POLL_INTERVAL_SECONDS)
    return False


_PLAY_SPOTIFY_SONG_DESCRIPTION = (
    "Search Spotify for a song and play it in the Spotify app. Launches "
    "Spotify automatically if it isn't already running. Do not call a "
    "separate app-launch tool for Spotify before this one."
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
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    try:
        result = _search_track(query)
    except httpx.HTTPStatusError as exc:
        return f"Spotify search failed: {exc.response.status_code} {exc.response.text}"
    except httpx.HTTPError:
        return "Could not reach Spotify's API."

    if result is None:
        return f"Could not find a Spotify track matching '{query}'."
    track_id, title, artist = result

    if not _spotify_running():
        try:
            subprocess.Popen(
                ["gtk-launch", "spotify"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            return "gtk-launch is not available on this system."

    if not _wait_for_mpris_ready():
        return "Spotify didn't finish starting up in time. Try again."

    try:
        subprocess.run(
            ["playerctl", "-p", "spotify", "open", f"spotify:track:{track_id}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return "playerctl is not available on this system."

    return f"Playing '{title}' by {artist} on Spotify."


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

    token = _get_user_access_token()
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
    except httpx.HTTPError as exc:
        return f"Could not create the playlist: {exc}"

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

    token = _get_user_access_token()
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
    except httpx.HTTPError as exc:
        return f"Could not add the song to the playlist: {exc}"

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

    current = _get_current_track()
    if current is None:
        return "Nothing appears to be playing in Spotify right now."
    track_id, title, artist = current

    token = _get_user_access_token()
    if token is None:
        return "Spotify login didn't complete. Please try again."

    try:
        playlist_id = _find_playlist(token, playlist_name)
    except httpx.HTTPError:
        return "Could not read your Spotify playlists."
    if playlist_id is None:
        return f"Could not find a playlist matching '{playlist_name}'."

    try:
        _add_track_to_playlist(token, playlist_id, track_id)
    except httpx.HTTPError as exc:
        return f"Could not add the song to the playlist: {exc}"

    return f"Added '{title}' by {artist} to '{playlist_name}'."


if __name__ == "__main__":
    mcp.run(transport="stdio")
