import asyncio
import re
import sys
import threading
import time
import uuid
from datetime import datetime

import structlog
from openwakeword.vad import VAD

from mesh.audio.chimes import play_listening_chime, play_thinking_chime
from mesh.audio.recorder import record_until_signal, wait_for_start
from mesh.audio.wake_word import WakeWordDetector
from mesh.config import reload_settings, settings
from mesh import hud_server
from mesh.hud_server import broadcast, broadcast_state, listen_signal, run_hud_server
from mesh.llm import create_llm_client
from mesh.llm.base import Attachment, LLMClient, Message, StreamComplete, TextDelta, ToolResult
from mesh.logging import configure_logging, get_logger
from mesh.mcp_manager.client import MCPManager
from mesh.core import proposals, skills
from mesh.storage import models, review, sessions, uploads
from mesh.stt.transcribe import Transcriber
from mesh.tts.sentence_chunker import SentenceChunker
from mesh.tts.speak import Speaker

logger = get_logger(__name__)

SYSTEM_PROMPT = (
    "You are Mesh, a voice-activated automation assistant running on the "
    "user's own machine. Address the user in a friendly manner. "
    "Match reply length to what the request actually needs: for actions "
    "and quick factual asks (opening an app, playing a song, a quick "
    "lookup), a sentence or two is correct - don't pad it. But when the "
    "user asks you to explain or teach a concept (how something works, "
    "why something is true), give a genuinely thorough spoken explanation "
    "- length should track how much explaining the topic actually needs, "
    "not be compressed just because it's spoken aloud. Use the "
    "available tools to actually perform actions the user asks for rather "
    "than just describing how to do them. If a request is missing a "
    "detail you can't reasonably guess (e.g. whether a new playlist "
    "should be public or private), ask the user instead of assuming. "
    "They'll answer on their next turn and you'll still have this "
    "conversation's context. Some tools create or modify persistent state "
    "(their descriptions say so explicitly). For those, describe what "
    "you're about to do and get an explicit yes from the user before "
    "calling the tool, rather than acting immediately. "
    "When the user refers to a file, folder or document, locate it with "
    "the filesystem tools first: search_files with a recursive glob "
    "(e.g. '**/*ECE203*' or '**/*.pdf') or list_directory - never "
    "guess filenames or paths one after another. If a search finds "
    "nothing, say so and ask; if those tools aren't available, say that "
    "plainly. Read PDFs with read_pdf. "
    "Your reply is read "
    "aloud by a text-to-speech engine - write plain spoken language, with "
    "no markdown (no asterisks, bullet points, headers, or links). When "
    "you have multiple things to convey, weave them into natural spoken "
    "sentences instead of a list. "
    "The exception is anything that must be seen rather than heard: "
    "worked solutions and proofs, derivations, equations, code, tables, "
    "and anything with more than a few steps or items. For those, first "
    "say a short spoken lead of one to three sentences - the result or "
    "the gist, in plain speech (e.g. 'The block reaches four point two "
    "metres per second; the full working is on screen.') - then a line "
    "containing only [[screen]], then the complete written answer in "
    "Markdown with LaTeX for all math (inline $...$, displayed $$...$$ "
    "on their own lines), worked as you would on paper: name each step, "
    "show the algebra, keep units, state the final answer clearly. Only "
    "the part before [[screen]] is spoken; the part after is shown on "
    "screen and never read aloud, so don't narrate it and don't repeat "
    "it in speech. Never solve a problem in spoken prose."
    + proposals.PROMPT
)

# splits the spoken lead from the on-screen part of a voice reply
_SCREEN_MARKER = "[[screen]]"


class _ReplySplitter:
    """Spoken before the marker, screen-only after. Handles the marker arriving across deltas."""

    def __init__(self) -> None:
        self._held = ""
        self.on_screen = False

    def feed(self, text: str) -> tuple[str, bool, str]:
        """-> (spoken, switched_now, screen)"""
        if self.on_screen:
            return "", False, text
        buf = self._held + text
        idx = buf.find(_SCREEN_MARKER)
        if idx != -1:
            self.on_screen = True
            self._held = ""
            return buf[:idx].rstrip(), True, buf[idx + len(_SCREEN_MARKER):].lstrip()
        keep = 0
        for n in range(min(len(_SCREEN_MARKER) - 1, len(buf)), 0, -1):
            if _SCREEN_MARKER.startswith(buf[-n:]):
                keep = n
                break
        self._held = buf[len(buf) - keep:] if keep else ""
        return buf[: len(buf) - keep], False, ""

    def flush(self) -> str:
        held, self._held = self._held, ""
        return held


