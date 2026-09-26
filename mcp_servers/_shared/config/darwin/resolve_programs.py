from pathlib import Path

DARWIN_APPLICATION_DIRS = [
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path("/Applications/Utilities"),
    Path.home() / "Applications",
]

CHROME_DARWIN_CANDIDATES = [
    "Google Chrome.app",
    "Chromium.app",
    "Google Chrome Canary.app",
]

_FUZZY_MATCH_CUTOFF = 0.65


def _iter_darwin_apps() -> dict[str, Path]:
    """
    Maps display name / bundle name (lowercase) to .app Path.
    """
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


def resolve(app_name: str) -> Path | None:
    import difflib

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


def resolve_chrome() -> Path | None:
    for app_dir in DARWIN_APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DARWIN_CANDIDATES:
            candidate_path = app_dir / candidate
            if candidate_path.exists():
                return candidate_path
    return None


def resolve_chrome_binary() -> Path | None:
    """
    The executable inside the Chrome bundle. Running it directly (rather
    than `open -a`) is what lets Mesh start its own instance with a separate
    profile and the DevTools port switched on.
    """
    app = resolve_chrome()
    if app is None:
        return None
    binary = app / "Contents" / "MacOS" / app.stem
    return binary if binary.exists() else None
