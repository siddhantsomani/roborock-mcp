"""Plugin files and the installed console script."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from mcp import Client, StdioServerParameters


def test_readme_covers_install_auth_mock_and_review() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")
    assert "uvx --from git+https://github.com/siddhantsomani/roborock-mcp roborock-mcp-server" in readme
    assert "ROBOROCK_MOCK=1" in readme
    assert "424242" in readme
    assert "roborock_request_login_code" in readme
    assert "Cursor Marketplace reviewers" in readme
    assert "Privacy & Data Handling" in readme
    assert "no telemetry" in readme


def test_cursor_plugin_manifest_and_mcp_config() -> None:
    plugin = json.loads(Path(".cursor-plugin/plugin.json").read_text(encoding="utf-8"))
    assert plugin["name"] == "roborock-mcp-server"
    assert plugin["description"] == "Control and monitor Roborock robot vacuums via MCP."
    assert plugin["version"] == "0.1.0"
    assert plugin["author"] == {"name": "Siddhant Somani"}
    assert plugin["homepage"] == "https://github.com/siddhantsomani/roborock-mcp"
    assert plugin["repository"] == "https://github.com/siddhantsomani/roborock-mcp"
    assert plugin["license"] == "MIT"
    assert plugin["logo"] == "assets/logo.svg"
    assert "displayName" not in plugin
    logo = Path(plugin["logo"])
    assert logo.is_file()
    assert logo.suffix == ".svg"

    mcp = json.loads(Path("mcp.json").read_text(encoding="utf-8"))
    server = mcp["mcpServers"]["roborock"]
    assert server["command"] == "uvx"
    assert server["args"] == [
        "--from",
        "git+https://github.com/siddhantsomani/roborock-mcp",
        "roborock-mcp-server",
    ]


def test_plugin_manifest_points_at_the_stdio_launch() -> None:
    launch = json.loads(Path(".mcp.json").read_text(encoding="utf-8"))
    server = launch["mcpServers"]["roborock"]
    assert server["command"] == "uvx"
    assert server["args"] == [
        "--from",
        "git+https://github.com/siddhantsomani/roborock-mcp-server",
        "roborock-mcp-server",
    ]

    skill = Path("skills/roborock/SKILL.md").read_text(encoding="utf-8")
    assert "424242" in skill
    assert "Confirm with the user before" in skill
    assert "local_key" in skill

    logo = Path("assets/logo.svg").read_text(encoding="utf-8")
    assert 'viewBox="0 0 512 512"' in logo
    assert 'width="512"' in logo
    assert 'height="512"' in logo
    assert "<rect" in logo
    assert "fill=" in logo


async def test_installed_entry_point_boots_over_stdio(tmp_path: Path) -> None:
    script = shutil.which("roborock-mcp-server")
    assert script, "roborock-mcp-server is not on PATH; install the package before this test"
    session = tmp_path / "session.json"
    params = StdioServerParameters(
        command=script,
        args=[],
        env={
            "ROBOROCK_MOCK": "1",
            "ROBOROCK_SESSION_PATH": str(session),
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
        },
    )
    async with Client(params, mode="legacy") as client:
        info = client.server_info
        assert info is not None
        assert info.name == "roborock"
        assert client.protocol_version
        listed = await client.list_tools()
        names = {tool.name for tool in listed.tools}
        assert "roborock_complete_login" in names
        assert "list_devices" in names
        assert "return_to_dock" in names
