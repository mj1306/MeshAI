import base64
from typing import AsyncIterator

import anthropic
import httpx

from mesh.llm.base import (
    LLMClient,
    LLMResponse,
    Message,
    StreamComplete,
    StreamEvent,
    TextDelta,
    ToolCall,
    Usage,
)
from mesh.logging import get_logger

logger = get_logger(__name__)

_WEB_SEARCH_TOOL_TYPE = "web_search_20250305"


async def _log_request(request: httpx.Request) -> None:
    logger.info(
        "anthropic_http_request",
        method=request.method,
        retry_count=int(request.headers.get("x-stainless-retry-count", "0")),
    )


async def _log_response(response: httpx.Response) -> None:
    logger.info(
        "anthropic_http_response",
        status_code=response.status_code,
        retry_count=int(response.request.headers.get("x-stainless-retry-count", "0")),
    )


class ClaudeClient(LLMClient):
    def __init__(
        self,
        api_key: str,
        model: str,
        max_tokens: int = 2048,
        web_search_enabled: bool = True,
        web_search_max_uses: int = 5,
    ) -> None:
        http_client = httpx.AsyncClient(
            event_hooks={"request": [_log_request], "response": [_log_response]}
        )
        self._client = anthropic.AsyncAnthropic(api_key=api_key, http_client=http_client)
        self._model = model
        self._max_tokens = max_tokens
        self._web_search_enabled = web_search_enabled
        self._web_search_max_uses = web_search_max_uses

    def _all_tools(self, tools: list[dict]) -> list[dict]:
        all_tools = list(tools)
        if self._web_search_enabled:
            # Anthropic-executed server tool, not one of our own MCP tools -
            # Claude calls it and gets results back entirely on Anthropic's
            # side; we never see a tool_use for it to dispatch ourselves.
            all_tools.append(
                {
                    "type": _WEB_SEARCH_TOOL_TYPE,
                    "name": "web_search",
                    "max_uses": self._web_search_max_uses,
                }
            )
        return all_tools

    def _cacheable_tools(self, tools: list[dict]) -> list[dict]:
        # cache breakpoint on the last tool caches the whole tools block
        all_tools = self._all_tools(tools)
        if not all_tools:
            return all_tools
        return [*all_tools[:-1], {**all_tools[-1], "cache_control": {"type": "ephemeral"}}]

    @staticmethod
    def _system_blocks(system: str, dynamic_context: str) -> list[dict]:
        # date/time goes in its own uncached block so it doesn't bust the cache
        blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        if dynamic_context:
            blocks.append({"type": "text", "text": dynamic_context})
        return blocks

    def _to_response(self, content: list, usage=None) -> LLMResponse:
        text = "".join(block.text for block in content if block.type == "text")
        tool_calls = [
            ToolCall(id=block.id, name=block.name, input=block.input)
            for block in content
            if block.type == "tool_use"
        ]
        # Always carried through, not just when a search happened: any
        # assistant turn can contain server_tool_use/web_search_tool_result
        # blocks once the web search tool is offered, and those must be
        # replayed verbatim (encrypted_content and all) on the next turn.
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            provider_raw=content,
            usage=self._usage_from(usage) if usage is not None else None,
            model=self._model,
        )

    @staticmethod
    def _usage_from(usage) -> Usage:
        return Usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        )

    async def generate(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> LLMResponse:
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            system=self._system_blocks(system, dynamic_context),
            tools=self._cacheable_tools(tools),
            messages=[self._to_wire(message) for message in history],
        )
        return self._to_response(response.content, response.usage)

    async def generate_stream(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> AsyncIterator[StreamEvent]:
        async with self._client.messages.stream(
            model=self._model,
            max_tokens=self._max_tokens,
            system=self._system_blocks(system, dynamic_context),
            tools=self._cacheable_tools(tools),
            messages=[self._to_wire(message) for message in history],
        ) as stream:
            async for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    yield TextDelta(event.delta.text)
            message = await stream.get_final_message()

        yield StreamComplete(self._to_response(message.content, message.usage))

    @staticmethod
    def _to_wire(message: Message) -> dict:
        # only our own raw blocks; a gemini Content from before a model switch is rebuilt below
        if isinstance(message.provider_raw, list):
            return {"role": "assistant", "content": message.provider_raw}
        if message.tool_results:
            return {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": result.tool_call_id,
                        "content": result.content,
                    }
                    for result in message.tool_results
                ],
            }
        if message.tool_calls:
            content = []
            if message.text:
                content.append({"type": "text", "text": message.text})
            content.extend(
                {"type": "tool_use", "id": call.id, "name": call.name, "input": call.input}
                for call in message.tool_calls
            )
            return {"role": "assistant", "content": content}
        if message.attachments:
            content = []
            for att in message.attachments:
                if att.kind == "text":
                    content.append({"type": "text", "text": att.as_text_block()})
                    continue
                source = {
                    "type": "base64",
                    "media_type": att.mime,
                    "data": base64.b64encode(att.read_bytes()).decode("ascii"),
                }
                content.append({"type": "image" if att.kind == "image" else "document", "source": source})
            content.append({"type": "text", "text": message.text or "See the attached files."})
            return {"role": "user", "content": content}
        return {"role": message.role, "content": message.text or ""}
