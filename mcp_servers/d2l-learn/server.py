"""
Waterloo LEARN MCP Entry (via Chrome DevTools Protocol / CDP)
"""

import json
import os
import platform
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from websockets.sync.client import connect

from mcp_servers._shared.launch import launch_darwin, launch_linux, launch_windows

mcp = MCPServer("d2l-learn")

CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"
LEARN_URL = "https://learn.uwaterloo.ca"

APPLICATION_DIRS = [
    Path("/usr/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]

CHROME_DESKTOP_ID_CANDIDATES = [
    "google-chrome",
    "com.google.Chrome",
    "google-chrome-stable",
    "chromium-browser",
    "chromium",
]

DARWIN_APPLICATION_DIRS = [
    Path("/Applications"),
    Path.home() / "Applications",
    Path("/System/Applications"),
]

CHROME_DARWIN_CANDIDATES = [
    "Google Chrome.app",
    "Chromium.app",
    "Google Chrome Canary.app",
]


def _find_chrome_desktop_id() -> str | None:
    for app_dir in APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DESKTOP_ID_CANDIDATES:
            if (app_dir / f"{candidate}.desktop").exists():
                return candidate
    return None


def _find_chrome_path_windows() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
        ) as key:
            path, _ = winreg.QueryValueEx(key, "")
            return path
    except OSError:
        return None


def _find_chrome_path_darwin() -> Path | None:
    for app_dir in DARWIN_APPLICATION_DIRS:
        if not app_dir.is_dir():
            continue
        for candidate in CHROME_DARWIN_CANDIDATES:
            candidate_path = app_dir / candidate
            if candidate_path.exists():
                return candidate_path
    return None


def _is_cdp_available() -> bool:
    try:
        res = httpx.get(f"{CDP_BASE_URL}/json/version", timeout=1.0)
        return res.status_code == 200
    except Exception:
        return False


def _launch_chrome_with_cdp() -> str | None:
    system = platform.system()
    args = [f"--remote-debugging-port={CDP_PORT}"]

    if system == "Windows":
        chrome_path = _find_chrome_path_windows()
        if chrome_path is None:
            return "Chrome is not installed on this machine."
        launch_windows(chrome_path, args=args)
    elif system == "Darwin":
        chrome_darwin_path = _find_chrome_path_darwin()
        if chrome_darwin_path is None:
            return "Chrome is not installed on this machine."
        if not launch_darwin(chrome_darwin_path, args=args):
            return "Failed to launch Chrome via 'open' on macOS."
    else:
        chrome_id = _find_chrome_desktop_id()
        if chrome_id is None:
            return "Chrome is not installed on this machine."
        if not launch_linux(chrome_id, args=args):
            return "Failed to launch Chrome via gtk-launch."

    # Wait briefly for CDP server to initialize
    for _ in range(10):
        time.sleep(0.4)
        if _is_cdp_available():
            return None

    return (
        f"Chrome was launched, but remote debugging port {CDP_PORT} did not respond. "
        f"If Chrome is already running without remote debugging, please restart Chrome with "
        f"'--remote-debugging-port={CDP_PORT}'."
    )


def _ensure_cdp() -> str | None:
    if not _is_cdp_available():
        return _launch_chrome_with_cdp()
    return None


def _get_tabs() -> list[dict[str, Any]]:
    try:
        res = httpx.get(f"{CDP_BASE_URL}/json/list", timeout=2.0)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return []


def _find_learn_tab() -> dict[str, Any] | None:
    tabs = _get_tabs()
    # First check for page-type tabs with learn.uwaterloo.ca
    for tab in tabs:
        if tab.get("type") == "page" and "learn.uwaterloo.ca" in tab.get("url", ""):
            return tab
    return None


def _activate_tab(tab_id: str) -> None:
    try:
        httpx.get(f"{CDP_BASE_URL}/json/activate/{tab_id}", timeout=2.0)
    except Exception:
        pass


def _open_new_tab(url: str) -> dict[str, Any] | None:
    try:
        res = httpx.put(f"{CDP_BASE_URL}/json/new?{url}", timeout=3.0)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return None


def _cdp_eval_js(ws_url: str, js_code: str, timeout: float = 5.0) -> Any:
    """
    Connect to the target tab's WebSocket and evaluate a JavaScript expression.
    """
    with connect(ws_url) as ws:
        msg = {
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": js_code,
                "returnByValue": True,
                "awaitPromise": True,
            },
        }
        ws.send(json.dumps(msg))
        start_time = time.time()
        while time.time() - start_time < timeout:
            raw = ws.recv(timeout=timeout)
            data = json.loads(raw)
            if data.get("id") == 1:
                result = data.get("result", {})
                if "exceptionDetails" in result:
                    desc = result["exceptionDetails"].get("exception", {}).get("description", "JS Error")
                    raise RuntimeError(desc)
                return result.get("result", {}).get("value")
    return None


