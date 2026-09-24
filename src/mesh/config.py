from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mesh.paths import models_dir, user_data_dir

# Read-only bundled files live under resource_dir(); everything below is
# either user state or a downloaded model, so it hangs off user_data_dir().
# In a checkout that is still the repo root, so these paths are unchanged.
DATA_DIR = user_data_dir()
MODELS_DIR = models_dir()


class Settings(BaseSettings):
    # Anchored to the data dir like every other path below, so .env is found
    # regardless of the working directory a script is launched from. Packaged,
    # that is the per-user config dir rather than a read-only bundle.
    model_config = SettingsConfigDict(env_file=DATA_DIR / ".env", env_file_encoding="utf-8")

    llm_provider: Literal["claude", "gemini"] = "gemini" # Default to gemini since it's free
    anthropic_api_key: str | None = None 
    claude_model: str = "claude-sonnet-5"
    claude_max_tokens: int = 2048
    claude_web_search_enabled: bool = True
    claude_web_search_max_uses: int = 5
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-flash-latest"
    gemini_web_search_enabled: bool = True
    whisper_model_size: str = "small"
    tts_model_path: Path = MODELS_DIR / "kokoro" / "kokoro-v1.0.onnx"
    tts_voices_path: Path = MODELS_DIR / "kokoro" / "voices-v1.0.bin"
    tts_voice: str = "am_michael"
    tts_speed: float = 1.2
    tts_volume: float = 1.0
    spotify_client_id: str | None = None
    spotify_client_secret: str | None = None
    spotify_redirect_uri: str = "http://127.0.0.1:8888/callback"
    spotify_token_path: Path = DATA_DIR / ".spotify_token.json"
    google_client_id: str | None = None
    google_client_secret: str | None = None
    gmail_redirect_uri: str = "http://127.0.0.1:8889/callback"
    gmail_token_path: Path = DATA_DIR / ".gmail_token.json"
    # Optional: if set, draft_email refuses to act unless the authorized
    # Gmail account matches - catches a mis-picked account during login or
    # a successful auth-code injection despite the state/PKCE defenses.
    gmail_expected_address: str | None = None
    calendar_redirect_uri: str = "http://127.0.0.1:8890/callback"
    calendar_token_path: Path = DATA_DIR / ".calendar_token.json"
    calendar_expected_address: str | None = None
    
    # Path to an Obsidian vault (or any folder of .md notes) - read directly
    # off disk, no API required. No sensible default: any install location.
    notes_vault_path: Path | None = None

    @field_validator("notes_vault_path", mode="before")
    @classmethod
    def _blank_vault_is_unset(cls, value: object) -> object:
        # The Settings page clears a field by writing NOTES_VAULT_PATH= and
        # pydantic reads "" as Path("."), which would make the working
        # directory the vault. Blank means "auto-detect from Obsidian".
        if isinstance(value, str):
            value = value.strip()
            return Path(value).expanduser() if value else None
        return value
    # Friendly name of the Google Cast device to control (as it appears in
    # the Google Home app, e.g. "SmartTV 4K FFM"). Leave unset to use the
    # only device found on the network, which is enough for a single-TV
    # setup; set it explicitly once there's more than one castable device.
    tv_device_name: str | None = None
    # Conversation history for the console's sidebar (voice and typed).
    sessions_db_path: Path = DATA_DIR / ".mesh_sessions.db"
    uploads_dir: Path = DATA_DIR / ".mesh_uploads"
    artifacts_dir: Path = DATA_DIR / ".mesh_artifacts"
    skills_dir: Path = DATA_DIR / ".mesh_skills"
    # Tools switched off from the console's connections / MCP pages.
    tool_prefs_path: Path = DATA_DIR / ".mesh_tools.json"
    # Provider + model picked in the console; beats LLM_PROVIDER when set.
    model_prefs_path: Path = DATA_DIR / ".mesh_model.json"
    # Skip remote (url:) MCP servers at startup. For CI, where nobody can
    # complete an OAuth login; local servers still start and are checked.
    mcp_skip_remote: bool = False
    hud_server_enabled: bool = True
    hud_server_host: str = "127.0.0.1"
    hud_server_port: int = 8765
    wake_word_enabled: bool = True
    startup_greeting_enabled: bool = False
    wake_word_model_dir: Path = MODELS_DIR / "openwakeword"
    wake_word_name: str = "hey_jarvis_v0.1"
    wake_word_threshold: float = 0.5
    vad_threshold: float = 0.5
    vad_silence_duration_s: float = 0.6
    conversation_speech_timeout_s: float = 8.0


settings = Settings()


def reload_settings() -> Settings:
    """Re-read .env into the existing settings object.

    Modules bind `settings` at import (`from mesh.config import settings`), so
    rebinding a new instance would leave them on the old one. Updating in place
    keeps one object that everything already points at - which is what lets the
    backend pick up an API key written by the setup screen without a restart.
    """
    fresh = Settings()
    settings.__dict__.update(fresh.__dict__)
    return settings
