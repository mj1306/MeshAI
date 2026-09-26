"""Mesh's own Chrome: started on demand with a dedicated profile and driven
over the DevTools protocol.

Chrome refuses DevTools control of the user's default profile (136+), so
Mesh runs a separate instance on its own profile directory. It is launched
the first time a browser tool needs it - never at server startup - and it
outlives Mesh: closing Mesh only drops the socket, and the next run
reattaches through the DevToolsActivePort file Chrome writes into the
profile.
"""

import asyncio
import itertools
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from mcp_servers._shared.resolve_program_path import resolve_chrome_binary
from mcp_servers.browser.axtree import (
    RefTable,
    approx_tokens,
    render_full,
    render_interactive,
    tidy_text,
)
from mcp_servers.browser.cdp import CDPConnection, CDPError
from mesh.logging import get_logger

logger = get_logger(__name__)

Status = Callable[[str], Awaitable[None]]

STALE_REF = "That element is from an older view of the page - take a new snapshot."

_LAUNCH_TIMEOUT_S = 15.0
_LOAD_TIMEOUT_S = 10.0
# how long after an action a navigation counts as caused by it
_NAV_START_WINDOW_S = 0.5
_SETTLE_S = 0.15
_MAX_TEXT_CHARS = 30_000
_VISIBILITY_SCAN_LIMIT = 20

_SELECT_ALL_JS = """function () {
  if (typeof this.select === "function") { this.select(); return; }
  if (this.isContentEditable) {
    const range = document.createRange();
    range.selectNodeContents(this);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }
}"""

_CHOOSE_OPTION_JS = """function (wanted) {
  if (this.tagName !== "SELECT") return { error: "not-select" };
  const want = wanted.trim().toLowerCase();
  const options = Array.from(this.options);
  const text = (o) => o.text.trim().toLowerCase();
  const match = options.find((o) => text(o) === want || o.value.toLowerCase() === want)
    || options.find((o) => text(o).includes(want));
  if (!match) return { error: "no-match", options: options.slice(0, 50).map((o) => o.text.trim()) };
  this.value = match.value;
  this.dispatchEvent(new Event("input", { bubbles: true }));
  this.dispatchEvent(new Event("change", { bubbles: true }));
  return { chosen: match.text.trim() };
}"""

_SCROLL_POSITION_JS = """(() => {
  const el = document.scrollingElement || document.documentElement;
  const max = el.scrollHeight - innerHeight;
  if (max <= 0) return -1;
  return Math.round(Math.min(1, scrollY / max) * 100);
})()"""

# (key, code, windowsVirtualKeyCode, text)
_KEYS = {
    "enter": ("Enter", "Enter", 13, "\r"),
    "tab": ("Tab", "Tab", 9, None),
    "escape": ("Escape", "Escape", 27, None),
    "backspace": ("Backspace", "Backspace", 8, None),
    "delete": ("Delete", "Delete", 46, None),
    "space": (" ", "Space", 32, " "),
    "arrowup": ("ArrowUp", "ArrowUp", 38, None),
    "arrowdown": ("ArrowDown", "ArrowDown", 40, None),
    "arrowleft": ("ArrowLeft", "ArrowLeft", 37, None),
    "arrowright": ("ArrowRight", "ArrowRight", 39, None),
    "pageup": ("PageUp", "PageUp", 33, None),
    "pagedown": ("PageDown", "PageDown", 34, None),
    "home": ("Home", "Home", 36, None),
    "end": ("End", "End", 35, None),
}
_KEY_ALIASES = {"esc": "escape", "return": "enter", "up": "arrowup", "down": "arrowdown",
                "left": "arrowleft", "right": "arrowright"}


class BrowserError(Exception):
    """Something to tell the model in plain words."""


async def _no_status(_: str) -> None:
    pass


