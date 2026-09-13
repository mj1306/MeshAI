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
from mesh.config import settings
from mesh.hud_server import broadcast_state, listen_signal, run_hud_server
from mesh.llm import create_llm_client
from mesh.llm.base import LLMClient, Message, StreamComplete, TextDelta, ToolResult
from mesh.logging import configure_logging, get_logger
from mesh.mcp_manager.client import MCPManager
from mesh.stt.transcribe import Transcriber
from mesh.tts.sentence_chunker import SentenceChunker
from mesh.tts.speak import Speaker

logger = get_logger(__name__)

SYSTEM_PROMPT = (
    "You are Mesh, a voice-activated automation assistant running on the "
    "user's own machine. Address the user as \"sir\" in your replies. "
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
    "calling the tool, rather than acting immediately. Your reply is read "
    "aloud by a text-to-speech engine, never shown as text - write plain "
    "spoken language only, with no markdown (no asterisks, bullet points, "
    "headers, or links). When you have multiple things to convey, weave "
    "them into natural spoken sentences instead of a list."
)


def _system_prompt_with_date() -> str:
    now = datetime.now().astimezone()
    return SYSTEM_PROMPT + f"\n\nCurrent date and time: {now.strftime('%A, %B %d, %Y, %I:%M %p (UTC%z)')}"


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
    system_prompt = _system_prompt_with_date()

    chunker = SentenceChunker()
    final_response = None
    speech_queue: "asyncio.Queue[str | object]" = asyncio.Queue()
    speaker_task = asyncio.create_task(_drain_speech_queue(speaker, speech_queue))
    try:
        async for event in llm.generate_stream(system_prompt, [], [kickoff]):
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


async def run_one_turn(
    llm: LLMClient,
    transcriber: Transcriber,
    mcp: MCPManager,
    speaker: Speaker,
    history: list[Message],
    vad: VAD | None = None,
    wake_word: WakeWordDetector | None = None,
    skip_trigger: bool = False,
) -> bool:
    session_id = str(uuid.uuid4())
    structlog.contextvars.bind_contextvars(session_id=session_id)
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

        history.append(Message(role="user", text=transcript))

        tool_schemas = mcp.tool_schemas
        if vad is not None:
            tool_schemas = tool_schemas + [_END_CONVERSATION_TOOL]
        end_conversation = vad is not None and _looks_like_farewell(transcript)

        speech_queue: "asyncio.Queue[str | object]" = asyncio.Queue()
        speaker_task = asyncio.create_task(_drain_speech_queue(speaker, speech_queue))
        tts_start = time.perf_counter()
        system_prompt = _system_prompt_with_date()

        try:
            while True:
                llm_start = time.perf_counter()
                chunker = SentenceChunker()
                final_response = None

                async for event in llm.generate_stream(
                    system_prompt, tool_schemas, history
                ):
                    if isinstance(event, TextDelta):
                        for sentence in chunker.feed(event.text):
                            speech_queue.put_nowait(sentence)
                    elif isinstance(event, StreamComplete):
                        final_response = event.response

                tail = chunker.flush()
                if tail:
                    speech_queue.put_nowait(tail)

                logger.info(
                    "llm_call_complete",
                    duration_ms=round((time.perf_counter() - llm_start) * 1000),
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
                    await broadcast_state("speaking", final_response.text)

                if not final_response.tool_calls:
                    print(f"Mesh: {final_response.text}")
                    logger.info("response_complete", response=final_response.text)
                    break

                tool_results = []
                for tool_call in final_response.tool_calls:
                    logger.info(
                        "tool_dispatched", tool=tool_call.name, arguments=tool_call.input
                    )
                    await broadcast_state("thinking", f"Using {tool_call.name}…")
                    if tool_call.name == "end_conversation":
                        end_conversation = True
                        result_text = "Ending the conversation."
                    else:
                        result_text = await mcp.call_tool(tool_call.name, tool_call.input)
                    logger.info("tool_result", tool=tool_call.name, result=result_text)
                    tool_results.append(
                        ToolResult(tool_call_id=tool_call.id, content=result_text)
                    )
                history.append(Message(role="user", tool_results=tool_results))
        finally:
            speech_queue.put_nowait(_SPEECH_QUEUE_DONE)
            await speaker_task
            logger.info(
                "tts_complete",
                duration_ms=round((time.perf_counter() - tts_start) * 1000),
            )

        await broadcast_state("idle")
        return vad is not None and not end_conversation
    except Exception as exc:
        logger.warning("turn_failed", error=str(exc))
        await broadcast_state("error", "Something went wrong")
        await broadcast_state("idle")
        raise
    finally:
        structlog.contextvars.unbind_contextvars("session_id")


async def main() -> None:
    configure_logging()
    llm = create_llm_client(settings)
    transcriber = Transcriber(model_size=settings.whisper_model_size)
    speaker = Speaker(
        settings.tts_model_path,
        settings.tts_voices_path,
        settings.tts_voice,
        settings.tts_speed,
        settings.tts_volume,
    )

    history: list[Message] = []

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
        vad = VAD(model_path=str(settings.wake_word_model_dir / "silero_vad.onnx"))
        wake_word = WakeWordDetector(
            settings.wake_word_model_dir,
            settings.wake_word_name,
            settings.wake_word_threshold,
        )
        wake_word_stop = threading.Event()
        threading.Thread(
            target=wake_word.run, args=(listen_signal, wake_word_stop), daemon=True
        ).start()
        logger.info("wake_word_enabled", wake_word=settings.wake_word_name)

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

    try:
        async with MCPManager() as mcp:
            logger.info("mesh_ready", tools=[t["name"] for t in mcp.tool_schemas])
            print("Mesh is ready. Ctrl+C to quit.")
            try:
                await _greet_user(llm, speaker, history)
            except Exception as exc:
                logger.warning("greeting_failed", error=str(exc))
            conversation_active = False
            while True:
                try:
                    conversation_active = await run_one_turn(
                        llm, transcriber, mcp, speaker, history, vad, wake_word,
                        skip_trigger=conversation_active,
                    )
                except KeyboardInterrupt:
                    break
    finally:
        if hud_task is not None:
            hud_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
