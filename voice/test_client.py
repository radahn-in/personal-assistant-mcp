"""Smoke test: ask the assistant one question through the Agent SDK.

Run from anywhere with `uv run python voice/test_client.py`.
"""

from pathlib import Path

import anyio
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

REPO_ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    options = ClaudeAgentOptions(
        cwd=REPO_ROOT,
        # Register the server explicitly instead of relying on setup that
        # only exists on one machine.
        mcp_servers={
            "personal-assistant": {
                "type": "stdio",
                "command": "uv",
                "args": ["run", "--directory", str(REPO_ROOT), "python", "server.py"],
            }
        },
        allowed_tools=["mcp__personal-assistant__get_tasks"],
    )

    async with ClaudeSDKClient(options=options) as client:
        await client.query("What tasks do I have pending?")
        async for message in client.receive_response():
            print(message)


if __name__ == "__main__":
    anyio.run(main)
