"""
The slice of .env the console is allowed to edit, and what applying each
change costs.

Some settings are read fresh every time they're used, so a save takes hold
immediately. Others are baked into an object built once at startup - the
Whisper model, the wake word listener - and can only change on the next
launch. Each field says which it is, so the page can tell the truth about
what just happened rather than claiming everything is live.
"""

from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from mesh.config import settings
from mesh.logging import get_logger
from mesh.storage import envfile

logger = get_logger(__name__)

Kind = Literal["select", "number", "toggle", "secret", "text"]

# Voices ship in the pack rather than the code, so the list is read off the
# file the engine actually loads. This is the fallback if that read fails.
_FALLBACK_VOICES = ("am_michael", "af_heart", "bf_emma", "bm_george")

_LANGUAGE_NAMES = {
    "a": "American English",
    "b": "British English",
    "e": "Spanish",
    "f": "French",
    "h": "Hindi",
    "i": "Italian",
    "j": "Japanese",
    "p": "Portuguese",
    "z": "Mandarin",
}


@lru_cache(maxsize=1)
def _voice_options() -> list[dict[str, str]]:
    try:
        import numpy as np

        pack = np.load(settings.tts_voices_path, allow_pickle=True)
        names = sorted(pack.keys() if hasattr(pack, "keys") else pack.files)
    except Exception as exc:  # noqa: BLE001 - a missing pack shouldn't break the page
        logger.warning("voice_pack_unreadable", error=str(exc))
        names = list(_FALLBACK_VOICES)

    options = []
    for name in names:
        language = _LANGUAGE_NAMES.get(name[:1], "Other")
        gender = {"f": "Female", "m": "Male"}.get(name[1:2], "")
        person = name.split("_", 1)[-1].replace("_", " ").title()
        options.append(
            {"value": name, "label": person, "group": f"{language} · {gender}".rstrip(" ·")}
        )
    return options


def _folder_or_blank(value: str) -> Path | None:
    """Blank clears the setting; anything else has to be a real folder, so a
    typo is caught on save rather than on the first voice request."""
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_dir():
        raise ValueError(f"There's no folder at {value}.")
    return path


class Field:
    def __init__(
        self,
        key: str,
        attr: str,
        label: str,
        kind: Kind,
        help: str = "",
        live: bool = False,
        options: Any = None,
        minimum: float | None = None,
        maximum: float | None = None,
        step: float | None = None,
        parse: Callable[[str], Any] | None = None,
    ) -> None:
        self.key = key  # the .env name
        self.attr = attr  # the Settings attribute it feeds
        self.label = label
        self.kind = kind
        self.help = help
        self.live = live
        self._options = options
        self.minimum = minimum
        self.maximum = maximum
        self.step = step
        # text -> the typed Settings value, raising ValueError to reject it.
        # save() sets the attribute directly, bypassing pydantic, so a field
        # whose Settings type isn't str needs this to get the right type.
        self.parse = parse

    @property
    def options(self) -> list[dict[str, str]]:
        if callable(self._options):
            return self._options()
        return self._options or []

    def describe(self) -> dict:
        spec: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "help": self.help,
            "live": self.live,
        }
        if self.kind == "select":
            spec["options"] = self.options
        if self.minimum is not None:
            spec["min"] = self.minimum
        if self.maximum is not None:
            spec["max"] = self.maximum
        if self.step is not None:
            spec["step"] = self.step
        return spec


