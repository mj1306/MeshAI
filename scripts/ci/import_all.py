"""
CI check: every module in the codebase imports cleanly on this platform.

Catches the class of bug a syntax check can't.
Runs each MCP server file as a module too, since those are
entrypoints Mesh spawns and never imports directly.

  uv run python scripts/ci/import_all.py
"""
import importlib
import importlib.util
import pkgutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

import mesh  # noqa: E402


def mesh_modules() -> list[str]:
    return sorted(
        name
        for _, name, _ in pkgutil.walk_packages(mesh.__path__, prefix="mesh.")
        # __main__ starts the whole app; everything it imports is covered.
        if not name.endswith("__main__")
    )


def server_files() -> list[Path]:
    return sorted((REPO_ROOT / "mcp_servers").glob("*/server.py"))


def main() -> int:
    failures: list[tuple[str, BaseException]] = []

    for name in mesh_modules():
        try:
            importlib.import_module(name)
            print(f"  ok   {name}")
        except BaseException as exc:  # noqa: BLE001 - report everything, then fail once
            failures.append((name, exc))
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")

    for path in server_files():
        label = f"mcp_servers/{path.parent.name}/server.py"
        spec = importlib.util.spec_from_file_location(f"_ci_{path.parent.name}_server", path)
        try:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            print(f"  ok   {label}")
        except BaseException as exc:  # noqa: BLE001
            failures.append((label, exc))
            print(f"  FAIL {label}: {type(exc).__name__}: {exc}")

    if failures:
        print(f"\n{len(failures)} module(s) failed to import on {sys.platform}")
        return 1
    print(f"\nall modules import cleanly on {sys.platform}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
