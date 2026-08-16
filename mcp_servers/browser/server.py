import subprocess
from pathlib import Path

import yt_dlp
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("browser")

_PLAY_YOUTUBE_VIDEO_DESCRIPTION = (
    "Search YouTube for a video matching the query and play it in Chrome."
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


def _find_chrome_desktop_id() -> str | None:
    for app_dir in APPLICATION_DIRS:
        if not app_dir.is_dir(): 
            continue
        for candidate in CHROME_DESKTOP_ID_CANDIDATES:
            if (app_dir / f"{candidate}.desktop").exists():
                return candidate
    return None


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


@mcp.tool(description=_PLAY_YOUTUBE_VIDEO_DESCRIPTION)
def play_youtube_video(query: str) -> str:
    """
    Search YouTube for a video matching the query and play it in Chrome.

    Args:
        - query (str): what to search for (e.g. "never gonna give you up").

    Returns:
        - Success / error status message (str)
    
    TODO: 
        Figure out how to scale this to mac/windows pls. Might need refactoring.
    """

    chrome_id = _find_chrome_desktop_id()
    if chrome_id is None:
        return "Chrome is not installed on this machine."

    try:
        url, title = _resolve_youtube_video(query)
    except Exception:
        return f"Could not find a YouTube video matching '{query}'."

    try:
        subprocess.Popen(
            ["gtk-launch", chrome_id, url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "gtk-launch is not available on this system."

    return f"Playing '{title}' on YouTube in Chrome."


if __name__ == "__main__":
    mcp.run(transport="stdio")
