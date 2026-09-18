"""
Models the console can pick from: each provider's API, cached, with a
short built-in list as fallback.
"""

import asyncio
import time

import anthropic
from google import genai

from mesh.config import settings
from mesh.llm.switch import PROVIDERS, configured, default_model
from mesh.logging import get_logger

logger = get_logger(__name__)

CACHE_SECONDS = 600

FALLBACK = {
    "claude": [
        ("claude-opus-5", "Claude Opus 5"),
        ("claude-sonnet-5", "Claude Sonnet 5"),
        ("claude-haiku-4-5-20251001", "Claude Haiku 4.5"),
    ],
    "gemini": [
        ("gemini-pro-latest", "Gemini Pro Latest"),
        ("gemini-flash-latest", "Gemini Flash Latest"),
        ("gemini-flash-lite-latest", "Gemini Flash-Lite Latest"),
    ],
}

# gemini lists everything under one roof; these aren't chat models
_GEMINI_SKIP = ("tts", "image", "transcribe", "robotics", "computer-use", "omni", "customtools", "embedding")

_cache: dict[str, tuple[float, list[dict]]] = {}


async def _claude_models() -> list[dict]:
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    page = await client.models.list(limit=100)
    return [{"id": m.id, "label": m.display_name} for m in page.data]


def _gemini_models_sync() -> list[dict]:
    client = genai.Client(api_key=settings.gemini_api_key)
    out = []
    for m in client.models.list():
        name = (m.name or "").removeprefix("models/")
        if "gemini" not in name or any(s in name for s in _GEMINI_SKIP):
            continue
        if not m.supported_actions or "generateContent" not in m.supported_actions:
            continue
        out.append({"id": name, "label": m.display_name or name})
    return out


async def models_for(provider: str) -> list[dict]:
    cached = _cache.get(provider)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        if provider == "claude":
            models = await _claude_models()
        else:
            models = await asyncio.to_thread(_gemini_models_sync)
    except Exception as exc:  # noqa: BLE001 - any SDK/network failure means "use the fallback"
        logger.warning("model_list_failed", provider=provider, error=str(exc))
        models = [{"id": i, "label": l} for i, l in FALLBACK[provider]]
    # whatever .env names should always be pickable, even if the API doesn't list it
    default = default_model(provider)
    if all(m["id"] != default for m in models):
        models.insert(0, {"id": default, "label": default})
    _cache[provider] = (time.time(), models)
    return models


async def listing() -> list[dict]:
    result = []
    for provider in PROVIDERS:
        ok = configured(provider)
        result.append(
            {
                "name": provider,
                "label": "Claude" if provider == "claude" else "Gemini",
                "configured": ok,
                "models": await models_for(provider) if ok else [],
            }
        )
    return result
