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

2. Clone the repo, then run the setup script — installs dependencies and downloads every model file Mesh needs by default (Kokoro TTS, wake-word/VAD). Safe to re-run; it skips anything already done.

   ```
   ./setup.sh
   ```

3. Edit `.env` (created for you by `setup.sh` from `.env.example`) and set at least `ANTHROPIC_API_KEY`. See `.env.example` for every other setting (Spotify, Gmail, Calendar, Gemini, TTS voice, etc.) — all optional.

4. Run it:

   ```
   uv run python -m mesh
   ```

   or, to also start the HUD widget:

   ```
   ./start.sh
   ```

<details>
<summary>Doing it manually instead of <code>setup.sh</code></summary>

```
uv sync
cp .env.example .env
mkdir -p models/kokoro models/openwakeword
curl -L -o models/kokoro/kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
curl -L -o models/kokoro/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
# openwakeword 0.6+: download_models(...). On 0.4 (macOS/Linux + Python 3.12),
# copy the ONNX files from the installed package into models/openwakeword/.
uv run python -c "from pathlib import Path; import shutil, openwakeword; src=Path(openwakeword.__file__).parent/'resources'/'models'; dest=Path('models/openwakeword'); dest.mkdir(parents=True, exist_ok=True); [shutil.copy2(src/n, dest/n) for n in ['hey_jarvis_v0.1.onnx','melspectrogram.onnx','embedding_model.onnx','silero_vad.onnx'] if not (dest/n).exists()]"
```

The wake-word/VAD step can be skipped if you set `WAKE_WORD_ENABLED=false` in `.env`.

</details>

Say the wake word ("Hey Jarvis" by default), press Enter, or click the Mesh widget to start recording - it stops automatically once you finish talking. Ctrl+C to quit.

## Desktop app (macOS)

Mesh also builds as a standalone `Mesh.app` / `.dmg` that needs no Python, uv or checkout: the backend is frozen with PyInstaller and bundled inside the Tauri app. Models download on first launch.

```bash
packaging/macos/build.sh   # -> frontend/src-tauri/target/release/bundle/{macos,dmg}/
```

**Signing.** Builds aren't notarized (that needs a paid Apple Developer ID). They can still be signed with one self-signed certificate, which keeps microphone and folder permissions from being asked again after every update. Make it once with `packaging/macos/make-signing-cert.sh`; `build.sh` signs with it from then on. Keep the `~/.mesh-signing/` folder it creates backed up, and share that one folder with anyone else producing builds rather than having them make their own.

**Opening a shared build.** macOS blocks apps from unidentified developers the first time. After the first launch attempt, go to System Settings → Privacy & Security and click **Open Anyway** (once per downloaded version). Alternatively, after copying Mesh to Applications: `xattr -dr com.apple.quarantine /Applications/Mesh.app`.

## Notes

- First run downloads the faster-whisper STT model automatically into `models/whisper/` (a copy already in the Hugging Face cache is reused instead).
- GPU acceleration (STT + TTS) is used automatically on Windows if an NVIDIA GPU and CUDA runtime are available, falling back to CPU otherwise.
- Optional integrations (Spotify, Gmail, weather, web search) are configured entirely through `.env` — nothing to install unless you want them.
- The wake word is currently "Hey Jarvis" - a pretrained placeholder that ships with zero setup, not custom-trained branding. Swappable later via `WAKE_WORD_NAME` in `.env` once a custom model exists.
