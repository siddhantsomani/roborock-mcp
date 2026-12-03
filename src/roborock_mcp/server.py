"""stdio MCP server for Roborock vacuums.

The official MCP Python SDK renamed FastMCP to MCPServer in mcp 2.x. This module
keeps the FastMCP name as an alias so the entry point still reads as FastMCP.
"""

from __future__ import annotations

from mcp.server import MCPServer as FastMCP

from roborock_mcp import __version__
from roborock_mcp.redact import install_log_safety
from roborock_mcp.tools import register_tools

_INSTRUCTIONS = (
    "Control Roborock robot vacuums. Roborock has no public OAuth. "
    "Sign in with roborock_request_login_code and roborock_complete_login. "
    "Never ask for, repeat, or log passwords, session tokens, or local keys. "
    "Confirm with the user before start_clean, clean_rooms, empty_dustbin, or wash_mop. "
    "If list_devices returns more than one vacuum, pass device_id on later calls. "
    "Only V1 protocol vacuums can be controlled. Unsupported docks return an error instead of failing."
)


def build_server() -> FastMCP:
    """Create the Roborock MCP server without starting a transport."""
    install_log_safety()
    server = FastMCP(
        "roborock",
        instructions=_INSTRUCTIONS,
        version=__version__,
    )
    register_tools(server)
    return server


def main() -> None:
    """Run the server over stdio. stdout is the MCP stream; logs go to stderr."""
    build_server().run(transport="stdio")
