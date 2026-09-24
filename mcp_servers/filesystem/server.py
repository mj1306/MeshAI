"""
Filesystem MCP Entry

Read-only access to the user's Documents, Desktop and Downloads. These are
the five tools Mesh used to take from the MCP project's Node server
(@modelcontextprotocol/server-filesystem), reimplemented so a packaged
install doesn't need Node. Tool names and parameters match the Node
server's exactly: the system prompt and the notes and documents servers
point the model at search_files and list_directory by name.
"""

import os
import re
import stat
import time
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("filesystem")
logger = get_logger(__name__)

mcp = MCPServer("filesystem")

# Relative to home. The OneDrive pair covers Windows accounts that redirect
# Desktop and Documents into OneDrive; variants that don't exist are skipped.
_CANDIDATE_ROOTS = (
    "Documents",
    "Desktop",
    "Downloads",
    "OneDrive/Documents",
    "OneDrive/Desktop",
)

# Everything a tool returns stays in the conversation and is re-sent every
# turn, so none of these can be unbounded: uncapped, "**/*" over a real
# Desktop came back at 2M characters. Search itself is fast (a 52k-file tree
# walks in ~0.15s on SSD); the time budget is for iCloud and network drives.
LIST_MAX_ENTRIES = 200
SEARCH_MAX_RESULTS = 100
SEARCH_TIME_BUDGET_S = 5.0
READ_MAX_CHARS = 50_000
# Directories search never descends into: huge, and never what someone means
# by "find my file". Matched case-insensitively against each directory name.
SEARCH_SKIP_DIRS = ("node_modules", "__pycache__", "*.photoslibrary", "*.app")

# Enough to tell text from binary without reading the whole file.
_SNIFF_BYTES = 8192
# Memory guard, not a conversation limit: the most read_text_file pulls off
# disk in one call, so a multi-GB log in Downloads can't be loaded whole.
_READ_MAX_BYTES = 16 * 1024 * 1024

_PERMISSION_HINT = (
    "Mesh doesn't have permission to look there. On a Mac, allow it under "
    "System Settings > Privacy & Security > Files and Folders."
)


def _allowed_roots() -> list[Path]:
    """Resolved per call rather than at import, so macOS's folder-access
    prompt appears when someone first asks for a file, not at launch."""
    roots: list[Path] = []
    home = Path.home()
    for name in _CANDIDATE_ROOTS:
        try:
            root = (home / name).resolve()
        except (OSError, RuntimeError):
            continue
        if root.is_dir() and root not in roots:
            roots.append(root)
    return roots


def _resolve(path: str) -> tuple[Path | None, str | None]:
    """(resolved path, error). The path comes from the model, so it's
    untrusted: resolving first means a "../" or a symlink that leads outside
    the allowed folders is judged by where it actually lands."""
    text = path.strip()
    if not text:
        return None, "No path given."
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = Path.home() / candidate
    try:
        target = candidate.resolve()
    except (OSError, RuntimeError):
        return None, f"Couldn't understand the path '{path}'."

    roots = _allowed_roots()
    if not roots:
        return None, "There's no Documents, Desktop or Downloads folder on this machine to read from."
    if not any(target.is_relative_to(root) for root in roots):
        # Also refuses a case mismatch (~/documents): fail closed, and name
        # the real folders so the model can retry with the right spelling.
        allowed = ", ".join(str(root) for root in roots)
        return None, f"'{path}' is outside the folders I can read ({allowed})."
    return target, None


def _hidden(name: str) -> bool:
    # Finder's rule: dotfiles and the like aren't what anyone is looking for.
    return name.startswith(".")


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("bytes", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} bytes"  # unreachable


def _timestamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="seconds")


# ---- glob matching ---------------------------------------------------------
# Python 3.12's fnmatch lets * cross "/", and pathlib.Path.glob can neither
# prune a directory nor stop on a time budget, so patterns are compiled here.
# Semantics follow minimatch, which the Node server used: * and ? stay within
# one path segment, ** spans any number, {a,b} is alternation, [abc] a class.


