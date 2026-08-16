"""
Browser MCP Entry
"""

import platform
from pathlib import Path

import yt_dlp
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.launch import launch_linux, launch_windows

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
    """
    is_windows = platform.system() == "Windows"

    if is_windows:
        chrome_path = _find_chrome_path_windows()
        if chrome_path is None:
            return "Chrome is not installed on this machine."
    else:
        chrome_id = _find_chrome_desktop_id()
        if chrome_id is None:
            return "Chrome is not installed on this machine."

    try:
        url, title = _resolve_youtube_video(query)
    except Exception:
        return f"Could not find a YouTube video matching '{query}'."

    if is_windows:
        launch_windows(chrome_path, args=[url])
        return f"Playing '{title}' on YouTube in Chrome."

    if not launch_linux(chrome_id, args=[url]):
        return "gtk-launch is not available on this system."

    return f"Playing '{title}' on YouTube in Chrome."


if __name__ == "__main__":
    mcp.run(transport="stdio")
