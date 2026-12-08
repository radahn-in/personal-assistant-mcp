"""Drive the real MCP server in-process, the way Claude Code would."""

import io
import json
import wave
from contextlib import asynccontextmanager

import anyio
import numpy
from mcp.client import Client
from mcp_types import ElicitRequestFormParams, ElicitResult

import server
from voice.stt import Transcript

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


# --- confirmation forms -------------------------------------------------------

CONFIRM = {
    "type": "object",
    "properties": {"confirm": {"type": "boolean", "title": "Yes, delete it"}},
    "required": ["confirm"],
}


def form(schema=CONFIRM, message='Delete the task "Renew passport" (abc)?'):
    """The confirmation form part 2's server sends, as the client receives it."""
    return ElicitRequestFormParams(
        mode="form", message=message, requested_schema=schema
    )


# --- audio --------------------------------------------------------------------


def wav(samples=None, *, rate=16_000, channels=1, sampwidth=2) -> bytes:
    """WAV bytes; int16 `samples` (default: 1 s of silence)."""
    if samples is None:
        samples = numpy.zeros(rate, numpy.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        w.writeframes(samples.tobytes() if sampwidth == 2 else bytes(len(samples)))
    return buf.getvalue()


def tone(seconds: float, amplitude: float = 0.5) -> numpy.ndarray:
    """A 440 Hz sine as float32 samples at 16 kHz."""
    t = numpy.arange(int(16_000 * seconds)) / 16_000
    return (amplitude * numpy.sin(2 * numpy.pi * 440 * t)).astype(numpy.float32)


def tone_wav(seconds: float = 1.0, amplitude: float = 0.5) -> bytes:
    """A clip that passes the clip checks."""
    return wav((tone(seconds, amplitude) * 32767).astype(numpy.int16))


# --- voice session fakes ------------------------------------------------------


class FakeTranscriber:
    """Returns a fixed transcript and counts calls."""

    def __init__(self, text: str = "what's on tomorrow", probs=(0.1,)):
        self.transcript = Transcript(text, tuple(probs))
        self.calls = 0

    def transcribe(self, samples):
        self.calls += 1
        return self.transcript

    def warm_up(self):
        pass


class FakeAssistant:
    """Stands in for the Claude conversation.

    Records what it was asked. If `error` is set it raises it; if `block` is
    an `anyio.Event` it waits on it before answering.
    """

    def __init__(self, reply: str = "Done.", error=None, block=None):
        self.reply = reply
        self.error = error
        self.block = block
        self.asked: list[str] = []

    async def ask(self, text: str) -> str:
        self.asked.append(text)
        if self.block is not None:
            await self.block.wait()
        if self.error is not None:
            raise self.error
        return self.reply


class FakeOpener:
    """An `OpenAssistant` that yields one `FakeAssistant` and counts opens/closes.

    Tests call an instance `open_fake` and pass it to `VoiceSession.run`.
    """

    def __init__(self, assistant: FakeAssistant | None = None, fail=None):
        self.assistant = assistant or FakeAssistant()
        self.fail = fail  # raised on enter
        self.hang = False  # set to make the next enter hang forever
        self.opens = 0
        self.closes = 0

    @asynccontextmanager
    async def __call__(self):
        if self.fail is not None:
            raise self.fail
        if self.hang:
            await anyio.sleep_forever()
        self.opens += 1
        try:
            yield self.assistant
        finally:
            self.closes += 1


async def wait_until(predicate, timeout: float = 1.0) -> None:
    """Poll until `predicate()` is true (fails the test after `timeout`)."""
    with anyio.fail_after(timeout):
        while not predicate():
            await anyio.sleep(0.005)