@mcp.tool(
    description=(
        "Open Waterloo LEARN (D2L / Waterloo's course portal) in Chrome or switch to an existing "
        "Waterloo LEARN tab. Use whenever the user asks to open Learn, Waterloo Learn, D2L, or navigate to a course."
    )
)
def open_waterloo_learn(course_name: str | None = None) -> str:
    """
    Open Waterloo LEARN in Chrome or switch to an existing Waterloo LEARN tab.
    Optionally navigates or searches for a specific course.

    Args:
        - course_name (str | None): Optional course title or code to switch/navigate to (e.g. "CS 350", "MATH 239").

    Returns:
        - Status message indicating whether LEARN was opened or focused.
    """
    err = _ensure_cdp()
    if err:
        return err

    tab = _find_learn_tab()
    if tab:
        _activate_tab(tab["id"])
        ws_url = tab.get("webSocketDebuggerUrl")
        if course_name and ws_url:
            # Try to find and click or navigate to course
            js = f"""
            (() => {{
                const term = {json.dumps(course_name.lower())};
                const links = Array.from(document.querySelectorAll('a[href*="/d2l/home/"]'));
                for (const a of links) {{
                    if (a.innerText.toLowerCase().includes(term)) {{
                        a.click();
                        return a.innerText.trim();
                    }}
                }}
                return null;
            }})()
            """
            try:
                clicked = _cdp_eval_js(ws_url, js)
                if clicked:
                    return f"Found and navigated to course '{clicked}' on Waterloo LEARN."
            except Exception:
                pass
        return f"Focused active Waterloo LEARN tab ({tab.get('title', 'Waterloo LEARN')})."

    # Not currently open, create a new tab
    new_tab = _open_new_tab(LEARN_URL)
    if new_tab:
        return "Opened Waterloo LEARN in Chrome."
    return "Failed to open Waterloo LEARN tab."


@mcp.tool(
    description=(
        "Check login status and active page/course info on Waterloo LEARN (D2L). "
        "Use to verify if Learn is open and authenticated."
    )
)
def get_learn_status() -> str:
    """
    Check if Waterloo LEARN is currently open in Chrome, whether the user is logged in,
    and what page/course is currently displayed.

    Returns:
        - Status summary of Waterloo LEARN session in Chrome.
    """
    err = _ensure_cdp()
    if err:
        return err

    tab = _find_learn_tab()
    if not tab:
        return "Waterloo LEARN is not currently open in Chrome."

    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return "Waterloo LEARN is open, but debugger connection is unavailable."

    js = """
    (() => {
        const title = document.title;
        const url = window.location.href;
        const isLogin = url.includes('adfs') || url.includes('login') || url.includes('idp') || document.querySelector('input[type="password"]') !== null;
        
        let userName = null;
        const userMenu = document.querySelector('.d2l-navigation-s-personal-menu, [class*="user-menu"], .d2l-minibar-profile');
        if (userMenu) {
            userName = userMenu.innerText.trim();
        }

        let currentCourse = null;
        const courseHeader = document.querySelector('.d2l-navigation-s-title-container, .d2l-navbar-title');
        if (courseHeader) {
            currentCourse = courseHeader.innerText.trim();
        }

        return {
            title: title,
            url: url,
            isLogin: isLogin,
            userName: userName,
            currentCourse: currentCourse
        };
    })()
    """
    try:
        info = _cdp_eval_js(ws_url, js)
        if not info:
            return "Could not retrieve Waterloo LEARN page status."
        if info.get("isLogin"):
            return "Waterloo LEARN is open on the login/SSO screen. Waiting for authentication."
        status = f"Waterloo LEARN is open (Page: {info.get('title')})."
        if info.get("currentCourse"):
            status += f" Active course: {info.get('currentCourse')}."
        if info.get("userName"):
            status += f" Logged in as: {info.get('userName')}."
        return status
    except Exception as e:
        return f"Error reading Waterloo LEARN status: {e}"


@mcp.tool(
    description=(
        "List enrolled courses or classes visible on Waterloo LEARN (D2L). "
        "Use when the user asks what classes or courses they are enrolled in or taking on Learn."
    )
)
def get_learn_courses() -> str:
    """
    Read the list of enrolled courses displayed on the Waterloo LEARN homepage or course selector.

    Returns:
        - List of course names found on Waterloo LEARN.
    """
    err = _ensure_cdp()
    if err:
        return err

    tab = _find_learn_tab()
    if not tab:
        return "Waterloo LEARN is not open in Chrome. Please open it first."

    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return "Cannot connect to Waterloo LEARN tab."

    js = """
    (() => {
        const courses = [];
        // D2L Course selector widgets, cards, and homepage tiles
        const elements = document.querySelectorAll('d2l-enrollment-card, .d2l-course-card, a[href*="/d2l/home/"]');
        for (const el of elements) {
            let name = el.getAttribute('text') || el.getAttribute('title') || el.innerText;
            if (name) {
                name = name.trim().replace(/\\s+/g, ' ');
                // Filter out non-course links (e.g. general nav)
                if (name.length > 2 && !courses.includes(name) && !name.toLowerCase().includes('homepage')) {
                    courses.push(name);
                }
            }
        }
        return courses;
    })()
    """
    try:
        courses = _cdp_eval_js(ws_url, js)
        if not courses:
            return "No courses found on the current Waterloo LEARN view. Make sure you are on the homepage or course catalog."
        course_list = "\\n- " + "\\n- ".join(courses[:12])
        return f"Found {len(courses)} enrolled courses on Waterloo LEARN:{course_list}"
    except Exception as e:
        return f"Error retrieving courses: {e}"


