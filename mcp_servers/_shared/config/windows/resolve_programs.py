import os
from pathlib import Path

_FUZZY_MATCH_CUTOFF = 0.65


def _iter_windows_shortcuts() -> dict[str, Path]:
    """
    Maps display name (lowercase) to Start Menu shortcut path.
    """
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


def resolve(app_name: str) -> Path | None:
    import difflib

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


def resolve_chrome() -> str | None:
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


def resolve_chrome_binary() -> str | None:
    # App Paths already points at chrome.exe itself
    return resolve_chrome()
