"""The voice client's own connection to the real server, offered to the model.

The Agent SDK can't pass the server's "are you sure?" questions back to us,
and Claude Code won't let a hook answer yes. So the voice client connects to
the server itself (with `fail_closed` as its elicitation callback), copies the
server's tools at startup, and offers them to the model through an in-process
SDK MCP server. Each call is forwarded unchanged; the question comes back on
*our* connection, to a person, never through Claude Code or the model.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server
from mcp.client import Client

from voice.confirm import Confirmer, fail_closed

SERVER_NAME = "personal-assistant"
"""Same name as in Claude Code, so the model sees the same tool names."""


@asynccontextmanager
async def open_upstream(
    target: Any,
    confirmer: Confirmer,
    *,
    timeout: float = 60.0,
    mode: str = "auto",
) -> AsyncIterator[Client]:
    """Connect to the real server; its confirmations go to `confirmer`."""
    async with Client(
        target,
        mode=mode,
        elicitation_callback=fail_closed(confirmer, timeout),
    ) as client:
        yield client


def make_handler(
    upstream: Client, name: str
) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
    """Forward one tool's calls to the real server and return its result as-is."""

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        result = await upstream.call_tool(name, args)
        return {
            "content": [
                block.model_dump(by_alias=True, exclude_none=True)
                for block in result.content
            ],
            "is_error": bool(result.is_error),
        }

    return handler


async def build_passthrough(upstream: Client) -> McpSdkServerConfig:
    """An SDK MCP server with a copy of every tool the real server has right now."""
    tools = [
        SdkMcpTool(
            name=tool.name,
            description=tool.description or "",
            input_schema=tool.input_schema,
            handler=make_handler(upstream, tool.name),
        )
        for tool in (await upstream.list_tools()).tools
    ]
    return create_sdk_mcp_server(SERVER_NAME, tools=tools)