@mcp.tool(
    description=(
        "Read recent announcements or news from Waterloo LEARN (D2L) or the active course. "
        "Use when the user asks for announcements, news, or updates on Learn."
    )
)
def get_learn_announcements(limit: int = 5) -> str:
    """
    Read recent announcements from the Waterloo LEARN homepage or active course news feed.

    Args:
        - limit (int): Maximum number of announcements to return (default 5).

    Returns:
        - Formatted list of recent announcements.
    """
    err = _ensure_cdp()
    if err:
        return err

    tab = _find_learn_tab()
    if not tab:
        return "Waterloo LEARN is not open in Chrome."

    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return "Cannot connect to Waterloo LEARN tab."

    js = f"""
    (() => {{
        const items = [];
        // D2L News widget items
        const newsNodes = document.querySelectorAll('.d2l-datalist-item, .d2l-widget-content .d2l-le-disc-pos, [class*="news-item"], .d2l-collapsepane');
        for (const node of newsNodes) {{
            const titleEl = node.querySelector('.d2l-heading, .d2l-link, h2, h3');
            const bodyEl = node.querySelector('.d2l-htmlblock, .d2l-placeholder, p');
            const dateEl = node.querySelector('.d2l-text-block, [class*="date"], .d2l-label');
            
            const title = titleEl ? titleEl.innerText.trim() : null;
            const body = bodyEl ? bodyEl.innerText.trim().replace(/\\s+/g, ' ') : '';
            const date = dateEl ? dateEl.innerText.trim() : '';

            if (title && !items.some(i => i.title === title)) {{
                items.push({{
                    title: title,
                    date: date,
                    snippet: body.substring(0, 160)
                }});
            }}
            if (items.length >= {limit}) break;
        }}
        return items;
    }})()
    """
    try:
        items = _cdp_eval_js(ws_url, js)
        if not items:
            return "No announcements found on the current Waterloo LEARN page."
        
        result_lines = ["Recent Announcements:"]
        for idx, item in enumerate(items, 1):
            date_str = f" ({item['date']})" if item.get("date") else ""
            line = f"{idx}. **{item['title']}**{date_str}"
            if item.get("snippet"):
                line += f": {item['snippet']}"
            result_lines.append(line)
        return "\n".join(result_lines)
    except Exception as e:
        return f"Error retrieving announcements: {e}"


@mcp.tool(
    description=(
        "Read upcoming deadlines, assignments, due dates, quizzes, or calendar events from Waterloo LEARN (D2L). "
        "Use when the user asks about deadlines, due dates, upcoming work, assignments, or schedule on Learn."
    )
)
def get_learn_deadlines(limit: int = 5) -> str:
    """
    Read upcoming assignments, quizzes, and deadlines from the Waterloo LEARN calendar or Work To Do widget.

    Args:
        - limit (int): Maximum number of deadlines to return (default 5).

    Returns:
        - Formatted list of upcoming deadlines and events.
    """
    err = _ensure_cdp()
    if err:
        return err

    tab = _find_learn_tab()
    if not tab:
        return "Waterloo LEARN is not open in Chrome."

    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return "Cannot connect to Waterloo LEARN tab."

    js = f"""
    (() => {{
        const events = [];
        // Work to do / calendar items
        const nodes = document.querySelectorAll('.d2l-work-to-do-item, [class*="calendar-event"], .d2l-datalist-item');
        for (const node of nodes) {{
            const text = node.innerText.trim().replace(/\\s+/g, ' ');
            if (text && text.length > 5 && !events.includes(text)) {{
                events.push(text);
            }}
            if (events.length >= {limit}) break;
        }}
        return events;
    }})()
    """
    try:
        events = _cdp_eval_js(ws_url, js)
        if not events:
            return "No upcoming deadlines or calendar events found on the current view."
        
        lines = ["Upcoming Deadlines & Work To Do:"]
        for idx, ev in enumerate(events, 1):
            lines.append(f"{idx}. {ev}")
        return "\n".join(lines)
    except Exception as e:
        return f"Error reading deadlines: {e}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
