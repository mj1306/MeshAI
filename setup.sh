#!/usr/bin/env bash
# One-time setup: installs dependencies and downloads every model file
# Mesh needs by default (Kokoro TTS, wake-word/VAD). Safe to re-run - it
# skips anything already done. After this, `.env` just needs an API key.
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv isn't installed. Install it first:"
  echo "  Windows: winget install --id=astral-sh.uv -e --source winget"
  echo "  macOS/Linux: curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "Then restart your terminal and re-run this script."
  exit 1
fi

echo "Installing dependencies..."
uv sync

if [ ! -f .env ]; then
  echo "Creating .env from template..."
  cp .env.example .env
else
  echo ".env already exists, leaving it as-is."
fi

echo "Downloading Kokoro TTS model files..."
mkdir -p models/kokoro
if [ ! -f models/kokoro/kokoro-v1.0.onnx ]; then
  curl -L -o models/kokoro/kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
fi
if [ ! -f models/kokoro/voices-v1.0.bin ]; then
  curl -L -o models/kokoro/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
fi

echo "Downloading wake-word/VAD model files..."
mkdir -p models/openwakeword
# openwakeword 0.6+ exposes download_models; 0.4 (used on macOS/Linux with
# Python 3.12) still ships the ONNX files inside the package.
uv run python - <<'PY'
from pathlib import Path
import shutil

dest = Path("models/openwakeword")
needed = [
    "hey_jarvis_v0.1.onnx",
    "melspectrogram.onnx",
    "embedding_model.onnx",
    "silero_vad.onnx",
]
if all((dest / name).exists() for name in needed):
    print("Wake-word models already present.")
else:
    try:
        from openwakeword.utils import download_models
        download_models(model_names=["hey_jarvis"], target_directory=str(dest))
    except ImportError:
        import openwakeword
        src = Path(openwakeword.__file__).parent / "resources" / "models"
        for name in needed:
            target = dest / name
            if not target.exists():
                shutil.copy2(src / name, target)
                print(f"Copied {name}")
PY

echo ""
echo "Setup complete. Edit .env and set the API key for your desired LLM provider, then run:"
echo "  uv run python -m mesh"
echo "or, to also start the HUD:"
echo "  ./start.sh"
