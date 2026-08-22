"""
Browser MCP Entry
"""

import platform
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.launch import launch_darwin, launch_linux, launch_windows
from mesh.logging import configure_subprocess_logging

configure_subprocess_logging("browser")

mcp = MCPServer("browser")

_PLAY_YOUTUBE_VIDEO_DESCRIPTION = (
    "Search YouTube for a video matching the query and play it in Chrome."
)
_OPEN_URL_DESCRIPTION = (
    "Open a specific web page in Chrome. Use this to show the user a page "
    "you already have the exact URL for (e.g. a result from web search), "
    "not to search - pass the literal http(s) URL, never a search query."
)

_PLAY_YOUTUBE_MUSIC_DESCRIPTION = (
    "Search Youtube music for a song/video matching the query and play it in Chrome."
)
APPLICATION_DIRS = [
    Path("/usr/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]

CHROME_DESKTOP_ID_CANDIDATES = [
    "google-chrome",
    "com.google.Chrome",
    "google-chrome-stable",
    "chromium-browser",
    "chromium",
]

DARWIN_APPLICATION_DIRS = [
    Path("/Applications"),
    Path.home() / "Applications",
    Path("/System/Applications"),
]

CHROME_DARWIN_CANDIDATES = [
    "Google Chrome.app",
    "Chromium.app",
    "Google Chrome Canary.app",
]


def _find_chrome_desktop_id() -> str | None:
    for app_dir in APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DESKTOP_ID_CANDIDATES:
            if (app_dir / f"{candidate}.desktop").exists():
                return candidate
    return None


def _find_chrome_path_windows() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
        ) as key:
            path, _ = winreg.QueryValueEx(key, "")
            return path
    except OSError:
        return None


def _find_chrome_path_darwin() -> Path | None:
    for app_dir in DARWIN_APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DARWIN_CANDIDATES:
            candidate_path = app_dir / candidate
            if candidate_path.exists():
                return candidate_path
    return None


def _is_http_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _resolve_youtube_video(query: str) -> tuple[str, str]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "default_search": "ytsearch1",
        "noplaylist": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(query, download=False)
        entry = info["entries"][0] if "entries" in info else info
        return entry["webpage_url"], entry["title"]


def _resolve_youtube_music(query: str) -> tuple[str, str]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "default_search": "ytsearch1",
        "noplaylist": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(query, download=False)
        entry = info["entries"][0] if "entries" in info else info
        return f"https://music.youtube.com/watch?v={entry['id']}", entry["title"]


def _open_in_chrome(url: str) -> str | None:
    system = platform.system()

    if system == "Windows":
        chrome_path = _find_chrome_path_windows()
        if chrome_path is None:
            return "Chrome is not installed on this machine."
        launch_windows(chrome_path, args=[url])
        return None
    elif system == "Darwin":
        chrome_darwin_path = _find_chrome_path_darwin()
        if chrome_darwin_path is None:
            return "Chrome is not installed on this machine."
        if not launch_darwin(chrome_darwin_path, args=[url]):
            return "open is not available on this system."
        return None
    else:
        chrome_id = _find_chrome_desktop_id()
        if chrome_id is None:
            return "Chrome is not installed on this machine."
        if not launch_linux(chrome_id, args=[url]):
            return "gtk-launch is not available on this system."
        return None


@mcp.tool(description=_PLAY_YOUTUBE_VIDEO_DESCRIPTION)
def play_youtube_video(query: str) -> str:
    """
    Search YouTube for a video matching the query and play it in Chrome.

    Args:
        - query (str): what to search for (e.g. "never gonna give you up").

    Returns:
        - Success / error status message (str)
    """
    try:
        url, title = _resolve_youtube_video(query)
    except Exception:
        return f"Could not find a YouTube video matching '{query}'."

    err = _open_in_chrome(url)
    if err:
        return err

    return f"Playing '{title}' on YouTube in Chrome."


@mcp.tool(description=_PLAY_YOUTUBE_MUSIC_DESCRIPTION)
def play_youtube_music(query: str) -> str:
    """
    Search YouTube Music for a song/video matching the query and play it in Chrome.

    Args:
        - query (str): what to search for (e.g. "never gonna give you up").

    Returns:
        - Success / error status message (str)
    """
    try:
        url, title = _resolve_youtube_music(query)
    except Exception:
        return f"Could not find YouTube Music matching '{query}'."

    err = _open_in_chrome(url)
    if err:
        return err

    return f"Playing '{title}' on YouTube Music in Chrome."


@mcp.tool(description=_OPEN_URL_DESCRIPTION)
def open_url(url: str) -> str:
    """
    Open a specific web page in Chrome.

    Args:
        - url (str): the exact http(s) URL to open (not a search query).

    Returns:
        - Success / error status message (str)
    """
    if not _is_http_url(url):
        return "That's not a valid http(s) URL."

    error = _open_in_chrome(url)
    if error:
        return error
    return f"Opened {url} in Chrome."


if __name__ == "__main__":
    mcp.run(transport="stdio")
