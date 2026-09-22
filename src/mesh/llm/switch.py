"""
The model the console picked, swappable while Mesh runs. The orchestrator
holds this one object for the whole session; the choice is saved to disk.
"""

import json
from typing import AsyncIterator

from mesh.config import Settings, settings
from mesh.llm.base import LLMClient, LLMResponse, Message, StreamEvent
from mesh.llm.claude import ClaudeClient
from mesh.llm.gemini import GeminiClient
from mesh.logging import get_logger
from mesh.paths import ensure_dir

logger = get_logger(__name__)

PROVIDERS = ("claude", "gemini")


def configured(provider: str, cfg: Settings = settings) -> bool:
    if provider == "claude":
        return bool(cfg.anthropic_api_key)
    if provider == "gemini":
        return bool(cfg.gemini_api_key)
    return False


def default_model(provider: str, cfg: Settings = settings) -> str:
    return cfg.claude_model if provider == "claude" else cfg.gemini_model


def build(provider: str, model: str, cfg: Settings = settings) -> LLMClient:
    if provider == "gemini":
        return GeminiClient(
            api_key=cfg.gemini_api_key,
            model=model,
            web_search_enabled=cfg.gemini_web_search_enabled,
        )
    if provider == "claude":
        return ClaudeClient(
            api_key=cfg.anthropic_api_key,
            model=model,
            max_tokens=cfg.claude_max_tokens,
            web_search_enabled=cfg.claude_web_search_enabled,
            web_search_max_uses=cfg.claude_web_search_max_uses,
        )
    raise ValueError(f"Unknown provider '{provider}'")


def _load_choice() -> tuple[str, str] | None:
    try:
        data = json.loads(settings.model_prefs_path.read_text(encoding="utf-8"))
        provider, model = data["provider"], data["model"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if provider not in PROVIDERS or not isinstance(model, str) or not model:
        return None
    return provider, model


def _save_choice(provider: str, model: str) -> None:
    ensure_dir(settings.model_prefs_path.parent)
    settings.model_prefs_path.write_text(
        json.dumps({"provider": provider, "model": model}, indent=2), encoding="utf-8"
    )


class LLMSwitch(LLMClient):
    def __init__(self, cfg: Settings = settings) -> None:
        provider, model = cfg.llm_provider, default_model(cfg.llm_provider, cfg)
        saved = _load_choice()
        # the saved pick wins if its key is still there, else .env decides
        if saved and configured(saved[0], cfg):
            provider, model = saved
        self.provider = provider
        self.model = model
        self._client = build(provider, model, cfg)
        logger.info("llm_selected", provider=provider, model=model)

    def select(self, provider: str, model: str) -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"Unknown provider '{provider}'")
        if not configured(provider):
            raise ValueError(f"{provider} has no API key in .env")
        if not model.strip():
            raise ValueError("Pick a model")
        self._client = build(provider, model)
        self.provider, self.model = provider, model
        _save_choice(provider, model)
        logger.info("llm_selected", provider=provider, model=model)

    async def generate(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> LLMResponse:
        return await self._client.generate(system, tools, history, dynamic_context)

    def generate_stream(
        self, system: str, tools: list[dict], history: list[Message], dynamic_context: str = ""
    ) -> AsyncIterator[StreamEvent]:
        return self._client.generate_stream(system, tools, history, dynamic_context)