def _display_text(text: str) -> str:
    """lead + blank line + written part, marker removed"""
    if _SCREEN_MARKER not in text:
        return text
    lead, _, written = text.partition(_SCREEN_MARKER)
    lead, written = lead.strip(), written.strip()
    return f"{lead}\n\n{written}" if lead else written


def _current_datetime_line() -> str:
    now = datetime.now().astimezone()
    return f"Current date and time: {now.strftime('%A, %B %d, %Y, %I:%M %p (UTC%z)')}"


_SPEECH_QUEUE_DONE = object()

_GREETING_KICKOFF_MESSAGE = (
    "[The app just started up - this isn't something you said, it's a "
    "system trigger telling Mesh to greet you. Greet the user warmly and "
    "naturally in one or two sentences, as an assistant that's just come "
    "online and is ready to help. Don't mention that this is a system "
    "trigger.]"
)


async def _greet_user(llm: LLMClient, speaker: Speaker, history: list[Message]) -> None:
    kickoff = Message(role="user", text=_GREETING_KICKOFF_MESSAGE)

    chunker = SentenceChunker()
    final_response = None
    speech_queue: "asyncio.Queue[str | object]" = asyncio.Queue()
    speaker_task = asyncio.create_task(_drain_speech_queue(speaker, speech_queue))
    try:
        async for event in llm.generate_stream(
            SYSTEM_PROMPT, [], [kickoff], dynamic_context=_current_datetime_line()
        ):
            if isinstance(event, TextDelta):
                for sentence in chunker.feed(event.text):
                    speech_queue.put_nowait(sentence)
            elif isinstance(event, StreamComplete):
                final_response = event.response

        tail = chunker.flush()
        if tail:
            speech_queue.put_nowait(tail)
        if final_response and final_response.text:
            await broadcast_state("speaking", final_response.text)
    finally:
        speech_queue.put_nowait(_SPEECH_QUEUE_DONE)
        await speaker_task
        await asyncio.to_thread(speaker.wait_until_done)

    if final_response and final_response.text:
        print(f"Mesh: {final_response.text}")
        logger.info("greeting_complete", response=final_response.text)
        history.append(kickoff)
        history.append(Message(role="assistant", text=final_response.text))

    await broadcast_state("idle")


_END_CONVERSATION_TOOL = {
    "name": "end_conversation",
    "description": (
        "End the current hands-free conversation. Call this as soon as "
        "the user signals they're done for now - e.g. \"that'll be all\", "
        "\"thank you, that's it\", \"bye Jarvis\", \"stop listening\" - "
        "rather than just replying. This does not turn off the wake word "
        "itself (it keeps listening for it exactly as before) - it only "
        "ends the current back-and-forth, so the next thing said needs "
        "the wake word again instead of being heard automatically."
    ),
    "input_schema": {"type": "object", "properties": {}},
}

_FAREWELL_WORDS = {"bye", "goodbye", "cya"}
_FAREWELL_PHRASES = {
    "thats all",
    "thats all for now",
    "thatll be all",
    "thatll be all for now",
    "thats it",
    "thank you thats it",
    "thank you thats all",
    "stop listening",
    "im done",
    "were done",
}


def _looks_like_farewell(transcript: str) -> bool:
    normalized = re.sub(r"[^a-z0-9\s]", " ", transcript.lower().replace("'", ""))
    words = normalized.split()
    if not words:
        return False
    collapsed = [w for i, w in enumerate(words) if i == 0 or w != words[i - 1]]
    if len(collapsed) == 1 and collapsed[0] in _FAREWELL_WORDS:
        return True
    return " ".join(collapsed) in _FAREWELL_PHRASES


