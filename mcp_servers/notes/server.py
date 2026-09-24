import json
import os
import platform
from pathlib import Path

import yaml
from mcp.server.mcpserver import MCPServer

from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("notes")
logger = get_logger(__name__)

mcp = MCPServer("notes")

_LIST_NOTES_DESCRIPTION = (
    "List notes in the user's Obsidian vault, optionally within a specific "
    "folder of the vault. Returns note titles/paths, not their content - "
    "use read_note to get a specific note's content. This covers only the "
    "Obsidian vault, not the rest of the machine: to find files or folders "
    "elsewhere, use the filesystem tools (search_files, list_directory)."
)

_READ_NOTE_DESCRIPTION = (
    "Read the full content of a specific note in the user's Obsidian vault. "
    "Use list_notes first to find the right path if you don't already know "
    "it. To summarize a note, read it with this tool and summarize the "
    "content yourself - there's no separate summarize tool."
)

_NOTE_QUALITY_GUIDANCE = (
    "Write genuinely well-structured Markdown, not a flat wall of text: "
    "headers to organize sections, \"- [ ] \" checklists for actionable "
    "items (groceries, tasks, packing lists), tables for structured or "
    "comparable data, and bold/italic used sparingly for emphasis. For a "
    "shopping or grocery item, look up a real product link with web search "
    "and include it as a Markdown link next to the item - never invent or "
    "guess a URL. For a study or research note, research the topic "
    "thoroughly with web search first, then write a comprehensive, "
    "well-organized note (background, key concepts, examples, sources) "
    "rather than a shallow summary."
)

_CREATE_NOTE_DESCRIPTION = (
    "Create a new note in the user's Obsidian vault with the given "
    "Markdown content. Missing parent folders are created automatically. "
    "Fails if a note already exists at that path unless overwrite=True is "
    "set. This creates persistent state - per your usual practice, "
    "describe what you're about to create and get an explicit yes from "
    "the user before calling it.\n\n" + _NOTE_QUALITY_GUIDANCE
)

_APPEND_NOTE_DESCRIPTION = (
    "Append Markdown content to the end of an existing note in the user's "
    "Obsidian vault - use this to add items to an existing list or note "
    "instead of creating a duplicate. Fails if the note doesn't exist yet "
    "(use create_note instead). This modifies persistent state - get an "
    "explicit yes from the user before calling it.\n\n"
    "Match the note's existing formatting (e.g. keep using checklists if "
    "it already has them). " + _NOTE_QUALITY_GUIDANCE
)

_EDIT_NOTE_DESCRIPTION = (
    "Replace an existing note's full content in the user's Obsidian vault - "
    "use this for actual edits (checking off an item, fixing a mistake, "
    "removing something, reorganizing a section), which append_to_note "
    "can't do since it only adds to the end. Read the note first with "
    "read_note, then pass this tool the note's complete new content with "
    "your changes applied - not just the changed part, since this "
    "overwrites the whole file. Fails if the note doesn't exist (use "
    "create_note instead). This modifies persistent state - get an "
    "explicit yes from the user before calling it.\n\n" + _NOTE_QUALITY_GUIDANCE
)

NOT_CONFIGURED_MESSAGE = (
    "Notes isn't configured and no Obsidian vault could be auto-detected. "
    "Set a notes folder in Mesh's Settings, under Connections, or open a "
    "vault in Obsidian at least once so it can be found automatically."
)


def _obsidian_registry_path() -> Path | None:
    """Obsidian's own global config listing every vault it's ever opened
    on this machine - present on every platform, keyed by a random vault
    id, e.g. {"vaults": {"<id>": {"path": "...", "ts": ..., "open": bool}}}.
    Reading this is how Obsidian itself remembers vault locations across
    restarts - no vault-side config or plugin needed to discover it."""
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA")
        return Path(base) / "obsidian" / "obsidian.json" if base else None
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    return Path.home() / ".config" / "obsidian" / "obsidian.json"


