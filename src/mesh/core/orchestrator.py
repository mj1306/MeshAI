import asyncio
import time
import uuid

import anthropic
import structlog

from mesh.audio.recorder import record_until_enter
from mesh.config import settings
from mesh.logging import configure_logging, get_logger
from mesh.mcp_manager.client import MCPManager
from mesh.stt.transcribe import Transcriber
from mesh.tts.speak import Speaker

logger = get_logger(__name__)

SYSTEM_PROMPT = (
    "You are Mesh, a voice-activated automation assistant running on the "
    "user's own machine. Address the user as \"sir\" in your replies. Keep "
    "replies to a sentence or two, suitable for a spoken response. Use the "
    "available tools to actually perform actions the user asks for rather "
    "than just describing how to do them. If a request is missing a "
    "detail you can't reasonably guess (e.g. whether a new playlist "
    "should be public or private), ask the user instead of assuming. "
    "They'll answer on their next turn and you'll still have this "
    "conversation's context. Some tools create or modify persistent state "
    "(their descriptions say so explicitly). For those, describe what "
    "you're about to do and get an explicit yes from the user before "
    "calling the tool, rather than acting immediately."
)


async def run_one_turn(
    client: anthropic.AsyncAnthropic,
    transcriber: Transcriber,
    mcp: MCPManager,
    speaker: Speaker,
    messages: list[dict],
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

        messages.append({"role": "user", "content": transcript})

        while True:
            claude_start = time.perf_counter()
            response = await client.messages.create(
                model=settings.claude_model,
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                tools=mcp.tool_schemas,
                messages=messages,
            )
            logger.info(
                "claude_call_complete",
                duration_ms=round((time.perf_counter() - claude_start) * 1000),
            )
            messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                final_text = "".join(
                    b.text for b in response.content if b.type == "text"
                )
                print(f"Mesh: {final_text}")
                logger.info("response_complete", response=final_text)
                if final_text:
                    tts_start = time.perf_counter()
                    await asyncio.to_thread(speaker.speak, final_text)
                    logger.info(
                        "tts_complete",
                        duration_ms=round((time.perf_counter() - tts_start) * 1000),
                    )
                break

            tool_results = []
            for tool_use in tool_uses:
                logger.info(
                    "tool_dispatched", tool=tool_use.name, arguments=tool_use.input
                )
                result_text = await mcp.call_tool(tool_use.name, tool_use.input)
                logger.info("tool_result", tool=tool_use.name, result=result_text)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use.id,
                        "content": result_text,
                    }
                )
            messages.append({"role": "user", "content": tool_results})
    finally:
        structlog.contextvars.unbind_contextvars("session_id")


async def main() -> None:
    configure_logging()
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    transcriber = Transcriber(model_size=settings.whisper_model_size)
    speaker = Speaker(
        settings.tts_model_path,
        settings.tts_voices_path,
        settings.tts_voice,
        settings.tts_speed,
    )

    messages: list[dict] = []

    async with MCPManager() as mcp:
        logger.info("mesh_ready", tools=[t["name"] for t in mcp.tool_schemas])
        print("Mesh is ready. Ctrl+C to quit.")
        while True:
            try:
                await run_one_turn(client, transcriber, mcp, speaker, messages)
            except KeyboardInterrupt:
                break


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
