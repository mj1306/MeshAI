from typing import AsyncIterator

from google import genai
from google.genai import types

from mesh.logging import get_logger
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

logger = get_logger(__name__)


def _usage_from(usage_metadata) -> Usage | None:
    if usage_metadata is None:
        return None
    return Usage(
        input_tokens=usage_metadata.prompt_token_count or 0,
        output_tokens=usage_metadata.candidates_token_count or 0,
        cache_read_input_tokens=getattr(usage_metadata, "cached_content_token_count", 0) or 0,
    )


class GeminiClient(LLMClient):
    def __init__(self, api_key: str, model: str, web_search_enabled: bool = True) -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._web_search_enabled = web_search_enabled

    def _gemini_tools(self, tools: list[dict]) -> list[types.Tool]:
        result: list[types.Tool] = []
        if self._web_search_enabled:
            result.append(types.Tool(google_search=types.GoogleSearch()))
        if tools:
            result.append(
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=tool["name"],
                            description=tool["description"],
                            parameters_json_schema=tool["input_schema"],
                        )
                        for tool in tools
                    ]
                )
            )
        return result

    def _config(self, system: str, tools: list[dict], dynamic_context: str) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=self._system_instruction(system, dynamic_context),
            tools=self._gemini_tools(tools),
            tool_config=types.ToolConfig(include_server_side_tool_invocations=True)
            if self._web_search_enabled
            else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    @staticmethod
    def _log_searches(candidate) -> None:
        gm = getattr(candidate, "grounding_metadata", None)
        if gm is not None and gm.web_search_queries:
            logger.info("gemini_web_search", queries=list(gm.web_search_queries))

    @staticmethod
    def _system_instruction(system: str, dynamic_context: str) -> str:
        # date/time last so the static prefix stays cacheable
        return f"{system}\n\n{dynamic_context}" if dynamic_context else system

    async def generate(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> LLMResponse:
        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=self._wire_history(history),
            config=self._config(system, tools, dynamic_context),
        )
        parts = []
        if response.candidates:
            self._log_searches(response.candidates[0])
            if response.candidates[0].content:
                parts = response.candidates[0].content.parts or []
        text = "".join(p.text for p in parts if p.text and not p.thought)
        tool_calls = [
            # Gemini has no independent call id, only a function name - it
            # correlates results by name/position, not id, so the name
            # doubles as the id for our neutral representation.
            ToolCall(id=call.name, name=call.name, input=dict(call.args or {}))
            for call in (response.function_calls or [])
        ]
        # response.function_calls is a simplified view that drops
        # thought_signature - newer models attach one to each function-call
        # part and reject the next request if it's missing on replay, so the
        # raw candidate content (which still carries it) has to round-trip
        # verbatim instead of being rebuilt from our simplified ToolCall.
        provider_raw = response.candidates[0].content if response.candidates else None
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            provider_raw=provider_raw,
            usage=_usage_from(response.usage_metadata),
            model=self._model,
        )

    async def generate_stream(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> AsyncIterator[StreamEvent]:
        stream = await self._client.aio.models.generate_content_stream(
            model=self._model,
            contents=self._wire_history(history),
            config=self._config(system, tools, dynamic_context),
        )

        raw_parts: list[types.Part] = []
        text_buffer: list[str] = []
        function_call_parts: list[types.Part] = []
        usage_metadata = None
        last_candidate = None

        def flush_text() -> None:
            if text_buffer:
                raw_parts.append(types.Part.from_text(text="".join(text_buffer)))
                text_buffer.clear()

        async for chunk in stream:
            if chunk.candidates and chunk.candidates[0].content:
                last_candidate = chunk.candidates[0]
                for part in chunk.candidates[0].content.parts or []:
                    if part.text and not part.thought:
                        text_buffer.append(part.text)
                        yield TextDelta(part.text)
                        continue
                    flush_text()
                    raw_parts.append(part)
                    if part.function_call is not None:
                        function_call_parts.append(part)
            # usage is cumulative per chunk, last one wins
            if chunk.usage_metadata is not None:
                usage_metadata = chunk.usage_metadata
        flush_text()
        if last_candidate is not None:
            self._log_searches(last_candidate)

        text = "".join(p.text for p in raw_parts if p.text and not p.thought)
        tool_calls = [
            ToolCall(
                id=part.function_call.name,
                name=part.function_call.name,
                input=dict(part.function_call.args or {}),
            )
            for part in function_call_parts
        ]
        provider_raw = types.Content(role="model", parts=raw_parts) if raw_parts else None

        yield StreamComplete(
            LLMResponse(
                text=text,
                tool_calls=tool_calls,
                provider_raw=provider_raw,
                usage=_usage_from(usage_metadata),
                model=self._model,
            )
        )

    @classmethod
    def _wire_history(cls, history: list[Message]) -> list[types.Content]:
        # gemini matches results to calls by function name. our ids are the
        # names already, unless the turn came from claude before a switch
        names = {call.id: call.name for m in history for call in m.tool_calls}
        return [cls._to_wire(message, names) for message in history]

    @staticmethod
    def _to_wire(message: Message, names: dict[str, str] | None = None) -> types.Content:
        # only our own Content; claude blocks from before a model switch are rebuilt below
        if isinstance(message.provider_raw, types.Content):
            return message.provider_raw
        if message.tool_results:
            return types.Content(
                # The SDK's own README shows role="tool" here, but the live
                # API rejects that with a 400 (INVALID_ARGUMENT) and lists
                # USER/MODEL/etc as the only valid roles - verified against
                # a real request, not just re-trusting docs a second time.
                role="user",
                parts=[
                    types.Part.from_function_response(
                        name=(names or {}).get(result.tool_call_id, result.tool_call_id),
                        response={"result": result.content},
                    )
                    for result in message.tool_results
                ],
            )
        if message.tool_calls:
            parts = []
            if message.text:
                parts.append(types.Part.from_text(text=message.text))
            parts.extend(
                types.Part.from_function_call(name=call.name, args=call.input)
                for call in message.tool_calls
            )
            return types.Content(role="model", parts=parts)
        if message.attachments:
            parts = []
            for att in message.attachments:
                if att.kind == "text":
                    parts.append(types.Part.from_text(text=att.as_text_block()))
                else:
                    parts.append(types.Part.from_bytes(data=att.read_bytes(), mime_type=att.mime))
            parts.append(types.Part.from_text(text=message.text or "See the attached files."))
            return types.Content(role="user", parts=parts)
        return types.Content(
            role="user" if message.role == "user" else "model",
            parts=[types.Part.from_text(text=message.text or "")],
        )
