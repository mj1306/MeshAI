"""
What each MCP server needs from the person running Mesh before it can
do its job - keys in .env, a sign-in, a program on the PATH. A server
can start cleanly and still be useless without these, so the console's
tools page checks them here rather than waiting for a tool call to fail.
"""
import json
import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path

from mcp_servers._shared.resolve_program_path import resolve_chrome_binary
from mesh.config import settings


@dataclass(frozen=True)
class Requirement:
    label: str
    satisfied: bool
    # What to do about it when it isn't - one plain sentence.
    hint: str


def _env(*names: str) -> bool:
    return all(getattr(settings, name) for name in names)


def _google_credentials() -> Requirement:
    return Requirement(
        "Google API credentials",
        _env("google_client_id", "google_client_secret"),
        "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.",
    )


def _signed_in(service: str, token_path: Path) -> Requirement:
    return Requirement(
        f"Signed in to {service}",
        token_path.is_file(),
        f"Sign in to {service} on the Connections page.",
    )


def _obsidian_vault_known() -> bool:
    if settings.notes_vault_path is not None:
        return settings.notes_vault_path.is_dir()
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA")
        registry = Path(base) / "obsidian" / "obsidian.json" if base else None
    elif system == "Darwin":
        registry = Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    else:
        registry = Path.home() / ".config" / "obsidian" / "obsidian.json"
    if registry is None or not registry.is_file():
        return False
    try:
        return bool(json.loads(registry.read_text(encoding="utf-8")).get("vaults"))
    except (OSError, ValueError):
        return False


def requirements_for(server: str) -> list[Requirement]:
    """Everything `server` needs, each marked met or not. Empty when it
    works out of the box."""
    if server == "spotify":
        return [
            Requirement(
                "Spotify app credentials",
                _env("spotify_client_id", "spotify_client_secret"),
                "Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to .env.",
            ),
            _signed_in("Spotify", settings.spotify_token_path),
        ]
    if server == "gmail":
        return [_google_credentials(), _signed_in("Google", settings.gmail_token_path)]
    if server == "calendar":
        return [_google_credentials(), _signed_in("Google", settings.calendar_token_path)]
    if server == "notes":
        return [
            Requirement(
                "A notes vault",
                _obsidian_vault_known(),
                "Set NOTES_VAULT_PATH in .env, or open a vault in Obsidian once so Mesh can find it.",
            )
        ]
    if server == "browser":
        return [
            Requirement(
                "Google Chrome",
                resolve_chrome_binary() is not None,
                "Install Google Chrome so Mesh can open and read web pages.",
            )
        ]
    if server == "filesystem":
        return [
            Requirement(
                "Node.js (npx)",
                shutil.which("npx") is not None,
                "Install Node.js so npx can run the filesystem server.",
            )
        ]
    return []