async def _drain_speech_queue(speaker: Speaker, queue: "asyncio.Queue[str | object]") -> None:
    while True:
        chunk = await queue.get()
        if chunk is _SPEECH_QUEUE_DONE:
            return
        await asyncio.to_thread(speaker.speak, chunk)


class _SpeechControl:
    def __init__(self) -> None:
        self.queue: "asyncio.Queue[str | object] | None" = None
        self.speaker: Speaker | None = None
        self.muted = False

    def begin(self, queue: "asyncio.Queue[str | object]", speaker: Speaker) -> None:
        self.queue, self.speaker, self.muted = queue, speaker, False

    def end(self) -> None:
        self.queue = None

    def say(self, sentence: str) -> None:
        if self.queue is not None and not self.muted:
            self.queue.put_nowait(sentence)


_speech = _SpeechControl()


def stop_speaking() -> None:
    """stop the voice for the rest of this turn. text keeps streaming."""
    _speech.muted = True
    queue = _speech.queue
    if queue is not None:
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is _SPEECH_QUEUE_DONE:
                queue.put_nowait(item)
                break
    if _speech.speaker is not None:
        _speech.speaker.stop()
    logger.info("speech_stopped_by_user")


# typed turns are read, not heard, so markdown/latex is wanted here
TEXT_SYSTEM_PROMPT = (
    "You are Mesh, an assistant running on the user's own machine, "
    "replying in a chat window where your answer is displayed as text. "
    "Address the user in a friendly manner. Use Markdown for structure "
    "and LaTeX for all math: inline as $...$ and displayed equations as "
    "$$...$$ on their own lines - never plain-text approximations like "
    "x^2 or sqrt(x). For coursework (math, physics, engineering), work "
    "through problems step by step: name each step, show the algebra, "
    "keep units, and state the final answer clearly. Match length to the "
    "question - a quick fact gets a sentence, a derivation gets the room "
    "it needs. Use the available tools to actually do things the user "
    "asks for rather than describing how. "
    "When the user refers to a file, folder or document, locate it with "
    "the filesystem tools first: search_files with a recursive glob "
    "(e.g. '**/*ECE203*' or '**/*.pdf') or list_directory - never "
    "guess filenames or paths one after another. If a search finds "
    "nothing, say so and ask; if those tools aren't available, say that "
    "plainly. Read PDFs with read_pdf. "
    "If a request is missing a detail you can't reasonably guess, ask. Some "
    "tools create or modify persistent state (their descriptions say so "
    "explicitly): for those, say what you're about to do and get an "
    "explicit yes before calling the tool."
    + proposals.PROMPT
)

# one turn at a time, voice or typed
_turn_lock = asyncio.Lock()


async def _broadcast_turn(
    session_id: str | None, event: str, text: str, channel: str | None = None
) -> None:
    # channel: "spoken" or "screen" on voice replies
    payload = {"type": "turn", "session_id": session_id, "event": event, "text": text}
    if channel is not None:
        payload["channel"] = channel
    await broadcast(payload)


_TITLE_PROMPT = (
    "You write sidebar titles for chat conversations. Reply with only the title: "
    "2 to 6 words, sentence case, no quotes, no trailing punctuation. Name the "
    "topic or request, not the greeting - 'Hey' becomes something like 'Quick hello'."
)


async def _title_session(llm: LLMClient, session_id: str) -> None:
    try:
        if await asyncio.to_thread(sessions.has_auto_title, session_id):
            return
        exchange = await asyncio.to_thread(sessions.first_exchange, session_id)
        if exchange is None:
            return
        user_text, reply = exchange
        prompt = "User: " + user_text[:1500] + chr(10) * 2 + "Assistant: " + reply[:1500]
        response = await llm.generate(_TITLE_PROMPT, [], [Message(role="user", text=prompt)])
        title = " ".join(response.text.strip().strip('"').strip("'").split())
        title = title.rstrip(".!")
        if not title or len(title) > 80:
            return
        await asyncio.to_thread(sessions.set_title, session_id, title)
        await broadcast({"type": "sessions_changed"})
        logger.info("session_titled", session_id=session_id, title=title)
    except Exception as exc:  # noqa: BLE001 - a title is a nicety
        logger.warning("session_title_failed", session_id=session_id, error=str(exc))


