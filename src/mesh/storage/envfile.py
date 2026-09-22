"""
Reading and writing .env in place.

The console edits the same file a person maintains by hand, so a save has
to land on the one line it's changing and leave everything else - the
comments explaining each knob, the ordering, the commented-out templates -
exactly as it found it. Dumping a dict back out would lose all of that.
"""

import os
import re
import tempfile
from pathlib import Path

from mesh.paths import user_data_dir

# The same file Settings reads (see config.py), which is the repo root in a
# checkout and the per-user data dir in a packaged app. Reader and writer have
# to agree here: .env is the only place a packaged user can supply an API key,
# and Settings forbids unknown keys, so a mismatch is a silent dead app.
ENV_PATH = user_data_dir() / ".env"

# A live assignment: KEY=value, optionally "export KEY=value". Anchored so a
# commented-out template line (# TTS_MODEL_PATH=) never matches - those stay
# untouched, and a new value for that key is appended instead.
_ASSIGNMENT = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)(\s*=)(.*)$")

_NEEDS_QUOTING = re.compile(r"""[\s#"'\\]""")

# Written once, above the first key the console appends, so it's obvious in
# the file where the hand-maintained part stops.
_APPENDED_HEADER = "# Added from the Mesh console."


def _unquote(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    quote = value[0]
    if quote not in ('"', "'"):
        # An unquoted value ends at an inline comment. Requiring the space
        # matches how python-dotenv reads it, so a value like sk-ant-a#b
        # survives intact.
        return value.split(" #", 1)[0].rstrip()
    end = value.rfind(quote)
    if end <= 0:
        return value
    inner = value[1:end]
    if quote == "'":
        return inner  # single quotes are literal
    return inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def _quote(value: str) -> str:
    if value == "":
        return ""
    if not _NEEDS_QUOTING.search(value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def read(path: Path | None = None) -> dict[str, str]:
    """Every live assignment in the file. Missing file reads as empty."""
    path = path or ENV_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ASSIGNMENT.match(line)
        if match is not None:
            values[match.group(2)] = _unquote(match.group(4))
    return values


def update(changes: dict[str, str], path: Path | None = None) -> None:
    """
    Apply `changes` to the file, rewriting matched keys where they already
    sit and appending the rest. The write goes through a temp file in the
    same directory and an atomic replace, so a crash mid-save can't leave a
    half-written .env behind - which would take every secret with it.

    The default is resolved here rather than bound to the signature, so
    pointing ENV_PATH at a scratch file in a test actually redirects the
    write instead of silently landing on the real one.
    """
    if not changes:
        return
    path = path or ENV_PATH

    try:
        original = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        original = ""
    except OSError as exc:
        raise RuntimeError(f"Could not read {path.name}: {exc}") from exc

    lines = original.splitlines()
    remaining = dict(changes)

    for index, line in enumerate(lines):
        match = _ASSIGNMENT.match(line)
        if match is None:
            continue
        key = match.group(2)
        if key not in remaining:
            continue
        prefix, _, equals = match.group(1), key, match.group(3)
        lines[index] = f"{prefix}{key}{equals}{_quote(remaining.pop(key))}"

    if remaining:
        if lines and lines[-1].strip():
            lines.append("")
        if _APPENDED_HEADER not in original:
            lines.append(_APPENDED_HEADER)
        for key, value in remaining.items():
            lines.append(f"{key}={_quote(value)}")

    body = "\n".join(lines)
    if body and not body.endswith("\n"):
        body += "\n"

    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        # .env holds API keys; keep it owner-only rather than inheriting
        # whatever umask the temp file was created under.
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
