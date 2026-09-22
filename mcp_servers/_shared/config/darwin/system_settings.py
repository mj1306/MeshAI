"""macOS implementations of the system-settings primitives: volume and mute
through osascript, screen brightness through the private DisplayServices
framework, display sleep through pmset, screen lock through login.framework.

Every macOS-only library load happens inside a function: this module is
imported on Windows and Linux too, because the dispatcher imports all three
platform modules at module scope and CI exec_modules every server on all
three OSes (scripts/ci/import_all.py)."""

import ctypes
import re
import subprocess

_CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_DISPLAY_SERVICES = (
    "/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices"
)
_LOGIN = "/System/Library/PrivateFrameworks/login.framework/Versions/A/login"

# "output volume:81, input volume:71, alert volume:100, output muted:true"
_VOLUME_PATTERN = re.compile(r"output volume:(\d+)")
_MUTED_PATTERN = re.compile(r"output muted:(true|false)")

_BRIGHTNESS_UNAVAILABLE = (
    "Couldn't reach the display brightness control on this version of macOS."
)
_NO_SOFTWARE_BRIGHTNESS = (
    "This Mac's main display doesn't support software brightness control - an "
    "external monitor usually has to be adjusted with its own buttons."
)


def _run(command: list[str]) -> tuple[str | None, str | None]:
    """Runs a short command, returning (stdout, error message)."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return None, f"{command[0]} is not available on this system."
    except subprocess.TimeoutExpired:
        return None, "The system didn't respond to that command."

    if result.returncode != 0:
        return None, result.stderr.strip() or "The system rejected that command."
    return result.stdout.strip(), None


def _osascript(script: str) -> tuple[str | None, str | None]:
    return _run(["osascript", "-e", script])


def get_audio() -> tuple[tuple[int, bool] | None, str | None]:
    """Volume and mute come back from one osascript call - each call costs
    ~150-300ms, and the two are always wanted together."""
    output, error = _osascript("get volume settings")
    if error:
        return None, error

    volume = _VOLUME_PATTERN.search(output or "")
    muted = _MUTED_PATTERN.search(output or "")
    if not volume or not muted:
        # Some output devices report "missing value" instead of a level.
        return None, "This Mac's output device doesn't report a volume level."
    return (int(volume.group(1)), muted.group(1) == "true"), None


def set_volume(level: int) -> str | None:
    # Note: macOS unmutes the output as a side effect of setting a level,
    # which is how its own volume keys behave - so mute has to be applied
    # after a volume change, never before.
    _, error = _osascript(f"set volume output volume {level}")
    return error


def set_muted(muted: bool) -> str | None:
    _, error = _osascript(f"set volume output muted {'true' if muted else 'false'}")
    return error


def _display_services() -> tuple[ctypes.CDLL | None, int, str | None]:
    """Loads the DisplayServices private framework and resolves the main
    display. Returns (framework, display id, error).

    DisplayServices is private API - the same category as CGSession, which
    macOS 26 removed - so a missing library or symbol is reported as an
    ordinary error rather than raised at the user."""
    try:
        core_graphics = ctypes.CDLL(_CORE_GRAPHICS)
        display_services = ctypes.CDLL(_DISPLAY_SERVICES)

        core_graphics.CGMainDisplayID.restype = ctypes.c_uint32
        display_services.DisplayServicesGetBrightness.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_float),
        ]
        display_services.DisplayServicesGetBrightness.restype = ctypes.c_int
        display_services.DisplayServicesSetBrightness.argtypes = [
            ctypes.c_uint32,
            ctypes.c_float,
        ]
        display_services.DisplayServicesSetBrightness.restype = ctypes.c_int
        display_services.DisplayServicesCanChangeBrightness.argtypes = [ctypes.c_uint32]
        display_services.DisplayServicesCanChangeBrightness.restype = ctypes.c_bool

        return display_services, core_graphics.CGMainDisplayID(), None
    except (OSError, AttributeError):
        return None, 0, _BRIGHTNESS_UNAVAILABLE


def get_brightness() -> tuple[int | None, str | None]:
    display_services, display_id, error = _display_services()
    if error:
        return None, error

    value = ctypes.c_float(0)
    if display_services.DisplayServicesGetBrightness(display_id, ctypes.byref(value)) != 0:
        return None, _NO_SOFTWARE_BRIGHTNESS
    return round(value.value * 100), None


def set_brightness(level: int) -> str | None:
    display_services, display_id, error = _display_services()
    if error:
        return error

    if not display_services.DisplayServicesCanChangeBrightness(display_id):
        return _NO_SOFTWARE_BRIGHTNESS
    if display_services.DisplayServicesSetBrightness(display_id, level / 100) != 0:
        return "The display didn't accept the brightness change."
    return None


def sleep_display() -> str | None:
    _, error = _run(["pmset", "displaysleepnow"])
    return error


def lock_screen() -> str | None:
    """SACLockScreenImmediate is what the Apple menu's own "Lock Screen" item
    calls. Unlike the Ctrl-Cmd-Q keystroke it needs no Accessibility
    permission, and unlike CGSession -suspend it still exists in macOS 26."""
    try:
        ctypes.CDLL(_LOGIN).SACLockScreenImmediate()
    except (OSError, AttributeError):
        # Display sleep locks too on any machine set to ask for a password
        # after sleep, which is the default.
        return sleep_display()
    return None
