"""Fetch the model files Mesh needs at runtime.

A checkout gets these from setup.sh. A packaged install has no setup step, so
the app downloads them on first run into the per-user data dir - roughly
350MB, which is exactly why they aren't in the installer.

Downloads resume: a dropped connection partway through a 325MB file should
not start again from zero. Each file lands at `<name>.part` and is renamed
only once it is complete, so an interrupted run can never leave a truncated
file that looks valid to onnxruntime.

The wake-word models are not downloaded at all - openwakeword ships every
ONNX file it needs inside its own wheel (see resolve_wake_word_dir).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from mesh.config import settings
from mesh.logging import get_logger
from mesh.paths import ensure_dir

logger = get_logger(__name__)

_KOKORO_RELEASE = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
)

# Reported by the server; used only to sanity-check a file already on disk, so
# a truncated or half-written one is re-fetched instead of handed to
# onnxruntime, which fails with an unhelpful protobuf parse error.
_EXPECTED_SIZES = {
    "kokoro-v1.0.onnx": 325_532_387,
    "voices-v1.0.bin": 28_214_398,
}

# (label, url, destination) - label is what the UI shows.
ProgressFn = Callable[[str, int | None], Awaitable[None]]


@dataclass(frozen=True)
class ModelFile:
    label: str
    url: str
    path: Path

    @property
    def expected_size(self) -> int | None:
        return _EXPECTED_SIZES.get(self.path.name)


def required_models() -> list[ModelFile]:
    kokoro = settings.tts_model_path
    voices = settings.tts_voices_path
    return [
        ModelFile("voice model", f"{_KOKORO_RELEASE}/{kokoro.name}", kokoro),
        ModelFile("voice pack", f"{_KOKORO_RELEASE}/{voices.name}", voices),
    ]


def _is_complete(model: ModelFile) -> bool:
    if not model.path.is_file():
        return False
    if model.expected_size is None:
        return True
    return model.path.stat().st_size == model.expected_size


def missing_models() -> list[ModelFile]:
    return [m for m in required_models() if not _is_complete(m)]


async def _download(model: ModelFile, on_progress: ProgressFn | None) -> None:
    ensure_dir(model.path.parent)
    partial = model.path.with_suffix(model.path.suffix + ".part")
    done = partial.stat().st_size if partial.is_file() else 0

    headers = {"Range": f"bytes={done}-"} if done else {}
    timeout = httpx.Timeout(30.0, read=60.0)

    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        async with client.stream("GET", model.url, headers=headers) as response:
            if done and response.status_code == 200:
                # Server ignored the range; start over rather than append.
                done = 0
                partial.unlink(missing_ok=True)
            elif response.status_code not in (200, 206):
                response.raise_for_status()

            remaining = int(response.headers.get("content-length") or 0)
            total = done + remaining
            last_pct = -1

            with partial.open("ab" if done else "wb") as fh:
                async for chunk in response.aiter_bytes(1024 * 256):
                    fh.write(chunk)
                    done += len(chunk)
                    if on_progress and total:
                        pct = int(done * 100 / total)
                        # Only on change: this fires every 256KB otherwise.
                        if pct != last_pct:
                            last_pct = pct
                            await on_progress(model.label, pct)

    if model.expected_size is not None and partial.stat().st_size != model.expected_size:
        partial.unlink(missing_ok=True)
        raise OSError(
            f"{model.path.name} downloaded incomplete "
            f"({partial.stat().st_size if partial.exists() else 0} of {model.expected_size} bytes)"
        )

    partial.replace(model.path)
    logger.info("model_downloaded", model=model.path.name, bytes=model.path.stat().st_size)


async def ensure_models(on_progress: ProgressFn | None = None) -> None:
    """Download whatever is missing. A no-op once everything is present."""
    missing = missing_models()
    if not missing:
        return

    logger.info("models_missing", models=[m.path.name for m in missing])
    for model in missing:
        if on_progress:
            await on_progress(model.label, 0)
        await _download(model, on_progress)


def resolve_wake_word_dir() -> Path:
    """Where the wake-word and VAD ONNX files actually are.

    Prefer the configured directory (a checkout populated by setup.sh), and
    otherwise fall back to the copies inside the openwakeword wheel - which
    are the same files, and are already collected into the frozen bundle. That
    is why a packaged first run downloads no wake-word models at all.
    """
    configured = settings.wake_word_model_dir
    if (configured / "silero_vad.onnx").is_file():
        return configured

    import openwakeword

    bundled = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
    if (bundled / "silero_vad.onnx").is_file():
        logger.info("wake_word_models_from_package", path=str(bundled))
        return bundled
    return configured
