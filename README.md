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

5. Run it:

   ```
   uv run python -m mesh
   ```

Press Enter to start recording, speak, press Enter again to stop. Ctrl+C to quit.

## Notes

- First run downloads the faster-whisper STT model automatically (no action needed).
- GPU acceleration (STT + TTS) is used automatically on Windows if an NVIDIA GPU and CUDA runtime are available, falling back to CPU otherwise.
- Optional integrations (Spotify, Gmail, weather, web search) are configured entirely through `.env` — nothing to install unless you want them.
