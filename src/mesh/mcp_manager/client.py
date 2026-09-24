import asyncio
import importlib
import os
from pathlib import Path

import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client import Client
from mcp.client.stdio import get_default_environment, stdio_client
from mcp.shared.exceptions import MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mesh.config import settings
from mesh.logging import LOG_DIR, get_logger
from mesh.paths import ensure_dir, is_frozen, resource_dir
from mesh.mcp_manager.remote import google_bearer_auth
from mesh.mcp_manager.setup import requirements_for
from mesh.storage import toolprefs

logger = get_logger(__name__)

# Ships with the app and is only ever read, so it is a bundled resource.
DEFAULT_CONFIG_PATH = resource_dir() / "config" / "mcp_servers.yaml"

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

# Appended to the description of any tool listed under a server's
# `confirm_tools`. Mesh's own servers say this in their descriptions
# already; third-party servers don't, and the system prompt relies on
# the description to know which tools need an explicit yes first.
_CONFIRM_SUFFIX = (
    " This tool creates or modifies persistent state: describe what you're "
    "about to do and get an explicit yes from the user before calling it."
)


def _describe_error(exc: BaseException) -> str:
    """The SDK wraps transport failures in an ExceptionGroup, whose str()
    is just "unhandled errors in a TaskGroup" - dig out the leaf errors,
    and for HTTP errors include the response body, which is where Google
    puts the actual reason (API not enabled, wrong scope, ...)."""
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(_describe_error(e) for e in exc.exceptions)
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            body = " ".join(response.text.split())[:400]
        except Exception:  # noqa: BLE001 - body may be unread/streamed
            body = ""
        return f"{exc} | {body}" if body else str(exc)
    return str(exc)


def _server_environment() -> dict[str, str]:
    env = get_default_environment()
    for key in _DESKTOP_SESSION_ENV_VARS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    return env


