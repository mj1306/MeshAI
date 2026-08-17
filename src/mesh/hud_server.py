import json
import threading

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from mesh.logging import get_logger

logger = get_logger(__name__)

app = FastAPI()

_clients: set[WebSocket] = set()

listen_signal = threading.Event()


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
                listen_signal.set()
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


async def broadcast_state(state: str, text: str | None = None) -> None:
    await broadcast({"type": "state", "state": state, "text": text})


async def run_hud_server(host: str, port: int) -> None:
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()
