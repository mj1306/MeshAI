"""Linux stubs for the system-settings primitives.

Not implemented yet - macOS and Windows ship first. Every function reports
that plainly rather than failing in a way the user can't act on.

For whoever picks this up: XDG_RUNTIME_DIR and DBUS_SESSION_BUS_ADDRESS are
already forwarded to MCP server subprocesses (src/mesh/mcp_manager/client.py),
so a pactl/wpctl volume path and a brightnessctl or
/sys/class/backlight brightness path both work without touching the spawn
environment. If an implementation needs a binary on PATH, surface it from
requirements_for() in src/mesh/mcp_manager/setup.py so the console's tools
page can tell the user what's missing."""

_UNSUPPORTED = "Mesh can't control this machine's {setting} on Linux yet."


def get_audio() -> tuple[tuple[int, bool] | None, str | None]:
    return None, _UNSUPPORTED.format(setting="volume")


def set_volume(level: int) -> str | None:
    return _UNSUPPORTED.format(setting="volume")


def set_muted(muted: bool) -> str | None:
    return _UNSUPPORTED.format(setting="audio muting")


def get_brightness() -> tuple[int | None, str | None]:
    return None, _UNSUPPORTED.format(setting="screen brightness")


def set_brightness(level: int) -> str | None:
    return _UNSUPPORTED.format(setting="screen brightness")


def sleep_display() -> str | None:
    return _UNSUPPORTED.format(setting="display power")


def lock_screen() -> str | None:
    return _UNSUPPORTED.format(setting="screen lock")
