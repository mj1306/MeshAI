"""Windows implementations of the system-settings primitives: volume and mute
through Core Audio (pycaw), screen brightness through WMI, display sleep and
screen lock through user32.

Every Windows-only import happens inside a function - `pycaw` is installed
only under a sys_platform == 'win32' marker, and this module is imported on
macOS and Linux too (see mcp_servers/_shared/system_settings.py and
scripts/ci/import_all.py)."""

import ctypes
import subprocess

# WmiMonitorBrightness is exposed by integrated panels only. Desktops driving
# an external monitor don't have the class at all, hence the specific wording.
#
# Both commands force $ErrorActionPreference to Stop: a missing WMI class is a
# *non-terminating* error in PowerShell, which would otherwise leave the exit
# code at 0 and make a failed set look like a success.
_STOP_ON_ERROR = "$ErrorActionPreference='Stop'; "
_GET_BRIGHTNESS_COMMAND = _STOP_ON_ERROR + (
    "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"
)
_SET_BRIGHTNESS_COMMAND = _STOP_ON_ERROR + (
    "Invoke-CimMethod -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
    "-MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}"
)

_NO_BRIGHTNESS = (
    "This PC's monitor doesn't report a software-controllable brightness - "
    "that's normal for an external monitor, which has to be adjusted with its "
    "own buttons."
)

# SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, MONITOR_OFF)
_HWND_BROADCAST = 0xFFFF
_WM_SYSCOMMAND = 0x0112
_SC_MONITORPOWER = 0xF170
_MONITOR_OFF = 2


def _endpoint_volume() -> tuple[object | None, str | None]:
    """Resolves the default output device's IAudioEndpointVolume interface."""
    try:
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        return None, (
            "Volume control needs the pycaw package, which isn't installed - "
            "run 'uv sync' to pick it up."
        )

    try:
        speakers = AudioUtilities.GetSpeakers()
        interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return ctypes.cast(interface, ctypes.POINTER(IAudioEndpointVolume)), None
    except Exception:  # noqa: BLE001 - comtypes raises a wide range of COM errors
        return None, "Couldn't reach this PC's audio output device."


def _powershell(command: str) -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=20,
            # Without this every call flashes a console window, since the MCP
            # server runs as a subprocess with no window of its own. The flag
            # only exists on Windows; this module is imported elsewhere.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        return None, "PowerShell is not available on this system."
    except subprocess.TimeoutExpired:
        return None, "Windows didn't respond to that command."

    # stderr is checked as well as the exit code: PowerShell's exit status is
    # unreliable enough that a written error is the surer signal.
    if result.returncode != 0 or result.stderr.strip():
        return None, _NO_BRIGHTNESS
    return result.stdout.strip(), None


def get_audio() -> tuple[tuple[int, bool] | None, str | None]:
    volume, error = _endpoint_volume()
    if error:
        return None, error

    try:
        return (round(volume.GetMasterVolumeLevelScalar() * 100), bool(volume.GetMute())), None
    except Exception:  # noqa: BLE001
        return None, "Couldn't read this PC's volume."


def set_volume(level: int) -> str | None:
    volume, error = _endpoint_volume()
    if error:
        return error

    try:
        volume.SetMasterVolumeLevelScalar(level / 100, None)
    except Exception:  # noqa: BLE001
        return "This PC didn't accept the volume change."
    return None


def set_muted(muted: bool) -> str | None:
    volume, error = _endpoint_volume()
    if error:
        return error

    try:
        volume.SetMute(int(muted), None)
    except Exception:  # noqa: BLE001
        return "This PC didn't accept the mute change."
    return None


def get_brightness() -> tuple[int | None, str | None]:
    output, error = _powershell(_GET_BRIGHTNESS_COMMAND)
    if error:
        return None, error

    # Multiple integrated panels return one line each; the first is the
    # primary one, which is the display these tools claim to control.
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    if not lines or not lines[0].isdigit():
        return None, _NO_BRIGHTNESS
    return int(lines[0]), None


def set_brightness(level: int) -> str | None:
    _, error = _powershell(_SET_BRIGHTNESS_COMMAND.format(level=level))
    return error


def sleep_display() -> str | None:
    try:
        ctypes.windll.user32.SendMessageW(
            _HWND_BROADCAST, _WM_SYSCOMMAND, _SC_MONITORPOWER, _MONITOR_OFF
        )
    except (AttributeError, OSError):
        return "Couldn't turn the display off on this PC."
    return None


def lock_screen() -> str | None:
    try:
        if not ctypes.windll.user32.LockWorkStation():
            return "Windows wouldn't lock the screen."
    except (AttributeError, OSError):
        return "Couldn't lock the screen on this PC."
    return None