async def _backfill_titles(llm: LLMClient) -> None:
    try:
        pending = await asyncio.to_thread(sessions.sessions_needing_titles)
    except Exception as exc:  # noqa: BLE001
        logger.warning("session_title_backfill_failed", error=str(exc))
        return
    for session_id in pending:
        await _title_session(llm, session_id)
        await asyncio.sleep(0.5)


async def _persist(
    session_id: str | None, role: str, text: str, attachments: list[dict] | None = None
) -> None:
    """best effort, never breaks a turn"""
    if not session_id or not (text or attachments):
        return
    try:
        await asyncio.to_thread(
            sessions.append_message, session_id, role, text, None, attachments
        )
        await broadcast({"type": "sessions_changed"})
    except Exception as exc:  # noqa: BLE001
        logger.warning("session_persist_failed", session_id=session_id, error=str(exc))


_active_turn: asyncio.Task | None = None


def cancel_turn() -> None:
    if _active_turn is None or _active_turn.done():
        return
    stop_speaking()
    _active_turn.cancel()
    logger.info("turn_cancelled_by_user")


async def _execute_turn(
    llm: LLMClient,
    mcp: MCPManager,
    history: list[Message],
    tool_schemas: list[dict],
    system_prompt: str,
    session_id: str | None,
    speaker: Speaker | None,
    source: str = "voice",
) -> tuple[str, bool]:
    """model/tool loop for one turn. speaks as it streams if a speaker is given. -> (text, end_conversation)"""
    global _active_turn
    progress = {"text": ""}
    task = asyncio.create_task(
        _turn_loop(llm, mcp, history, tool_schemas, system_prompt, session_id, speaker, source, progress)
    )
    _active_turn = task
    try:
        return await task
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise  # we're being shut down, not the user stopping a reply
        partial = progress["text"].strip()
        last = history[-1] if history else None
        if last is not None and last.role == "assistant" and last.tool_calls:
            history.append(Message(role="user", tool_results=[
                ToolResult(tool_call_id=tc.id, content="Cancelled by the user.") for tc in last.tool_calls
            ]))
        history.append(Message(role="assistant", text=partial or "(stopped)"))
        await _persist(session_id, "assistant", partial)
        await _broadcast_turn(session_id, "done", partial)
        return partial, False
    finally:
        if _active_turn is task:
            _active_turn = None


