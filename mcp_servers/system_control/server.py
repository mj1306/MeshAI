"""
System MCP Entry
"""

from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.resolve_program_path import launch_app_by_name
from mesh.logging import configure_subprocess_logging

configure_subprocess_logging("system-control")

mcp = MCPServer("system-control")

_OPEN_APP_DESCRIPTION = (
    "Open an application on this machine by name, e.g. 'firefox' or 'vs code'."
)


@mcp.tool(description=_OPEN_APP_DESCRIPTION)
def open_app(app_name: str) -> str:
    """
    Open an application on this machine by name

    Args:
        - app_name (str): (e.g. "firefox", "vs code").

    Returns:
        - Success / Error status message (str)
    """
    error = launch_app_by_name(app_name)
    if error:
        return error
    return f"Launched '{app_name}'."


if __name__ == "__main__":
    mcp.run(transport="stdio")
