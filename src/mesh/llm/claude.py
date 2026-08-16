import anthropic

from mesh.llm.base import LLMClient, LLMResponse, Message, ToolCall

_WEB_SEARCH_TOOL_TYPE = "web_search_20250305"


class ClaudeClient(LLMClient):
    def __init__(
        self,
        api_key: str,
        model: str,
        max_tokens: int = 2048,
        web_search_enabled: bool = True,
        web_search_max_uses: int = 5,
    ) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model
        self._max_tokens = max_tokens
        self._web_search_enabled = web_search_enabled
        self._web_search_max_uses = web_search_max_uses

    async def generate(
        self, system: str, tools: list[dict], history: list[Message]
    ) -> LLMResponse:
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

        response = await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            system=system,
            tools=all_tools,
            messages=[self._to_wire(message) for message in history],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        tool_calls = [
            ToolCall(id=block.id, name=block.name, input=block.input)
            for block in response.content
            if block.type == "tool_use"
        ]
        # Always carried through, not just when a search happened: any
        # assistant turn can contain server_tool_use/web_search_tool_result
        # blocks once the web search tool is offered, and those must be
        # replayed verbatim (encrypted_content and all) on the next turn.
        return LLMResponse(text=text, tool_calls=tool_calls, provider_raw=response.content)

    @staticmethod
    def _to_wire(message: Message) -> dict:
        if message.provider_raw is not None:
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
        return {"role": message.role, "content": message.text or ""}
