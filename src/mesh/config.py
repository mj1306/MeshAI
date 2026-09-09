from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    llm_provider: Literal["claude", "gemini"] = "gemini" # Default to gemini since it's free
    anthropic_api_key: str | None = None 
    claude_model: str = "claude-sonnet-5"
    claude_max_tokens: int = 2048
    claude_web_search_enabled: bool = True
    claude_web_search_max_uses: int = 5
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-flash-latest"
    whisper_model_size: str = "small"
    tts_model_path: Path = REPO_ROOT / "models" / "kokoro" / "kokoro-v1.0.onnx"
    tts_voices_path: Path = REPO_ROOT / "models" / "kokoro" / "voices-v1.0.bin"
    tts_voice: str = "am_michael"
    tts_speed: float = 1.2
    tts_volume: float = 1.0
    spotify_client_id: str | None = None
    spotify_client_secret: str | None = None
    spotify_redirect_uri: str = "http://127.0.0.1:8888/callback"
    spotify_token_path: Path = REPO_ROOT / ".spotify_token.json"
    google_client_id: str | None = None
    google_client_secret: str | None = None
    gmail_redirect_uri: str = "http://127.0.0.1:8889/callback"
    gmail_token_path: Path = REPO_ROOT / ".gmail_token.json"
    # Optional: if set, draft_email refuses to act unless the authorized
    # Gmail account matches - catches a mis-picked account during login or
    # a successful auth-code injection despite the state/PKCE defenses.
    gmail_expected_address: str | None = None
    calendar_redirect_uri: str = "http://127.0.0.1:8890/callback"
    calendar_token_path: Path = REPO_ROOT / ".calendar_token.json"
    calendar_expected_address: str | None = None
    hud_server_enabled: bool = True
    hud_server_host: str = "127.0.0.1"
    hud_server_port: int = 8765
    wake_word_enabled: bool = True
    wake_word_model_dir: Path = REPO_ROOT / "models" / "openwakeword"
    wake_word_name: str = "hey_jarvis_v0.1"
    wake_word_threshold: float = 0.5
    vad_threshold: float = 0.5
    vad_silence_duration_s: float = 0.6
    conversation_speech_timeout_s: float = 8.0
    # Path to an Obsidian vault (or any folder of .md notes) - read
    # directly off disk, no API required. 
    notes_vault_path: Path | None = None # No sensible default (user can set any install location)
    sessions_db_path: Path = REPO_ROOT / ".mesh_sessions.db"


settings = Settings()
