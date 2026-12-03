# Agent notes

## Language

Write every tool name, tool description, error message, docstring, comment, the README, and `skills/roborock/SKILL.md` in clear English.

## Package name

The distribution, console script, and repository are `roborock-mcp-server` (`https://github.com/siddhantsomani/roborock-mcp-server`). An unrelated package already owns the name `roborock-mcp` on PyPI. Launch with:

```bash
uvx --from git+https://github.com/siddhantsomani/roborock-mcp-server roborock-mcp-server
```

Keep the import path `src/roborock_mcp`. Keep session files at `~/.roborock-mcp/session.json` unless `ROBOROCK_SESSION_PATH` is set. Keep environment variables `ROBOROCK_MOCK` and `ROBOROCK_SESSION_PATH`. Tool names stay as they are (`roborock_request_login_code`, `roborock_complete_login`, and the rest).

## Architecture

- `src/roborock_mcp/` is the stdio MCP server. `server.py` builds it, `tools.py` registers the tools, `devices.py` picks the backend, and `live.py` talks to Roborock. Result payloads shared by the live and mock backends are built in `present.py`.
- `ROBOROCK_MOCK=1` uses the in-memory simulator in `mock.py`. It makes no network calls. The mock login code is `424242`.
- Sign-in is an in-chat email code. Call `roborock_request_login_code`, then `roborock_complete_login`. Roborock has no public OAuth.

## Contributing

Open small, focused pull requests.

Before you open one, run:

```bash
ruff check .
ruff format --check .
pytest
```

Never commit credentials or session files.
