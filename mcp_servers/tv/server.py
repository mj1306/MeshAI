import threading

import pychromecast
import yt_dlp
from mcp.server.mcpserver import MCPServer
from pychromecast.controllers.youtube import YouTubeController

from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("tv")
logger = get_logger(__name__)

mcp = MCPServer("tv")

DISCOVERY_TIMEOUT_SECONDS = 8
MEDIA_READY_TIMEOUT_SECONDS = 10

NO_DEVICE_MESSAGE = (
    "Couldn't find a castable TV on the network. Make sure the TV is on "
    "and on the same Wi-Fi as this machine."
)

# Discovery takes several seconds, so the connected device is cached for
# the life of this server rather than rediscovered per tool call - otherwise
# every "pause the TV" would pay the full discovery cost. This server runs
# inside the Mesh process, so "the life of this server" is the life of the
# app: see shutdown() at the bottom, which the MCP manager calls on exit to
# release the mDNS browser and the Chromecast socket thread.
_cast_lock = threading.Lock()
_cached_cast: pychromecast.Chromecast | None = None
_cached_browser = None


def _discover_cast() -> tuple[pychromecast.Chromecast | None, object]:
    """
    Finds the configured Cast device (or the only one on the network).
    """
    names = [settings.tv_device_name] if settings.tv_device_name else None
    if names:
        casts, browser = pychromecast.get_listed_chromecasts(
            friendly_names=names, timeout=DISCOVERY_TIMEOUT_SECONDS
        )
    else:
        casts, browser = pychromecast.get_chromecasts(timeout=DISCOVERY_TIMEOUT_SECONDS)

    if not casts:
        pychromecast.discovery.stop_discovery(browser)
        return None, None

    if len(casts) > 1 and not settings.tv_device_name:
        logger.info(
            "tv_multiple_devices_found",
            devices=[c.cast_info.friendly_name for c in casts],
        )
    return casts[0], browser


def _get_cast() -> tuple[pychromecast.Chromecast | None, str | None]:
    """
    Returns (device, error_message). Reuses the cached connection when
    it's still alive, reconnecting transparently if the TV dropped off
    (power cycle, network blip) since the last call.
    """
    global _cached_cast, _cached_browser

    with _cast_lock:
        if _cached_cast is not None:
            try:
                if _cached_cast.socket_client.is_connected:
                    return _cached_cast, None
            except Exception:  # noqa: BLE001 - any failure means reconnect
                pass
            _teardown_locked()

        try:
            cast, browser = _discover_cast()
        except Exception as exc:  # noqa: BLE001 - discovery touches the network stack
            logger.warning("tv_discovery_failed", error=str(exc))
            return None, "Couldn't search the network for the TV."

        if cast is None:
            return None, NO_DEVICE_MESSAGE

        try:
            cast.wait(timeout=DISCOVERY_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tv_connect_failed", error=str(exc))
            pychromecast.discovery.stop_discovery(browser)
            return None, "Found the TV but couldn't connect to it."

        _cached_cast, _cached_browser = cast, browser
        logger.info("tv_connected", device=cast.cast_info.friendly_name)
        return cast, None


def _teardown_locked() -> None:
    """
    Drops the cached connection. Caller must hold _cast_lock.
    """
    global _cached_cast, _cached_browser
    if _cached_cast is not None:
        try:
            _cached_cast.disconnect(blocking=False)
        except Exception:  # noqa: BLE001
            pass
    if _cached_browser is not None:
        try:
            pychromecast.discovery.stop_discovery(_cached_browser)
        except Exception:  # noqa: BLE001
            pass
    _cached_cast, _cached_browser = None, None


def _search_youtube(query: str) -> tuple[str, str] | None:
    """
    Returns (video_id, title) for the top YouTube hit, or None.
    extract_flat keeps this to a single fast search request instead of
    also resolving stream formats we never use - the TV does that itself.
    """
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query}", download=False)

    entries = (info or {}).get("entries") or []
    if not entries:
        return None
    entry = entries[0]
    video_id = entry.get("id")
    if not video_id:
        return None
    return video_id, entry.get("title") or query


_PLAY_ON_TV_DESCRIPTION = (
    "Search YouTube and play a video on the user's TV via Google Cast. "
    "Use this for any \"play X on the TV\" request - a song, a show, a "
    "video, a genre. The TV must be on and on the same network. Note that "
    "only YouTube is supported: Netflix, Disney+, Prime and similar can't "
    "be deep-linked into a specific title over local Cast, so if the user "
    "explicitly asks for one of those services, say so instead of "
    "silently playing the YouTube version."
)


