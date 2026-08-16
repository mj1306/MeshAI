from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    anthropic_api_key: str
    claude_model: str = "claude-sonnet-5"
    whisper_model_size: str = "small"
    tts_model_path: Path = REPO_ROOT / "models" / "kokoro" / "kokoro-v1.0.onnx"
    tts_voices_path: Path = REPO_ROOT / "models" / "kokoro" / "voices-v1.0.bin"
    tts_voice: str = "am_michael"
    tts_speed: float = 1.2
    spotify_client_id: str | None = None
    spotify_client_secret: str | None = None
    spotify_redirect_uri: str = "http://127.0.0.1:8888/callback"
    spotify_token_path: Path = REPO_ROOT / ".spotify_token.json"


settings = Settings()