def _autodetect_vault_path() -> Path | None:
    registry_path = _obsidian_registry_path()
    if registry_path is None or not registry_path.is_file():
        return None

    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("notes_vault_registry_unreadable", error=str(exc))
        return None

    vaults = list(registry.get("vaults", {}).values())
    if not vaults:
        return None

    # Prefer whichever vault Obsidian currently has open; otherwise fall
    # back to the most recently used one (ts = last-opened timestamp) -
    # both are reasonable single guesses when more than one vault exists,
    # without needing to ask the user which one they meant.
    open_vaults = [v for v in vaults if v.get("open")]
    chosen = open_vaults[0] if len(open_vaults) == 1 else max(vaults, key=lambda v: v.get("ts", 0))
    path = chosen.get("path")
    return Path(path) if path else None


def _effective_vault_path() -> Path | None:
    if settings.notes_vault_path is not None:
        return settings.notes_vault_path
    return _autodetect_vault_path()


def _list_notes(vault: Path, target_dir: Path) -> list[str]:
    return sorted(
        path.relative_to(vault).as_posix() for path in target_dir.rglob("*.md")
    )


def _resolve_note_path(vault: Path, path: str) -> Path | None:
    """Resolves a vault-relative note path, refusing anything that escapes
    the vault (e.g. an absolute path or a "../" traversal) - path comes
    straight from the LLM, so it's untrusted input."""
    note_path = (vault / path).resolve()
    if not note_path.is_relative_to(vault.resolve()):
        return None
    return note_path


def _with_md_suffix(path: str) -> str:
    return path if path.endswith(".md") else f"{path}.md"


_MESH_TAG = "mesh"


def _add_mesh_tag(content: str) -> str:
    """Adds a `mesh` tag to the note's YAML frontmatter, creating the
    frontmatter block if there isn't one - lets the user spot or filter
    notes Mesh created via Obsidian's own tag system, rather than a tag
    cluttering the visible note body."""
    body = content
    frontmatter: dict = {}
    if content.startswith("---\n"):
        end = content.find("\n---", 4)
        if end != -1:
            try:
                loaded = yaml.safe_load(content[4:end])
            except yaml.YAMLError:
                loaded = None
            if isinstance(loaded, dict):
                frontmatter = loaded
                body = content[end + 4:].lstrip("\n")

    tags = frontmatter.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    if _MESH_TAG not in tags:
        tags = [*tags, _MESH_TAG]
    frontmatter["tags"] = tags

    dumped = yaml.safe_dump(frontmatter, sort_keys=False).strip()
    return f"---\n{dumped}\n---\n\n{body}" if body else f"---\n{dumped}\n---\n"


@mcp.tool(description=_LIST_NOTES_DESCRIPTION)
def list_notes(folder: str = "") -> str:
    """
    List notes in the vault, optionally scoped to one folder.

    Args:
        - folder (str): relative path within the vault to list, e.g.
          "Projects" or "Projects/Mesh". Leave empty to list the whole
          vault.

    Returns:
        - A natural-language list of note paths, or an error message.
    """
    vault = _effective_vault_path()
    if vault is None:
        return NOT_CONFIGURED_MESSAGE
    if not vault.is_dir():
        return f"Vault path doesn't exist: {vault}"

    # Same containment rule as every other tool here: the folder comes
    # from the model, and "../.." must not turn this into a listing of
    # the whole home directory.
    target_dir = _resolve_note_path(vault, folder) if folder else vault.resolve()
    if target_dir is None:
        return f"'{folder}' is outside the vault."
    if not target_dir.is_dir():
        return f"No folder '{folder}' in the vault."

    try:
        notes = _list_notes(vault.resolve(), target_dir)
    except OSError as exc:
        logger.warning("notes_list_failed", folder=folder, error=str(exc))
        return "Couldn't read the vault."

    if not notes:
        return f"No notes found in '{folder}'." if folder else "No notes found in the vault."

    return "Notes: " + "; ".join(notes)


@mcp.tool(description=_READ_NOTE_DESCRIPTION)
def read_note(path: str) -> str:
    """
    Read a note's full content.

    Args:
        - path (str): note path relative to the vault, e.g.
          "Projects/Mesh.md" (as returned by list_notes).

    Returns:
        - The note's content, or an error message.
    """
    vault = _effective_vault_path()
    if vault is None:
        return NOT_CONFIGURED_MESSAGE
    if not vault.is_dir():
        return f"Vault path doesn't exist: {vault}"

    note_path = _resolve_note_path(vault, path)
    if note_path is None:
        return f"'{path}' is outside the vault."
    if not note_path.is_file():
        return f"No note found at '{path}'."

    try:
        return note_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("notes_read_failed", path=path, error=str(exc))
        return "Couldn't read that note."


