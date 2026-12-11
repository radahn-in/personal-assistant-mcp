"""Ask the assistant something through the Agent SDK, confirming at the terminal.

    uv run python voice/test_client.py "delete my task called Test task"

The model runs under Claude Code (your Claude login), but it only sees the
pass-through tools in `voice/passthrough.py`. When the server asks "are you
sure?", the question comes here and you answer y/N in this terminal.
"""

import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import anyio
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, McpSdkServerConfig
from mcp.client.stdio import StdioServerParameters

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:  # run as a script: make `voice` importable
    sys.path.insert(0, str(REPO_ROOT))

from voice.confirm import TerminalConfirmer
from voice.passthrough import (
    SERVER_NAME,
    build_passthrough,
    open_upstream,
)

CONFIRM_TIMEOUT_S = 60.0
"""How long the y/N prompt waits before the answer counts as no."""

TOOL_TIMEOUT_MS = 180_000
"""Claude Code's per-call limit. Longer than the prompt, so we say no first."""

BLOCKED_TOOLS = [
    "Bash",
    "Write",
    "Edit",
    "NotebookEdit",
    "Read",
    "Glob",
    "Grep",
    "WebFetch",
    "WebSearch",
    "Task",
    "Agent",
    "MultiEdit",
    "LS",
    "Skill",
    "TodoWrite",
    "ToolSearch",
    "BashOutput",
    "KillShell",
]
"""A second fence behind `tools=[]`: nothing that could touch data/ directly."""

DEFAULT_PROMPT = "What tasks do I have pending?"  # read-only by default; pass a prompt to try a delete


def build_options(
    passthrough: McpSdkServerConfig, *, tool_timeout_ms: int = TOOL_TIMEOUT_MS
) -> ClaudeAgentOptions:
    """Claude Code with no built-in tools, no settings files, one MCP server."""
    return ClaudeAgentOptions(
        cwd=REPO_ROOT,
        tools=[],
        allowed_tools=[f"mcp__{SERVER_NAME}__*"],
        disallowed_tools=list(BLOCKED_TOOLS),
        # Only the pass-through: don't also load the real server from
        # .mcp.json, user settings or plugins.
        mcp_servers={SERVER_NAME: passthrough},
        strict_mcp_config=True,
        setting_sources=[],
        env={"MCP_TOOL_TIMEOUT": str(tool_timeout_ms)},
    )


def server_params() -> StdioServerParameters:
    # This Python, not `uv run`: we already run in the project's environment,
    # and `uv run` may resolve or install first, inside the start-up limit.
    # The MCP client passes on only a few variables; the data folder must go too.
    data = os.environ.get("PA_DATA_DIR")
    return StdioServerParameters(
        command=sys.executable,
        args=[str(REPO_ROOT / "server.py")],
        cwd=REPO_ROOT,
        env={"PA_DATA_DIR": data} if data else None,
    )


def _first_line(error: BaseException) -> str:
    """The innermost message of a (possibly grouped) exception, on one line."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return (str(error) or type(error).__name__).splitlines()[0]


async def main(prompt: str) -> None:
    async with AsyncExitStack() as stack:
        try:
            upstream = await stack.enter_async_context(
                open_upstream(
                    server_params(), TerminalConfirmer(), timeout=CONFIRM_TIMEOUT_S
                )
            )
            passthrough = await build_passthrough(upstream)
        except Exception as error:  # noqa: BLE001 - any start-up failure gets one readable line
            raise SystemExit(
                f"Couldn't start the personal-assistant server: {_first_line(error)}"
            ) from None
        async with ClaudeSDKClient(options=build_options(passthrough)) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                print(message)


if __name__ == "__main__":
    anyio.run(main, " ".join(sys.argv[1:]) or DEFAULT_PROMPT)
