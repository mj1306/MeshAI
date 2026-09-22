import asyncio
import json
import threading
from dataclasses import asdict
from pathlib import Path
from collections.abc import Awaitable, Callable

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from mesh.core import appsettings, connections, skills
from mesh.llm import catalog
from mesh.llm.switch import LLMSwitch
from mesh.logging import get_logger
from mesh.storage import review, sessions, toolprefs, uploads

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
text_turn_handler: Callable[[str, str, list[dict]], Awaitable[str]] | None = None
stop_speaking_handler: Callable[[], None] | None = None
cancel_turn_handler: Callable[[], None] | None = None
review_actions: object | None = None
forget_histories: Callable[[], None] | None = None
active_session_id: str | None = None
mcp_status_provider: Callable[[], list[dict]] | None = None
model_switch: LLMSwitch | None = None
speaker: object | None = None

# Where the backend is in its startup sequence. The console can now connect
# before the models are loaded - it used to be started last, so anything that
# connected early just saw a dead socket - and a first run spends a long time
# fetching the speech model. Phases:
#   starting     - process is up, nothing loaded yet
#   needs_setup  - no API key configured; detail names the missing one
#   downloading  - fetching a model; detail names it, progress is 0-100 or None
#   loading      - loading a model into memory; detail names it
#   ready        - fully up, turns can be taken
#   error        - startup failed; detail is the reason
_startup: dict = {"phase": "starting", "detail": None, "progress": None}


def startup_status() -> dict:
    return dict(_startup)


async def set_startup_status(
    phase: str, detail: str | None = None, progress: int | None = None
) -> None:
    _startup.update(phase=phase, detail=detail, progress=progress)
    logger.info("startup_status", phase=phase, detail=detail, progress=progress)
    await broadcast({"type": "startup", **_startup})


@app.get("/api/status")
async def api_status() -> dict:
    """Polled by the console before its socket is up, so a cold start shows
    progress rather than a failed fetch."""
    return startup_status()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    _clients.add(websocket)
    logger.info("hud_client_connected", client_count=len(_clients))
    # Replay the current phase: a client that connects mid-boot missed the
    # broadcast for the phase it's actually in.
    try:
        await websocket.send_json({"type": "startup", **_startup})
    except Exception:  # noqa: BLE001 - client vanished between accept and send
        pass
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
            elif message.get("type") == "cancel_turn":
                logger.info("cancel_turn_received")
                if cancel_turn_handler is not None:
                    cancel_turn_handler()
            elif message.get("type") == "active_session":
                global active_session_id
                sid = message.get("session_id")
                active_session_id = sid if isinstance(sid, str) and sid else None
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
    attachments: list[str] = []