@mcp.tool(description=_CREATE_NOTE_DESCRIPTION)
def create_note(path: str, content: str, overwrite: bool = False) -> str:
    """
    Create a new note with the given content.

    Args:
        - path (str): note path relative to the vault, e.g. "Groceries.md"
          or "Projects/Mesh.md". ".md" is added automatically if missing.
        - content (str): the note's full Markdown content.
        - overwrite (bool): replace an existing note at that path instead
          of failing. Defaults to False.

    Returns:
        - A confirmation message, or an error message.
    """
    vault = _effective_vault_path()
    if vault is None:
        return NOT_CONFIGURED_MESSAGE
    if not vault.is_dir():
        return f"Vault path doesn't exist: {vault}"

    note_path = _resolve_note_path(vault, _with_md_suffix(path))
    if note_path is None:
        return f"'{path}' is outside the vault."
    if note_path.is_file() and not overwrite:
        return f"A note already exists at '{path}'. Pass overwrite=True to replace it."

    try:
        note_path.parent.mkdir(parents=True, exist_ok=True)
        note_path.write_text(_add_mesh_tag(content), encoding="utf-8")
    except OSError as exc:
        logger.warning("notes_create_failed", path=path, error=str(exc))
        return "Couldn't create that note."

    logger.info("notes_created", path=path, overwrite=overwrite)
    return f"Created '{path}'."


@mcp.tool(description=_APPEND_NOTE_DESCRIPTION)
def append_to_note(path: str, content: str) -> str:
    """
    Append content to the end of an existing note.

    Args:
        - path (str): note path relative to the vault, as returned by
          list_notes.
        - content (str): Markdown content to add to the end of the note.

    Returns:
        - A confirmation message, or an error message.
    """
    vault = _effective_vault_path()
    if vault is None:
        return NOT_CONFIGURED_MESSAGE
    if not vault.is_dir():
        return f"Vault path doesn't exist: {vault}"

    note_path = _resolve_note_path(vault, _with_md_suffix(path))
    if note_path is None:
        return f"'{path}' is outside the vault."
    if not note_path.is_file():
        return f"No note found at '{path}'. Use create_note to make a new one."

    try:
        existing = note_path.read_text(encoding="utf-8")
        separator = "" if not existing or existing.endswith("\n") else "\n"
        with note_path.open("a", encoding="utf-8") as f:
            f.write(separator + content.rstrip("\n") + "\n")
    except OSError as exc:
        logger.warning("notes_append_failed", path=path, error=str(exc))
        return "Couldn't update that note."

    logger.info("notes_appended", path=path)
    return f"Updated '{path}'."


@mcp.tool(description=_EDIT_NOTE_DESCRIPTION)
def edit_note(path: str, content: str) -> str:
    """
    Replace a note's full content with new content.

    Args:
        - path (str): note path relative to the vault, as returned by
          list_notes.
        - content (str): the note's complete new Markdown content,
          replacing everything currently in the file.

    Returns:
        - A confirmation message, or an error message.
    """
    vault = _effective_vault_path()
    if vault is None:
        return NOT_CONFIGURED_MESSAGE
    if not vault.is_dir():
        return f"Vault path doesn't exist: {vault}"

    note_path = _resolve_note_path(vault, _with_md_suffix(path))
    if note_path is None:
        return f"'{path}' is outside the vault."
    if not note_path.is_file():
        return f"No note found at '{path}'. Use create_note to make a new one."

    try:
        note_path.write_text(content, encoding="utf-8")
    except OSError as exc:
        logger.warning("notes_edit_failed", path=path, error=str(exc))
        return "Couldn't update that note."

    logger.info("notes_edited", path=path)
    return f"Updated '{path}'."


if __name__ == "__main__":
    mcp.run(transport="stdio")
