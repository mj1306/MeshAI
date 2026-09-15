"""
Browser MCP Entry
"""

from urllib.parse import urlparse

import yt_dlp
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.resolve_program_path import launch_chrome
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
    return launch_chrome(args=[url])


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
