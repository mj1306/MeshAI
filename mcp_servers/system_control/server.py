"""
System MCP Entry
"""

from mcp.server.mcpserver import MCPServer

from mcp_servers._shared import system_settings
from mcp_servers._shared.resolve_program_path import launch_app_by_name
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("system-control")
logger = get_logger(__name__)

mcp = MCPServer("system-control")

_OPEN_APP_DESCRIPTION = (
    "Open an application on this machine by name, e.g. 'firefox' or 'vs code'."
)

# The TV server has its own volume tool; without this the model picks between
# them by coin flip on a bare "turn the volume down".
_THIS_MACHINE = (
    "This is the volume of the computer Mesh is running on - its own speakers "
    "or headphones. For the user's TV, use set_tv_volume instead."
)

_RELATIVE_STEP = (
    "Pass a positive delta to raise it and a negative one to lower it - 10 is "
    "a good step for \"a bit\", 20 for a bigger change. The current level is "
    "read and clamped to 0-100 for you, so don't call get_system_settings "
    "first."
)

_GET_SYSTEM_SETTINGS_DESCRIPTION = (
    "Read this computer's current output volume, mute state and screen "
    "brightness in one call. Use it to answer \"how loud is it?\" or "
    "\"what's my brightness?\". You don't need it before a relative change: "
    "adjust_system_volume and adjust_screen_brightness read the current "
    "value themselves."
)

_SET_SYSTEM_VOLUME_DESCRIPTION = (
    "Set this computer's output volume to a specific level from 0 to 100, for "
    "a request like \"set the volume to 30\". For \"turn it up/down\" use "
    "adjust_system_volume instead. " + _THIS_MACHINE + " Setting a level also "
    "unmutes the output, matching how the machine's own volume keys behave."
)

_ADJUST_SYSTEM_VOLUME_DESCRIPTION = (
    "Turn this computer's volume up or down by a relative amount, for a "
    "request like \"turn it up a bit\" or \"a little quieter\". "
    + _RELATIVE_STEP
    + " "
    + _THIS_MACHINE
)

_SET_SYSTEM_MUTE_DESCRIPTION = (
    "Mute or unmute this computer's audio output. Muting leaves the volume "
    "level untouched, so unmuting restores it. Note this also silences Mesh's "
    "own spoken replies, since they play through the same output device - "
    "after muting, the user won't hear your response."
)

_SET_SCREEN_BRIGHTNESS_DESCRIPTION = (
    "Set the main display's brightness to a specific level from 0 to 100, for "
    "a request like \"set the brightness to 60\". For \"brighter\" or "
    "\"dimmer\" use adjust_screen_brightness instead. This controls the "
    "built-in or main display only; an external monitor with no software "
    "brightness control will say so. If the user has automatic brightness on, "
    "the ambient light sensor may move the level again on its own - report "
    "what you set rather than re-applying it."
)

_ADJUST_SCREEN_BRIGHTNESS_DESCRIPTION = (
    "Make the main display brighter or dimmer by a relative amount, for a "
    "request like \"turn the brightness down a bit\". " + _RELATIVE_STEP
)

_SLEEP_DISPLAY_DESCRIPTION = (
    "Turn the screen off without locking the session, for \"turn the screen "
    "off\". The user wakes it with a key press or the trackpad, and isn't "
    "asked for a password unless their machine is set to require one. To "
    "actually lock the machine, use lock_screen."
)

_LOCK_SCREEN_DESCRIPTION = (
    "Lock the computer, sending the user back to the login window, for \"lock "
    "my screen\". They'll need their password to get back in. This ends the "
    "conversation from their point of view, so say whatever you need to say "
    "before calling it."
)


def _clamp(level: int) -> int:
    return max(0, min(100, level))


@mcp.tool(description=_OPEN_APP_DESCRIPTION)
def open_app(app_name: str) -> str:
    """
    Open an application on this machine by name

    Args:
        - app_name (str): (e.g. "firefox", "vs code").

    Returns:
        - Success / Error status message (str)
    """
    error = launch_app_by_name(app_name)
    if error:
        return error
    return f"Launched '{app_name}'."


@mcp.tool(description=_GET_SYSTEM_SETTINGS_DESCRIPTION)
def get_system_settings() -> str:
    """
    Report this machine's volume, mute state and screen brightness.

    Returns:
        - A natural-language status line, or an error message.
    """
    audio, audio_error = system_settings.get_audio()
    brightness, brightness_error = system_settings.get_brightness()

    if audio_error and brightness_error:
        return audio_error

    # One half failing is worth reporting alongside the half that worked -
    # a desktop with an external monitor has volume but no brightness.
    if audio_error:
        volume_part = audio_error
    elif audio.muted:
        volume_part = f"The volume is at {audio.volume} but the output is muted."
    else:
        volume_part = f"The volume is at {audio.volume}."

    brightness_part = brightness_error or f"Brightness is at {brightness}."
    return f"{volume_part} {brightness_part}"


