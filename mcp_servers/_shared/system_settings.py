"""Cross-platform "read and change a system setting" primitives shared by the
system_control MCP server: output volume, mute, screen brightness, display
sleep and screen lock.

Mirrors resolve_program_path.py - this module picks the platform, and each
config/<platform>/system_settings.py does the work. Every function follows the
same convention as launch_app_by_name: a returned string is a user-facing
error message, and None means success. Getters return (value, error).

All three platform modules are imported here at module scope, so none of them
may import a platform-only library at *their* module scope - CI imports every
server on all three OSes (scripts/ci/import_all.py)."""

import platform
from typing import NamedTuple

from mcp_servers._shared.config.darwin import system_settings as _darwin
from mcp_servers._shared.config.linux import system_settings as _linux
from mcp_servers._shared.config.windows import system_settings as _windows


class AudioState(NamedTuple):
    volume: int  # 0-100
    muted: bool


def _impl():
    system = platform.system()
    if system == "Windows":
        return _windows
    if system == "Darwin":
        return _darwin
    return _linux


def get_audio() -> tuple[AudioState | None, str | None]:
    """Reads volume and mute together - on macOS that's one osascript call,
    and callers essentially always want both."""
    state, error = _impl().get_audio()
    if error:
        return None, error
    return AudioState(*state), None


def set_volume(level: int) -> str | None:
    return _impl().set_volume(level)


def set_muted(muted: bool) -> str | None:
    return _impl().set_muted(muted)


def get_brightness() -> tuple[int | None, str | None]:
    return _impl().get_brightness()


def set_brightness(level: int) -> str | None:
    return _impl().set_brightness(level)


def sleep_display() -> str | None:
    return _impl().sleep_display()


def lock_screen() -> str | None:
    return _impl().lock_screen()
