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
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import anyio.to_thread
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


def render_question(message: str, prompt_line: str) -> str:
    """Header, the server's message escaped on one quoted line, the fixed prompt."""
    # unicode_escape turns backslashes, newlines, \r, ESC and other control
    # characters into visible escapes, so nothing can start a new line or
    # recolour the terminal.
    quoted = message.encode("unicode_escape").decode("ascii").replace('"', '\\"')
    return "\n".join([HEADER, f'"{quoted}"', prompt_line])


def parse_answer(line: str | None) -> bool:
    """Yes only for `y`/`yes`, any case, surrounding whitespace allowed. EOF is no."""
    return line is not None and line.strip().lower() in {"y", "yes"}


class TerminalConfirmer:
    """Asks at the terminal, one question at a time."""

    def __init__(
        self,
        read_line: Callable[[], str] = input,
        write: Callable[[str], None] = print,
    ) -> None:
        self._read_line = read_line
        self._write = write
        self._lock = anyio.Lock()

    async def __call__(self, message: str, prompt_line: str) -> bool:
        async with self._lock:
            self._write(render_question(message, prompt_line))
            try:
                # The read thread can outlive a timeout or cancellation; its
                # answer is then dropped, because nobody awaits it any more.
                line = await anyio.to_thread.run_sync(
                    self._read_line, abandon_on_cancel=True
                )
            except (EOFError, OSError):
                return False
            return parse_answer(line)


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
        if scope.cancelled_caught:
            return ElicitResult(action="cancel")
        if answer is True:
            return ElicitResult(action="accept", content={"confirm": True})
        return ElicitResult(action="decline")

    return callback
