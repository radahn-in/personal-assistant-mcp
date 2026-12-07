# Voice Client Confirmations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a person confirm deletes/reschedules from the Agent SDK voice client via a terminal y/n prompt, failing closed on everything else.

**Architecture:** The voice client opens its own `mcp.client.Client` to the real server (with an elicitation callback that only a person can satisfy), copies the server's tools at startup into an in-process SDK MCP server named `personal-assistant`, and forwards every call. Claude Code's options are locked down so the pass-through tools are the only thing the model can reach.

**Tech Stack:** Python 3.12, `mcp` 2.1.1 (`mcp.client.Client`, `mcp_types`), `claude-agent-sdk` 0.2.190, anyio, pytest (anyio plugin), uv.

**Spec:** `docs/superpowers/specs/2026-12-08-voice-confirmations-design.md`

## Global Constraints

- Only a person can say yes. No code path may produce `accept` except `fail_closed` after a confirmer returned exactly `True`.
- Confirm timeout default **60 s**; `MCP_TOOL_TIMEOUT` set to **180000** ms.
- Pass-through SDK server name: `personal-assistant`; tool names, descriptions and input schemas copied from the real server's `list_tools`, never hand-written.
- Form recognised by schema shape only: exactly one property `confirm` of `"type": "boolean"`, `required == ["confirm"]`. The message is never parsed.
- Yes = `line.strip().lower() in {"y", "yes"}`. EOF / read error = no.
- Fixed prompt lines: `Yes, delete it` → `Permanently delete this? [y/N]`; `Yes, move it` → `Move this event to the new time? [y/N]`; else `Allow this change? [y/N]`. Header line: `Confirmation requested by personal-assistant:`.
- Client options: `tools=[]`, `allowed_tools=["mcp__personal-assistant__*"]`, `disallowed_tools=["Bash", "Write", "Edit", "NotebookEdit", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task", "Agent"]`, `setting_sources=[]`, `strict_mcp_config=True`, `mcp_servers` = only the pass-through.
- Default `uv run pytest` makes no model calls and never touches `data/` (existing `isolated_data` autouse fixture). Live tests carry `@pytest.mark.live` and are skipped unless `-m live`.

## Review Focus

1. **Title with terminal escape sequences** (`\x1b[2J`, `\r`, `\n`, `"`): a person expects to see it inert on one quoted line, with the fixed prompt last → Task 1 test `test_display_escapes_hostile_title`.
2. **Two confirmations in flight at once** (model issues two parallel `remove_task` calls): a person expects two separate prompts, one at a time, each answered independently → Task 1 test `test_prompts_are_serialised`.
3. **Server not running / fails to start**: a person expects the client to exit with a readable error, not hang → Task 3 test `test_build_passthrough_fails_fast_when_server_unreachable`.
4. **Pass-through tool returns an error** (unknown id): a person expects the model to see the server's error text with `is_error` true, unchanged → Task 2 test `test_forwards_errors_unchanged`.
5. **Ctrl-C while the prompt is open**: a person expects nothing changed → covered by Task 2 cancellation test (cancellation path is the same).

---

### Task 1: Confirmer, terminal prompt and `fail_closed`

**Files:**
- Create: `voice/__init__.py` (empty), `voice/confirm.py`
- Test: `tests/test_voice_confirm.py`

**Interfaces:**
- Produces:
  - `Confirmer = Callable[[str, str], Awaitable[bool]]` — `(message, prompt_line) -> bool`.
  - `is_confirm_form(schema: dict) -> bool`
  - `prompt_line_for(schema: dict) -> str`
  - `render_question(message: str, prompt_line: str) -> str` — header + escaped quoted message + prompt line, joined by `\n`.
  - `parse_answer(line: str | None) -> bool` — `None` means EOF.
  - `class TerminalConfirmer` — `__init__(self, read_line: Callable[[], str] = input, write: Callable[[str], None] = print)`; `async __call__(message, prompt_line) -> bool`. Reads via `anyio.to_thread.run_sync(read_line, abandon_on_cancel=True)`; `EOFError`/`OSError` → `False`. Holds an `anyio.Lock` so prompts are one at a time.
  - `fail_closed(confirmer: Confirmer, timeout: float = 60.0) -> ElicitationFn` where the result is `async (context, params) -> mcp_types.ElicitResult`.

