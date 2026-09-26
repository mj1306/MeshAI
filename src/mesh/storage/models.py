"""Fetch the model files Mesh needs at runtime.

A checkout gets the voice models from setup.sh. A packaged install has no
setup step, so the app downloads them on first run into the per-user data dir
- about 350MB of voice models plus the Whisper speech model (464MB at the
default "small" size), which is exactly why they aren't in the installer.

Whisper used to be left to faster-whisper, which downloads silently into
~/.cache/huggingface: no progress while a first-time user watched "Loading
speech recognition" for minutes, and nothing an uninstall would clean up. It
now goes through the same downloader into the app's models dir. A copy already
in the Hugging Face cache (any checkout that ran Mesh before this) is reused
rather than fetched again.

Downloads resume: a dropped connection partway through a 325MB file should
not start again from zero. Each file lands at `<name>.part` and is renamed
only once it is complete, so an interrupted run can never leave a truncated
file that looks valid to onnxruntime.

The wake-word models are not downloaded at all - openwakeword ships every
ONNX file it needs inside its own wheel (see resolve_wake_word_dir).
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from mesh.config import settings
from mesh.logging import get_logger
from mesh.paths import ensure_dir, models_dir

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
    # Known up front for Whisper files (the Hub lists them); Kokoro's come
    # from _EXPECTED_SIZES.
    size: int | None = None

    @property
    def expected_size(self) -> int | None:
        return self.size if self.size is not None else _EXPECTED_SIZES.get(self.path.name)


class DownloadFailed(Exception):
    """A model couldn't be fetched. The message names which one, for the
    startup screen."""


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


# faster-whisper's own size -> repo map and file patterns (see
# faster_whisper.utils.download_model), restated so the download goes through
# _download above rather than huggingface_hub's silent one. Only the sizes the
# Settings page offers; any other WHISPER_MODEL_SIZE is left to faster-whisper
# to resolve and download itself, exactly as before.
_WHISPER_REPOS = {
    size: f"Systran/faster-whisper-{size}"
    for size in ("tiny", "base", "small", "medium", "large-v3")
}
_WHISPER_FILES = re.compile(r"(config|preprocessor_config|tokenizer)\.json|model\.bin|vocabulary\.\w+")
# Written once every file is in, so a normal launch never asks the Hub for a
# file list - Mesh has to start offline.
_WHISPER_COMPLETE = ".complete"


def _whisper_dir(size: str) -> Path:
    return models_dir() / "whisper" / size


def _whisper_hf_cache(size: str) -> str | None:
    """The copy faster-whisper downloaded before Mesh managed this, if any."""
    try:
        from faster_whisper.utils import download_model

        return download_model(size, local_files_only=True)
    except Exception:  # noqa: BLE001 - "not cached" surfaces as a range of errors
        return None


def whisper_model() -> str:
    """What to hand WhisperModel: the downloaded folder, else an existing
    Hugging Face cache copy, else the bare size name for faster-whisper to
    resolve itself."""
    size = settings.whisper_model_size
    local = _whisper_dir(size)
    if (local / _WHISPER_COMPLETE).is_file():
        return str(local)
    return _whisper_hf_cache(size) or size


async def _whisper_files(size: str) -> list[ModelFile] | None:
    """Every file the model needs, or None when there's nothing for Mesh to
    fetch - already downloaded, already cached, or a size it doesn't manage."""
    repo = _WHISPER_REPOS.get(size)
    if repo is None:
        return None
    if (_whisper_dir(size) / _WHISPER_COMPLETE).is_file() or _whisper_hf_cache(size):
        return None

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(f"https://huggingface.co/api/models/{repo}/tree/main")
        response.raise_for_status()

    files = []
    for entry in response.json():
        name = entry.get("path", "")
        if entry.get("type") != "file" or not _WHISPER_FILES.fullmatch(name):
            continue
        files.append(
            ModelFile(
                "speech model",
                f"https://huggingface.co/{repo}/resolve/main/{name}",
                _whisper_dir(size) / name,
                (entry.get("lfs") or {}).get("size") or entry.get("size"),
            )
        )
    if not any(f.path.name == "model.bin" for f in files):
        raise OSError(f"{repo} doesn't list a model.bin")
    # The small files first, so the bar that stays on screen is model.bin's.
    return sorted(files, key=lambda f: f.path.name == "model.bin")


def _reason(exc: Exception) -> str:
    # A first run with no network is the likely failure; say that, rather
    # than "[Errno 8] nodename nor servname provided".
    if isinstance(exc, httpx.TransportError):
        return "couldn't reach the download server. Check the internet connection and restart Mesh."
    return str(exc)


async def ensure_models(on_progress: ProgressFn | None = None) -> None:
    """Download whatever is missing. A no-op once everything is present.

    Raises DownloadFailed, naming the model, if any download fails.
    """
    size = settings.whisper_model_size
    try:
        whisper = await _whisper_files(size)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise DownloadFailed(f"Couldn't look up the speech model: {_reason(exc)}") from exc

    missing = missing_models() + [m for m in whisper or [] if not _is_complete(m)]
    if missing:
        logger.info("models_missing", models=[m.path.name for m in missing])
    for model in missing:
        if on_progress:
            await on_progress(model.label, 0)
        try:
            await _download(model, on_progress)
        except (httpx.HTTPError, OSError) as exc:
            raise DownloadFailed(f"Couldn't download the {model.label}: {_reason(exc)}") from exc

    if whisper is not None:
        (_whisper_dir(size) / _WHISPER_COMPLETE).write_text("")
        logger.info("whisper_model_ready", size=size, path=str(_whisper_dir(size)))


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
