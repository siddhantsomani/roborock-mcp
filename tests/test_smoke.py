"""Package skeleton: the module imports and the stdio entry point completes the handshake."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

import roborock_mcp
from roborock_mcp.server import build_server, main


def test_package_exposes_a_version_and_entry_point() -> None:
    assert roborock_mcp.__version__ == "0.1.0"
    assert callable(main)
    assert build_server().name == "roborock"


async def test_stdio_entry_point_initializes() -> None:
    src = str(Path("src").resolve())
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "roborock_mcp"],
        env={"PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")},
    )
    async with Client(params, mode="legacy") as client:
        info = client.server_info
        assert info is not None
        assert info.name == "roborock"
        assert client.protocol_version
        listed = await client.list_tools()
        assert listed.tools is not None