async def _turn_loop(
    llm: LLMClient,
    mcp: MCPManager,
    history: list[Message],
    tool_schemas: list[dict],
    system_prompt: str,
    session_id: str | None,
    speaker: Speaker | None,
    source: str,
    progress: dict,
) -> tuple[str, bool]:
    end_conversation = False
    speech_queue: "asyncio.Queue[str | object]" = asyncio.Queue()
    speaker_task = (
        asyncio.create_task(_drain_speech_queue(speaker, speech_queue)) if speaker else None
    )
    if speaker:
        _speech.begin(speech_queue, speaker)
    tts_start = time.perf_counter()
    dynamic_context = _current_datetime_line()
    final_text = ""

    try:
        while True:
            llm_start = time.perf_counter()
            first_token_at: float | None = None
            chunker = SentenceChunker()
            splitter = _ReplySplitter() if speaker else None
            final_response = None
            progress["text"] = ""

            async for event in llm.generate_stream(
                system_prompt + skills.prompt_section(), tool_schemas, history, dynamic_context=dynamic_context
            ):
                if isinstance(event, TextDelta):
                    if first_token_at is None:
                        first_token_at = time.perf_counter()
                    if splitter is None:
                        progress["text"] += event.text
                        await _broadcast_turn(session_id, "delta", event.text)
                        continue
                    spoken, switched, screen = splitter.feed(event.text)
                    if spoken:
                        progress["text"] += spoken
                        await _broadcast_turn(session_id, "delta", spoken, channel="spoken")
                        for sentence in chunker.feed(spoken):
                            _speech.say(sentence)
                    if switched:
                        # lead is done, speak its last sentence now
                        tail = chunker.flush()
                        if tail:
                            _speech.say(tail)
                        progress["text"] = progress["text"].rstrip() + "\n\n"
                        await _broadcast_turn(session_id, "screen", "")
                    if screen:
                        progress["text"] += screen
                        await _broadcast_turn(session_id, "delta", screen, channel="screen")
                elif isinstance(event, StreamComplete):
                    final_response = event.response

            if splitter is not None:
                held = splitter.flush()
                if held:
                    await _broadcast_turn(session_id, "delta", held, channel="spoken")
                    for sentence in chunker.feed(held):
                        _speech.say(sentence)
                tail = chunker.flush()
                if tail:
                    _speech.say(tail)

            usage = final_response.usage
            logger.info(
                "llm_call_complete",
                duration_ms=round((time.perf_counter() - llm_start) * 1000),
                ttft_ms=(
                    round((first_token_at - llm_start) * 1000)
                    if first_token_at is not None
                    else None
                ),
                model=final_response.model,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                cache_read_input_tokens=usage.cache_read_input_tokens if usage else None,
                cache_creation_input_tokens=usage.cache_creation_input_tokens if usage else None,
            )
            history.append(
                Message(
                    role="assistant",
                    text=final_response.text,
                    tool_calls=final_response.tool_calls,
                    provider_raw=final_response.provider_raw,
                )
            )

            if final_response.text:
                await broadcast_state("speaking", _display_text(final_response.text), source=source)

            if not final_response.tool_calls:
                final_text = _display_text(final_response.text)
                print(f"Mesh: {final_text}")
                logger.info("response_complete", response=final_text)
                await _persist(session_id, "assistant", final_text)
                await _broadcast_turn(session_id, "done", final_text)
                if session_id:
                    asyncio.create_task(_title_session(llm, session_id))
                break

            if any(tc.name == "end_conversation" for tc in final_response.tool_calls):
                end_conversation = True

            async def _run_tool_call(tool_call) -> ToolResult:
                logger.info(
                    "tool_dispatched", tool=tool_call.name, arguments=tool_call.input
                )
                await broadcast_state("thinking", f"Using {tool_call.name}…", source=source)
                await _broadcast_turn(session_id, "tool", tool_call.name)
                if tool_call.name == "end_conversation":
                    result_text = "Ending the conversation."
                else:
                    result_text = await proposals.call(tool_call.name, tool_call.input, session_id)
                    if result_text is None:
                        result_text = await mcp.call_tool(tool_call.name, tool_call.input)
                logger.info("tool_result", tool=tool_call.name, result=result_text)
                return ToolResult(tool_call_id=tool_call.id, content=result_text)

            # tool calls run concurrently; the MCP session multiplexes them
            tool_results = await asyncio.gather(
                *(_run_tool_call(tc) for tc in final_response.tool_calls)
            )
            history.append(Message(role="user", tool_results=list(tool_results)))
    finally:
        if speaker_task is not None:
            _speech.end()
            speech_queue.put_nowait(_SPEECH_QUEUE_DONE)
            await speaker_task
            await asyncio.to_thread(speaker.wait_until_done)
            logger.info(
                "tts_complete",
                duration_ms=round((time.perf_counter() - tts_start) * 1000),
            )

    return final_text, end_conversation


def _attachments_from(records: list[dict]) -> list[Attachment]:
    result = []
    for rec in records:
        info = uploads.get(rec["id"])
        if info is None or info["kind"] is None:
            continue
        result.append(Attachment(info["name"], info["mime"], info["path"], info["kind"]))
    return result


