# Mesh

Voice-activated automation assistant. Push-to-talk in the terminal, speech goes through faster-whisper, Claude (or Gemini) decides what to do and calls tools via MCP, response is spoken back with Kokoro TTS.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- An Anthropic API key (or a Gemini API key if using Gemini instead)

## Setup

1. Install uv, if you don't have it:

   - Windows: `winget install --id=astral-sh.uv -e --source winget`
   - macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

   Restart your terminal afterward so `uv` is on PATH.

2. Clone the repo and install dependencies:

   ```
   uv sync
   ```

3. Copy the env template and fill in your API key:

   ```
   cp .env.example .env
   ```

   At minimum, set `ANTHROPIC_API_KEY`. See `.env.example` for every other setting (Spotify, Gmail, Gemini, TTS voice, etc.) — all optional.

4. Download the Kokoro TTS model files into `models/kokoro/`:

   ```
   mkdir -p models/kokoro
   curl -L -o models/kokoro/kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
   curl -L -o models/kokoro/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
   ```

5. Download the wake-word and voice-activity-detection model files into `models/openwakeword/` (skip this if you set `WAKE_WORD_ENABLED=false` in `.env`):

   ```
   uv run python -c "from openwakeword.utils import download_models; download_models(model_names=['hey_jarvis'], target_directory='models/openwakeword')"
   ```

6. Run it:

   ```
   uv run python -m mesh
   ```

Say the wake word ("Hey Jarvis" by default), press Enter, or click the Mesh widget to start recording - it stops automatically once you finish talking. Ctrl+C to quit.

## Notes

- First run downloads the faster-whisper STT model automatically (no action needed).
- GPU acceleration (STT + TTS) is used automatically on Windows if an NVIDIA GPU and CUDA runtime are available, falling back to CPU otherwise.
- Optional integrations (Spotify, Gmail, weather, web search) are configured entirely through `.env` — nothing to install unless you want them.
- The wake word is currently "Hey Jarvis" - a pretrained placeholder that ships with zero setup, not custom-trained branding. Swappable later via `WAKE_WORD_NAME` in `.env` once a custom model exists.
