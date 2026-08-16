import asyncio
import time
import uuid

import structlog

from mesh.audio.recorder import record_until_enter
from mesh.config import settings
from mesh.llm import create_llm_client
from mesh.llm.base import LLMClient, Message, ToolResult
from mesh.logging import configure_logging, get_logger
from mesh.mcp_manager.client import MCPManager
from mesh.stt.transcribe import Transcriber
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


async def run_one_turn(
    llm: LLMClient,
    transcriber: Transcriber,
    mcp: MCPManager,
    speaker: Speaker,
    history: list[Message],
) -> None:

    session_id = str(uuid.uuid4())
    structlog.contextvars.bind_contextvars(session_id=session_id)
    try:
        audio_path = await asyncio.to_thread(record_until_enter)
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
            return
        print(f"You said: {transcript}")

        history.append(Message(role="user", text=transcript))

        while True:
            llm_start = time.perf_counter()
            response = await llm.generate(SYSTEM_PROMPT, mcp.tool_schemas, history)
            logger.info(
                "llm_call_complete",
                duration_ms=round((time.perf_counter() - llm_start) * 1000),
            )
            history.append(
                Message(
                    role="assistant",
                    text=response.text,
                    tool_calls=response.tool_calls,
                    provider_raw=response.provider_raw,
                )
            )

            if not response.tool_calls:
                print(f"Mesh: {response.text}")
                logger.info("response_complete", response=response.text)
                if response.text:
                    tts_start = time.perf_counter()
                    await asyncio.to_thread(speaker.speak, response.text)
                    logger.info(
                        "tts_complete",
                        duration_ms=round((time.perf_counter() - tts_start) * 1000),
                    )
                break

            tool_results = []
            for tool_call in response.tool_calls:
                logger.info(
                    "tool_dispatched", tool=tool_call.name, arguments=tool_call.input
                )
                result_text = await mcp.call_tool(tool_call.name, tool_call.input)
                logger.info("tool_result", tool=tool_call.name, result=result_text)
                tool_results.append(
                    ToolResult(tool_call_id=tool_call.id, content=result_text)
                )
            history.append(Message(role="user", tool_results=tool_results))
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

    async with MCPManager() as mcp:
        logger.info("mesh_ready", tools=[t["name"] for t in mcp.tool_schemas])
        print("Mesh is ready. Ctrl+C to quit.")
        while True:
            try:
                await run_one_turn(llm, transcriber, mcp, speaker, history)
            except KeyboardInterrupt:
                break


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
