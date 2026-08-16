"""
System MCP Entry
"""

import difflib
import subprocess
from configparser import ConfigParser
from pathlib import Path

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("system-control")

_OPEN_APP_DESCRIPTION = (
    "Open an application on this machine by name, e.g. 'firefox' or 'vs code'."
)

APPLICATION_DIRS = [
    Path("/usr/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]


def _iter_desktop_entries() -> dict[str, str]:
    """
    Maps display name (lowercase) to desktop file id, for gtk-launch.
    """
    entries: dict[str, str] = {}
    for app_dir in APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for desktop_file in app_dir.glob("*.desktop"):
            parser = ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(desktop_file, encoding="utf-8")
            except Exception:
                continue
            if "Desktop Entry" not in parser:
                continue
            section = parser["Desktop Entry"]
            if section.get("NoDisplay", "false").lower() == "true":
                continue
            name = section.get("Name")
            if not name:
                continue
            entries[name.lower()] = desktop_file.stem
    return entries


def _resolve_app(app_name: str) -> str | None:
    entries = _iter_desktop_entries()
    query = app_name.lower().strip()
    if query in entries:
        return entries[query]
    matches = difflib.get_close_matches(query, entries.keys(), n=1, cutoff=0.5)
    if matches:
        return entries[matches[0]]
    for name, desktop_id in entries.items():
        if query in name:
            return desktop_id
    return None


@mcp.tool(description=_OPEN_APP_DESCRIPTION)
def open_app(app_name: str) -> str:
    """
    Open an application on this machine by name 

    Args: 
        - app_name (str): (e.g. "firefox", "vs code").

    Returns: 
        - Success / Error status message (str)
    
    TODO: 
        Figure out how to scale this to mac/windows pls. Might need refactoring.
    
    """
    desktop_id = _resolve_app(app_name)
    if desktop_id is None:
        return f"Could not find an installed application matching '{app_name}'."

    try:
        subprocess.Popen(
            ["gtk-launch", desktop_id],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "gtk-launch is not available on this system."

    return f"Launched '{app_name}' ({desktop_id})."


if __name__ == "__main__":
    mcp.run(transport="stdio")
