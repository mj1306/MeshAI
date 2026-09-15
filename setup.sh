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
uv run python -c "from openwakeword.utils import download_models; download_models(model_names=['hey_jarvis'], target_directory='models/openwakeword')"

echo ""
echo "Setup complete. Edit .env and set the API key for your desired LLM provider, then run:"
echo "  uv run python -m mesh"
echo "or, to also start the HUD:"
echo "  ./start.sh"
