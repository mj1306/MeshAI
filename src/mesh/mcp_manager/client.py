import asyncio
import os
import sys
from pathlib import Path

import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

from mesh.logging import get_logger

logger = get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "mcp_servers.yaml"

_DESKTOP_SESSION_ENV_VARS = [
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP",
    # Windows: needed to find machine-wide Start Menu shortcuts and per-app
    # data dirs (e.g. Spotify's install path) - not in the MCP SDK's
    # get_default_environment() by default, unlike APPDATA/LOCALAPPDATA.
    "PROGRAMDATA",
]


def _server_environment() -> dict[str, str]:
    env = get_default_environment()
    for key in _DESKTOP_SESSION_ENV_VARS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    return env


class MCPManager:
    def __init__(self,
                 config_path: Path = DEFAULT_CONFIG_PATH) -> None:

        self._config_path = config_path
        self._sessions_by_tool: dict[str, ClientSession] = {}
        self.tool_schemas: list[dict] = []
        # server name -> the tool names it advertised, filled in as each
        # server finishes its handshake.
        self.connected_servers: dict[str, list[str]] = {}
        self._server_tasks: list[asyncio.Task] = []
        self._shutdown = asyncio.Event()

    async def _run_server(
        self,
        server_name: str,
        server_conf: dict,
        ready: asyncio.Event,
        errors: dict[str, BaseException],
    ) -> None:
        try:
            script_path = REPO_ROOT / server_conf["script"]
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(script_path)],
                env=_server_environment(),
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()

                    tools = await session.list_tools()
                    for tool in tools.tools:
                        self._sessions_by_tool[tool.name] = session
                        self.tool_schemas.append(
                            {
                                "name": tool.name,
                                "description": tool.description or "",
                                "input_schema": tool.input_schema,
                            }
                        )
                    self.connected_servers[server_name] = [t.name for t in tools.tools]
                    logger.info(
                        "mcp_server_connected",
                        server=server_name,
                        tools=self.connected_servers[server_name],
                    )
                    ready.set()
                    await self._shutdown.wait()
        except Exception as exc:
            errors[server_name] = exc
            ready.set()
            raise

    async def __aenter__(self) -> "MCPManager":
        config = yaml.safe_load(self._config_path.read_text())
        ready_events: dict[str, asyncio.Event] = {}
        errors: dict[str, BaseException] = {}
        for server_name, server_conf in config.get("servers", {}).items():
            ready = asyncio.Event()
            ready_events[server_name] = ready
            task = asyncio.create_task(
                self._run_server(server_name, server_conf, ready, errors)
            )
            self._server_tasks.append(task)

        await asyncio.gather(*(event.wait() for event in ready_events.values()))

        if errors:
            await self.__aexit__(None, None, None)
            raise next(iter(errors.values()))
        return self # add 

    async def __aexit__(self, *exc_info) -> None:
        self._shutdown.set()
        results = await asyncio.gather(*self._server_tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.warning("mcp_server_shutdown_error", error=str(result))

    async def call_tool(self, name: str, arguments: dict) -> str:
        session = self._sessions_by_tool.get(name)
        if session is None:
            raise ValueError(f"No connected MCP server exposes tool '{name}'")
        result = await session.call_tool(name, arguments)
        return "\n".join(
            block.text for block in result.content if hasattr(block, "text")
        )
