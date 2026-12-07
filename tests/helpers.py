"""Drive the real MCP server in-process, the way Claude Code would."""

import json
from contextlib import asynccontextmanager

from mcp.client import Client
from mcp_types import ElicitResult

import server

PROTOCOLS = ["legacy", "2026-07-28"]  # mid-call elicitation vs InputRequiredResult


class FakeUser:
    """Stands in for the person answering Claude Code's confirmation dialog."""

    def __init__(self, action: str = "accept", confirm: bool = True):
        self.action = action
        self.confirm = confirm
        self.questions: list[str] = []

    async def __call__(self, context, params):
        self.questions.append(params.message)
        if self.action == "accept":
            return ElicitResult(action="accept", content={"confirm": self.confirm})
        return ElicitResult(action=self.action)


@asynccontextmanager
async def connect(mode: str, user: FakeUser | None = None):
    async with Client(server.mcp, mode=mode, elicitation_callback=user) as client:
        yield client


async def call(client: Client, tool: str, **args):
    """Call a tool; return (is_error, parsed JSON or error text)."""
    result = await client.call_tool(tool, args)
    text = result.content[0].text if result.content else ""
    if result.is_error:
        return True, text
    return False, json.loads(text) if text else None


class ScriptedConfirmer:
    """Stands in for the person at the voice client's terminal prompt."""

    def __init__(self, answer: object = True, block=None):
        self.answer = answer
        self.block = block  # an anyio.Event to wait on before answering
        self.asked: list[tuple[str, str]] = []

    async def __call__(self, message: str, prompt_line: str):
        self.asked.append((message, prompt_line))
        if self.block is not None:
            await self.block.wait()
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer
