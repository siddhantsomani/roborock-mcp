"""Plugin files and the installed console script."""

from __future__ import annotations

import json
import os
import shutil
import sys
from importlib.metadata import version
from pathlib import Path

from mcp import Client, StdioServerParameters

import roborock_mcp
from tests.helpers import ROOT

LIVE_REPO = "https://github.com/siddhantsomani/roborock-mcp"
DEAD_REPO = "siddhantsomani/roborock-mcp-server"
UVX_ARGS = ["--from", f"git+{LIVE_REPO}", "roborock-mcp-server"]
PRIVACY = (
    "The server runs locally on your machine. "
    "It stores credentials only in `~/.roborock-mcp/session.json` (file mode `0600`), "
    "or in the path set by `ROBOROCK_SESSION_PATH`. "
    "It communicates only with Roborock's API. "
    "It collects no telemetry and sends no data to third parties."
)


def _stdio_server(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    server = payload["mcpServers"]["roborock"]
    assert server["command"] == "uvx"
    assert server["args"] == UVX_ARGS
    return server


def test_readme_covers_install_auth_mock_and_review() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "uvx --from git+https://github.com/siddhantsomani/roborock-mcp roborock-mcp-server" in readme
    assert "ROBOROCK_MOCK=1" in readme
    assert "424242" in readme
    assert "roborock_request_login_code" in readme
    assert "Cursor Marketplace reviewers" in readme
    assert "Privacy & Data Handling" in readme
    assert "no telemetry" in readme


def test_cursor_plugin_manifest_and_mcp_config() -> None:
    plugin = json.loads((ROOT / ".cursor-plugin/plugin.json").read_text(encoding="utf-8"))
    assert plugin["name"] == "roborock-mcp-server"
    assert plugin["description"] == "Control and monitor Roborock robot vacuums via MCP."
    assert plugin["version"] == "0.1.0"
    assert plugin["author"] == {"name": "Siddhant Somani"}
    assert plugin["homepage"] == "https://github.com/siddhantsomani/roborock-mcp"
    assert plugin["repository"] == "https://github.com/siddhantsomani/roborock-mcp"
    assert plugin["license"] == "MIT"
    assert plugin["logo"] == "assets/logo.svg"
    assert "displayName" not in plugin
    logo = ROOT / plugin["logo"]
    assert logo.is_file()
    assert logo.suffix == ".svg"

    assert _stdio_server(ROOT / "mcp.json") == _stdio_server(ROOT / ".mcp.json")


def test_one_version_everywhere() -> None:
    plugin = json.loads((ROOT / ".cursor-plugin/plugin.json").read_text(encoding="utf-8"))
    assert version("roborock-mcp-server") == roborock_mcp.__version__ == plugin["version"]


def test_docs_name_the_live_repository() -> None:
    for relative in ("README.md", "AGENTS.md", "skills/roborock/SKILL.md"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert DEAD_REPO not in text
        assert LIVE_REPO in text
        assert PRIVACY in text
        assert "ROBOROCK_MOCK=1" in text
        assert "424242" in text

    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert DEAD_REPO not in project
    assert f'Homepage = "{LIVE_REPO}"' in project
    assert f'Repository = "{LIVE_REPO}"' in project
    assert f'Issues = "{LIVE_REPO}/issues"' in project


def test_plugin_manifest_points_at_the_stdio_launch() -> None:
    assert _stdio_server(ROOT / ".mcp.json")["args"][1] == f"git+{LIVE_REPO}"

    skill = (ROOT / "skills/roborock/SKILL.md").read_text(encoding="utf-8")
    assert "424242" in skill
    assert "Confirm with the user before" in skill
    assert "local_key" in skill

    logo = (ROOT / "assets/logo.svg").read_text(encoding="utf-8")
    assert 'viewBox="0 0 512 512"' in logo
    assert 'width="512"' in logo
    assert 'height="512"' in logo
    assert "<rect" in logo
    assert "fill=" in logo


def _console_script() -> str | None:
    """Find the installed command, even when the virtualenv is not activated."""
    beside_python = Path(sys.executable).with_name("roborock-mcp-server")
    if beside_python.is_file():
        return str(beside_python)
    return shutil.which("roborock-mcp-server")


async def test_installed_entry_point_boots_over_stdio(tmp_path: Path) -> None:
    script = _console_script()
    assert script, "roborock-mcp-server is not installed; run pip install -e . before this test"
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
