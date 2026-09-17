from mesh.config import Settings
from mesh.llm.base import LLMClient
from mesh.llm.claude import ClaudeClient
from mesh.llm.gemini import GeminiClient


def create_llm_client(settings: Settings) -> LLMClient:
    if settings.llm_provider == "gemini":
        return GeminiClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            web_search_enabled=settings.gemini_web_search_enabled,
        )
    return ClaudeClient(
        api_key=settings.anthropic_api_key,
        model=settings.claude_model,
        max_tokens=settings.claude_max_tokens,
        web_search_enabled=settings.claude_web_search_enabled,
        web_search_max_uses=settings.claude_web_search_max_uses,
    )
