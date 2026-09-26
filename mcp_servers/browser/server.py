"""
Browser MCP Entry

Two kinds of tools. open_url and the YouTube ones hand a page to the user's
everyday Chrome and are done. The browser_* tools drive Mesh's own Chrome
(chrome.py) through its accessibility tree, so the model can read a page
and act on it.
"""

import itertools
from collections.abc import Awaitable, Callable
from typing import Literal
from urllib.parse import urlparse

import yt_dlp
from mcp.server.mcpserver import Context, MCPServer

from mcp_servers._shared.resolve_program_path import launch_chrome
from mcp_servers.browser.cdp import CDPError
from mcp_servers.browser.chrome import Browser, BrowserError
from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("browser")
logger = get_logger(__name__)

mcp = MCPServer("browser")
_browser = Browser(settings.browser_profile_dir, headless=settings.browser_headless)

_PLAY_YOUTUBE_VIDEO_DESCRIPTION = (
    "Search YouTube for a video matching the query and play it in Chrome."
)
_OPEN_URL_DESCRIPTION = (
    "Open a specific web page in the user's own Chrome, for them to look "
    "at. Use this to show the user a page you already have the exact URL "
    "for (e.g. a result from web search), not to search - pass the literal "
    "http(s) URL, never a search query. To read or work in a page yourself, "
    "use browser_navigate instead."
)

_PLAY_YOUTUBE_MUSIC_DESCRIPTION = (
    "Search Youtube music for a song/video matching the query and play it in Chrome."
)

def _is_http_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _resolve_youtube_video(query: str) -> tuple[str, str]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "default_search": "ytsearch1",
        "noplaylist": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(query, download=False)
        entry = info["entries"][0] if "entries" in info else info
        return entry["webpage_url"], entry["title"]


def _resolve_youtube_music(query: str) -> tuple[str, str]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "default_search": "ytsearch1",
        "noplaylist": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(query, download=False)
        entry = info["entries"][0] if "entries" in info else info
        return f"https://music.youtube.com/watch?v={entry['id']}", entry["title"]


def _open_in_chrome(url: str) -> str | None:
    return launch_chrome(args=[url])


@mcp.tool(description=_PLAY_YOUTUBE_VIDEO_DESCRIPTION)
def play_youtube_video(query: str) -> str:
    """
    Search YouTube for a video matching the query and play it in Chrome.

    Args:
        - query (str): what to search for (e.g. "never gonna give you up").

    Returns:
        - Success / error status message (str)
    """
    try:
        url, title = _resolve_youtube_video(query)
    except Exception:
        return f"Could not find a YouTube video matching '{query}'."

    err = _open_in_chrome(url)
    if err:
        return err

    return f"Playing '{title}' on YouTube in Chrome."


@mcp.tool(description=_PLAY_YOUTUBE_MUSIC_DESCRIPTION)
def play_youtube_music(query: str) -> str:
    """
    Search YouTube Music for a song/video matching the query and play it in Chrome.

    Args:
        - query (str): what to search for (e.g. "never gonna give you up").

    Returns:
        - Success / error status message (str)
    """
    try:
        url, title = _resolve_youtube_music(query)
    except Exception:
        return f"Could not find YouTube Music matching '{query}'."

    err = _open_in_chrome(url)
    if err:
        return err

    return f"Playing '{title}' on YouTube Music in Chrome."


@mcp.tool(description=_OPEN_URL_DESCRIPTION)
def open_url(url: str) -> str:
    """
    Open a specific web page in Chrome.

    Args:
        - url (str): the exact http(s) URL to open (not a search query).

    Returns:
        - Success / error status message (str)
    """
    if not _is_http_url(url):
        return "That's not a valid http(s) URL."

    error = _open_in_chrome(url)
    if error:
        return error
    return f"Opened {url} in Chrome."


# ---- Mesh's own Chrome, driven through the accessibility tree ----

_CONSEQUENTIAL = (
    " If this would buy or pay for something, send or post a message, "
    "delete something, or change account or security settings, first tell "
    "the user exactly what you're about to do and get an explicit yes."
)
_NAVIGATE_DESCRIPTION = (
    "Open a web page in Mesh's own Chrome window so you can read it or work "
    "in it (click, type, fill in forms). Pass the http(s) URL; new_tab keeps "
    "the current page open. Then call browser_snapshot to see what's on it. "
    "To just show the user a page in their own browser, use open_url."
)
_SNAPSHOT_DESCRIPTION = (
    "See the current page in Mesh's Chrome as a list of its buttons, links "
    "and form fields, each with a ref (e.g. e12) to pass to browser_click, "
    "browser_type or browser_select. mode 'interactive' (default) lists only "
    "controls, grouped under the page's sections. query keeps only elements "
    "whose text matches - the cheapest way to find one control on a long "
    "page. limit caps how many are listed. mode 'full' returns the whole "
    "accessibility tree including text; use it only when the interactive "
    "view isn't enough. Take a fresh snapshot after the page changes."
)
_GET_TEXT_DESCRIPTION = (
    "Read the visible text of the current page in Mesh's Chrome (an article, "
    "search results, prices). Cheaper than a full snapshot for reading. "
    "max_chars caps the length."
)
_CLICK_DESCRIPTION = (
    "Click an element in Mesh's Chrome by its ref from the latest "
    "browser_snapshot." + _CONSEQUENTIAL
)
_TYPE_DESCRIPTION = (
    "Type into a text field in Mesh's Chrome by ref, replacing what's there "
    "(empty text clears it). submit=true presses Enter afterwards, e.g. to "
    "run a search." + _CONSEQUENTIAL
)
_SELECT_DESCRIPTION = (
    "Choose an option in a dropdown in Mesh's Chrome by ref. option is the "
    "visible text of the choice; close matches work." + _CONSEQUENTIAL
)
_PRESS_KEY_DESCRIPTION = (
    "Press a key in Mesh's Chrome, on whatever has focus: Enter, Escape, "
    "Tab, Backspace, Delete, Space, ArrowUp/Down/Left/Right, PageUp, "
    "PageDown, Home, End, or a single character." + _CONSEQUENTIAL
)
_SCROLL_DESCRIPTION = (
    "Scroll the current page in Mesh's Chrome up or down by most of a "
    "screen, or pass ref to bring that element into view."
)
_BACK_DESCRIPTION = "Go back to the previous page in the current tab of Mesh's Chrome."
_TABS_DESCRIPTION = (
    "Tabs in Mesh's Chrome: action 'list' shows them, 'switch' makes tab "
    "number index the current one, 'close' closes tab number index."
)

