"""
Copy the version in pyproject.toml into the desktop app's own manifests.

release-please bumps pyproject.toml and nothing else, but the installer's
version - the .dmg name, Finder's Get Info, About Mesh - comes from
tauri.conf.json, and Cargo.toml/Cargo.lock carry one too. Without this they
stay at whatever they were last set to by hand.

    uv run python scripts/sync_app_version.py          # write
    uv run python scripts/sync_app_version.py --check  # CI: fail on drift

Edits are line-level so the files' formatting survives untouched.
"""

import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TAURI = REPO_ROOT / "frontend" / "src-tauri"

# Each target: (file, regex whose group 2 is the version, what it's called).
# Anchored to the specific entry so no dependency's version can match.
TARGETS = [
    (
        TAURI / "tauri.conf.json",
        # the top-level "version", which sits right after "productName"
        re.compile(r'^(  "version": ")([^"]+)(",?)$', re.MULTILINE),
    ),
    (
        TAURI / "Cargo.toml",
        re.compile(r'(\[package\]\n(?:(?!\[).*\n)*?version = ")([^"]+)(")'),
    ),
    (
        TAURI / "Cargo.lock",
        # the app crate's own entry, name "app" (see Cargo.toml [package])
        re.compile(r'(\[\[package\]\]\nname = "app"\nversion = ")([^"]+)(")'),
    ),
]


def main() -> int:
    check = "--check" in sys.argv[1:]
    version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["version"]

    stale = []
    for path, pattern in TARGETS:
        text = path.read_text()
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            print(f"error: expected one version entry in {path.relative_to(REPO_ROOT)}, found {len(matches)}")
            return 2
        current = matches[0].group(2)
        if current == version:
            continue
        stale.append(f"{path.relative_to(REPO_ROOT)} ({current})")
        if not check:
            path.write_text(pattern.sub(rf"\g<1>{version}\g<3>", text, count=1))

    if not stale:
        print(f"app version already {version}")
        return 0
    if check:
        print(f"version drift: pyproject.toml is {version}, but " + ", ".join(stale))
        print("fix with: uv run python scripts/sync_app_version.py")
        return 1
    print(f"set {version} in " + ", ".join(stale))
    return 0


if __name__ == "__main__":
    sys.exit(main())
