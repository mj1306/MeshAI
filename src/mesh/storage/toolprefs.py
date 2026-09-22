"""
Tools switched off from the console. Only ever takes away from what the
yaml allows; re-read on change so a toggle applies on the next turn.
"""

import json
import threading

from mesh.config import settings
from mesh.paths import ensure_dir

_lock = threading.Lock()
_cache: tuple[float, frozenset[str]] = (-1.0, frozenset())


def disabled() -> frozenset[str]:
    global _cache
    path = settings.tool_prefs_path
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return frozenset()
    with _lock:
        if _cache[0] == mtime:
            return _cache[1]
        try:
            names = json.loads(path.read_text(encoding="utf-8")).get("disabled", [])
        except (OSError, ValueError, AttributeError):
            names = []
        _cache = (mtime, frozenset(n for n in names if isinstance(n, str)))
        return _cache[1]


def set_enabled(name: str, enabled: bool) -> None:
    global _cache
    current = set(disabled())
    with _lock:
        if enabled:
            current.discard(name)
        else:
            current.add(name)
        path = settings.tool_prefs_path
        ensure_dir(path.parent)
        path.write_text(json.dumps({"disabled": sorted(current)}, indent=2), encoding="utf-8")
        _cache = (path.stat().st_mtime, frozenset(current))