Status = Callable[[str], Awaitable[None]]


def _status(ctx: Context) -> Status:
    """Reports what the tool is doing, e.g. "Reading the page on github.com…".
    Mesh shows these to the user as progress while the call runs."""
    step = itertools.count(1)

    async def report(message: str) -> None:
        try:
            await ctx.report_progress(next(step), None, message)
        except Exception as exc:  # noqa: BLE001 - status is a nicety, never fail the tool
            logger.warning("browser_status_failed", error=str(exc))

    return report


async def _guarded(op: Callable[[], Awaitable[str]]) -> str:
    """Browser failures come back as text the model can pass on, not
    errors that abort the turn. A dropped connection (the window was
    closed) gets one retry, which reopens Chrome."""
    for attempt in (1, 2):
        try:
            return await op()
        except BrowserError as exc:
            return str(exc)
        except ConnectionError as exc:
            _browser.forget()
            logger.warning("browser_connection_lost", error=str(exc), attempt=attempt)
            if attempt == 2:
                return "Lost the connection to Mesh's Chrome. Try again in a moment."
        except TimeoutError:
            return "Chrome didn't respond in time. The page may still be loading - try again."
        except CDPError as exc:
            logger.warning("browser_cdp_error", error=str(exc))
            return f"Chrome couldn't do that: {exc}"
    return "Lost the connection to Mesh's Chrome. Try again in a moment."


@mcp.tool(description=_NAVIGATE_DESCRIPTION)
async def browser_navigate(url: str, ctx: Context, new_tab: bool = False) -> str:
    return await _guarded(lambda: _browser.navigate(url, new_tab, _status(ctx)))


@mcp.tool(description=_SNAPSHOT_DESCRIPTION)
async def browser_snapshot(
    ctx: Context,
    mode: Literal["interactive", "full"] = "interactive",
    query: str | None = None,
    limit: int = 150,
) -> str:
    return await _guarded(lambda: _browser.snapshot(mode, query, limit, _status(ctx)))


@mcp.tool(description=_GET_TEXT_DESCRIPTION)
async def browser_get_text(ctx: Context, max_chars: int = 8000) -> str:
    return await _guarded(lambda: _browser.get_text(max_chars, _status(ctx)))


@mcp.tool(description=_CLICK_DESCRIPTION)
async def browser_click(ref: str, ctx: Context) -> str:
    return await _guarded(lambda: _browser.click(ref, _status(ctx)))


@mcp.tool(description=_TYPE_DESCRIPTION)
async def browser_type(ref: str, text: str, ctx: Context, submit: bool = False) -> str:
    return await _guarded(lambda: _browser.type_text(ref, text, submit, _status(ctx)))


@mcp.tool(description=_SELECT_DESCRIPTION)
async def browser_select(ref: str, option: str, ctx: Context) -> str:
    return await _guarded(lambda: _browser.select(ref, option, _status(ctx)))


@mcp.tool(description=_PRESS_KEY_DESCRIPTION)
async def browser_press_key(key: str, ctx: Context) -> str:
    return await _guarded(lambda: _browser.press_key(key, _status(ctx)))


@mcp.tool(description=_SCROLL_DESCRIPTION)
async def browser_scroll(
    ctx: Context, direction: Literal["up", "down"] = "down", ref: str | None = None
) -> str:
    return await _guarded(lambda: _browser.scroll(direction, ref, _status(ctx)))


@mcp.tool(description=_BACK_DESCRIPTION)
async def browser_back(ctx: Context) -> str:
    return await _guarded(lambda: _browser.back(_status(ctx)))


@mcp.tool(description=_TABS_DESCRIPTION)
async def browser_tabs(
    ctx: Context,
    action: Literal["list", "switch", "close"] = "list",
    index: int | None = None,
) -> str:
    return await _guarded(lambda: _browser.tabs(action, index, _status(ctx)))


def shutdown() -> None:
    """Close the DevTools socket when Mesh exits. Mesh's Chrome keeps
    running - it's a window the user may still be using."""
    _browser.close_soon()


if __name__ == "__main__":
    mcp.run(transport="stdio")
