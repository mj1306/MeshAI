import difflib
import os
import random
import platform
import subprocess
import time
from pathlib import Path

import httpx
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.launch import launch_linux, launch_windows
from mcp_servers._shared.spotify_oauth import SpotifyOAuthClient, credentials_missing
from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("spotify")
logger = get_logger(__name__)

mcp = MCPServer("spotify")

_app_token_cache: dict[str, float | str] = {"token": "", "expires_at": 0.0}
_oauth = SpotifyOAuthClient()

DEVICE_READY_TIMEOUT_SECONDS = 15
DEVICE_READY_POLL_INTERVAL_SECONDS = 0.5
FUZZY_MATCH_CUTOFF = 0.65
MUTATION_RATE_LIMIT = 20
MUTATION_RATE_WINDOW_SECONDS = 3600

NOT_CONFIGURED_MESSAGE = (
    "Spotify isn't configured. Add a Spotify client ID and secret in Mesh's "
    "Settings, under Connections."
)

_ERROR_MESSAGES = {
    400: "Spotify rejected the request.",
    401: "Spotify login expired. Please try again.",
    403: "Spotify denied permission for this action (Premium may be required).",
    429: "Spotify rate-limited this request. Try again shortly.",
}

_mutation_timestamps: list[float] = []


def _credentials_missing() -> bool:
    return credentials_missing()


def _map_spotify_error(status_code: int, body: str) -> str:
    logger.warning("spotify_api_error", status_code=status_code, body=body)
    if status_code == 401:
        _oauth.invalidate_cache()
    return _ERROR_MESSAGES.get(status_code, f"Spotify request failed (HTTP {status_code}).")


def _mutation_rate_limit_exceeded() -> bool:
    now = time.time()
    while _mutation_timestamps and now - _mutation_timestamps[0] > MUTATION_RATE_WINDOW_SECONDS:
        _mutation_timestamps.pop(0)
    if len(_mutation_timestamps) >= MUTATION_RATE_LIMIT:
        return True
    _mutation_timestamps.append(now)
    return False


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


# album the track came from, so playback has a queue to skip through
_album_of: dict[str, str] = {}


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
    album_uri = (track.get("album") or {}).get("uri")
    if album_uri:
        _album_of[track["id"]] = album_uri
    return track["id"], track["name"], artist



def _get_user_access_token() -> tuple[str | None, str | None]:
    return _oauth.get_access_token()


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

    track_uri = f"spotify:track:{track_id}"
    album_uri = _album_of.get(track_id)
    # a lone uri makes a one-song queue and "next" replays it. playing the track
    # inside its album gives skip somewhere to go
    body = {"context_uri": album_uri, "offset": {"uri": track_uri}} if album_uri else {"uris": [track_uri]}
    try:
        response = httpx.put(
            "https://api.spotify.com/v1/me/player/play",
            headers={"Authorization": f"Bearer {token}"},
            params={"device_id": device_id},
            json=body,
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to start playback."

    return f"Playing '{title}' by {artist} on Spotify."


def _playlist_tracks(access_token: str, playlist_id: str) -> list[dict]:
    tracks: list[dict] = []
    # /items, not the older /tracks - that one is 403 for newer apps
    url = f"https://api.spotify.com/v1/playlists/{playlist_id}/items"
    params = {"limit": 100, "fields": "next,items(item(id,uri,name,artists(name)))"}
    while url and len(tracks) < 500:
        response = httpx.get(url, params=params, headers={"Authorization": f"Bearer {access_token}"}, timeout=10)
        response.raise_for_status()
        data = response.json()
        for entry in data.get("items", []):
            track = entry.get("item")
            if track and track.get("uri") and track.get("artists") is not None:
                tracks.append(track)
        url, params = data.get("next"), None
    return tracks


def _pick_from_playlist(tracks: list[dict], query: str | None) -> dict | None:
    """a song or artist name narrows it down, else anything in the playlist"""
    if not tracks:
        return None
    if not query or not query.strip():
        return random.choice(tracks)
    q = query.lower().strip()
    hits = [
        t for t in tracks
        if q in t["name"].lower() or any(q in a["name"].lower() for a in t["artists"])
    ]
    if hits:
        return random.choice(hits)
    names = {f"{t['name']} {' '.join(a['name'] for a in t['artists'])}".lower(): t for t in tracks}
    close = difflib.get_close_matches(q, names.keys(), n=1, cutoff=0.5)
    return names[close[0]] if close else None


def _ensure_spotify_running() -> str | None:
    if platform.system() == "Windows":
        if not _spotify_running_windows() and not _launch_spotify_windows():
            return "Could not find Spotify installed on this machine."
    elif not _spotify_running() and not launch_linux("spotify"):
        return "gtk-launch is not available on this system."
    return None


_PLAY_FROM_PLAYLIST_DESCRIPTION = (
    "Play music from one of the user's own Spotify playlists, by playlist name. "
    "Use this whenever the user says 'from my <name> playlist'. Optionally "
    "narrow to a song or artist within that playlist; with no song_query it "
    "picks any track. Playback continues through the playlist afterwards."
)


@mcp.tool(description=_PLAY_FROM_PLAYLIST_DESCRIPTION)
def play_from_playlist(playlist_name: str, song_query: str | None = None) -> str:
    """
    Play a track from one of the user's playlists, continuing through the playlist.

    Args:
        - playlist_name (str): the user's playlist, matched loosely by name.
        - song_query (str | None): a song or artist to pick within it; any track if omitted.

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

    try:
        playlist_id = _find_playlist(token, playlist_name)
        if playlist_id is None:
            return f"Could not find a playlist matching '{playlist_name}'."
        tracks = _playlist_tracks(token, playlist_id)
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not read your Spotify playlists."

    track = _pick_from_playlist(tracks, song_query)
    if track is None:
        what = f"'{song_query}'" if song_query else "any track"
        return f"Could not find {what} in the '{playlist_name}' playlist."

    launch_error = _ensure_spotify_running()
    if launch_error:
        return launch_error
    device_id = _wait_for_available_device(token)
    if device_id is None:
        return "Spotify didn't finish starting up in time. Try again."

    try:
        response = httpx.put(
            "https://api.spotify.com/v1/me/player/play",
            headers={"Authorization": f"Bearer {token}"},
            params={"device_id": device_id},
            json={"context_uri": f"spotify:playlist:{playlist_id}", "offset": {"uri": track["uri"]}},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return _map_spotify_error(exc.response.status_code, exc.response.text)
    except httpx.HTTPError:
        return "Could not reach Spotify's API to start playback."

    artist = ", ".join(a["name"] for a in track["artists"])
    return f"Playing '{track['name']}' by {artist} from your '{playlist_name}' playlist."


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