@mcp.tool(description=_SET_SYSTEM_VOLUME_DESCRIPTION)
def set_system_volume(level: int) -> str:
    """
    Set this machine's output volume.

    Args:
        - level (int): target volume from 0 (silent) to 100 (maximum).

    Returns:
        - Success / error status message (str)
    """
    if not 0 <= level <= 100:
        return "Volume has to be between 0 and 100."

    error = system_settings.set_volume(level)
    if error:
        logger.warning("system_volume_failed", level=level, error=error)
        return error

    logger.info("system_volume_set", level=level)
    return f"Set the volume to {level}."


@mcp.tool(description=_ADJUST_SYSTEM_VOLUME_DESCRIPTION)
def adjust_system_volume(delta: int) -> str:
    """
    Raise or lower this machine's output volume by a relative amount.

    Args:
        - delta (int): change in volume points, positive or negative.

    Returns:
        - Success / error status message (str)
    """
    audio, error = system_settings.get_audio()
    if error:
        logger.warning("system_volume_read_failed", error=error)
        return error

    level = _clamp(audio.volume + delta)
    error = system_settings.set_volume(level)
    if error:
        logger.warning("system_volume_failed", level=level, error=error)
        return error

    # Mute is settled explicitly, because the platforms disagree about it:
    # macOS clears mute as a side effect of setting any level, Windows keeps
    # it. Turning a muted machine *up* means "let me hear it", so unmute;
    # turning it *down* means "quieter", which should not start sound
    # playing out of a machine that was silent a moment ago.
    stayed_muted = audio.muted and delta < 0
    if audio.muted:
        error = system_settings.set_muted(stayed_muted)
        if error:
            logger.warning("system_mute_failed", muted=stayed_muted, error=error)
            return error

    logger.info(
        "system_volume_adjusted",
        delta=delta,
        level=level,
        was_muted=audio.muted,
        muted=stayed_muted,
    )
    if stayed_muted:
        return f"Volume is now {level}, still muted."
    # Unmuting is itself a change, so an unchanged number isn't "already".
    if level == audio.volume and not audio.muted:
        return f"The volume is already at {level}."
    return f"Volume is now {level}."


@mcp.tool(description=_SET_SYSTEM_MUTE_DESCRIPTION)
def set_system_mute(muted: bool) -> str:
    """
    Mute or unmute this machine's audio output.

    Args:
        - muted (bool): True to mute, False to unmute.

    Returns:
        - Success / error status message (str)
    """
    error = system_settings.set_muted(muted)
    if error:
        logger.warning("system_mute_failed", muted=muted, error=error)
        return error

    logger.info("system_mute_set", muted=muted)
    return "Muted the audio." if muted else "Unmuted the audio."


@mcp.tool(description=_SET_SCREEN_BRIGHTNESS_DESCRIPTION)
def set_screen_brightness(level: int) -> str:
    """
    Set the main display's brightness.

    Args:
        - level (int): target brightness from 0 (dimmest) to 100 (brightest).

    Returns:
        - Success / error status message (str)
    """
    if not 0 <= level <= 100:
        return "Brightness has to be between 0 and 100."

    error = system_settings.set_brightness(level)
    if error:
        logger.warning("system_brightness_failed", level=level, error=error)
        return error

    logger.info("system_brightness_set", level=level)
    return f"Set the brightness to {level}."


@mcp.tool(description=_ADJUST_SCREEN_BRIGHTNESS_DESCRIPTION)
def adjust_screen_brightness(delta: int) -> str:
    """
    Brighten or dim the main display by a relative amount.

    Args:
        - delta (int): change in brightness points, positive or negative.

    Returns:
        - Success / error status message (str)
    """
    current, error = system_settings.get_brightness()
    if error:
        logger.warning("system_brightness_read_failed", error=error)
        return error

    level = _clamp(current + delta)
    error = system_settings.set_brightness(level)
    if error:
        logger.warning("system_brightness_failed", level=level, error=error)
        return error

    logger.info("system_brightness_adjusted", delta=delta, level=level)
    if level == current:
        return f"The brightness is already at {level}."
    return f"Brightness is now {level}."


@mcp.tool(description=_SLEEP_DISPLAY_DESCRIPTION)
def sleep_display() -> str:
    """
    Turn the screen off without locking the session.

    Returns:
        - Success / error status message (str)
    """
    error = system_settings.sleep_display()
    if error:
        logger.warning("system_display_sleep_failed", error=error)
        return error

    logger.info("system_display_slept")
    return "Turned the screen off."


@mcp.tool(description=_LOCK_SCREEN_DESCRIPTION)
def lock_screen() -> str:
    """
    Lock the machine, returning the user to the login window.

    Returns:
        - Success / error status message (str)
    """
    error = system_settings.lock_screen()
    if error:
        logger.warning("system_lock_failed", error=error)
        return error

    logger.info("system_locked")
    return "Locked the screen."


if __name__ == "__main__":
    mcp.run(transport="stdio")
