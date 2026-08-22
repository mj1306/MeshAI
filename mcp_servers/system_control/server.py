"""
System MCP Entry
"""

import difflib
import os
import platform
from configparser import ConfigParser
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.launch import launch_darwin, launch_linux, launch_windows
from mesh.logging import configure_subprocess_logging

configure_subprocess_logging("system-control")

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

DARWIN_APPLICATION_DIRS = [
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path("/Applications/Utilities"),
    Path.home() / "Applications",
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


_FUZZY_MATCH_CUTOFF = 0.65


def _resolve_app(app_name: str) -> str | None:
    entries = _iter_desktop_entries()
    query = app_name.lower().strip()
    if query in entries:
        return entries[query]
    for name, desktop_id in entries.items():
        if query in name:
            return desktop_id
    matches = difflib.get_close_matches(query, entries.keys(), n=1, cutoff=_FUZZY_MATCH_CUTOFF)
    if matches:
        return entries[matches[0]]
    return None


def _iter_windows_shortcuts() -> dict[str, Path]:
    """Maps display name (lowercase) to Start Menu shortcut path."""
    shortcut_dirs = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    entries: dict[str, Path] = {}
    for shortcut_dir in shortcut_dirs:
        if not shortcut_dir.is_dir():
            continue
        for shortcut in shortcut_dir.rglob("*.lnk"):
            entries[shortcut.stem.lower()] = shortcut
    return entries


def _resolve_app_windows(app_name: str) -> Path | None:
    entries = _iter_windows_shortcuts()
    query = app_name.lower().strip()
    if query in entries:
        return entries[query]
    for name, path in entries.items():
        if query in name:
            return path
    matches = difflib.get_close_matches(query, entries.keys(), n=1, cutoff=_FUZZY_MATCH_CUTOFF)
    if matches:
        return entries[matches[0]]
    return None


def _iter_darwin_apps() -> dict[str, Path]:
    """Maps display name / bundle name (lowercase) to .app Path."""
    import plistlib

    entries: dict[str, Path] = {}
    for app_dir in DARWIN_APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for app in app_dir.glob("*.app"):
            entries[app.stem.lower()] = app
            plist_path = app / "Contents" / "Info.plist"
            if plist_path.exists():
                try:
                    with open(plist_path, "rb") as f:
                        pl = plistlib.load(f)
                        for key in ("CFBundleDisplayName", "CFBundleName"):
                            val = pl.get(key)
                            if val and isinstance(val, str):
                                entries[val.lower()] = app
                except Exception:
                    pass
    return entries


def _resolve_app_darwin(app_name: str) -> Path | None:
    entries = _iter_darwin_apps()
    query = app_name.lower().strip()
    if query in entries:
        return entries[query]
    for name, path in entries.items():
        if query in name:
            return path
    matches = difflib.get_close_matches(query, entries.keys(), n=1, cutoff=_FUZZY_MATCH_CUTOFF)
    if matches:
        return entries[matches[0]]
    return None


@mcp.tool(description=_OPEN_APP_DESCRIPTION)
def open_app(app_name: str) -> str:
    """
    Open an application on this machine by name 

    Args: 
        - app_name (str): (e.g. "firefox", "vs code").

    Returns:
        - Success / Error status message (str)
    """
    if platform.system() == "Windows":
        shortcut = _resolve_app_windows(app_name)
        if shortcut is None:
            return f"Could not find an installed application matching '{app_name}'."
        launch_windows(shortcut)
        return f"Launched '{app_name}'."
    elif platform.system() == "Darwin":
        app_path = _resolve_app_darwin(app_name)
        if app_path is None:
            return f"Could not find an installed application matching '{app_name}'."
        if not launch_darwin(app_path):
            return "open is not available on this system."
        return f"Launched '{app_name}' ({app_path.stem})."

    desktop_id = _resolve_app(app_name)
    if desktop_id is None:
        return f"Could not find an installed application matching '{app_name}'."

    if not launch_linux(desktop_id):
        return "gtk-launch is not available on this system."

    return f"Launched '{app_name}' ({desktop_id})."


if __name__ == "__main__":
    mcp.run(transport="stdio")