@mcp.tool(description=_PLAY_ON_TV_DESCRIPTION)
def play_on_tv(query: str) -> str:
    """
    Search YouTube and play the top result on the TV.

    Args:
        - query (str): what to play (e.g. "Planet Earth narrated by
          Attenborough", "lofi hip hop radio").

    Returns:
        - Success / error status message (str)
    """
    try:
        result = _search_youtube(query)
    except Exception as exc:  # noqa: BLE001 - yt-dlp raises a wide range
        logger.warning("tv_youtube_search_failed", query=query, error=str(exc))
        return "Couldn't search YouTube just now."

    if result is None:
        return f"Couldn't find anything on YouTube matching '{query}'."
    video_id, title = result

    cast, error = _get_cast()
    if error:
        return error

    try:
        youtube = YouTubeController()
        cast.register_handler(youtube)
        youtube.play_video(video_id)
    except Exception as exc:  # noqa: BLE001 - cast protocol errors vary
        logger.warning("tv_play_failed", video_id=video_id, error=str(exc))
        return "Couldn't start playback on the TV."

    logger.info("tv_playing", title=title, video_id=video_id)
    return f"Playing '{title}' on {cast.cast_info.friendly_name}."


_PAUSE_TV_DESCRIPTION = "Pause whatever is currently playing on the user's TV."


@mcp.tool(description=_PAUSE_TV_DESCRIPTION)
def pause_tv() -> str:
    """
    Pause playback on the TV.

    Returns:
        - Success / error status message (str)
    """
    return _transport_command("pause")


_RESUME_TV_DESCRIPTION = "Resume playback on the user's TV after it was paused."


@mcp.tool(description=_RESUME_TV_DESCRIPTION)
def resume_tv() -> str:
    """
    Resume playback on the TV.

    Returns:
        - Success / error status message (str)
    """
    return _transport_command("play")


_STOP_TV_DESCRIPTION = (
    "Stop playback on the user's TV entirely and close the media that's "
    "playing. Use pause_tv instead if they just want it paused."
)


@mcp.tool(description=_STOP_TV_DESCRIPTION)
def stop_tv() -> str:
    """
    Stop playback on the TV.

    Returns:
        - Success / error status message (str)
    """
    return _transport_command("stop")


def _transport_command(action: str) -> str:
    cast, error = _get_cast()
    if error:
        return error

    controller = cast.media_controller
    try:
        if action == "pause":
            controller.pause()
        elif action == "play":
            controller.play()
        else:
            controller.stop()
    except Exception as exc:  # noqa: BLE001
        logger.warning("tv_transport_failed", action=action, error=str(exc))
        return "The TV didn't accept that command."

    logger.info("tv_transport", action=action)
    return {"pause": "Paused the TV.", "play": "Resumed the TV."}.get(
        action, "Stopped playback on the TV."
    )


_SET_TV_VOLUME_DESCRIPTION = (
    "Set the user's TV volume to a specific level from 0 to 100. Use this "
    "for both \"set the volume to 30\" and \"turn it up/down\" requests - "
    "for the latter, read the current level with tv_status first so the "
    "new level is a real adjustment rather than a guess. This is the TV's "
    "volume only: for the volume of the computer Mesh is running on, use "
    "set_system_volume or adjust_system_volume instead."
)


@mcp.tool(description=_SET_TV_VOLUME_DESCRIPTION)
def set_tv_volume(level: int) -> str:
    """
    Set the TV's volume.

    Args:
        - level (int): target volume from 0 (muted) to 100 (maximum).

    Returns:
        - Success / error status message (str)
    """
    if not 0 <= level <= 100:
        return "Volume has to be between 0 and 100."

    cast, error = _get_cast()
    if error:
        return error

    try:
        cast.set_volume(level / 100)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tv_volume_failed", level=level, error=str(exc))
        return "The TV didn't accept the volume change."

    logger.info("tv_volume_set", level=level)
    return f"Set the TV volume to {level}."


_TV_STATUS_DESCRIPTION = (
    "Check what's currently playing on the user's TV and its volume "
    "level. Useful before a relative volume change, or to answer "
    "\"what's playing?\"."
)


@mcp.tool(description=_TV_STATUS_DESCRIPTION)
def tv_status() -> str:
    """
    Report what's playing on the TV and the current volume.

    Returns:
        - A natural-language status line, or an error message.
    """
    cast, error = _get_cast()
    if error:
        return error

    name = cast.cast_info.friendly_name
    volume = round((cast.status.volume_level if cast.status else 0) * 100)
    status = cast.media_controller.status
    title = status.title if status else None
    state = (status.player_state or "").lower() if status else ""

    if not title:
        return f"Nothing is playing on {name} right now. Volume is at {volume}."

    verb = {"playing": "Playing", "paused": "Paused"}.get(state, "Loaded")
    return f"{verb} '{title}' on {name}. Volume is at {volume}."


def shutdown() -> None:
    """Release the cached Cast connection and the mDNS browser.

    Called by the MCP manager when Mesh exits. Both pychromecast's socket
    thread and zeroconf's browser are daemon threads, so they never block
    shutdown - but without this they'd hold a live TCP socket and a multicast
    listener open for the rest of the app's life.
    """
    with _cast_lock:
        _teardown_locked()


if __name__ == "__main__":
    mcp.run(transport="stdio")
