import shutil
from configparser import ConfigParser
from pathlib import Path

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

# Executables on PATH, for launching Chrome directly with Mesh's own flags
CHROME_BINARY_CANDIDATES = [
    "google-chrome",
    "google-chrome-stable",
    "chromium-browser",
    "chromium",
]

_FUZZY_MATCH_CUTOFF = 0.65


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


def resolve(app_name: str) -> str | None:
    import difflib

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


def resolve_chrome() -> str | None:
    for app_dir in APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DESKTOP_ID_CANDIDATES:
            if (app_dir / f"{candidate}.desktop").exists():
                return candidate
    return None


def resolve_chrome_binary() -> str | None:
    for candidate in CHROME_BINARY_CANDIDATES:
        path = shutil.which(candidate)
        if path:
            return path
    return None
