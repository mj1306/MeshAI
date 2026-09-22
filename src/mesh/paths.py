"""Where Mesh reads its bundled files and where it writes its own state.

A packaged app has two very different directories, and until now Mesh had
only one - everything hung off the repo root via ``__file__``. Frozen, that
lands inside the application bundle, which is read-only and code-signed, so
the first ``mkdir`` at startup fails.

- :func:`resource_dir` is read-only and ships with the app (PyInstaller's
  ``_MEIPASS`` when frozen, the checkout otherwise). Never write here.
- :func:`user_data_dir` is writable and per-user. Everything Mesh creates at
  runtime - logs, the sessions DB, OAuth tokens, downloaded models - goes here.

Outside a frozen build both resolve to the repo root, so a developer checkout
behaves exactly as it always has and no dev workflow changes.

``MESH_DATA_DIR`` overrides the writable root. It has to be forwarded
explicitly to MCP server subprocesses, which get a scrubbed environment (see
``_DESKTOP_SESSION_ENV_VARS`` in mcp_manager/client.py).
"""

import os
import sys
from pathlib import Path

APP_NAME = "Mesh"
DATA_DIR_ENV_VAR = "MESH_DATA_DIR"

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def is_frozen() -> bool:
    """True inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Read-only files shipped with Mesh, e.g. config/mcp_servers.yaml."""
    if is_frozen():
        # _MEIPASS is the unpacked bundle; for a onedir build it is the
        # _internal/ directory beside the executable.
        meipass = getattr(sys, "_MEIPASS", None)
        return Path(meipass) if meipass else Path(sys.executable).resolve().parent
    return _REPO_ROOT


def user_data_dir() -> Path:
    """Writable per-user state. In a checkout this is the repo root, which is
    where all of these files already live."""
    override = os.environ.get(DATA_DIR_ENV_VAR)
    if override:
        return Path(override).expanduser()

    if not is_frozen():
        return _REPO_ROOT

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / APP_NAME
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / APP_NAME.lower()


def user_log_dir() -> Path:
    return user_data_dir() / "logs"


def models_dir() -> Path:
    """Kokoro and wake-word models. Committed under a checkout; downloaded on
    first run when packaged."""
    return user_data_dir() / "models"


def ensure_dir(path: Path) -> Path:
    """mkdir that actually works against the per-user root.

    The data dir is nested (~/Library/Application Support/Mesh/logs), so a
    plain mkdir(exist_ok=True) raises FileNotFoundError the first time - the
    intermediate directories don't exist yet.
    """
    path.mkdir(parents=True, exist_ok=True)
    return path
