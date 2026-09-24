"""
CI check: every MCP server in config/mcp_servers.yaml actually starts.

Uses Mesh's real MCPManager to start each server (in-process for Mesh's
own, a subprocess for any third-party stdio one), complete the MCP
handshake, and list its tools - the same path `python -m mesh` takes on
startup. Then round-trips one tool call
through the transport. Needs no audio hardware, GPU, or API keys.

  uv run python scripts/ci/mcp_smoke.py
"""
import asyncio
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from mesh.logging import configure_logging  # noqa: E402
from mesh.mcp_manager.client import DEFAULT_CONFIG_PATH, MCPManager  # noqa: E402

ROUND_TRIP_TOOL = ("list_notes", {})

async def main() -> int:
    configure_logging()
    expected = set(yaml.safe_load(DEFAULT_CONFIG_PATH.read_text())["servers"])

    async with MCPManager() as mcp:
        connected = mcp.connected_servers
        # Remote servers skipped on purpose (MCP_SKIP_REMOTE, as in CI)
        # aren't expected; ones that were attempted and failed are.
        for name in mcp.skipped_servers:
            print(f"  skip {name}: remote, MCP_SKIP_REMOTE set")
        for name, reason in mcp.failed_servers.items():
            print(f"  FAIL {name}: {reason}")
        expected -= set(mcp.skipped_servers)
        missing = expected - set(connected)
        if missing:
            print(f"FAIL: servers never connected: {sorted(missing)}")
            return 1

        empty = [name for name, tools in connected.items() if not tools]
        if empty:
            print(f"FAIL: servers advertised no tools: {sorted(empty)}")
            return 1

        for name in sorted(connected):
            print(f"  ok   {name}: {', '.join(connected[name])}")

        tool, args = ROUND_TRIP_TOOL
        result = await mcp.call_tool(tool, args)
        if not isinstance(result, str) or not result:
            print(f"FAIL: {tool} round trip returned {result!r}")
            return 1
        print(f"  ok   call_tool({tool}) -> {result[:70]!r}")

    print(f"\nall {len(expected)} expected MCP servers started, {len(mcp.tool_schemas)} tools total")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
