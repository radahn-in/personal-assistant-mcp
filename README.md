# personal-assistant-mcp

An MCP server that gives Claude a task list, a calendar and an Obsidian-style
vault of notes. Data lives in `data/` (not tracked).

![The HUD: tasks, calendar, recent activity and the vault graph.](https://hackandhost.dev/blog/jarvis-hud.png)

## Write-up

How it was built, and why it works the way it does, is written up on
[hackandhost.dev](https://hackandhost.dev):

1. [A personal assistant MCP server in Python](https://hackandhost.dev/blog/personal-assistant-mcp-server/)
2. [Confirmations the model can't skip](https://hackandhost.dev/blog/jarvis-part-2-confirmations-the-model-cant-skip/)
3. [Talking to it, and talking over it](https://hackandhost.dev/blog/jarvis-part-3-talking-to-it/)

## Run it

```sh
uv sync                    # add --extra voice for the Agent SDK client
claude                     # picks up .mcp.json; approve the server once
```

`.mcp.json` starts the server with `uv run python server.py`.

## Tools

| Area     | Tools                                                                                                           |
| -------- | --------------------------------------------------------------------------------------------------------------- |
| Tasks    | `create_task`, `get_tasks`, `mark_task_done`, `remove_task`                                                     |
| Calendar | `create_event`, `get_events`, `edit_event` (title/notes), `reschedule_event`, `remove_event`                    |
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

## Voice client

```sh
uv sync --extra voice
uv run python voice/test_client.py "delete my task called Test task"
```

The voice client runs the model through the Claude Agent SDK, which signs in
with your Claude login. Its usage counts against the same limit as the rest
of your Claude use. The SDK can't pass the server's confirmation questions
back, so the client opens its own connection to the server
(`voice/passthrough.py`). It copies the server's tools at startup and offers
them to the model under the same `mcp__personal-assistant__*` names.

When a delete or reschedule needs your OK, the question comes to this
terminal:

![The terminal asking "Permanently delete this? [y/N]" for a task.](https://hackandhost.dev/blog/jarvis-terminal-confirm.png)

Only `y` or `yes` (any case, surrounding spaces allowed) counts as yes.
Anything else counts as no, and so do end of input (Ctrl-D), an error, an
unfamiliar question, or no answer within 60 seconds (`voice/confirm.py`).
The task title is shown escaped on one quoted line, so a title can't pose
as the prompt.

The model can only reach those pass-through tools. The client turns off
Claude Code's built-in tools (Bash, Write, Edit and the rest), loads no
settings files, and doesn't load the server a second time from `.mcp.json`
(`build_options` in `voice/test_client.py`).

Two tests start Claude Code for real and are skipped by default. Run them
with `uv run pytest -m live -v -s`.

## Voice HUD

```sh
uv sync --extra voice      # add --extra voice-gpu for the GPU libraries
uv run python -m voice.service
```

Then open `http://localhost:8420` (not `127.0.0.1`, which redirects there).
Hold the mic button or Space to talk, or switch on continuous mode. Only the
HUD page on this machine may start a turn.

![The voice panel after two spoken questions, with what Whisper heard, the replies and a timing line for each turn.](https://hackandhost.dev/blog/jarvis-voice-panel.png)

Spoken clips are transcribed on this machine with faster-whisper. The model
downloads once, on first use (about 1.5 GB). `VOICE_STT_DEVICE` picks the
device: `auto` (default), `cuda` or `cpu`. With `auto`, a GPU that won't load
falls back to the CPU and the service prints
`GPU speech-to-text unavailable (...); using CPU`.

Replies are spoken only with voices that run on your machine (`localService`
in the browser). If there are none, replies are shown but not spoken.

### Confirming in the HUD

Delete and reschedule questions appear as a popup in the HUD and in the
terminal running `voice.service`; whichever you answer first decides.

![The HUD popup asking to delete a task, with the seconds left, No and a red "Yes, delete it".](https://hackandhost.dev/blog/jarvis-hud-confirm-popup.png)

Yes needs a mouse click on the popup, or `y` in the terminal. Escape,
closing the tab, a dropped connection, Ctrl-D at the terminal, or no answer
within 60 seconds all count as no. Each answer is written to the audit log
with where it came from: terminal, HUD, timeout or dropped connection.

Only a person at the HUD may answer through the popup's route
(`/api/voice/confirm/{id}/answer`). The Origin check stops other websites,
but not programs on this machine, so no script, test or agent should ever
post to it.

The speech tests in `tests/test_voice_live.py` need two clips recorded first;
see `tests/fixtures/README.md`.

## Settings

| Variable           | Default | What it does                                                                                |
| ------------------ | ------- | ------------------------------------------------------------------------------------------- |
| `PA_DATA_DIR`      | `data/` | Where tasks, calendar, vault and audit log live. Point test runs at a scratch folder.       |
| `VOICE_PORT`       | `8420`  | The voice service's port. Use another one for test runs, so they don't clash with your HUD. |
| `VOICE_STT_DEVICE` | `auto`  | Speech-to-text device: `auto`, `cuda` or `cpu`.                                             |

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
