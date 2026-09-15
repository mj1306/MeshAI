import asyncio
import json
import threading
from collections.abc import Awaitable, Callable

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from mesh.logging import get_logger
from mesh.storage import sessions

logger = get_logger(__name__)

app = FastAPI()

# windows load from tauri://localhost so every fetch is cross-origin; loopback only anyway
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_clients: set[WebSocket] = set()

listen_signal = threading.Event()

# set by the orchestrator once everything is up
text_turn_handler: Callable[[str, str], Awaitable[str]] | None = None
stop_speaking_handler: Callable[[], None] | None = None
mcp_status_provider: Callable[[], list[dict]] | None = None


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    _clients.add(websocket)
    logger.info("hud_client_connected", client_count=len(_clients))
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if message.get("type") == "listen_signal":
                client = websocket.client
                logger.info(
                    "listen_signal_received",
                    client=f"{client.host}:{client.port}" if client else "unknown",
                    already_set=listen_signal.is_set(),
                )
                listen_signal.set()
            elif message.get("type") == "stop_speaking":
                logger.info("stop_speaking_received")
                if stop_speaking_handler is not None:
                    stop_speaking_handler()
    except WebSocketDisconnect:
        pass
    finally:
        _clients.discard(websocket)
        logger.info("hud_client_disconnected", client_count=len(_clients))


async def broadcast(event: dict) -> None:
    if not _clients:
        return
    payload = json.dumps(event)
    dead = []
    for client in _clients:
        try:
            await client.send_text(payload)
        except Exception:
            dead.append(client)
    for client in dead:
        _clients.discard(client)


async def broadcast_state(state: str, text: str | None = None, source: str = "voice") -> None:
    # source: "voice" or "text", so the console knows whether to show the sphere
    await broadcast({"type": "state", "state": state, "text": text, "source": source})


# ---- console: sessions, typed turns, mcp status ----

@app.get("/api/mcp")
async def api_mcp_status() -> dict:
    if mcp_status_provider is None:
        return {"ready": False, "servers": []}
    servers = await asyncio.to_thread(mcp_status_provider)
    return {"ready": True, "servers": servers}


@app.get("/api/sessions")
async def api_list_sessions() -> list[dict]:
    return await asyncio.to_thread(sessions.list_sessions)


@app.post("/api/sessions")
async def api_create_session() -> dict:
    session_id = await asyncio.to_thread(sessions.create_session, "text")
    return {"id": session_id}


@app.get("/api/sessions/{session_id}/messages")
async def api_session_messages(session_id: str) -> list[dict]:
    if not await asyncio.to_thread(sessions.session_exists, session_id):
        raise HTTPException(status_code=404, detail="No such session")
    return await asyncio.to_thread(sessions.get_messages, session_id)


@app.delete("/api/sessions/{session_id}")
async def api_delete_session(session_id: str) -> dict:
    await asyncio.to_thread(sessions.delete_session, session_id)
    await broadcast({"type": "sessions_changed"})
    return {"ok": True}


class TurnRequest(BaseModel):
    text: str
    session_id: str | None = None


@app.post("/api/turn")
async def api_turn(request: TurnRequest) -> dict:
    """one typed turn. streams over the socket as it goes, returns the final text."""
    if text_turn_handler is None:
        raise HTTPException(status_code=503, detail="Mesh is still starting up")
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty message")

    session_id = request.session_id
    if session_id is None or not await asyncio.to_thread(sessions.session_exists, session_id):
        session_id = await asyncio.to_thread(sessions.create_session, "text")

    try:
        reply = await text_turn_handler(session_id, text)
    except Exception as exc:  # noqa: BLE001 - surfaced to the client as a 500 with detail
        logger.warning("api_turn_failed", error=str(exc))
        raise HTTPException(status_code=500, detail="The turn failed; see logs") from exc
    return {"session_id": session_id, "text": reply}


async def run_hud_server(host: str, port: int) -> None:
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()
