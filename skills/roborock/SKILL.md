---
name: roborock
description: Control a Roborock robot vacuum through the Roborock MCP tools. Use when the user wants to start or stop a clean, clean specific rooms, check battery or consumables, send the vacuum to the dock, or sign in to a Roborock account.
---

# Roborock vacuum

The server package is `roborock-mcp-server`. The repository is `https://github.com/siddhantsomani/roborock-mcp`. It is not the unrelated `roborock-mcp` package on PyPI.

The server runs locally on your machine. It stores credentials only in `~/.roborock-mcp/session.json` (file mode `0600`), or in the path set by `ROBOROCK_SESSION_PATH`. It communicates only with Roborock's API. It collects no telemetry and sends no data to third parties.

Roborock has no public OAuth. Sign in with an email code, then call the vacuum tools. Prefer the saved session over asking the user to log in again.

## Sign in

1. Call `roborock_auth_status`. If `logged_in` is true, skip the rest of this section.
2. Ask for the email on the Roborock account. Do not ask for a password.
3. Call `roborock_request_login_code` with that email.
4. Ask the user for the 6-digit code from their inbox. In mock mode (`ROBOROCK_MOCK=1`) no email is sent; the tool result includes the reviewer code `424242`.
5. Call `roborock_complete_login` with the email and code.
6. Tell the user they are signed in. Do not read, repeat, or log the session file, tokens, or `local_key`. Those values are not in the tool result. If a result ever contains one, do not pass it on.

`roborock_logout` deletes the local session. Use it only when the user asks to sign out.

## Choose a vacuum

Call `list_devices`. If there is one vacuum, omit `device_id`. If there are several, show the names and ask which one, then pass that `device_id`. A non-`v1` protocol is listed but cannot be controlled; say so and stop.

## Safe commands

Confirm with the user before `start_clean`, `clean_rooms`, `empty_dustbin`, or `wash_mop`. Name the vacuum and, for room cleans, the rooms and repeat count.

- `get_status` for battery, state, error, fan, mop mode, and the current clean.
- `get_rooms` for names and segment ids. Pass those names or ids to `clean_rooms`. Repeat is 1–3.
- `pause_clean`, `resume_clean`, `stop_clean`, and `return_to_dock` do not need an extra confirmation beyond the user asking for that action.
- `find_me` plays a sound.
- `set_fan_power` accepts quiet, balanced, turbo, max, max_plus, or gentle (off is an alias of gentle), or a numeric code.
- `set_mop_mode` accepts water intensity (off, low, medium, high) or a route (standard, deep, deep_plus, fast).
- `get_consumables` and `get_clean_summary` are read-only.

If a tool says a dock feature is not supported, tell the user the model cannot do that. Do not retry the same command.

State names you can trust: charging, cleaning, paused, returning, docked, idle, emptying, washing, error. Quote `error` when it is present.