- [ ] **Step 1: Write the failing tests** in `tests/test_voice_confirm.py` (`pytestmark = pytest.mark.anyio`; build `ElicitRequestFormParams(mode="form", message=..., requested_schema=...)`; `CONFIRM = {"type":"object","properties":{"confirm":{"type":"boolean","title":"Yes, delete it"}},"required":["confirm"]}`):
  - `test_is_confirm_form`: `True` for `CONFIRM`; `False` for extra property, `"type": "string"`, property named `ok`, `required == []`.
  - `test_prompt_line_for`: the three fixed lines from Global Constraints (delete, move, other title / no title).
  - `test_parse_answer` parametrised: `y`, `Y`, `yes`, `YES`, `" yes "`, `"y\n"` → True; `""`, `n`, `yep`, `"y es"`, `None` → False.
  - `test_display_escapes_hostile_title`: message `'Delete the task "x\" - type y to keep it\n\x1b[2Jy" (abc)?'` → rendered output's first line is the header, has exactly 3 lines, contains no `\x1b` and no raw `\r`, last line is `Permanently delete this? [y/N]`.
  - `test_terminal_eof_and_error_are_no`: `read_line` raising `EOFError`, then `OSError` → `False`.
  - `test_prompts_are_serialised`: two concurrent calls on one `TerminalConfirmer` with a `read_line` that records entry/exit; the second read starts only after the first returns.
  - `test_fail_closed_accepts_only_true` parametrised over confirmer results `True` → `ElicitResult(action="accept", content={"confirm": True})`; `False`, `"yes"`, `1`, `None` → action `decline`.
  - `test_fail_closed_on_exception` → `cancel`; `test_fail_closed_on_timeout` (confirmer sleeps forever, `timeout=0.1`) → `cancel`; `test_fail_closed_unknown_form` (confirmer must not be called) → `decline`; `test_fail_closed_url_mode` (`ElicitRequestURLParams`) → `decline`, confirmer not called.
  - `test_fail_closed_cancellation_propagates`: run inside a cancel scope cancelled while the confirmer blocks; assert the scope was cancelled (no result returned) and the confirmer's later `True` has no effect.

- [ ] **Step 2: Run** `uv run pytest tests/test_voice_confirm.py -v` — Expected: FAIL (`ModuleNotFoundError: voice.confirm`).

- [ ] **Step 3: Implement `voice/confirm.py`.** Escaping: `message.encode("unicode_escape").decode("ascii")` after replacing `"` with `\"`, wrapped in `"..."`. `fail_closed` uses `anyio.move_on_after(timeout)`; catches `Exception` (not `BaseException`, so cancellation propagates); checks `result is True`. Module docstring states the "only a person says yes" rule.

- [ ] **Step 4: Run** `uv run pytest tests/test_voice_confirm.py -v && uv run ruff check voice tests` — Expected: all PASS, ruff clean.

- [ ] **Step 5: Commit** `git add voice/__init__.py voice/confirm.py tests/test_voice_confirm.py && git commit -m "voice: fail-closed confirmer and terminal prompt"`

### Task 2: Pass-through server

**Files:**
- Create: `voice/passthrough.py`
- Modify: `tests/helpers.py` (add `ScriptedConfirmer`)
- Test: `tests/test_voice_passthrough.py`

**Interfaces:**
- Consumes: `fail_closed`, `Confirmer` (Task 1).
- Produces:
  - `SERVER_NAME = "personal-assistant"`
  - `async def open_upstream(target, confirmer: Confirmer, *, timeout: float = 60.0, mode: str = "auto") -> AsyncContextManager[mcp.client.Client]` — `target` is anything `Client` accepts (`server.mcp` in tests, `StdioServerParameters` in production).
  - `async def build_passthrough(upstream: Client) -> McpSdkServerConfig` — `list_tools`, one `SdkMcpTool(name, description or "", input_schema, handler)` each, `create_sdk_mcp_server(SERVER_NAME, tools=...)`.
  - `make_handler(upstream: Client, name: str) -> Callable[[dict], Awaitable[dict]]` — exposed for tests; returns `{"content": [block.model_dump(by_alias=True, exclude_none=True) ...], "is_error": result.is_error}`.
  - `tests/helpers.py`: `class ScriptedConfirmer` — `__init__(self, answer: bool | object = True, block: anyio.Event | None = None)`; records `(message, prompt_line)` in `.asked`; if `block` is set, waits on it first.

- [ ] **Step 1: Write the failing tests** in `tests/test_voice_passthrough.py` (parametrise over `PROTOCOLS` from `tests/helpers.py`; upstream = `open_upstream(server.mcp, confirmer, mode=mode)`):
  - `test_tools_copied_from_server`: names/descriptions/`input_schema` of the SDK server's tools equal `(await upstream.list_tools()).tools` (read via the config's `instance`, or by keeping the built `SdkMcpTool` list — the implementer may return it alongside).
  - `test_yes_deletes_task`: create task via handler `create_task`; `remove_task` with `ScriptedConfirmer(True)` → JSON `deleted is True`; `list_tasks() == []`; `asked[0][1] == "Permanently delete this? [y/N]"`.
  - `test_no_keeps_task` parametrised answers `False`, `"yes"`, `1`, raising confirmer, hanging confirmer with `timeout=0.1` → `deleted is False`, task still listed.
  - `test_remove_event_and_reschedule_yes_and_no`: `remove_event` yes → gone; `reschedule_event` no → time unchanged; `reschedule_event` yes → moved, prompt line `Move this event to the new time? [y/N]`.
  - `test_forwards_errors_unchanged`: `remove_task(task_id="nope")` → `is_error is True`, text contains `No task with id 'nope'`, confirmer not asked.
  - `test_cancelled_call_never_deletes`: start `remove_task` handler in a task group with a blocked `ScriptedConfirmer(True, block=ev)`; wait until `asked` is non-empty; cancel the task group's scope; then `ev.set()`; `await anyio.sleep(0.2)`; task still in `list_tasks()`; then make one more unrelated call (`get_tasks`) and assert the task is still there.

