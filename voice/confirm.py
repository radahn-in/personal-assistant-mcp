"""Who answers the server's "are you sure?" when the voice client is the MCP client.

The rule from part 2 still holds: **only a person can say yes.** In Claude
Code the dialog enforces it; here this module does. `fail_closed` is the
only place in the voice client that can produce an `accept`, and only when
a `Confirmer` (a person at the terminal today; voice or the HUD later)
returned exactly `True` in time for part 2's confirmation form. Anything
else - no, a timeout, an error, an unfamiliar form - is no.

Task and event titles are written by the model, so the server's message is
shown inert on one quoted line, and the question the person actually answers
is a fixed line chosen by this client.
"""

import logging
import os
import select
import sys
import termios
import unicodedata
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
from mcp_types import ElicitRequestFormParams, ElicitResult

log = logging.getLogger(__name__)

Confirmer = Callable[[str, str], Awaitable[bool]]
"""`(server message, fixed prompt line) -> True only if the person said yes`."""

HEADER = "Confirmation requested by personal-assistant:"
PROMPT_LINES = {
    "Yes, delete it": "Permanently delete this? [y/N]",
    "Yes, move it": "Move this event to the new time? [y/N]",
}
DEFAULT_PROMPT_LINE = "Allow this change? [y/N]"


def is_confirm_form(schema: dict[str, Any]) -> bool:
    """Part 2's form: one required boolean property named `confirm`, nothing else."""
    properties = schema.get("properties")
    return (
        isinstance(properties, dict)
        and list(properties) == ["confirm"]
        and isinstance(properties["confirm"], dict)
        and properties["confirm"].get("type") == "boolean"
        and schema.get("required") == ["confirm"]
    )


def prompt_line_for(schema: dict[str, Any]) -> str:
    """The fixed question to show, picked by the field title the server sets."""
    title = schema.get("properties", {}).get("confirm", {}).get("title")
    return PROMPT_LINES.get(title, DEFAULT_PROMPT_LINE)


def _escape(char: str) -> str:
    """Keep printable text (accents, emoji); make anything invisible visible."""
    if char in '"\\':
        return "\\" + char
    if unicodedata.category(char).startswith("C"):  # controls, ESC, CR/LF, bidi
        return char.encode("unicode_escape").decode("ascii")
    return char


def render_question(message: str, prompt_line: str) -> str:
    """Header, the server's message escaped on one quoted line, the fixed prompt."""
    quoted = "".join(_escape(c) for c in message)
    return "\n".join([HEADER, f'"{quoted}"', prompt_line])


def parse_answer(line: str | None) -> bool:
    """Yes only for `y`/`yes`, any case, surrounding whitespace allowed. EOF is no."""
    return line is not None and line.strip().lower() in {"y", "yes"}


LineReader = Callable[[], Awaitable[str | None]]
"""Reads one line of the person's answer; `None` means end of input."""


class StdinReader:
    """Reads one line from a terminal (or pipe) fd, cancellably, without a thread.

    A blocking `input()` in a worker thread can't be stopped: after a timeout
    it lives on and swallows the person's answer to the *next* question. This
    waits on the fd with the event loop instead, so a timeout or Ctrl-C simply
    stops waiting. Anything typed before the question appears is thrown away,
    so a stray or late "y" can't answer a new question. POSIX only.
    """

    def __init__(self, fd: int | None = None) -> None:
        self._fd = sys.stdin.fileno() if fd is None else fd

    def _discard_typed_ahead(self) -> None:
        if os.isatty(self._fd):
            termios.tcflush(self._fd, termios.TCIFLUSH)
            return
        while select.select([self._fd], [], [], 0)[0]:
            if not os.read(self._fd, 4096):
                return  # end of input: leave it for the read to report

    async def __call__(self) -> str | None:
        self._discard_typed_ahead()
        await anyio.wait_readable(self._fd)
        data = os.read(self._fd, 4096)
        if not data:
            return None
        return data.decode(errors="replace").splitlines()[0] if data.strip() else ""


class TerminalConfirmer:
    """Asks at the terminal, one question at a time."""

    def __init__(
        self,
        read_line: LineReader | None = None,
        write: Callable[[str], None] = print,
    ) -> None:
        self._read_line = read_line or StdinReader()
        self._write = write
        self._lock = anyio.Lock()

    async def __call__(self, message: str, prompt_line: str) -> bool:
        async with self._lock:
            self._write(render_question(message, prompt_line))
            try:
                line = await self._read_line()
            except (EOFError, OSError):
                return False
            return parse_answer(line)


class AnnouncingConfirmer:
    """Wraps a `Confirmer` so others can see a question is waiting.

    `on_ask(message)` runs before the question, `on_done()` after it however
    it ended. The answer is the inner confirmer's, untouched.
    """

    def __init__(
        self,
        inner: Confirmer,
        on_ask: Callable[[str], None],
        on_done: Callable[[], None],
    ) -> None:
        self._inner = inner
        self._on_ask = on_ask
        self._on_done = on_done

    async def __call__(self, message: str, prompt_line: str) -> bool:
        self._on_ask(message)
        try:
            return await self._inner(message, prompt_line)
        finally:
            self._on_done()


ElicitationFn = Callable[[Any, Any], Awaitable[ElicitResult]]


def fail_closed(confirmer: Confirmer, timeout: float = 60.0) -> ElicitationFn:
    """Build the MCP `elicitation_callback`: accept only on an explicit, timely yes."""

    async def callback(context: Any, params: Any) -> ElicitResult:
        if not isinstance(params, ElicitRequestFormParams) or not is_confirm_form(
            params.requested_schema
        ):
            return ElicitResult(action="decline")
        answer: object = None
        try:
            with anyio.move_on_after(timeout) as scope:
                answer = await confirmer(
                    params.message, prompt_line_for(params.requested_schema)
                )
        except Exception:
            log.exception("confirmation failed; treating it as no")
            return ElicitResult(action="cancel")
        # Check the clock, not just whether the wait was cut short: a
        # confirmer that ignores cancellation must still not say yes late.
        if scope.cancel_called or anyio.current_time() >= scope.deadline:
            return ElicitResult(action="cancel")
        if answer is True:
            return ElicitResult(action="accept", content={"confirm": True})
        return ElicitResult(action="decline")

    return callback