def _detached() -> dict:
    # Chrome must keep running after Mesh (or this server) exits
    if sys.platform == "win32":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _host(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        return parsed.hostname.removeprefix("www.")
    return "this page"


def _normalize_url(url: str) -> str:
    url = url.strip()
    if url == "about:blank":
        return url
    parsed = urlparse(url)
    if not parsed.scheme:
        # "wikipedia.org" or "news.ycombinator.com/newest"
        parsed = urlparse("https://" + url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in parsed.netloc:
        raise BrowserError("That's not a web address. Pass an http(s) URL, not a search query.")
    return parsed.geturl()


@dataclass
class _Page:
    target_id: str
    session_id: str
    index: int
    count: int


class Browser:
    def __init__(self, profile_dir: Path, headless: bool = False) -> None:
        self._profile = Path(profile_dir)
        self._headless = headless
        self._conn: CDPConnection | None = None
        # one browser operation at a time; the model may call several at once
        self._lock = asyncio.Lock()
        self._current: str | None = None
        self._sessions: dict[str, str] = {}
        self._targets_by_session: dict[str, str] = {}
        self._refs: dict[str, RefTable] = {}
        # one numbering for every tab and reconnect, so no ref is ever reused
        self._ref_counter = itertools.count(1)
        # target -> first-seen order; Chrome has no tab-strip order over CDP,
        # so tabs are numbered in the order Mesh first saw them
        self._order: dict[str, int] = {}
        self._seen = itertools.count()

    # ---- connection ----

    @property
    def _port_file(self) -> Path:
        return self._profile / "DevToolsActivePort"

    def _read_port_file(self) -> str | None:
        try:
            lines = self._port_file.read_text().splitlines()
        except OSError:
            return None
        if len(lines) < 2 or not lines[0].strip().isdigit():
            return None
        return f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"

    async def _ensure(self, status: Status) -> CDPConnection:
        if self._conn is not None and not self._conn.closed:
            return self._conn
        self._forget_state()
        conn = await self._attach_existing()
        if conn is None:
            await status("Opening Mesh's Chrome…")
            conn = await self._launch()
        self._conn = conn
        conn.on_event(self._on_event)
        await conn.send("Target.setDiscoverTargets", {"discover": True})
        return conn

    async def _attach_existing(self) -> CDPConnection | None:
        ws_url = self._read_port_file()
        if ws_url is None:
            return None
        try:
            conn = await CDPConnection.open(ws_url, timeout=2.0)
        except (OSError, TimeoutError) as exc:
            logger.info("chrome_port_file_stale", error=str(exc))
            return None
        logger.info("chrome_attached", profile=str(self._profile))
        return conn

    async def _launch(self) -> CDPConnection:
        binary = resolve_chrome_binary()
        if binary is None:
            raise BrowserError(
                "Google Chrome isn't installed on this machine, so Mesh can't browse. "
                "Install Chrome and try again."
            )
        self._profile.mkdir(parents=True, exist_ok=True)
        self._port_file.unlink(missing_ok=True)
        args = [
            binary,
            "--remote-debugging-port=0",
            f"--user-data-dir={self._profile}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if self._headless:
            args.append("--headless=new")
        args.append("about:blank")
        subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **_detached(),
        )
        logger.info("chrome_launched", profile=str(self._profile), headless=self._headless)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + _LAUNCH_TIMEOUT_S
        while loop.time() < deadline:
            ws_url = self._read_port_file()
            if ws_url is not None:
                try:
                    return await CDPConnection.open(ws_url, timeout=2.0)
                except (OSError, TimeoutError):
                    pass
            await asyncio.sleep(0.1)
        raise BrowserError(
            "Mesh's Chrome didn't start. If a Chrome window using Mesh's profile is "
            "already open without Mesh, quit it and try again."
        )

    def _forget_state(self) -> None:
        self._sessions.clear()
        self._targets_by_session.clear()
        self._refs.clear()

    def forget(self) -> None:
        """Drop a connection that went bad; the next call reattaches or relaunches."""
        if self._conn is not None:
            self._conn.close_soon()
        self._conn = None
        self._forget_state()

    def close_soon(self) -> None:
        """Shutdown hook: close the socket, leave Chrome running."""
        self.forget()

    def _on_event(self, method: str, params: dict, session_id: str | None) -> None:
        if method == "Page.frameNavigated":
            frame = params.get("frame", {})
            target = self._targets_by_session.get(session_id or "")
            if target and not frame.get("parentId") and target in self._refs:
                self._refs[target].clear()
        elif method == "Target.targetCreated":
            info = params.get("targetInfo", {})
            if info.get("type") == "page":
                self._order.setdefault(info["targetId"], next(self._seen))
        elif method == "Target.targetDestroyed":
            target = params.get("targetId")
            session = self._sessions.pop(target, None)
            if session:
                self._targets_by_session.pop(session, None)
            self._refs.pop(target, None)
            self._order.pop(target, None)
            if self._current == target:
                self._current = None
        elif method == "Target.detachedFromTarget":
            target = self._targets_by_session.pop(params.get("sessionId", ""), None)
            if target:
                self._sessions.pop(target, None)

    # ---- pages ----

    async def _send(self, method: str, params: dict | None = None,
                    session_id: str | None = None, timeout: float = 10.0) -> dict:
        assert self._conn is not None
        return await self._conn.send(method, params, session_id, timeout)

    async def _pages(self) -> list[dict]:
        infos = (await self._send("Target.getTargets"))["targetInfos"]
        pages = [t for t in infos if t.get("type") == "page"]
        for page in pages:
            self._order.setdefault(page["targetId"], next(self._seen))
        return sorted(pages, key=lambda t: self._order[t["targetId"]])

    async def _session(self, target_id: str) -> str:
        session = self._sessions.get(target_id)
        if session is not None:
            return session
        session = (await self._send(
            "Target.attachToTarget", {"targetId": target_id, "flatten": True}
        ))["sessionId"]
        self._sessions[target_id] = session
        self._targets_by_session[session] = target_id
        await self._send("Page.enable", session_id=session)
        return session

    async def _eval(self, session_id: str, expression: str, timeout: float = 10.0):
        result = await self._send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            session_id, timeout,
        )
        if "exceptionDetails" in result:
            raise BrowserError("The page raised an error while Mesh was reading it.")
        return result.get("result", {}).get("value")

    async def _visible(self, target_id: str) -> bool:
        try:
            session = await self._session(target_id)
            return await self._eval(session, "document.visibilityState", timeout=2.0) == "visible"
        except (CDPError, TimeoutError, BrowserError):
            return False

    async def _page(self, status: Status) -> _Page:
        """The tab to work in: the one the user is looking at if they've
        switched tabs themselves, otherwise the one Mesh used last."""
        await self._ensure(status)
        pages = await self._pages()
        if not pages:
            target = (await self._send("Target.createTarget", {"url": "about:blank"}))["targetId"]
            self._order.setdefault(target, next(self._seen))
            pages = await self._pages()
        ids = [p["targetId"] for p in pages]

        chosen = None
        if self._current in ids and await self._visible(self._current):
            chosen = self._current
        else:
            for target in ids[:_VISIBILITY_SCAN_LIMIT]:
                if target != self._current and await self._visible(target):
                    chosen = target
                    break
        if chosen is None:
            chosen = self._current if self._current in ids else ids[0]
        self._current = chosen
        return _Page(chosen, await self._session(chosen), ids.index(chosen) + 1, len(ids))

    async def _page_for(self, target_id: str) -> _Page:
        """A specific tab Mesh just opened, made current."""
        self._current = target_id
        session = await self._session(target_id)
        ids = [p["targetId"] for p in await self._pages()]
        return _Page(target_id, session, ids.index(target_id) + 1, len(ids))

    async def _info(self, target_id: str) -> tuple[str, str]:
        info = (await self._send("Target.getTargetInfo", {"targetId": target_id}))["targetInfo"]
        return " ".join(info.get("title", "").split())[:100], info.get("url", "")

    async def _wait_ready(self, session_id: str, timeout: float = _LOAD_TIMEOUT_S) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            try:
                if await self._eval(session_id, "document.readyState", timeout=2.0) == "complete":
                    return
            except (CDPError, TimeoutError, BrowserError):
                pass  # mid-navigation: the old document is gone, the new one isn't up
            await asyncio.sleep(0.1)

    async def _describe(self, page: _Page) -> str:
        title, url = await self._info(page.target_id)
        return f"{title} — {url}" if title else url

    # ---- elements ----

    def _ref_table(self, target_id: str) -> RefTable:
        table = self._refs.get(target_id)
        if table is None:
            table = self._refs[target_id] = RefTable(self._ref_counter)
        return table

    def _element(self, page: _Page, ref: str):
        element = self._ref_table(page.target_id).get(ref)
        if element is None:
            raise BrowserError(STALE_REF)
        return element

    async def _dom(self, method: str, params: dict, session_id: str) -> dict:
        try:
            return await self._send(method, params, session_id)
        except CDPError as exc:
            if "node" in str(exc).lower():
                raise BrowserError(STALE_REF) from exc
            raise

    async def _object_id(self, backend_id: int, session_id: str) -> str:
        result = await self._dom("DOM.resolveNode", {"backendNodeId": backend_id}, session_id)
        return result["object"]["objectId"]

    async def _key(self, session_id: str, name: str) -> None:
        spec = _KEYS.get(_KEY_ALIASES.get(name.lower(), name.lower()))
        if spec is None:
            if len(name) != 1:
                raise BrowserError(
                    f"Mesh can't press '{name}'. Use Enter, Escape, Tab, Backspace, Delete, "
                    "Space, the arrow keys, PageUp, PageDown, Home, End, or a single character."
                )
            spec = (name, "", 0, name)
        key, code, keycode, text = spec
        down = {"type": "keyDown" if text else "rawKeyDown", "key": key, "code": code,
                "windowsVirtualKeyCode": keycode, "nativeVirtualKeyCode": keycode}
        if text:
            down["text"] = text
        await self._send("Input.dispatchKeyEvent", down, session_id)
        await self._send("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": key, "code": code,
            "windowsVirtualKeyCode": keycode, "nativeVirtualKeyCode": keycode,
        }, session_id)

    async def _act(self, page: _Page, action: Callable[[], Awaitable[None]]) -> str:
        """Run an action, wait out any navigation or new tab it causes, and
        say where things ended up."""
        assert self._conn is not None
        before = {p["targetId"] for p in await self._pages()}
        loading = self._conn.wait_for("Page.frameStartedLoading", page.session_id)
        try:
            await action()
            try:
                await asyncio.wait_for(loading, _NAV_START_WINDOW_S)
                await self._wait_ready(page.session_id)
            except TimeoutError:
                pass
        finally:
            loading.cancel()
        await asyncio.sleep(_SETTLE_S)

        opened = [p for p in await self._pages()
                  if p["targetId"] not in before and p.get("openerId") == page.target_id]
        if opened:
            new_page = await self._page_for(opened[0]["targetId"])
            await self._wait_ready(new_page.session_id)
            return f"It opened a new tab (tab {new_page.index}), now current: {await self._describe(new_page)}"
        return f"Page is now: {await self._describe(page)}"

    # ---- operations (each one holds the lock throughout) ----

    async def navigate(self, url: str, new_tab: bool = False, status: Status = _no_status) -> str:
        url = _normalize_url(url)
        async with self._lock:
            await self._ensure(status)
            await status(f"Loading {_host(url)}…")
            if new_tab:
                target = (await self._send("Target.createTarget", {"url": url}))["targetId"]
                self._order.setdefault(target, next(self._seen))
                page = await self._page_for(target)
            else:
                page = await self._page(status)
                result = await self._send("Page.navigate", {"url": url}, page.session_id, timeout=20.0)
                if result.get("errorText"):
                    raise BrowserError(f"Couldn't open {url}: {result['errorText']}.")
                self._ref_table(page.target_id).clear()
            await self._send("Target.activateTarget", {"targetId": page.target_id})
            await self._wait_ready(page.session_id)
            return f"Opened {await self._describe(page)}. Take a snapshot to see what's on it."

    async def back(self, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            history = await self._send("Page.getNavigationHistory", session_id=page.session_id)
            index = history["currentIndex"]
            if index <= 0:
                return "There's no earlier page in this tab."
            await status("Going back…")
            entry = history["entries"][index - 1]
            await self._send("Page.navigateToHistoryEntry", {"entryId": entry["id"]}, page.session_id)
            await self._wait_ready(page.session_id)
            self._ref_table(page.target_id).clear()
            return f"Went back to {await self._describe(page)}."

    async def tabs(self, action: str = "list", index: int | None = None, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            pages = await self._pages()
            if action == "list":
                lines = []
                for i, p in enumerate(pages, 1):
                    title = " ".join(p.get("title", "").split())[:80] or "(untitled)"
                    mark = " (current)" if p["targetId"] == page.target_id else ""
                    lines.append(f"{i}. {title} — {p.get('url', '')}{mark}")
                return "\n".join(lines)
            if index is None or not 1 <= index <= len(pages):
                return f"There's no tab {index}. Mesh's Chrome has {len(pages)} open."
            target = pages[index - 1]
            if action == "switch":
                await self._send("Target.activateTarget", {"targetId": target["targetId"]})
                self._current = target["targetId"]
                title = " ".join(target.get("title", "").split())[:80]
                return f"Switched to tab {index}: {title} — {target.get('url', '')}"
            if action == "close":
                await self._send("Target.closeTarget", {"targetId": target["targetId"]})
                if self._current == target["targetId"]:
                    self._current = None
                return f"Closed tab {index}."
            return "action must be list, switch or close."

    async def _read_tree(self, page: _Page, status: Status) -> tuple[str, str, list[dict]]:
        title, url = await self._info(page.target_id)
        await status(f"Reading the page on {_host(url)}…")
        await self._wait_ready(page.session_id, timeout=5.0)
        nodes = (await self._send(
            "Accessibility.getFullAXTree", session_id=page.session_id, timeout=20.0
        ))["nodes"]
        return title, url, nodes

    async def raw_tree(self, status: Status = _no_status) -> tuple[str, str, list[dict]]:
        """(title, url, AX nodes) of the current tab, unrendered - for the
        size script and for regenerating the CI fixture."""
        async with self._lock:
            return await self._read_tree(await self._page(status), status)

    async def snapshot(self, mode: str = "interactive", query: str | None = None,
                       limit: int = 150, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            title, url, nodes = await self._read_tree(page, status)
            refs = self._ref_table(page.target_id)
            header = f"Page: {title or '(untitled)'} — {url} (tab {page.index} of {page.count})"
            if mode == "full":
                snap = render_full(nodes, refs, header)
                await status(f"Read {snap.elements} controls and the page's text")
            else:
                snap = render_interactive(nodes, refs, header, query=query, limit=limit)
                if query:
                    await status(f'Found {snap.shown} matching "{query}"')
                else:
                    await status(f"Found {snap.elements} buttons, links and fields")
            logger.info(
                "axtree_snapshot", url=url, mode=mode, query=query,
                total_nodes=snap.total_nodes, elements=snap.elements, shown=snap.shown,
                chars=len(snap.text), approx_tokens=approx_tokens(snap.text),
                truncated=snap.truncated,
            )
            return snap.text

    async def get_text(self, max_chars: int = 8000, status: Status = _no_status) -> str:
        max_chars = max(500, min(max_chars, _MAX_TEXT_CHARS))
        async with self._lock:
            page = await self._page(status)
            title, url = await self._info(page.target_id)
            await status(f"Reading the text on {_host(url)}…")
            await self._wait_ready(page.session_id, timeout=5.0)
            text = tidy_text(await self._eval(
                page.session_id, "document.body ? document.body.innerText : ''"
            ) or "")
            header = f"Page: {title or '(untitled)'} — {url}"
            logger.info("page_text", url=url, chars=len(text), returned=min(len(text), max_chars))
            if not text:
                return header + "\n(the page has no visible text)"
            if len(text) > max_chars:
                return (f"{header}\n{text[:max_chars]}\n(showing the first {max_chars} of "
                        f"{len(text)} characters - raise max_chars or scroll for more)")
            return f"{header}\n{text}"

    async def click(self, ref: str, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            element = self._element(page, ref)
            await status(f"Clicking {element.label()}…")
            sid, backend = page.session_id, element.backend_id

            async def do_click() -> None:
                await self._dom("DOM.scrollIntoViewIfNeeded", {"backendNodeId": backend}, sid)
                try:
                    quads = (await self._dom("DOM.getContentQuads", {"backendNodeId": backend}, sid)).get("quads")
                except CDPError:
                    quads = None
                if quads:
                    q = quads[0]
                    x, y = sum(q[0::2]) / 4, sum(q[1::2]) / 4
                    await self._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}, sid)
                    for kind in ("mousePressed", "mouseReleased"):
                        await self._send("Input.dispatchMouseEvent", {
                            "type": kind, "x": x, "y": y, "button": "left", "clickCount": 1,
                        }, sid)
                else:
                    # no box to aim at (zero-size or hidden): click it from script
                    await self._send("Runtime.callFunctionOn", {
                        "objectId": await self._object_id(backend, sid),
                        "functionDeclaration": "function () { this.click(); }",
                    }, sid)

            where = await self._act(page, do_click)
            return f"Clicked {element.label()}. {where}"

    async def type_text(self, ref: str, text: str, submit: bool = False, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            element = self._element(page, ref)
            await status(f"Typing into {element.label()}…")
            sid, backend = page.session_id, element.backend_id

            async def do_type() -> None:
                try:
                    await self._dom("DOM.focus", {"backendNodeId": backend}, sid)
                except CDPError as exc:
                    raise BrowserError(f"Can't type into {element.label()} - it doesn't take focus.") from exc
                await self._send("Runtime.callFunctionOn", {
                    "objectId": await self._object_id(backend, sid),
                    "functionDeclaration": _SELECT_ALL_JS,
                }, sid)
                if text:
                    await self._send("Input.insertText", {"text": text}, sid)
                else:
                    await self._key(sid, "Backspace")
                if submit:
                    await self._key(sid, "Enter")

            where = await self._act(page, do_type)
            done = "Typed into" if text else "Cleared"
            return f"{done} {element.label()}{' and pressed Enter' if submit else ''}. {where}"

    async def select(self, ref: str, option: str, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            element = self._element(page, ref)
            await status(f'Choosing "{option}" in {element.label()}…')
            sid = page.session_id
            result: dict = {}

            async def do_select() -> None:
                nonlocal result
                response = await self._send("Runtime.callFunctionOn", {
                    "objectId": await self._object_id(element.backend_id, sid),
                    "functionDeclaration": _CHOOSE_OPTION_JS,
                    "arguments": [{"value": option}],
                    "returnByValue": True,
                }, sid)
                result = response.get("result", {}).get("value") or {}

            where = await self._act(page, do_select)
            if result.get("error") == "not-select":
                return (f"{element.label()} isn't a plain dropdown. Click it, take a snapshot, "
                        "then click the option you want.")
            if result.get("error") == "no-match":
                return f'No option matches "{option}". The options are: ' + "; ".join(result.get("options", []))
            return f'Chose "{result.get("chosen", option)}" in {element.label()}. {where}'

    async def press_key(self, key: str, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            await status(f"Pressing {key}…")
            where = await self._act(page, lambda: self._key(page.session_id, key))
            return f"Pressed {key}. {where}"

    async def scroll(self, direction: str = "down", ref: str | None = None, status: Status = _no_status) -> str:
        async with self._lock:
            page = await self._page(status)
            sid = page.session_id
            if ref:
                element = self._element(page, ref)
                await status(f"Scrolling to {element.label()}…")
                await self._dom("DOM.scrollIntoViewIfNeeded", {"backendNodeId": element.backend_id}, sid)
                return f"Scrolled {element.label()} into view."
            await status(f"Scrolling {direction}…")
            metrics = await self._send("Page.getLayoutMetrics", session_id=sid)
            viewport = metrics.get("cssLayoutViewport", {})
            width, height = viewport.get("clientWidth", 800), viewport.get("clientHeight", 600)
            delta = height * 0.8 * (-1 if direction == "up" else 1)
            await self._send("Input.dispatchMouseEvent", {
                "type": "mouseWheel", "x": width / 2, "y": height / 2, "deltaX": 0, "deltaY": delta,
            }, sid)
            await asyncio.sleep(0.3)
            position = await self._eval(sid, _SCROLL_POSITION_JS)
            if position == -1:
                return "The page fits on one screen - there's nothing to scroll."
            if position >= 100:
                return "Scrolled down - that's the bottom of the page."
            if position <= 0:
                return "Scrolled up - that's the top of the page."
            return f"Scrolled {direction} - now about {position}% of the way down the page."