GROUPS: list[dict[str, Any]] = [
    {
        "title": "Voice",
        "summary": "How Mesh sounds when it speaks back. These take effect on the next sentence.",
        "fields": [
            Field(
                "TTS_VOICE", "tts_voice", "Voice", "select",
                help="From the downloaded Kokoro pack.",
                live=True, options=_voice_options,
            ),
            Field(
                "TTS_SPEED", "tts_speed", "Speed", "number",
                help="1.0 is the model's natural pace.",
                live=True, minimum=0.5, maximum=2.0, step=0.05,
            ),
            Field(
                "TTS_VOLUME", "tts_volume", "Volume", "number",
                help="Gain on the raw audio. Above ~1.4 sounds compressed, not louder.",
                live=True, minimum=0.1, maximum=1.5, step=0.05,
            ),
        ],
    },
    {
        "title": "API keys",
        "summary": "Stored in .env and never sent back to this page once saved.",
        "fields": [
            Field(
                "ANTHROPIC_API_KEY", "anthropic_api_key", "Anthropic", "secret",
                help="Needed for the Claude models.", live=True,
            ),
            Field(
                "GEMINI_API_KEY", "gemini_api_key", "Gemini", "secret",
                help="Needed for the Gemini models. Free tier available.", live=True,
            ),
        ],
    },
    {
        "title": "Connections",
        "summary": (
            "Credentials for the accounts Mesh can act on. Save them here, then "
            "sign in from the Connections page."
        ),
        "fields": [
            Field(
                "GOOGLE_CLIENT_ID", "google_client_id", "Google client ID", "text",
                help="From a Google Cloud OAuth client of type Desktop app. Used by Gmail and Calendar.",
                live=True,
            ),
            Field(
                "GOOGLE_CLIENT_SECRET", "google_client_secret", "Google client secret", "secret",
                help="From the same OAuth client.", live=True,
            ),
            Field(
                "SPOTIFY_CLIENT_ID", "spotify_client_id", "Spotify client ID", "text",
                help=(
                    "From an app in the Spotify developer dashboard, with "
                    f"{settings.spotify_redirect_uri} as a redirect URI."
                ),
                live=True,
            ),
            Field(
                "SPOTIFY_CLIENT_SECRET", "spotify_client_secret", "Spotify client secret", "secret",
                help="From the same Spotify app.", live=True,
            ),
            Field(
                "NOTES_VAULT_PATH", "notes_vault_path", "Notes folder", "text",
                help="An Obsidian vault or any folder of Markdown notes. Leave blank to use Obsidian's last vault.",
                live=True, parse=_folder_or_blank,
            ),
        ],
    },
    {
        "title": "Speech",
        "summary": "Transcription and the wake word. Each needs a restart to reload its model.",
        "fields": [
            Field(
                "WHISPER_MODEL_SIZE", "whisper_model_size", "Whisper model", "select",
                help="Bigger is more accurate but slower and heavier on memory.",
                options=[
                    {"value": "tiny", "label": "Tiny"},
                    {"value": "base", "label": "Base"},
                    {"value": "small", "label": "Small"},
                    {"value": "medium", "label": "Medium"},
                    {"value": "large-v3", "label": "Large v3"},
                ],
            ),
            Field(
                "WAKE_WORD_ENABLED", "wake_word_enabled", "Wake word", "toggle",
                help="Listen for the wake phrase in the background.",
            ),
            Field(
                "WAKE_WORD_THRESHOLD", "wake_word_threshold", "Wake word sensitivity", "number",
                help="Lower triggers more easily, and misfires more.",
                minimum=0.0, maximum=1.0, step=0.05,
            ),
            Field(
                "STARTUP_GREETING_ENABLED", "startup_greeting_enabled", "Greet on launch",
                "toggle", help="Say something when Mesh finishes starting.",
            ),
        ],
    },
    {
        "title": "Web search",
        "summary": "Lets the model search the web mid-answer.",
        "fields": [
            Field(
                "CLAUDE_WEB_SEARCH_ENABLED", "claude_web_search_enabled",
                "Claude web search", "toggle",
                help="Billed per search on top of tokens.", live=True,
            ),
            Field(
                "CLAUDE_WEB_SEARCH_MAX_USES", "claude_web_search_max_uses",
                "Max searches per turn", "number",
                help="Caps what a single answer can spend.",
                live=True, minimum=1, maximum=20, step=1,
            ),
            Field(
                "GEMINI_WEB_SEARCH_ENABLED", "gemini_web_search_enabled",
                "Gemini web search", "toggle", live=True,
            ),
        ],
    },
]

FIELDS: dict[str, Field] = {f.key: f for group in GROUPS for f in group["fields"]}


def _mask(value: str | None) -> dict:
    """A secret is described, never returned - the page shows the shape only."""
    if not value:
        return {"set": False, "hint": ""}
    tail = value[-4:] if len(value) > 8 else ""
    return {"set": True, "hint": f"••••••••{tail}"}


