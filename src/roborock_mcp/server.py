"""stdio MCP server for Roborock vacuums.

The official MCP Python SDK renamed FastMCP to MCPServer in mcp 2.x. This module
keeps the FastMCP name as an alias so the entry point still reads as FastMCP.
"""

from __future__ import annotations

from mcp.server import MCPServer as FastMCP

from roborock_mcp import __version__


def build_server() -> FastMCP:
    """Create the Roborock MCP server without starting a transport."""
    return FastMCP(
        "roborock",
        instructions="Control Roborock robot vacuums.",
        version=__version__,
    )


def main() -> None:
    """Run the server over stdio. stdout is the MCP stream; logs go to stderr."""
    build_server().run(transport="stdio")