class MCPManager:
    """
    Connects to every server in config/mcp_servers.yaml. An entry is one of:

      name:
        script: mcp_servers/name/server.py     # one of Mesh's own servers

      name:
        command: npx                           # any third-party stdio server
        args: [-y, some-mcp-server, ~/Documents]
        env: {SOME_VAR: value}                 # optional

      name:
        url: https://host/mcp/v1               # remote Streamable HTTP
        auth: google                           # optional; see remote.py
        google_service: calendar               # which OAuth preset (default: name)
        scopes: [...]                          # optional override

    Either kind may also set:
        tools: [a, b]            # expose only these tools to the model
        confirm_tools: [a]       # append the confirm-before-mutating note

    Mesh's own (script:) servers run in-process; third-party ones keep their
    own process.

    A third-party server failing - login declined, API not enabled, node
    missing, network down - is logged and skipped so the rest of Mesh still
    comes up. One of Mesh's own failing is a bug, so in a checkout it is fatal
    and loud. In a packaged build it is downgraded to the same skip: a bug in
    one server must not leave a shipped app unable to launch at all.
    """

    def __init__(self,
                 config_path: Path = DEFAULT_CONFIG_PATH) -> None:

        self._config_path = config_path
        self._sessions_by_tool: dict[str, ClientSession] = {}
        self._all_sessions_by_tool: dict[str, ClientSession] = {}
        # every allowlisted tool; tool_schemas drops the ones switched off
        self._schemas: list[dict] = []
        # server name -> the tool names it advertised, filled in as each
        # server finishes its handshake.
        self.connected_servers: dict[str, list[str]] = {}
        # Everything each server advertised, allowlisted or not, for the
        # console's tools page: [{name, description, enabled}].
        self.server_tools: dict[str, list[dict]] = {}
        # Config order and kind ("mesh" / "stdio" / "remote") per server.
        self.server_kinds: dict[str, str] = {}
        # Remote servers deliberately not started (settings.mcp_skip_remote,
        # e.g. in CI where there's no one to complete an OAuth login).
        self.skipped_servers: list[str] = []
        # Remote servers that were attempted but couldn't connect -> reason.
        self.failed_servers: dict[str, str] = {}
        self._server_tasks: list[asyncio.Task] = []
        self._shutdown = asyncio.Event()

    async def _register_tools(
        self, server_name: str, server_conf: dict, session: ClientSession
    ) -> None:
        tools = await session.list_tools()
        allowed = server_conf.get("tools")
        confirm = set(server_conf.get("confirm_tools") or [])

        names: list[str] = []
        advertised: list[dict] = []
        for tool in tools.tools:
            enabled = allowed is None or tool.name in allowed
            advertised.append(
                {"name": tool.name, "description": tool.description or "", "enabled": enabled}
            )
            self._all_sessions_by_tool[tool.name] = session
            if not enabled:
                continue
            description = tool.description or ""
            if tool.name in confirm:
                description += _CONFIRM_SUFFIX
            self._sessions_by_tool[tool.name] = session
            self._schemas.append(
                {
                    "name": tool.name,
                    "description": description,
                    "input_schema": tool.input_schema,
                }
            )
            names.append(tool.name)

        self.connected_servers[server_name] = names
        self.server_tools[server_name] = advertised
        logger.info("mcp_server_connected", server=server_name, tools=names)

    async def _run_stdio(
        self, server_name: str, server_conf: dict, ready: asyncio.Event
    ) -> None:
        env = _server_environment()
        env.update({k: str(v) for k, v in (server_conf.get("env") or {}).items()})
        # Third-party stdio servers only (npx/uvx/docker/a binary); Mesh's own
        # run in-process. Args get ~ and $VAR expansion so the committed yaml
        # can say "~/Documents" instead of a path specific to one machine.
        command = server_conf["command"]
        args = [
            os.path.expandvars(os.path.expanduser(str(arg)))
            for arg in (server_conf.get("args") or [])
        ]
        params = StdioServerParameters(command=command, args=args, env=env)
        # The SDK sends a server's stderr to ours by default, where it's
        # lost among everything else. A file per server means a server
        # that dies before the handshake leaves its reason somewhere.
        stderr_path = LOG_DIR / f"mcp_{server_name}.stderr.log"
        ensure_dir(LOG_DIR)
        with stderr_path.open("a", encoding="utf-8", errors="replace") as errlog:
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await self._register_tools(server_name, server_conf, session)
                    ready.set()
                    await self._shutdown.wait()

    async def _run_inprocess(
        self, server_name: str, server_conf: dict, ready: asyncio.Event
    ) -> None:
        """Run one of Mesh's own servers inside this process.

        The SDK's Client() speaks to a server object directly - no pipes, no
        JSON-RPC framing - and hands back a real ClientSession, so everything
        downstream (_register_tools, call_tool, tool_schemas) is unchanged.

        This replaces spawning `sys.executable <script>`, which cannot work in
        a frozen build: sys.executable is the app itself there, so each spawn
        would relaunch the whole of Mesh.
        """
        # Derived from the script path rather than the server name so the two
        # cannot drift, and so a directory name is never assumed importable.
        module_name = server_conf["script"].removesuffix(".py").replace("/", ".")
        module = importlib.import_module(module_name)

        try:
            async with Client(module.mcp) as client:
                await self._register_tools(server_name, server_conf, client.session)
                ready.set()
                await self._shutdown.wait()
        finally:
            # A subprocess exiting used to release whatever the server held
            # open - background threads, sockets, mDNS browsers. In-process
            # nothing does, so servers expose shutdown() to clean up.
            shutdown = getattr(module, "shutdown", None)
            if shutdown is not None:
                try:
                    shutdown()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "mcp_server_shutdown_failed", server=server_name, error=str(exc)
                    )

    async def _run_remote(
        self, server_name: str, server_conf: dict, ready: asyncio.Event
    ) -> None:
        auth = None
        if server_conf.get("auth") == "google":
            auth = await google_bearer_auth(
                server_conf.get("google_service", server_name),
                server_conf.get("scopes"),
            )
        elif server_conf.get("auth"):
            raise ValueError(f"Unsupported auth '{server_conf['auth']}' for server '{server_name}'")

        async with create_mcp_http_client(auth=auth) as http:
            async with streamable_http_client(server_conf["url"], http_client=http) as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await self._register_tools(server_name, server_conf, session)
                    ready.set()
                    await self._shutdown.wait()

    async def _run_server(
        self,
        server_name: str,
        server_conf: dict,
        ready: asyncio.Event,
        errors: dict[str, BaseException],
    ) -> None:
        remote = "url" in server_conf
        third_party = remote or "command" in server_conf
        try:
            if remote:
                await self._run_remote(server_name, server_conf, ready)
            elif third_party:
                await self._run_stdio(server_name, server_conf, ready)
            else:
                await self._run_inprocess(server_name, server_conf, ready)
        except BaseException as exc:
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                raise
            # A third-party server failing is never Mesh's code (login
            # declined, API disabled, npx/node missing), so it has always been
            # survivable. One of Mesh's own failing is a bug - worth failing
            # loudly on in a checkout, but in a shipped app it would mean one
            # broken server makes the whole product unlaunchable, with no way
            # for the user to work around it. So degrade there instead.
            if not ready.is_set() and (third_party or is_frozen()):
                reason = _describe_error(exc)
                self.failed_servers[server_name] = reason
                logger.warning(
                    "mcp_server_unavailable",
                    server=server_name,
                    error=reason,
                    # In-process failures have no stderr file to point at, so
                    # the traceback has to land in the log itself.
                    exc_info=not third_party,
                )
                # Say it where the person running Mesh will actually see it.
                where = (
                    f" (see logs/mcp_{server_name}.stderr.log)" if third_party else ""
                )
                print(
                    f"[mesh] MCP server '{server_name}' is unavailable this session: "
                    f"{reason}{where}"
                )
                ready.set()
                return
            errors[server_name] = exc
            ready.set()
            raise

    async def __aenter__(self) -> "MCPManager":
        config = yaml.safe_load(self._config_path.read_text())
        ready_events: dict[str, asyncio.Event] = {}
        errors: dict[str, BaseException] = {}
        for server_name, server_conf in config.get("servers", {}).items():
            self.server_kinds[server_name] = (
                "remote" if "url" in server_conf else "stdio" if "command" in server_conf else "mesh"
            )
            if "url" in server_conf and settings.mcp_skip_remote:
                self.skipped_servers.append(server_name)
                logger.info("mcp_server_skipped", server=server_name, reason="mcp_skip_remote")
                continue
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
        return self

    async def __aexit__(self, *exc_info) -> None:
        self._shutdown.set()
        results = await asyncio.gather(*self._server_tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.warning("mcp_server_shutdown_error", error=str(result))

    @property
    def tool_schemas(self) -> list[dict]:
        off = toolprefs.disabled()
        return [schema for schema in self._schemas if schema["name"] not in off]

    def status_report(self) -> list[dict]:
        """
        One entry per configured server, in config order, for the
        console's tools page. status is one of:
          ready        connected, and everything it needs is in place
          needs_setup  missing a key, a sign-in, a program (see requirements)
          unavailable  tried to start and couldn't (see reason)
          off          deliberately not started this session
        Each tool carries `enabled` (the yaml allowlist) and `on` (the
        user's toggle); the model sees it only when both hold.
        """
        off = toolprefs.disabled()
        report = []
        for name, kind in self.server_kinds.items():
            requirements = [
                {"label": r.label, "satisfied": r.satisfied, "hint": r.hint}
                for r in requirements_for(name)
            ]
            missing = [r for r in requirements if not r["satisfied"]]
            if name in self.skipped_servers:
                status, reason = "off", "Remote servers are skipped this session (MCP_SKIP_REMOTE)."
            elif missing:
                # Ahead of failed: a server missing a program fails with a bare
                # ENOENT, and the requirement's hint is the useful half.
                status, reason = "needs_setup", None
            elif name in self.failed_servers:
                status, reason = "unavailable", self.failed_servers[name]
            else:
                status, reason = "ready", None
            report.append(
                {
                    "name": name,
                    "kind": kind,
                    "status": status,
                    "reason": reason,
                    "requirements": requirements,
                    "tools": [
                        {**tool, "on": tool["name"] not in off}
                        for tool in self.server_tools.get(name, [])
                    ],
                }
            )
        return report

    async def call_tool(self, name: str, arguments: dict, hidden: bool = False) -> str:
        session = (self._all_sessions_by_tool if hidden else self._sessions_by_tool).get(name)
        if session is None:
            raise ValueError(f"No connected MCP server exposes tool '{name}'")
        if not hidden and name in toolprefs.disabled():
            # the model can still name a tool it saw earlier in the conversation
            return f"The {name} tool is switched off in Mesh's settings."
        try:
            result = await session.call_tool(name, arguments)
        except MCPError as exc:
            # Mesh's own servers return failures as text; third-party ones
            # may answer with a JSON-RPC error instead. Hand it to the
            # model as a result so it can tell the user, rather than
            # letting it abort the whole turn.
            detail = exc.data if isinstance(exc.data, str) and exc.data else str(exc)
            logger.warning("mcp_tool_error", tool=name, error=detail)
            return f"The {name} tool returned an error: {detail}"
        return "\n".join(
            block.text for block in result.content if hasattr(block, "text")
        )
