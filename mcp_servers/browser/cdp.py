"""Minimal async client for the Chrome DevTools Protocol.

One websocket to the browser. Pages are reached through flattened target
sessions (Target.attachToTarget with flatten=True), so a command or event
for a tab carries its sessionId instead of needing a socket per tab.
"""

import asyncio
import itertools
import json
from collections.abc import Callable
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

EventListener = Callable[[str, dict, str | None], None]


class CDPError(Exception):
    """Chrome answered a command with an error."""


class CDPConnection:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._listeners: list[EventListener] = []
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, ws_url: str, timeout: float = 5.0) -> "CDPConnection":
        # a big page's accessibility tree runs to several MB, past
        # websockets' 1 MiB default message cap
        ws = await asyncio.wait_for(
            connect(ws_url, max_size=None, ping_interval=None), timeout
        )
        return cls(ws)

    @property
    def closed(self) -> bool:
        return self._reader.done()

    def on_event(self, listener: EventListener) -> None:
        """listener(method, params, session_id) for every event Chrome sends"""
        self._listeners.append(listener)

    async def send(
        self,
        method: str,
        params: dict | None = None,
        session_id: str | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        if self.closed:
            raise ConnectionError("The connection to Chrome is closed.")
        msg_id = next(self._ids)
        message: dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
        if session_id is not None:
            message["sessionId"] = session_id
        future = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = future
        try:
            await self._ws.send(json.dumps(message))
            return await asyncio.wait_for(future, timeout)
        except ConnectionClosed as exc:
            raise ConnectionError("The connection to Chrome is closed.") from exc
        finally:
            self._pending.pop(msg_id, None)

    def wait_for(
        self,
        method: str,
        session_id: str | None = None,
        predicate: Callable[[dict], bool] | None = None,
    ) -> asyncio.Future:
        """Future for the next matching event. Create it before sending the
        command that triggers the event, and always await or cancel it."""
        future = asyncio.get_running_loop().create_future()

        def listener(event: str, params: dict, sid: str | None) -> None:
            if future.done() or event != method or sid != session_id:
                return
            if predicate is None or predicate(params):
                future.set_result(params)

        self._listeners.append(listener)
        future.add_done_callback(lambda _: self._listeners.remove(listener))
        return future

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                message = json.loads(raw)
                if "id" in message:
                    future = self._pending.get(message["id"])
                    if future is None or future.done():
                        continue
                    if "error" in message:
                        future.set_exception(CDPError(message["error"].get("message", "unknown error")))
                    else:
                        future.set_result(message.get("result", {}))
                    continue
                method = message.get("method", "")
                params = message.get("params", {})
                session_id = message.get("sessionId")
                for listener in list(self._listeners):
                    listener(method, params, session_id)
        except ConnectionClosed:
            pass
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("Chrome closed the connection."))

    async def close(self) -> None:
        self._reader.cancel()
        await self._ws.close()

    def close_soon(self) -> None:
        """For synchronous shutdown hooks: stop reading and close the socket
        on the running loop if there is one. Never closes Chrome itself."""
        self._reader.cancel()
        try:
            asyncio.get_running_loop().create_task(self._ws.close())
        except RuntimeError:
            pass