class ReviewActions:
    def __init__(self, mcp: MCPManager, runner: "TextTurnRunner") -> None:
        self._mcp = mcp
        self._runner = runner

    async def approve_email(self, proposal_id: str, fields: dict) -> dict:
        p = await asyncio.to_thread(review.update_proposal, proposal_id, fields)
        if p is None:
            raise ValueError("No such proposal")
        if p["status"] not in ("proposed", "approved"):
            raise ValueError(f"Proposal is already {p['status']}")
        paths = []
        for aid in p["attachments"]:
            art = await asyncio.to_thread(review.get_artifact, aid)
            if art is None or art["status"] != "approved":
                raise ValueError("An attached artifact is missing or not approved")
            path, err = await asyncio.to_thread(review.attachment_path, art)
            if path is None:
                raise ValueError(f"Couldn't compile {art['title']} to PDF: {err}")
            paths.append(str(path))
        result = await self._mcp.call_tool(
            "draft_email",
            {"to": p["to"], "subject": p["subject"], "body": p["body"], "attachments": paths},
            hidden=True,
        )
        ok = result.startswith("Draft created")
        p = await asyncio.to_thread(
            review.update_proposal, proposal_id,
            {"status": "approved" if ok else "proposed", "result": {"message": result, "ok": ok}},
        )
        await proposals.notify()
        if not ok:
            raise ValueError(result)
        return p

    async def revise(self, proposal_id: str, note: str) -> str:
        p = await asyncio.to_thread(review.get_proposal, proposal_id)
        if p is None or not p["session_id"]:
            raise ValueError("This proposal isn't tied to a chat")
        prompt = (
            f"Revise proposal #{p['seq']} (id {p['id']}, to {p['to']}, subject '{p['subject']}'). "
            f"The user says: {note}" + chr(10) * 2
            + "Propose the revised email with propose_email and supersedes set to that id."
        )
        return await self._runner.run(p["session_id"], prompt)


class TextTurnRunner:
    """typed turns from the console. history per session, rebuilt from the db after a restart."""

    def __init__(self, llm: LLMClient, mcp: MCPManager) -> None:
        self._llm = llm
        self._mcp = mcp
        self._histories: dict[str, list[Message]] = {}

    def forget_all(self) -> None:
        self._histories.clear()

    async def history_for(self, session_id: str) -> list[Message]:
        history = self._histories.get(session_id)
        if history is None:
            stored = await asyncio.to_thread(sessions.get_messages, session_id)
            history = [
                Message(role=m["role"], text=m["text"], attachments=_attachments_from(m["attachments"]))
                for m in stored
            ]
            self._histories[session_id] = history
        return history

    async def run(self, session_id: str, text: str, attachments: list[dict] | None = None) -> str:
        structlog.contextvars.bind_contextvars(session_id=session_id)
        attachments = attachments or []
        try:
            history = await self.history_for(session_id)
            history.append(Message(role="user", text=text, attachments=_attachments_from(attachments)))
            await _persist(session_id, "user", text, attachments)
            await broadcast_state("thinking", text, source="text")
            try:
                async with _turn_lock:
                    final_text, _ = await _execute_turn(
                        self._llm,
                        self._mcp,
                        history,
                        self._mcp.tool_schemas + proposals.TOOLS,
                        TEXT_SYSTEM_PROMPT,
                        session_id,
                        speaker=None,
                        source="text",
                    )
            except Exception as exc:
                logger.warning("text_turn_failed", error=str(exc))
                await _broadcast_turn(session_id, "error", "Something went wrong.")
                raise
            finally:
                await broadcast_state("idle", source="text")
            return final_text
        finally:
            structlog.contextvars.unbind_contextvars("session_id")


