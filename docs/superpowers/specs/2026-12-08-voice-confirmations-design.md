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
  - `Confirmer`: `async (message: str) -> bool`. The one plug-in point;
    terminal now, voice/HUD later.
  - `TerminalConfirmer`: prints the server's message, reads `y`/`n`. Only
    `y` / `yes` (case-insensitive) is yes; anything else is no.
  - `fail_closed(confirmer, timeout)` builds the MCP `elicitation_callback`.
    It returns `accept` with `{"confirm": true}` **only** if the form is
    exactly part 2's single boolean `confirm` field and the confirmer
    returned `True` (the bool, `is True`) within `timeout`. Every other outcome
    (exception, timeout, cancellation, `False`, a truthy non-bool, an
    unknown form or URL mode) returns `decline`/`cancel`. Cancellation
    still propagates after the prompt is closed.
- **`voice/passthrough.py`: the pass-through.**
  - Opens an `mcp.client.Client` to the real server with
    `elicitation_callback=fail_closed(...)`. Production: `StdioServerParameters`
    (`uv run --directory <repo> python server.py`). Tests: the in-process
    `server.mcp`. The client target is a parameter.
  - At startup, calls `list_tools` and builds one SDK tool per server tool,
    copying **name, description and input schema** as-is (raw JSON schema
    dict). Nothing is written out by hand, so the list can't drift.
  - Each handler forwards `call_tool(name, args)` and returns the content
    and `is_error` unchanged.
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
   one. Same for `remove_event` and `reschedule_event` (yes and one no).
4. **Claude Code gives up.** Start `remove_task` through the handler with a
   confirmer that blocks; cancel the handler mid-prompt; then release the
   confirmer with `True`. Task still exists, and no later call deletes it.
5. **Terminal parsing.** `y`, `Y`, `yes` → yes; `""`, `n`, `yep`, EOF → no.
6. **Locked-down options.** The built options have `tools == []`,
   `strict_mcp_config`, `setting_sources == []`, only the pass-through
   server, and only `mcp__personal-assistant__*` allowed.
7. **The model can't reach anything else (live, opt-in).** Start the SDK
   client and list the tools the session actually has (prefer a control call
   such as `get_server_info`/`get_mcp_status` that doesn't spend a model turn).
   Assert every tool is `mcp__personal-assistant__*` and there's exactly one
   `personal-assistant` server. Marked `live`, skipped by default (it starts
   Claude Code and may use Pro usage).

## Left to the builder

- Exact module/function names beyond the above; how the handler maps MCP
  content blocks to the SDK's return shape.
- Whether `TerminalConfirmer` reads via `anyio.to_thread` (the read thread
  may outlive a timeout; its answer must be ignored).
- README section on the voice client and confirmations; update the "known
  limitation" from part 2.

## Calls made in this doc (not explicitly decided by the user)

- 60 s confirm timeout / 180 s tool timeout.
- Pass-through server named `personal-assistant` (same names as Claude Code).
- Only part 2's single-boolean `confirm` form is accepted; any other form is no.
- Live tool-reach test is opt-in, not in the default `pytest` run.
- Extra built-in tools in `disallowed_tools` beyond Bash/Write/Edit.
