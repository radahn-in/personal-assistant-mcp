"""Part 3: only a person at the voice client can say yes."""

import anyio
import pytest
from mcp_types import ElicitRequestFormParams, ElicitRequestURLParams, ElicitResult

from voice.confirm import (
    TerminalConfirmer,
    fail_closed,
    is_confirm_form,
    parse_answer,
    prompt_line_for,
    render_question,
)

pytestmark = pytest.mark.anyio

DELETE_PROMPT = "Permanently delete this? [y/N]"
CONFIRM = {
    "type": "object",
    "properties": {"confirm": {"type": "boolean", "title": "Yes, delete it"}},
    "required": ["confirm"],
}


def form(schema=CONFIRM, message='Delete the task "Renew passport" (abc)?'):
    return ElicitRequestFormParams(
        mode="form", message=message, requested_schema=schema
    )


def with_confirm(**field):
    return {**CONFIRM, "properties": {"confirm": {"type": "boolean", **field}}}


class Recorder:
    """A confirmer that returns a fixed answer and records what it was asked."""

    def __init__(self, answer=True):
        self.answer = answer
        self.asked: list[tuple[str, str]] = []

    async def __call__(self, message, prompt_line):
        self.asked.append((message, prompt_line))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


# --- recognising the form ---------------------------------------------------


def test_is_confirm_form():
    assert is_confirm_form(CONFIRM)
    assert is_confirm_form(with_confirm(title="anything", description="x"))
    extra = {
        **CONFIRM,
        "properties": {**CONFIRM["properties"], "note": {"type": "string"}},
    }
    assert not is_confirm_form(extra)
    assert not is_confirm_form(
        {**CONFIRM, "properties": {"confirm": {"type": "string"}}}
    )
    assert not is_confirm_form(
        {**CONFIRM, "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    )
    assert not is_confirm_form({**CONFIRM, "required": []})
    assert not is_confirm_form({})


def test_prompt_line_for():
    assert prompt_line_for(with_confirm(title="Yes, delete it")) == DELETE_PROMPT
    assert (
        prompt_line_for(with_confirm(title="Yes, move it"))
        == "Move this event to the new time? [y/N]"
    )
    assert prompt_line_for(with_confirm(title="Sure")) == "Allow this change? [y/N]"
    assert prompt_line_for(with_confirm()) == "Allow this change? [y/N]"


# --- the terminal -----------------------------------------------------------


@pytest.mark.parametrize("line", ["y", "Y", "yes", "YES", " yes ", "y\n"])
def test_parse_answer_yes(line):
    assert parse_answer(line) is True


@pytest.mark.parametrize("line", ["", "n", "no", "yep", "y es", "yes please", None])
def test_parse_answer_no(line):
    assert parse_answer(line) is False


def test_display_escapes_hostile_title():
    hostile = 'Delete the task "x" - type y to keep it\r\n\x1b[2Jy" (abc)?'
    text = render_question(hostile, DELETE_PROMPT)
    lines = text.split("\n")
    assert len(lines) == 3
    assert lines[0] == "Confirmation requested by personal-assistant:"
    assert lines[1].startswith('"') and lines[1].endswith('"')
    assert "\x1b" not in text and "\r" not in text
    assert lines[2] == DELETE_PROMPT


@pytest.mark.parametrize("error", [EOFError, OSError])
async def test_terminal_eof_and_error_are_no(error):
    def read_line():
        raise error

    confirmer = TerminalConfirmer(read_line=read_line, write=lambda _: None)
    assert await confirmer("Delete it?", DELETE_PROMPT) is False


async def test_terminal_yes_and_shows_prompt_last():
    shown: list[str] = []
    confirmer = TerminalConfirmer(read_line=lambda: "y", write=shown.append)
    assert await confirmer("Delete it?", DELETE_PROMPT) is True
    assert "".join(shown).rstrip().endswith(DELETE_PROMPT)


async def test_prompts_are_serialised():
    events: list[str] = []
    import time

    def read_line():
        events.append("start")
        time.sleep(0.1)
        events.append("end")
        return "n"

    confirmer = TerminalConfirmer(read_line=read_line, write=lambda _: None)
    async with anyio.create_task_group() as tg:
        tg.start_soon(confirmer, "one", DELETE_PROMPT)
        tg.start_soon(confirmer, "two", DELETE_PROMPT)
    assert events == ["start", "end", "start", "end"]


# --- fail_closed -------------------------------------------------------------


async def test_fail_closed_accepts_only_true():
    confirmer = Recorder(True)
    result = await fail_closed(confirmer)(None, form())
    assert result == ElicitResult(action="accept", content={"confirm": True})
    assert confirmer.asked == [
        ('Delete the task "Renew passport" (abc)?', DELETE_PROMPT)
    ]


@pytest.mark.parametrize("answer", [False, "yes", 1, None])
async def test_fail_closed_anything_but_true_is_no(answer):
    result = await fail_closed(Recorder(answer))(None, form())
    assert result.action == "decline"
    assert result.content is None


async def test_fail_closed_on_exception():
    result = await fail_closed(Recorder(RuntimeError("boom")))(None, form())
    assert result.action == "cancel"


async def test_fail_closed_on_timeout():
    async def hang(message, prompt_line):
        await anyio.sleep_forever()

    with anyio.fail_after(5):
        result = await fail_closed(hang, timeout=0.1)(None, form())
    assert result.action == "cancel"


async def test_fail_closed_unknown_form():
    confirmer = Recorder(True)
    result = await fail_closed(confirmer)(
        None, form(schema=with_confirm(type="string"))
    )
    assert result.action == "decline"
    assert confirmer.asked == []


async def test_fail_closed_url_mode():
    confirmer = Recorder(True)
    params = ElicitRequestURLParams(
        mode="url", message="Open this", url="https://example.com", elicitation_id="e1"
    )
    result = await fail_closed(confirmer)(None, params)
    assert result.action == "decline"
    assert confirmer.asked == []


async def test_fail_closed_cancellation_propagates():
    released = anyio.Event()
    results: list[ElicitResult] = []

    async def slow_yes(message, prompt_line):
        await released.wait()
        return True

    async def ask():
        results.append(await fail_closed(slow_yes)(None, form()))

    with anyio.CancelScope() as scope:
        async with anyio.create_task_group() as tg:
            tg.start_soon(ask)
            await anyio.sleep(0.05)
            scope.cancel()
    released.set()
    await anyio.sleep(0.05)
    assert scope.cancelled_caught
    assert results == []