async def run_one_turn(
    llm: LLMClient,
    transcriber: Transcriber,
    mcp: MCPManager,
    speaker: Speaker,
    history: list[Message],
    vad: VAD | None = None,
    wake_word: WakeWordDetector | None = None,
    skip_trigger: bool = False,
    voice_session: dict | None = None,
    text_runner: "TextTurnRunner | None" = None,
) -> bool:
    voice_session = voice_session if voice_session is not None else {"id": None}
    trace_id = str(uuid.uuid4())
    structlog.contextvars.bind_contextvars(session_id=trace_id)
    try:
        if not skip_trigger:
            await broadcast_state("idle")
            if wake_word is not None:
                wake_word.resume()
            print(
                "Press Enter, click the Mesh widget, or say the wake word "
                "to start recording..."
            )
            await asyncio.to_thread(wait_for_start, listen_signal)
            if wake_word is not None:
                wake_word.pause()

        await broadcast_state("listening")
        print(
            "Still listening..." if skip_trigger
            else "Recording... it'll stop automatically once you finish talking."
        )
        await asyncio.to_thread(play_listening_chime)
        audio_path = await asyncio.to_thread(
            record_until_signal,
            listen_signal,
            vad,
            settings.vad_threshold,
            settings.vad_silence_duration_s,
            settings.conversation_speech_timeout_s if skip_trigger else None,
        )
        logger.info("recording_complete", path=str(audio_path))

        stt_start = time.perf_counter()
        transcript = await asyncio.to_thread(transcriber.transcribe, audio_path)
        logger.info(
            "transcription_complete",
            transcript=transcript,
            duration_ms=round((time.perf_counter() - stt_start) * 1000),
        )
        if not transcript:
            print("(heard nothing)")
            await broadcast_state("idle")
            return False
        print(f"You said: {transcript}")
        await broadcast_state("thinking", transcript)
        asyncio.create_task(asyncio.to_thread(play_thinking_chime))

        if voice_session["id"] is None:
            joined = hud_server.active_session_id
            if joined and await asyncio.to_thread(sessions.session_exists, joined):
                voice_session["id"] = joined
                voice_session["joined"] = True
                logger.info("voice_joined_session", session_id=joined)
            else:
                voice_session["joined"] = False
                try:
                    voice_session["id"] = await asyncio.to_thread(sessions.create_session, "voice")
                except Exception as exc:  # noqa: BLE001 - never block a turn on storage
                    logger.warning("session_create_failed", error=str(exc))
            voice_session["history"] = (
                await text_runner.history_for(voice_session["id"])
                if text_runner is not None and voice_session["id"] is not None
                else history
            )
        turn_history: list[Message] = voice_session.get("history", history)
        turn_history.append(Message(role="user", text=transcript))
        await _persist(voice_session["id"], "user", transcript)
        await _broadcast_turn(voice_session["id"], "user", transcript)

        tool_schemas = mcp.tool_schemas + proposals.TOOLS
        if vad is not None:
            tool_schemas = tool_schemas + [_END_CONVERSATION_TOOL]
        end_conversation = vad is not None and _looks_like_farewell(transcript)

        async with _turn_lock:
            _, ended_by_tool = await _execute_turn(
                llm, mcp, turn_history, tool_schemas, SYSTEM_PROMPT,
                voice_session["id"], speaker=speaker,
            )
        end_conversation = end_conversation or ended_by_tool

        await broadcast_state("idle")
        continuing = vad is not None and not end_conversation
        if not continuing and voice_session["id"] is not None:
            if not voice_session.get("joined"):
                try:
                    await asyncio.to_thread(sessions.end_session, voice_session["id"])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("session_end_failed", error=str(exc))
            voice_session["id"] = None
            voice_session.pop("history", None)
        return continuing
    except Exception as exc:
        logger.warning("turn_failed", error=str(exc))
        await broadcast_state("error", "Something went wrong")
        await broadcast_state("idle")
        raise
    finally:
        structlog.contextvars.unbind_contextvars("session_id")


def _missing_credential() -> str | None:
    """The API key the selected provider needs, if it isn't configured.

    Checked before building the client because the provider SDKs raise on
    construction with no key - which, in a packaged app, is a backend that
    exits before it can tell anyone why.
    """
    provider = (settings.llm_provider or "").lower()
    if provider == "claude":
        return None if settings.anthropic_api_key else "ANTHROPIC_API_KEY"
    return None if settings.gemini_api_key else "GEMINI_API_KEY"


async def _await_credentials() -> None:
    """Hold at needs_setup until a key appears, re-reading .env as we go.

    Lets the setup screen write a key and have the backend carry on, instead
    of the user having to quit and relaunch.
    """
    missing = _missing_credential()
    if not missing:
        return

    logger.warning("startup_needs_setup", missing=missing)
    await hud_server.set_startup_status("needs_setup", detail=missing)
    while _missing_credential():
        await asyncio.sleep(2)
        reload_settings()
    logger.info("startup_credentials_found")


