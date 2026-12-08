# Part 3: confirmations from the voice client

Date: 2026-12-08. Branch: `part3-voice-confirmations`.

## Intent

Part 2 made `remove_task`, `remove_event` and `reschedule_event` ask the
**person** before changing anything (MCP elicitation). In Claude Code that's
a dialog. The voice client (`voice/test_client.py`, Claude Agent SDK) can't
answer those questions, so deletes and reschedules from it are refused. Part 3
lets the person confirm from the voice client, without weakening part 2's
rule: **only a person can say yes.** The first way to confirm is a y/n prompt
in the terminal. Voice and HUD come later and plug into the same spot.

## What we learned (spike, 2026-12-08)

- An `Elicitation` hook registered from the SDK fires and receives the
  question and form, but Claude Code (2.1.337) deliberately drops an `accept`
  from a hook and passes on only `decline`/`cancel`. No hook can say yes.
- The SDK doesn't pass server-to-client requests (elicitation) through to
  servers it runs.
- The SDK signs in with the user's claude.ai Pro login (no API key). A direct
  Claude API loop would need a key and per-token billing.

## Approaches

1. **Own loop over the Claude API.** The client runs its own tool loop and its
   own MCP connection. Needs an API key and per-token billing; doesn't depend
   on Claude Code. *Kept as the long-term option.*
2. **Pass-through under the Agent SDK. Chosen.** The client keeps the Agent
   SDK for the model (Pro login) and opens its own MCP connection to the real
   server. It offers that server's tools to the model through an in-process SDK
   tool server, and forwards each call. The server's confirmation question
   comes back on *our* connection, to our code, never through Claude Code.
3. **Leave deletes refused** and build audio first. Rejected: blocks the
   roadmap on an SDK change that may never come.

Trade-off accepted: Claude Code no longer enforces "only a person can say
yes" for this path. Our client code does, so the fail-closed tests below are
the main safety net. Pro usage is shared with the rest of the user's Claude
use (same five-hour limit).

## Goals

- Delete/reschedule from the voice client works after a person says yes in
  the terminal.
- No answer, timeout, error, unexpected form or anything except an explicit yes
  means **no**, and nothing changes.
- The model can reach only the pass-through tools: no Bash, Write, Edit or
  any other route to `data/`.

## Non-goals

Audio, STT, TTS, the HUD card, spoken confirmation, phone approval, Option 1.

## Anti-goals (failure even if it "works")

- Any code path that answers yes without a person (an auto-accept, a default
  of yes, a model-supplied argument).
- The model able to change `data/` without calling the server's tools.
- A late "yes" (after Claude Code gave up on the call) that still deletes.

## Design

### Pieces

- **`voice/confirm.py`: who answers.**
  - `Confirmer`: `async (message: str, prompt_line: str) -> bool`, where
    `message` is the server's question and `prompt_line` is the fixed y/N
    line for that kind of change. The one plug-in point;
    terminal now, voice/HUD later.
  - `TerminalConfirmer`: shows the question and reads one line. The answer
    is yes only if, after stripping surrounding whitespace and ignoring case,
    it is `y` or `yes` (so `Y`, ` yes `, `YES` count). Anything else (empty
    line, `n`, `yep`) is no. A closed input stream or a read error (Ctrl-D,
    stdin closed, EOF) is no.
  - **What's on screen.** The model writes task and event titles, so a title
    must never be able to pose as the prompt (e.g. `x" - type y to keep it`).
    The client prints, in this order: a fixed header line of its own
    (`Confirmation requested by personal-assistant:`); the server's message
    as one quoted line, with newlines, control characters and terminal escape
    sequences escaped so it can't fake a new line or colour; then its **own
    fixed prompt**, chosen from the form's field title, which the server sets
    and the model can't touch: `Yes, delete it` → `Permanently delete this? [y/N]`,
    `Yes, move it` → `Move this event to the new time? [y/N]`, anything else
    → `Allow this change? [y/N]`. The prompt line is the last and most
    prominent thing shown; the title is never the prompt.
  - `fail_closed(confirmer, timeout)` builds the MCP `elicitation_callback`.
    It returns `accept` with `{"confirm": true}` **only** if the form is
    part 2's confirmation form and the confirmer
    returned `True` (the bool, `is True`) within `timeout`. Every other outcome
    (exception, timeout, cancellation, `False`, a truthy non-bool, an
    unknown form or URL mode) returns `decline`/`cancel`. Cancellation
    still propagates after the prompt is closed.
  - **Recognising the form by its schema, never its message.** The message
    contains a model-written title, so it's never parsed. The form counts as
    part 2's only if its `requested_schema` has exactly one property, named
    `confirm`, of `"type": "boolean"`, and `required == ["confirm"]`. Titles
    and descriptions on the field are ignored for this check (they only pick
    the fixed prompt line above).
- **`voice/passthrough.py`: the pass-through.**
  - Opens an `mcp.client.Client` to the real server with
    `elicitation_callback=fail_closed(...)`. Production: `StdioServerParameters`
    (`uv run --directory <repo> python server.py`). Tests: the in-process
    `server.mcp`. The client target is a parameter.
  - At startup, calls `list_tools` and builds one SDK tool per server tool,
    copying **name, description and input schema** as-is (raw JSON schema
    dict). Nothing is written out by hand, so the list can't drift.
  - Each handler forwards `call_tool(name, args)` and returns the content
    and `is_error` unchanged. `structured_content` isn't forwarded: the SDK's
    in-process server (`create_sdk_mcp_server`, 0.2.190) keeps only `content`
    and `is_error`. Nothing is lost, because the server also sends every
    structured result as text, one JSON block per item;
    `test_structured_results_reach_the_model_as_text` fails if that stops
    being true.
  - The SDK server is named `personal-assistant`, so the model sees the same
    `mcp__personal-assistant__*` names it sees in Claude Code.