def _glob_to_regex(pattern: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        char = pattern[i]
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[" and (end := pattern.find("]", i + 2)) != -1:
            body = pattern[i + 1 : end].replace("\\", "\\\\")
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append(f"[{body}]")
            i = end + 1
            continue
        elif char == "{" and (end := pattern.find("}", i)) != -1:
            options = pattern[i + 1 : end].split(",")
            out.append("(?:" + "|".join(_glob_to_regex(o) for o in options) + ")")
            i = end + 1
            continue
        else:
            out.append(re.escape(char))
        i += 1
    return "".join(out)


def _compile_glob(pattern: str) -> re.Pattern[str]:
    return re.compile(_glob_to_regex(pattern.strip().lstrip("/")) + r"\Z", re.IGNORECASE)


_SKIP_DIR_PATTERNS = [_compile_glob(p) for p in SEARCH_SKIP_DIRS]


def _skip_dir(name: str, relative: str, excludes: list[re.Pattern[str]]) -> bool:
    if _hidden(name) or any(p.match(name) for p in _SKIP_DIR_PATTERNS):
        return True
    return any(p.match(relative) or p.match(name) for p in excludes)


# ---- tools -----------------------------------------------------------------


_LIST_ALLOWED_DESCRIPTION = (
    "Returns the list of directories that this server is allowed to access. "
    "Subdirectories within these allowed directories are also accessible. Use "
    "this to understand which directories and their nested paths are "
    "available before trying to access files."
)


@mcp.tool(description=_LIST_ALLOWED_DESCRIPTION)
def list_allowed_directories() -> str:
    roots = _allowed_roots()
    if not roots:
        return "No folders are available to read."
    return "Allowed directories:\n" + "\n".join(str(root) for root in roots)


_LIST_DIRECTORY_DESCRIPTION = (
    "Get a detailed listing of all files and directories in a specified "
    "path. Results clearly distinguish between files and directories with "
    "[FILE] and [DIR] prefixes. This tool is essential for understanding "
    "directory structure and finding specific files within a directory. "
    "Only works within allowed directories."
)


@mcp.tool(description=_LIST_DIRECTORY_DESCRIPTION)
def list_directory(path: str) -> str:
    target, error = _resolve(path)
    if error:
        return error
    if not target.is_dir():
        return f"'{path}' isn't a folder."
    try:
        with os.scandir(target) as entries:
            visible = [e for e in entries if not _hidden(e.name)]
    except PermissionError:
        return _PERMISSION_HINT
    except OSError as exc:
        return f"Couldn't list '{path}': {exc.strerror or exc}."

    if not visible:
        return f"{target} is empty."

    def is_dir(entry: os.DirEntry) -> bool:
        try:
            return entry.is_dir()
        except OSError:
            return False

    # Folders first, then files, each alphabetical - how Finder shows them.
    visible.sort(key=lambda e: (not is_dir(e), e.name.lower()))
    lines = [f"[{'DIR' if is_dir(e) else 'FILE'}] {e.name}" for e in visible[:LIST_MAX_ENTRIES]]
    if len(visible) > LIST_MAX_ENTRIES:
        lines.append(
            f"... and {len(visible) - LIST_MAX_ENTRIES} more. Use search_files "
            "to narrow it down."
        )
    return "\n".join(lines)


_SEARCH_DESCRIPTION = (
    "Recursively search for files and directories matching a pattern. The "
    "patterns should be glob-style patterns that match paths relative to the "
    "working directory. Use pattern like '*.ext' to match files in current "
    "directory, and '**/*.ext' to match files in all subdirectories. Returns "
    "full paths to all matching items. Great for finding files when you "
    "don't know their exact location. Only searches within allowed "
    "directories. Matching ignores case."
)


@mcp.tool(description=_SEARCH_DESCRIPTION)
def search_files(path: str, pattern: str, excludePatterns: list[str] | None = None) -> str:  # noqa: N803 - the Node server's name
    target, error = _resolve(path)
    if error:
        return error
    if not target.is_dir():
        return f"'{path}' isn't a folder."
    if not pattern.strip():
        return "No pattern given."

    matcher = _compile_glob(pattern)
    excludes = [_compile_glob(p) for p in (excludePatterns or []) if p.strip()]
    deadline = time.monotonic() + SEARCH_TIME_BUDGET_S
    matches: list[str] = []
    truncated = timed_out = denied = False

    def on_error(exc: OSError) -> None:
        nonlocal denied
        if isinstance(exc, PermissionError):
            denied = True

    # followlinks=False (the default): a symlinked folder is reported if it
    # matches but never descended into, so search can't wander out of the
    # allowed folders or loop.
    for dirpath, dirnames, filenames in os.walk(target, onerror=on_error):
        base = Path(dirpath)
        prefix = base.relative_to(target).as_posix()
        prefix = "" if prefix == "." else prefix + "/"

        kept = []
        for name in dirnames:
            relative = prefix + name
            if _skip_dir(name, relative, excludes):
                continue
            kept.append(name)
            if matcher.match(relative):
                matches.append(str(base / name))
        dirnames[:] = sorted(kept, key=str.lower)

        for name in sorted(filenames, key=str.lower):
            relative = prefix + name
            if _hidden(name) or any(p.match(relative) or p.match(name) for p in excludes):
                continue
            if matcher.match(relative):
                matches.append(str(base / name))

        if len(matches) > SEARCH_MAX_RESULTS:
            truncated = True
            break
        if time.monotonic() > deadline:
            timed_out = True
            break

    logger.info(
        "filesystem_search",
        root=str(target),
        pattern=pattern,
        matches=len(matches),
        truncated=truncated,
        timed_out=timed_out,
    )

    if not matches:
        if denied:
            return f"No matches found. Some folders couldn't be opened. {_PERMISSION_HINT}"
        if timed_out:
            return (
                f"No matches found in the first {SEARCH_TIME_BUDGET_S:g} seconds of "
                "searching. Try a more specific folder."
            )
        return "No matches found"

    lines = matches[:SEARCH_MAX_RESULTS]
    if truncated:
        lines.append(
            f"(Stopped at {SEARCH_MAX_RESULTS} matches. Use a more specific "
            "pattern or folder to see the rest.)"
        )
    elif timed_out:
        lines.append(
            f"(Stopped after {SEARCH_TIME_BUDGET_S:g} seconds; there may be more. "
            "Use a more specific folder to search the rest.)"
        )
    return "\n".join(lines)


_READ_TEXT_DESCRIPTION = (
    "Read the complete contents of a file from the file system as text. "
    "Handles various text encodings and provides detailed error messages if "
    "the file cannot be read. Use this tool when you need to examine the "
    "contents of a single file. Use the 'head' parameter to read only the "
    "first N lines of a file, or the 'tail' parameter to read only the last "
    "N lines of a file. Operates on the file as text regardless of "
    "extension. Only works within allowed directories. For PDFs use "
    "read_pdf instead."
)


@mcp.tool(description=_READ_TEXT_DESCRIPTION)
def read_text_file(path: str, tail: int | None = None, head: int | None = None) -> str:
    if head is not None and tail is not None:
        return "Cannot specify both head and tail parameters simultaneously."
    target, error = _resolve(path)
    if error:
        return error
    if not target.is_file():
        return f"No file found at '{path}'."
    if target.suffix.lower() == ".pdf":
        return "That's a PDF. Use read_pdf to read it."

    try:
        size = target.stat().st_size
        partial = size > _READ_MAX_BYTES
        with target.open("rb") as fh:
            sniff = fh.read(_SNIFF_BYTES)
            # NUL bytes don't occur in text in any encoding worth guessing.
            if b"\x00" in sniff:
                return (
                    f"'{target.name}' is a binary file (an image, archive, "
                    "document format or program), so it can't be read as text."
                )
            if partial and tail is not None:
                # tail of a huge file: read its end, not its start.
                fh.seek(size - _READ_MAX_BYTES)
                raw = fh.read(_READ_MAX_BYTES)
                raw = raw[raw.find(b"\n") + 1 :]  # drop the cut-off first line
            else:
                fh.seek(0)
                raw = fh.read(_READ_MAX_BYTES)
    except PermissionError:
        return _PERMISSION_HINT
    except OSError as exc:
        return f"Couldn't read '{path}': {exc.strerror or exc}."

    # utf-8-sig drops a byte-order mark; anything that isn't UTF-8 at all
    # (old Windows-1252 exports, say) still comes through, with the odd
    # character replaced, rather than failing outright.
    text = raw.decode("utf-8-sig", errors="replace")

    if head is not None or tail is not None:
        lines = text.splitlines(keepends=True)
        count = max(0, head if head is not None else tail)
        text = "".join(lines[:count] if head is not None else lines[-count:] if count else [])

    if len(text) > READ_MAX_CHARS or (partial and head is None and tail is None):
        shown = text[:READ_MAX_CHARS]
        # A partial read doesn't know the full character count; the file
        # size is the honest figure then.
        whole = f"a {_human_size(size)} file" if partial else f"{len(text):,} characters"
        logger.info("filesystem_read_truncated", file=target.name, size=size)
        return (
            f"{shown}\n\n(Truncated: showing the first {len(shown):,} characters, "
            f"about {shown.count(chr(10))} lines, of {whole}. Use head or tail "
            "to read a specific part.)"
        )
    return text


_FILE_INFO_DESCRIPTION = (
    "Retrieve detailed metadata about a file or directory. Returns "
    "comprehensive information including size, creation time, last modified "
    "time, permissions, and type. This tool is perfect for understanding "
    "file characteristics without reading the actual content. Only works "
    "within allowed directories."
)


@mcp.tool(description=_FILE_INFO_DESCRIPTION)
def get_file_info(path: str) -> str:
    target, error = _resolve(path)
    if error:
        return error
    try:
        info = target.stat()
    except FileNotFoundError:
        return f"Nothing exists at '{path}'."
    except PermissionError:
        return _PERMISSION_HINT
    except OSError as exc:
        return f"Couldn't read '{path}': {exc.strerror or exc}."

    is_dir = stat.S_ISDIR(info.st_mode)
    # st_birthtime is the real creation time on macOS; elsewhere st_ctime is
    # the closest there is (on Linux it's the last metadata change).
    created = getattr(info, "st_birthtime", info.st_ctime)
    lines = [f"path: {target}", f"type: {'directory' if is_dir else 'file'}"]
    # A directory's st_size is its entry table, not its contents - noise.
    if not is_dir:
        size = _human_size(info.st_size)
        exact = "" if size.endswith("bytes") else f" ({info.st_size:,} bytes)"
        lines.append(f"size: {size}{exact}")
    lines += [
        f"created: {_timestamp(created)}",
        f"modified: {_timestamp(info.st_mtime)}",
        f"accessed: {_timestamp(info.st_atime)}",
        f"permissions: {stat.S_IMODE(info.st_mode):o}",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run(transport="stdio")