@app.post("/api/uploads")
async def api_upload(request: Request, name: str) -> dict:
    data = await request.body()
    mime = uploads.guess_mime(name, request.headers.get("content-type"))
    try:
        return await asyncio.to_thread(uploads.save, name, mime, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/uploads/{upload_id}")
async def api_get_upload(upload_id: str) -> FileResponse:
    info = await asyncio.to_thread(uploads.get, upload_id)
    if info is None:
        raise HTTPException(status_code=404, detail="No such upload")
    return FileResponse(info["path"], media_type=info["mime"], filename=info["name"])


@app.post("/api/turn")
async def api_turn(request: TurnRequest) -> dict:
    """one typed turn. streams over the socket as it goes, returns the final text."""
    if text_turn_handler is None:
        raise HTTPException(status_code=503, detail="Mesh is still starting up")
    text = request.text.strip()
    attachments = []
    for upload_id in request.attachments:
        info = await asyncio.to_thread(uploads.get, upload_id)
        if info is None:
            raise HTTPException(status_code=400, detail="An attachment is missing, drop it again")
        attachments.append({k: info[k] for k in ("id", "name", "mime", "kind", "size")})
    if not text and not attachments:
        raise HTTPException(status_code=400, detail="Empty message")

    session_id = request.session_id
    if session_id is None or not await asyncio.to_thread(sessions.session_exists, session_id):
        session_id = await asyncio.to_thread(sessions.create_session, "text")

    try:
        reply = await text_turn_handler(session_id, text, attachments)
    except Exception as exc:  # noqa: BLE001 - surfaced to the client as a 500 with detail
        logger.warning("api_turn_failed", error=str(exc))
        raise HTTPException(status_code=500, detail="The turn failed; see logs") from exc
    return {"session_id": session_id, "text": reply}



def _review_counts() -> dict:
    return review.counts()


async def _notify_review() -> None:
    await broadcast({"type": "review_changed", "counts": await asyncio.to_thread(_review_counts)})


@app.get("/api/review")
async def api_review() -> dict:
    proposals, artifacts, counts = await asyncio.gather(
        asyncio.to_thread(review.list_proposals),
        asyncio.to_thread(review.list_artifacts),
        asyncio.to_thread(_review_counts),
    )
    return {"counts": counts, "proposals": proposals, "artifacts": artifacts}


class ProposalEdit(BaseModel):
    to: str | None = None
    subject: str | None = None
    body: str | None = None
    note: str | None = None
    attachments: list[str] | None = None


@app.patch("/api/review/{proposal_id}")
async def api_review_edit(proposal_id: str, edit: ProposalEdit) -> dict:
    fields = {k: v for k, v in edit.model_dump().items() if v is not None}
    p = await asyncio.to_thread(review.update_proposal, proposal_id, fields)
    if p is None:
        raise HTTPException(status_code=404, detail="No such proposal")
    return p


@app.post("/api/review/{proposal_id}/approve")
async def api_review_approve(proposal_id: str, edit: ProposalEdit) -> dict:
    if review_actions is None:
        raise HTTPException(status_code=503, detail="Mesh is still starting up")
    fields = {k: v for k, v in edit.model_dump().items() if v is not None}
    try:
        return await review_actions.approve_email(proposal_id, fields)  # type: ignore[attr-defined]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/review/{proposal_id}/discard")
async def api_review_discard(proposal_id: str) -> dict:
    p = await asyncio.to_thread(review.update_proposal, proposal_id, {"status": "discarded"})
    if p is None:
        raise HTTPException(status_code=404, detail="No such proposal")
    await _notify_review()
    return p


class ReviseRequest(BaseModel):
    note: str


@app.post("/api/review/{proposal_id}/revise")
async def api_review_revise(proposal_id: str, req: ReviseRequest) -> dict:
    if review_actions is None:
        raise HTTPException(status_code=503, detail="Mesh is still starting up")
    try:
        text = await review_actions.revise(proposal_id, req.note.strip())  # type: ignore[attr-defined]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"text": text}


class ArtifactCreate(BaseModel):
    kind: str
    title: str
    filename: str
    content: str
    note: str = ""


class ArtifactEdit(BaseModel):
    title: str | None = None
    content: str | None = None
    note: str | None = None


@app.post("/api/artifacts")
async def api_artifact_create(req: ArtifactCreate) -> dict:
    if req.kind not in ("document", "note"):
        raise HTTPException(status_code=400, detail="kind must be document or note")
    a = await asyncio.to_thread(
        review.add_artifact, None, req.kind, req.title, req.filename, req.content, req.note, None, "approved"
    )
    await _notify_review()
    if review.is_tex(a):
        asyncio.create_task(_compile_artifact(a["id"]))
    return a


async def _compile_artifact(artifact_id: str) -> None:
    a = await asyncio.to_thread(review.get_artifact, artifact_id)
    if a is not None:
        _, err = await asyncio.to_thread(review.ensure_pdf, a)
        if err:
            logger.warning("artifact_pdf_failed", artifact_id=artifact_id, error=err)
        await _notify_review()


@app.get("/api/artifacts/{artifact_id}/pdf")
async def api_artifact_pdf(artifact_id: str) -> FileResponse:
    a = await asyncio.to_thread(review.get_artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    path, err = await asyncio.to_thread(review.ensure_pdf, a)
    if path is None:
        raise HTTPException(status_code=422, detail=f"Couldn't compile to PDF: {err}")
    return FileResponse(path, media_type="application/pdf", filename=Path(a["filename"]).stem + ".pdf")


@app.get("/api/artifacts/{artifact_id}")
async def api_artifact(artifact_id: str) -> dict:
    a = await asyncio.to_thread(review.get_artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    parent = await asyncio.to_thread(review.get_artifact, a["parent_id"]) if a["parent_id"] else None
    return {**a, "parent": parent, "pdf_ready": await asyncio.to_thread(review.pdf_ready, a), "is_tex": review.is_tex(a)}


@app.patch("/api/artifacts/{artifact_id}")
async def api_artifact_edit(artifact_id: str, edit: ArtifactEdit) -> dict:
    fields = {k: v for k, v in edit.model_dump().items() if v is not None}
    a = await asyncio.to_thread(review.update_artifact, artifact_id, fields)
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    await _notify_review()
    if "content" in fields and review.is_tex(a):
        asyncio.create_task(_compile_artifact(a["id"]))
    return a


@app.post("/api/artifacts/{artifact_id}/approve")
async def api_artifact_approve(artifact_id: str) -> dict:
    a = await asyncio.to_thread(review.update_artifact, artifact_id, {"status": "approved"})
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    await _notify_review()
    return a


@app.post("/api/artifacts/{artifact_id}/discard")
async def api_artifact_discard(artifact_id: str) -> dict:
    a = await asyncio.to_thread(review.update_artifact, artifact_id, {"status": "discarded"})
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    await _notify_review()
    return a


@app.delete("/api/review/{proposal_id}")
async def api_review_delete(proposal_id: str) -> dict:
    await asyncio.to_thread(review.delete_proposal, proposal_id)
    await _notify_review()
    return {"ok": True}


@app.delete("/api/artifacts/{artifact_id}")
async def api_artifact_delete(artifact_id: str) -> dict:
    await asyncio.to_thread(review.delete_artifact, artifact_id)
    await _notify_review()
    return {"ok": True}


class WipeRequest(BaseModel):
    confirm: str


@app.post("/api/data/wipe")
async def api_wipe(req: WipeRequest) -> dict:
    if req.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE to confirm")
    await asyncio.to_thread(sessions.wipe)
    await asyncio.to_thread(review.wipe)
    await asyncio.to_thread(uploads.wipe)
    if forget_histories is not None:
        forget_histories()
    logger.info("data_wiped")
    await broadcast({"type": "sessions_changed"})
    await _notify_review()
    return {"ok": True}


@app.get("/api/artifacts/{artifact_id}/download")
async def api_artifact_download(artifact_id: str) -> FileResponse:
    a = await asyncio.to_thread(review.get_artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="No such artifact")
    return FileResponse(review.artifact_path(a), filename=a["filename"])


# ---- model ----

@app.get("/api/models")
async def api_models() -> dict:
    current = (
        {"provider": model_switch.provider, "model": model_switch.model}
        if model_switch is not None
        else None
    )
    return {"current": current, "providers": await catalog.listing()}


class ModelChoice(BaseModel):
    provider: str
    model: str


@app.put("/api/model")
async def api_model_select(choice: ModelChoice) -> dict:
    if model_switch is None:
        raise HTTPException(status_code=503, detail="Mesh is still starting.")
    try:
        model_switch.select(choice.provider, choice.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await broadcast({"type": "model_changed", "provider": choice.provider, "model": choice.model})
    return {"provider": choice.provider, "model": choice.model}


# ---- settings ----

@app.get("/api/settings")
async def api_settings() -> dict:
    # First call reads the voice pack off disk, so keep it off the loop.
    return await asyncio.to_thread(appsettings.listing)


class SettingsUpdate(BaseModel):
    # None for a secret means "leave the stored key alone"; the page never
    # receives the real value, so it can't send it back unchanged.
    changes: dict[str, object | None]


@app.put("/api/settings")
async def api_settings_save(update: SettingsUpdate) -> dict:
    try:
        result = await asyncio.to_thread(
            appsettings.save, update.changes, speaker, model_switch
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if model_switch is not None:
        await broadcast(
            {
                "type": "model_changed",
                "provider": model_switch.provider,
                "model": model_switch.model,
            }
        )
    return result


# ---- connections ----

@app.get("/api/connections")
async def api_connections() -> list[dict]:
    return [asdict(c) for c in await asyncio.to_thread(connections.listing)]


@app.get("/api/connections/{name}")
async def api_connection(name: str) -> dict:
    servers = await asyncio.to_thread(mcp_status_provider) if mcp_status_provider else []
    found = await asyncio.to_thread(connections.detail, name, servers)
    if found is None:
        raise HTTPException(status_code=404, detail="No such connection")
    return found


class ToolToggle(BaseModel):
    enabled: bool


@app.patch("/api/tools/{name}")
async def api_tool_toggle(name: str, body: ToolToggle) -> dict:
    await asyncio.to_thread(toolprefs.set_enabled, name, body.enabled)
    logger.info("tool_toggled", tool=name, enabled=body.enabled)
    await broadcast({"type": "tools_changed"})
    return {"name": name, "enabled": body.enabled}


@app.post("/api/connections/{name}/connect")
async def api_connection_connect(name: str) -> dict:
    try:
        account, error = await asyncio.to_thread(connections.connect, name)
    except connections.Busy:
        raise HTTPException(status_code=409, detail="A sign-in is already open in the browser.")
    if error:
        raise HTTPException(status_code=400, detail=error)
    await broadcast({"type": "connections_changed"})
    return {"account": account}


@app.post("/api/connections/{name}/disconnect")
async def api_connection_disconnect(name: str) -> dict:
    try:
        await asyncio.to_thread(connections.disconnect, name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await broadcast({"type": "connections_changed"})
    return {"ok": True}


# ---- skills ----

@app.get("/api/skills")
async def api_skills() -> list[dict]:
    return await asyncio.to_thread(skills.listing)


@app.get("/api/skills/{name}")
async def api_skill(name: str) -> dict:
    content = await asyncio.to_thread(skills.raw, name)
    if content is None:
        raise HTTPException(status_code=404, detail="No such skill")
    return {"name": name, "content": content}


class SkillBody(BaseModel):
    content: str


@app.put("/api/skills/{name}")
async def api_skill_save(name: str, body: SkillBody) -> dict:
    try:
        return await asyncio.to_thread(skills.save_user, name, body.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/skills/{name}")
async def api_skill_delete(name: str) -> dict:
    try:
        await asyncio.to_thread(skills.delete_user, name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


async def run_hud_server(host: str, port: int) -> None:
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()