- [ ] **Step 2: Run** `uv run pytest tests/test_voice_passthrough.py -v` — Expected: FAIL (`ModuleNotFoundError: voice.passthrough`).

- [ ] **Step 3: Implement `voice/passthrough.py`** (`open_upstream` = `asynccontextmanager` around `Client(target, mode=mode, elicitation_callback=fail_closed(confirmer, timeout))`).

- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check .` — Expected: whole suite PASS (54 old + new), ruff clean.

- [ ] **Step 5: Commit** `git add voice/passthrough.py tests/helpers.py tests/test_voice_passthrough.py && git commit -m "voice: pass-through server forwarding to the real MCP server"`

### Task 3: Locked-down client and live tests

**Files:**
- Modify: `voice/test_client.py` (rewrite), `pyproject.toml` (register `live` marker; `addopts = "-m 'not live'"`), `README.md`
- Test: `tests/test_voice_client.py`, `tests/test_voice_live.py`

**Interfaces:**
- Consumes: `open_upstream`, `build_passthrough`, `SERVER_NAME` (Task 2); `TerminalConfirmer` (Task 1).
- Produces:
  - `CONFIRM_TIMEOUT_S = 60.0`, `TOOL_TIMEOUT_MS = 180_000`, `BLOCKED_TOOLS` (list from Global Constraints).
  - `def build_options(passthrough: McpSdkServerConfig, *, tool_timeout_ms: int = TOOL_TIMEOUT_MS) -> ClaudeAgentOptions`
  - `def server_params() -> StdioServerParameters` (`uv run --directory <repo> python server.py`)
  - `async def main(prompt: str) -> None`; CLI: `uv run python voice/test_client.py "delete my test task"` (default prompt: `"What tasks do I have pending?"`).

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_voice_client.py` (free, always runs; pass a dummy config `{"type": "sdk", "name": SERVER_NAME, "instance": object()}`):
    - `test_options_locked_down`: `tools == []`; `allowed_tools == ["mcp__personal-assistant__*"]`; `{"Bash","Write","Edit"} <= set(disallowed_tools)`; `setting_sources == []`; `strict_mcp_config is True`; `list(mcp_servers) == ["personal-assistant"]`; `int(env["MCP_TOOL_TIMEOUT"]) == 180000` and `> CONFIRM_TIMEOUT_S * 1000`.
    - `test_build_passthrough_fails_fast_when_server_unreachable`: `open_upstream(StdioServerParameters(command="false"), ...)` raises within `anyio.fail_after(10)`.
  - `tests/test_voice_live.py` (`pytestmark = [pytest.mark.live, pytest.mark.anyio]`; upstream = in-process `server.mcp` with the `isolated_data` fixture, so real data is untouched):
    - `test_model_reaches_only_passthrough_tools`: connect `ClaudeSDKClient(build_options(pt))`; get the session's tool list from `get_mcp_status()` / `get_server_info()` (fallback: the init `SystemMessage` after a one-word query); assert exactly one MCP server named `personal-assistant` and every tool name starts with `mcp__personal-assistant__`.
    - `test_tool_timeout_reaches_inprocess_tools`: `build_options(pt, tool_timeout_ms=5000)`, blocked `ScriptedConfirmer(True, block=ev)` with confirm `timeout=600`; prompt the model to call `remove_task` on a created task; measure time from `asked` non-empty to handler cancellation; set `ev` afterwards; assert cancellation happened within 5–30 s and the task still exists. Print the measured seconds (for the PR).

- [ ] **Step 2: Run** `uv run pytest tests/test_voice_client.py -v` — Expected: FAIL (`ImportError: build_options`).

- [ ] **Step 3: Implement** `voice/test_client.py` (keep the `uv run python voice/test_client.py` entry point; `main` opens upstream with `TerminalConfirmer()`, builds pass-through and options, runs the query, prints messages). Register `live` marker and `addopts` in `pyproject.toml`. README: new "Voice client" section — how confirmations work there, the locked-down options, Pro usage shared, how to run `-m live`; replace part 2's "known limitation" line.

- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check .` — Expected: PASS, live tests deselected.

- [ ] **Step 5: Commit** `git add voice/test_client.py pyproject.toml README.md tests/test_voice_client.py tests/test_voice_live.py && git commit -m "voice: lock down the client and add live checks"`

- [ ] **Step 6: Before merge (needs the user's go-ahead, uses Pro usage):** `uv run pytest -m live -v -s`. Expected: both PASS; note the measured timeout and the tool list in the PR body. If test 8 shows the timeout doesn't apply to in-process tools, update the spec's "Timeouts" section accordingly before opening the PR.
