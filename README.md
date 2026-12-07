# personal-assistant-mcp

An MCP server that gives Claude a task list, a calendar and an Obsidian-style
vault of notes. Data lives in `data/` (not tracked).

## Run it

```sh
uv sync                    # add --extra voice for the Agent SDK client
claude                     # picks up .mcp.json; approve the server once
```

`.mcp.json` starts the server with `uv run python server.py`.

## Tools

| Area     | Tools |
|----------|-------|
| Tasks    | `create_task`, `get_tasks`, `mark_task_done`, `remove_task` |
| Calendar | `create_event`, `get_events`, `edit_event` (title/notes), `reschedule_event`, `remove_event` |
| Vault    | `create_note`, `get_note`, `edit_note`, `remove_note` (archives), `find_notes`, `list_all_notes`, `check_links` |

## Confirmations

`remove_task`, `remove_event` and `reschedule_event` ask **you** before they
change anything, using MCP elicitation: Claude Code shows a dialog, and the
tool only proceeds if you accept and tick the box. The model can't answer
for you. The answer isn't a tool argument, and there's no separate
"confirm" tool to call. Clients without elicitation support get an error,
and nothing is changed. See `core/confirm.py`.

Rescheduling into a time that overlaps another event is refused without
asking; resolve the clash first.

## Times

Event times are ISO 8601. Include an offset (`2026-12-09T14:00:00+01:00`);
a time without one is read as the server's local time. Everything is stored
timezone-aware.

## Tests

```sh
uv run pytest
```

The confirmation tests run the real server in-process against both protocol
styles: mid-call `elicitation/create` (2025-11-25) and `InputRequiredResult`
(2026-07-28).
