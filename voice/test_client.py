"""Ask the assistant something through the Agent SDK, confirming at the terminal.

    uv run python voice/test_client.py "delete my task called Test task"

The model runs under Claude Code (your Claude login), but it only sees the
pass-through tools in `voice/passthrough.py`. When the server asks "are you
sure?", the question comes here and you answer y/N in this terminal.
"""

import sys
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
]
"""A second fence behind `tools=[]`: nothing that could touch data/ directly."""

DEFAULT_PROMPT = "What tasks do I have pending?"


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
    return StdioServerParameters(
        command="uv",
        args=["run", "--directory", str(REPO_ROOT), "python", "server.py"],
    )


async def main(prompt: str) -> None:
    async with open_upstream(
        server_params(), TerminalConfirmer(), timeout=CONFIRM_TIMEOUT_S
    ) as upstream:
        options = build_options(await build_passthrough(upstream))
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                print(message)


if __name__ == "__main__":
    anyio.run(main, " ".join(sys.argv[1:]) or DEFAULT_PROMPT)
