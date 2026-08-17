"""Cross-platform "launch a program" primitives shared by MCP servers that
open GUI apps (system_control, browser, spotify). Each server still owns its
own logic for resolving *what* to launch (desktop file lookup, registry
lookup, etc) - this only handles *how*."""

import os
import subprocess
from pathlib import Path


def launch_windows(target: str | Path, args: list[str] | None = None) -> None:
    if args:
        subprocess.Popen([str(target), *args])
    else:
        os.startfile(str(target))  # type: ignore[attr-defined]


def launch_linux(desktop_id: str, args: list[str] | None = None) -> bool:
    """Returns False if gtk-launch isn't available on this system."""
    try:
        subprocess.Popen(
            ["gtk-launch", desktop_id, *(args or [])],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return False
    return True

def launch_darwin(target: str | Path, args: list[str] | None = None) -> bool:
    """Returns False if 'open' isn't available on this system."""
    try:
        subprocess.Popen(
            ["open", "-a", str(target), *(args or [])],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return False
    return True

