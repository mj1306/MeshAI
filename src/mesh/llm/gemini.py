from google import genai
from google.genai import types

from mesh.llm.base import LLMClient, LLMResponse, Message, ToolCall


class GeminiClient(LLMClient):
    def __init__(self, api_key: str, model: str) -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def generate(
        self, system: str, tools: list[dict], history: list[Message]
    ) -> LLMResponse:
        gemini_tools = [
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
        ]

        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=[self._to_wire(message) for message in history],
            config=types.GenerateContentConfig(
                system_instruction=system, tools=gemini_tools
            ),
        )

        text = response.text or ""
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
        return LLMResponse(text=text, tool_calls=tool_calls, provider_raw=provider_raw)

    @staticmethod
    def _to_wire(message: Message) -> types.Content:
        if message.provider_raw is not None:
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
                        name=result.tool_call_id,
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
        return types.Content(
            role="user" if message.role == "user" else "model",
            parts=[types.Part.from_text(text=message.text or "")],
        )