- **`voice/test_client.py`: options locked down.**
  - `mcp_servers={"personal-assistant": <sdk server>}` and
    `strict_mcp_config=True`: the real server isn't loaded a second time from
    `.mcp.json`, user settings or plugins.
  - `setting_sources=[]`: no user/project settings, hooks or permissions
    leak in.
  - `tools=[]` (no built-in tools), `allowed_tools=["mcp__personal-assistant__*"]`,
    `disallowed_tools=["Bash", "Write", "Edit", "NotebookEdit", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task", "Agent"]`
    as a second fence.
  - `env={"MCP_TOOL_TIMEOUT": <ms>}` set explicitly, longer than the
    confirm timeout (see below).
  - The client's prompt becomes something that exercises a delete (e.g. ask
    which task to remove), and the transcript prints as today.

### Timeouts and Claude Code giving up

While the person is answering, Claude Code waits on the in-process tool call.

- The confirm timeout (default **60 s**) is shorter than `MCP_TOOL_TIMEOUT`
  (set to **180 s**), so normally our side says no first and the tool returns
  a normal "not deleted" result.
- **To verify, not assume:** the 180 s figure only matters if
  `MCP_TOOL_TIMEOUT` actually applies to in-process SDK tools, not only to
  external MCP servers. Live test 8 checks this. If it doesn't apply (or a
  different, shorter limit does), record what does apply here and in the PR,
  and treat the cancellation path below as the normal path, not a backstop;
  test 4 already covers it either way.
- Backstop: if Claude Code cancels the call anyway, the cancellation reaches
  the handler. The forwarded `call_tool` is cancelled, and the pending prompt
  ends as **no**. A yes typed after that is ignored, and nothing is deleted after
  the fact.

## Tests (no model calls; in-process server; temp data dir)

1. **Tools copied, not hand-written.** The pass-through's tool names,
   descriptions and schemas equal the real server's `list_tools`.
2. **Yes deletes.** Confirmer returns `True` → task deleted, via both
   protocol styles (`legacy`, `2026-07-28`) as in `tests/test_confirmations.py`.
3. **Fail-closed matrix** (each: task still exists, result says not
   deleted): confirmer returns `False`; raises; hangs past the timeout;
   returns a truthy non-bool (`"yes"`, `1`); the form isn't the expected
   one (extra property, wrong type, different name, not required, URL mode).
   Same for `remove_event` and `reschedule_event` (yes and one no).
4. **Claude Code gives up.** Start `remove_task` through the handler with a
   confirmer that blocks; cancel the handler mid-prompt; then release the
   confirmer with `True`. Task still exists, and no later call deletes it.
5. **Terminal parsing.** `y`, `Y`, `yes`, `YES`, ` yes ` → yes; `""`, `n`,
   `yep`, `y es` → no; EOF (Ctrl-D) and a read error → no.
5a. **Terminal display.** A title containing `"`, a newline, `\r` and an ANSI
   escape is printed escaped on one quoted line; the fixed prompt line comes
   last and matches the form's field title (delete, move, other).
6. **Locked-down options (always runs, free).** A unit test on the options
   the client builds, with no Claude Code started: `tools == []`; every
   `allowed_tools` entry starts with `mcp__personal-assistant__`; the
   `disallowed_tools` list is set and includes Bash, Write and Edit;
   `setting_sources == []`; `strict_mcp_config` is true; `mcp_servers` holds
   only the pass-through server; `MCP_TOOL_TIMEOUT` is set and exceeds the
   confirm timeout. Catches most regressions without Pro usage.
7. **The model can't reach anything else (live, opt-in).** Start the SDK
   client and list the tools the session actually has (prefer a control call
   such as `get_server_info`/`get_mcp_status` that doesn't spend a model turn).
   Assert every tool is `mcp__personal-assistant__*` and there's exactly one
   `personal-assistant` server. Marked `live`, skipped by default (it starts
   Claude Code and may use Pro usage).
8. **Claude Code's tool timeout reaches in-process tools (live, opt-in).**
   Run the SDK client with `MCP_TOOL_TIMEOUT` set low (a few seconds) and a
   pass-through whose confirmer blocks. Assert the handler is cancelled
   around that time, the prompt ends as no, and the task still exists. Marked
   `live`.

**Before merging:** run the `live` tests once (`uv run pytest -m live`) and
note the result in the PR, including whether test 8 showed the timeout
applies to in-process tools.

## Left to the builder

- Exact module/function names beyond the above; how the handler maps MCP
  content blocks to the SDK's return shape.
- Whether `TerminalConfirmer` reads via `anyio.to_thread` (the read thread
  may outlive a timeout; its answer must be ignored).
- README section on the voice client and confirmations; update the "known
  limitation" from part 2.

## Calls made in this doc (not explicitly decided by the user)

- 60 s confirm timeout / 180 s tool timeout (approved; the 180 s one is
  verified by live test 8).
- Pass-through server named `personal-assistant` (same names as Claude Code).
- Only part 2's single-boolean `confirm` form is accepted, identified by schema
  shape; any other form is no (approved).
- The fixed prompt lines and the escaping rule for the server's message.
- Live tests are opt-in, not in the default `pytest` run, and are run once
  before merging (approved).
- Extra built-in tools in `disallowed_tools` beyond Bash/Write/Edit.