def listing() -> dict:
    groups = []
    for group in GROUPS:
        described = []
        for field in group["fields"]:
            spec = field.describe()
            current = getattr(settings, field.attr, None)
            if field.kind == "secret":
                spec["value"] = _mask(current if isinstance(current, str) else None)
            elif field.kind == "toggle":
                spec["value"] = bool(current)
            elif field.kind == "number":
                spec["value"] = float(current) if current is not None else None
            else:
                spec["value"] = "" if current is None else str(current)
            described.append(spec)
        groups.append(
            {"title": group["title"], "summary": group["summary"], "fields": described}
        )
    return {"path": str(envfile.ENV_PATH), "groups": groups}


def _coerce(field: Field, raw: Any) -> tuple[Any, str]:
    """The typed value for Settings, and the string to write to .env."""
    if field.kind == "toggle":
        if not isinstance(raw, bool):
            raise ValueError(f"{field.label} must be true or false.")
        return raw, "true" if raw else "false"

    if field.kind == "number":
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{field.label} must be a number.") from None
        if field.minimum is not None and number < field.minimum:
            raise ValueError(f"{field.label} can't go below {field.minimum:g}.")
        if field.maximum is not None and number > field.maximum:
            raise ValueError(f"{field.label} can't go above {field.maximum:g}.")
        if field.step == 1:
            return int(number), str(int(number))
        return number, f"{number:g}"

    if not isinstance(raw, str):
        raise ValueError(f"{field.label} must be text.")
    value = raw.strip()

    if field.kind == "select":
        allowed = {option["value"] for option in field.options}
        if value not in allowed:
            raise ValueError(f"{value!r} isn't one of the {field.label.lower()} choices.")

    if field.parse is not None:
        return field.parse(value), value
    return value, value


def save(changes: dict[str, Any], speaker: Any = None, switch: Any = None) -> dict:
    """
    Validate everything before touching anything, then write .env, update the
    in-process Settings, and apply what can be applied without a restart.

    A secret the page didn't change arrives as None and is skipped, so an
    untouched form can be saved without wiping the keys it never received.
    """
    typed: dict[str, Any] = {}
    to_write: dict[str, str] = {}

    for key, raw in changes.items():
        field = FIELDS.get(key)
        if field is None:
            raise ValueError(f"{key} isn't an editable setting.")
        if field.kind == "secret" and raw is None:
            continue  # left as-is
        value, written = _coerce(field, raw)
        typed[key] = value
        to_write[key] = written

    if not to_write:
        return {"applied": [], "restart_required": []}

    envfile.update(to_write)

    for key, value in typed.items():
        setattr(settings, FIELDS[key].attr, value)

    applied: list[str] = []
    restart: list[str] = []
    for key in typed:
        (applied if FIELDS[key].live else restart).append(FIELDS[key].label)

    _apply_live(set(typed), speaker, switch)
    logger.info("settings_saved", keys=sorted(typed), restart_required=sorted(restart))
    return {"applied": sorted(applied), "restart_required": sorted(restart)}


def _apply_live(keys: set[str], speaker: Any, switch: Any) -> None:
    if speaker is not None:
        if "TTS_VOICE" in keys:
            speaker.configure(voice=settings.tts_voice)
        if "TTS_SPEED" in keys:
            speaker.configure(speed=settings.tts_speed)
        if "TTS_VOLUME" in keys:
            speaker.configure(volume=settings.tts_volume)

    # A new key or a changed search setting only reaches the model once its
    # client is rebuilt; the switch reads the Settings we just updated.
    rebuild = {
        "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "CLAUDE_WEB_SEARCH_ENABLED",
        "CLAUDE_WEB_SEARCH_MAX_USES", "GEMINI_WEB_SEARCH_ENABLED",
    }
    if switch is not None and keys & rebuild:
        try:
            switch.select(switch.provider, switch.model)
        except ValueError as exc:
            # Clearing the key for the provider in use is allowed - the save
            # stands, and the console's model picker shows it as unconfigured.
            logger.warning("llm_rebuild_skipped", error=str(exc))
