from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Literal


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    tool_call_id: str
    content: str


@dataclass
class Attachment:
    name: str
    mime: str
    path: str
    kind: Literal["image", "pdf", "text"]

    def read_bytes(self) -> bytes:
        with open(self.path, "rb") as f:
            return f.read()

    def as_text_block(self) -> str:
        try:
            body = Path(self.path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            body = "(file is no longer available)"
        return f'<file name="{self.name}">\n{body}\n</file>'


@dataclass
class Message:
    """
    Provider-neutral conversation turn. Exactly one of text / tool_calls /
    tool_results is meaningfully populated per message - each LLMClient
    translates this into its own wire format on every call.

    provider_raw is an escape hatch: opaque, provider-specific content that
    must round-trip back to that same provider byte-for-byte (e.g. Claude's
    native web search results carry encrypted_content that the API rejects
    with a 400 if it's missing or reconstructed instead of passed through
    verbatim). When set, the owning LLMClient uses it as-is instead of
    rebuilding wire content from text/tool_calls; other providers ignore it.
    """

    role: Literal["user", "assistant"]
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    provider_raw: object | None = None
    attachments: list[Attachment] = field(default_factory=list)


@dataclass
class Usage:
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    provider_raw: object | None = None
    usage: Usage | None = None
    model: str | None = None


@dataclass
class TextDelta:
    text: str


@dataclass
class StreamComplete:
    response: LLMResponse


StreamEvent = TextDelta | StreamComplete


class LLMClient(ABC):
    @abstractmethod
    async def generate(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> LLMResponse: ...

    @abstractmethod
    def generate_stream(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> AsyncIterator[StreamEvent]: ...
