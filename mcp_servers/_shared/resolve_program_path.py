import platform

from mcp_servers._shared.config.darwin import resolve_programs as _darwin
from mcp_servers._shared.config.linux import resolve_programs as _linux
from mcp_servers._shared.config.windows import resolve_programs as _windows
from mcp_servers._shared.launch import launch_darwin, launch_linux, launch_windows

system = platform.system() # Resolve OS

def launch_app_by_name(app_name: str) -> str | None:
    """
    Resolves app_name to an installed application and launches it.
    Returns None on success, or error message on failure.
    """
    system = platform.system()

    if system == "Windows":
        shortcut = _windows.resolve(app_name)
        if shortcut is None:
            return f"Could not find an installed application matching '{app_name}'."
        launch_windows(shortcut)
        return None

    if system == "Darwin":
        app_path = _darwin.resolve(app_name)
        if app_path is None:
            return f"Could not find an installed application matching '{app_name}'."
        if not launch_darwin(app_path):
            return "open is not available on this system."
        return None

    desktop_id = _linux.resolve(app_name)
    if desktop_id is None:
        return f"Could not find an installed application matching '{app_name}'."
    if not launch_linux(desktop_id):
        return "gtk-launch is not available on this system."
    return None


def launch_chrome(args: list[str] | None = None) -> str | None:
    """
    Resolves and launches Chrome (optionally with args, e.g. a URL).
    Returns None on success, or a user-facing error message on failure.
    """

    if system == "Windows":
        chrome_path = _windows.resolve_chrome()
        if chrome_path is None:
            return "Chrome is not installed on this machine."
        launch_windows(chrome_path, args=args)
        return None

    if system == "Darwin":
        chrome_path = _darwin.resolve_chrome()
        if chrome_path is None:
            return "Chrome is not installed on this machine."
        if not launch_darwin(chrome_path, args=args):
            return "open is not available on this system."
        return None

    chrome_id = _linux.resolve_chrome()
    if chrome_id is None:
        return "Chrome is not installed on this machine."
    if not launch_linux(chrome_id, args=args):
        return "gtk-launch is not available on this system."
    return None


def resolve_chrome_binary() -> str | None:
    """
    Path to the Chrome executable itself, for starting a separate instance
    with its own flags. None when Chrome isn't installed.
    """
    if system == "Windows":
        return _windows.resolve_chrome_binary()
    if system == "Darwin":
        binary = _darwin.resolve_chrome_binary()
        return str(binary) if binary is not None else None
    return _linux.resolve_chrome_binary()