async def main() -> None:
    configure_logging()

    # The HUD server comes up first so the console has something to talk to
    # while the models load. It used to start after them, which on a first run
    # meant a dead window through a ~460MB speech-model download.
    hud_task = None
    if settings.hud_server_enabled:
        hud_task = asyncio.create_task(
            run_hud_server(settings.hud_server_host, settings.hud_server_port)
        )
        logger.info(
            "hud_server_started",
            host=settings.hud_server_host,
            port=settings.hud_server_port,
        )

    await _await_credentials()

    llm = create_llm_client(settings)

    # Everything is fetched before anything loads: onnxruntime fails on a
    # missing Kokoro file with an opaque protobuf error, and the Whisper model
    # is 464MB that faster-whisper would otherwise download with no progress.
    async def _download_progress(label: str, pct: int | None) -> None:
        await hud_server.set_startup_status("downloading", detail=label, progress=pct)

    try:
        await models.ensure_models(_download_progress)
    except models.DownloadFailed as exc:
        logger.error("model_download_failed", error=str(exc))
        await hud_server.set_startup_status("error", detail=str(exc))
        raise

    await hud_server.set_startup_status("loading", detail="speech recognition")
    # Off the event loop, so the console's socket keeps being served while
    # CTranslate2 loads the model.
    transcriber = await asyncio.to_thread(Transcriber, models.whisper_model())

    await hud_server.set_startup_status("loading", detail="voice")
    speaker = Speaker(
        settings.tts_model_path,
        settings.tts_voices_path,
        settings.tts_voice,
        settings.tts_speed,
        settings.tts_volume,
    )

    history: list[Message] = []

    # subtitles: runs on the playback thread, so hop back to the loop
    loop = asyncio.get_running_loop()

    def _on_sentence_played(text: str) -> None:
        async def announce() -> None:
            await broadcast_state("speaking", text)
            await broadcast({"type": "speech", "text": text})

        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(announce()))

    speaker.on_play = _on_sentence_played

    def _terminal_trigger_loop() -> None:
        while True:
            try:
                input()
            except EOFError:
                return
            listen_signal.set()

    if sys.stdin is not None and sys.stdin.isatty():
        threading.Thread(target=_terminal_trigger_loop, daemon=True).start()

    vad = None
    wake_word = None
    if settings.wake_word_enabled:
        await hud_server.set_startup_status("loading", detail="wake word")
        wake_word_dir = models.resolve_wake_word_dir()
        vad = VAD(model_path=str(wake_word_dir / "silero_vad.onnx"))
        wake_word = WakeWordDetector(
            wake_word_dir,
            settings.wake_word_name,
            settings.wake_word_threshold,
        )
        wake_word_stop = threading.Event()
        threading.Thread(
            target=wake_word.run, args=(listen_signal, wake_word_stop), daemon=True
        ).start()
        logger.info("wake_word_enabled", wake_word=settings.wake_word_name)

    await hud_server.set_startup_status("loading", detail="tools")

    try:
        async with MCPManager() as mcp:
            logger.info("mesh_ready", tools=[t["name"] for t in mcp.tool_schemas])
            await hud_server.set_startup_status("ready")
            print("Mesh is ready. Ctrl+C to quit.")
            text_runner = TextTurnRunner(llm, mcp)
            hud_server.text_turn_handler = text_runner.run
            hud_server.review_actions = ReviewActions(mcp, text_runner)
            hud_server.forget_histories = text_runner.forget_all
            hud_server.stop_speaking_handler = stop_speaking
            hud_server.mcp_status_provider = mcp.status_report
            hud_server.cancel_turn_handler = cancel_turn
            hud_server.model_switch = llm
            hud_server.speaker = speaker
            if settings.startup_greeting_enabled:
                try:
                    await _greet_user(llm, speaker, history)
                except Exception as exc:
                    logger.warning("greeting_failed", error=str(exc))
            logger.info("conversation_loop_started")
            asyncio.create_task(_backfill_titles(llm))
            conversation_active = False
            voice_session: dict = {"id": None}
            while True:
                try:
                    conversation_active = await run_one_turn(
                        llm, transcriber, mcp, speaker, history, vad, wake_word,
                        skip_trigger=conversation_active,
                        voice_session=voice_session,
                        text_runner=text_runner,
                    )
                except KeyboardInterrupt:
                    break
    finally:
        hud_server.text_turn_handler = None
        hud_server.review_actions = None
        hud_server.forget_histories = None
        hud_server.stop_speaking_handler = None
        hud_server.cancel_turn_handler = None
        hud_server.mcp_status_provider = None
        hud_server.model_switch = None
        hud_server.speaker = None
        if hud_task is not None:
            hud_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
