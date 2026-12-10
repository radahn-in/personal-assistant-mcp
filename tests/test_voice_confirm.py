"""Part 3: only a person at the voice client can say yes."""

import os

import anyio
import pytest
from mcp_types import ElicitRequestURLParams, ElicitResult

from tests.helpers import CONFIRM, form
from voice.confirm import (
    FirstAnswerConfirmer,
    StdinReader,
    TerminalConfirmer,
    fail_closed,
    is_confirm_form,
    parse_answer,
    prompt_line_for,
    render_question,
)

pytestmark = pytest.mark.anyio

DELETE_PROMPT = "Permanently delete this? [y/N]"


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


def lines(*answers):
    """An async line reader returning each answer in turn (None = end of input)."""
    queue = list(answers)

    async def read_line():
        answer = queue.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    return read_line


@pytest.mark.parametrize("answer", [None, OSError("tty gone")])
async def test_terminal_eof_and_error_are_no(answer):
    confirmer = TerminalConfirmer(read_line=lines(answer), write=lambda _: None)
    assert await confirmer("Delete it?", DELETE_PROMPT) is False


async def test_terminal_yes_and_shows_prompt_last():
    shown: list[str] = []
    confirmer = TerminalConfirmer(read_line=lines("y"), write=shown.append)
    assert await confirmer("Delete it?", DELETE_PROMPT) is True
    assert "".join(shown).rstrip().endswith(DELETE_PROMPT)


def test_display_keeps_readable_unicode_but_escapes_invisible_marks():
    text = render_question('Delete the task "Café 📅 \u202eevil"?', DELETE_PROMPT)
    assert "Café 📅" in text
    assert "\u202e" not in text and "\\u202e" in text


async def test_prompts_are_serialised_and_answered_independently():
    events: list[str] = []
    answers = ["y", "n"]

    async def read_line():
        events.append("read")
        await anyio.sleep(0.05)
        return answers.pop(0)

    def write(text):
        events.append("ask " + text.split("\n")[1])

    confirmer = TerminalConfirmer(read_line=read_line, write=write)
    results: dict[str, bool] = {}

    async def ask(name):
        results[name] = await confirmer(name, DELETE_PROMPT)

    async with anyio.create_task_group() as tg:
        tg.start_soon(ask, "one")
        await anyio.sleep(0.01)
        tg.start_soon(ask, "two")
    assert events == ['ask "one"', "read", 'ask "two"', "read"]
    assert results == {"one": True, "two": False}


# --- the real stdin reader, on a pipe -----------------------------------------


@pytest.fixture
def pipe():
    r, w = os.pipe()
    yield r, w
    for fd in (r, w):
        try:
            os.close(fd)
        except OSError:
            pass


def ask_via(fd, timeout=0.2):
    confirmer = TerminalConfirmer(read_line=StdinReader(fd), write=lambda _: None)
    return lambda: fail_closed(confirmer, timeout=timeout)(None, form())


async def test_stdin_reader_after_timeout_next_answer_goes_to_next_prompt(pipe):
    r, w = pipe
    ask = ask_via(r)
    assert (await ask()).action == "cancel"  # nobody answered prompt one

    async def type_later(text):
        await anyio.sleep(0.05)
        os.write(w, text)

    async with anyio.create_task_group() as tg:
        tg.start_soon(type_later, b"n\n")
        second = await ask()
    assert second.action == "decline"  # the "n" reached prompt two, not a dead read

    async with anyio.create_task_group() as tg:
        tg.start_soon(type_later, b"y\n")
        third = await ask()
    assert third.action == "accept"


async def test_stdin_reader_ignores_typed_ahead_lines(pipe):
    r, w = pipe
    os.write(w, b"y\n")  # typed before the question was shown
    assert (await ask_via(r)()).action == "cancel"


async def test_stdin_reader_eof_is_no(pipe):
    r, w = pipe
    os.close(w)
    confirmer = TerminalConfirmer(read_line=StdinReader(r), write=lambda _: None)
    with anyio.fail_after(5):
        assert await confirmer("Delete it?", DELETE_PROMPT) is False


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


async def test_fail_closed_late_true_after_timeout_is_no():
    """A confirmer that ignores cancellation still can't say yes after the deadline."""

    async def stubborn_yes(message, prompt_line):
        with anyio.CancelScope(shield=True):
            await anyio.sleep(0.3)
        return True

    with anyio.fail_after(5):
        result = await fail_closed(stubborn_yes, timeout=0.1)(None, form())
    assert result.action == "cancel"


# --- the terminal raced against the HUD ----------------------------------------


class FakeHud:
    """Stands in for HudConfirmer: answers after a delay, or never (None)."""

    def __init__(self, answer=False, answer_after=None, reason="answered here"):
        self.answer = answer
        self.answer_after = answer_after
        self.reason = reason
        self.closed = None
        self.last_reason = None
        self.decided_first = None  # a click the board recorded before the terminal's answer

    async def __call__(self, message, prompt_line):
        if self.answer_after is None:
            await anyio.sleep_forever()
        await anyio.sleep(self.answer_after)
        self.last_reason = self.reason
        return self.answer

    def close(self, yes, reason):
        """Like the board: returns the question's actual result."""
        self.closed = (yes, reason)
        if self.decided_first is not None:
            self.last_reason = self.decided_first[1]
            return self.decided_first
        self.last_reason = reason
        return (yes, reason)


def quiet(_):
    pass


def slow_terminal():
    async def never():
        await anyio.sleep_forever()

    return TerminalConfirmer(read_line=never, write=quiet)


def eof_terminal():
    return TerminalConfirmer(read_line=lines(None), write=quiet, eof_is_answer=False)


def no_audit(message, yes, source):
    pass


async def test_terminal_eof_steps_out_when_not_an_answer():
    with anyio.move_on_after(0.1) as scope:
        await eof_terminal()("Delete it?", DELETE_PROMPT)
    assert scope.cancel_called


async def test_terminal_error_steps_out_when_not_an_answer():
    t = TerminalConfirmer(read_line=lines(OSError("tty gone")), write=quiet, eof_is_answer=False)
    with anyio.move_on_after(0.1) as scope:
        await t("Delete it?", DELETE_PROMPT)
    assert scope.cancel_called


async def test_first_answer_terminal_wins_closes_hud():
    hud = FakeHud(answer_after=1.0)
    terminal = TerminalConfirmer(read_line=lines("y"), write=quiet)
    c = FirstAnswerConfirmer(terminal, hud, write=quiet, audit=no_audit)
    with anyio.fail_after(0.5):
        assert await c("Delete it?", DELETE_PROMPT) is True
    assert hud.closed == (True, "answered in the terminal")


async def test_first_answer_hud_wins_tells_terminal():
    shown = []
    c = FirstAnswerConfirmer(
        slow_terminal(), FakeHud(answer=False, answer_after=0), write=shown.append, audit=no_audit
    )
    assert await c("Delete it?", DELETE_PROMPT) is False
    assert shown == ["answered in the HUD: no"]


async def test_first_answer_terminal_eof_leaves_hud():
    c = FirstAnswerConfirmer(
        eof_terminal(), FakeHud(answer=True, answer_after=0.05), write=quiet, audit=no_audit
    )
    assert await c("Delete it?", DELETE_PROMPT) is True


async def test_no_terminal_no_tab_still_no_at_timeout():
    seen = []
    c = FirstAnswerConfirmer(
        eof_terminal(),
        FakeHud(answer_after=None),
        write=quiet,
        audit=lambda m, y, s: seen.append((y, s)),
    )
    with anyio.fail_after(1.0):
        result = await fail_closed(c, timeout=0.1)(None, form())
    assert result.action == "cancel"
    assert seen == [(False, "timeout")]


async def test_hud_answer_prints_terminal_line_and_audits_source():
    shown, seen = [], []
    c = FirstAnswerConfirmer(
        slow_terminal(),
        FakeHud(answer=True, answer_after=0),
        write=shown.append,
        audit=lambda m, y, s: seen.append((m, y, s)),
    )
    assert await c("Delete it?", DELETE_PROMPT) is True
    assert shown == ["answered in the HUD: yes"]
    assert seen == [("Delete it?", True, "hud")]


async def test_audit_source_terminal():
    seen = []
    terminal = TerminalConfirmer(read_line=lines("n"), write=quiet)
    c = FirstAnswerConfirmer(
        terminal, FakeHud(answer_after=None), write=quiet, audit=lambda m, y, s: seen.append((y, s))
    )
    assert await c("Delete it?", DELETE_PROMPT) is False
    assert seen == [(False, "terminal")]


async def test_audit_source_dropped_connection():
    seen = []
    hud = FakeHud(answer=False, answer_after=0, reason="tab closed or connection lost")
    c = FirstAnswerConfirmer(
        slow_terminal(), hud, write=quiet, audit=lambda m, y, s: seen.append((y, s))
    )
    assert await c("Delete it?", DELETE_PROMPT) is False
    assert seen == [(False, "dropped connection")]


async def test_click_recorded_just_before_terminal_answer_wins():
    # Same tick: the board already holds the click when the terminal's "n" arrives.
    shown, seen = [], []
    hud = FakeHud(answer_after=None)
    hud.decided_first = (True, "answered here")
    terminal = TerminalConfirmer(read_line=lines("n"), write=quiet)
    c = FirstAnswerConfirmer(
        terminal, hud, write=shown.append, audit=lambda m, y, s: seen.append((y, s))
    )
    assert await c("Delete it?", DELETE_PROMPT) is True
    assert shown == ["answered in the HUD: yes"]
    assert seen == [(True, "hud")]


# --- with the real board, not a fake: cancellation runs HudConfirmer's cleanup ----


async def real_race(terminal_answer):
    from voice.hud_confirm import HudConfirmer, QuestionBoard

    board, seen, shown = QuestionBoard(), [], []

    async def late_read():
        await anyio.sleep(0.05)  # let the HUD side open its question first
        return terminal_answer

    terminal = TerminalConfirmer(read_line=late_read, write=quiet)
    c = FirstAnswerConfirmer(
        terminal,
        HudConfirmer(board, 60),
        write=shown.append,
        audit=lambda m, y, s: seen.append((y, s)),
    )
    with anyio.fail_after(1):
        result = await c("Delete it?", DELETE_PROMPT)
    return result, board, seen, shown


@pytest.mark.parametrize(("answer", "yes"), [("y", True), ("n", False)])
async def test_terminal_answer_stands_with_the_real_board(answer, yes):
    result, board, seen, shown = await real_race(answer)
    assert result is yes
    assert board._q.result == (yes, "answered in the terminal")  # what the popup shows
    assert seen == [(yes, "terminal")]
    assert shown == []


async def test_late_terminal_yes_is_no_everywhere():
    """One decision at the deadline: the result, popup, terminal and audit all say no."""
    from voice.hud_confirm import HudConfirmer, QuestionBoard

    board, seen, shown = QuestionBoard(), [], []

    async def late_yes():
        await anyio.sleep(0.15)  # after the board's deadline, before fail_closed's
        return "y"

    c = FirstAnswerConfirmer(
        TerminalConfirmer(read_line=late_yes, write=quiet),
        HudConfirmer(board, 0.05),
        write=shown.append,
        audit=lambda m, y, s: seen.append((y, s)),
    )
    with anyio.fail_after(2):
        result = await fail_closed(c, timeout=0.5)(None, form())
    assert result.action != "accept"
    assert board._q.result == (False, "timed out")
    assert seen == [(False, "timeout")]
    assert shown == ["no answer in time: no"]


async def test_hud_timeout_audits_timeout():
    seen, shown = [], []
    hud = FakeHud(answer=False, answer_after=0, reason="timed out")
    c = FirstAnswerConfirmer(
        slow_terminal(), hud, write=shown.append, audit=lambda m, y, s: seen.append((y, s))
    )
    assert await c("Delete it?", DELETE_PROMPT) is False
    assert seen == [(False, "timeout")]
    assert shown == ["no answer in time: no"]


# --- Ctrl-D at a real terminal is "no"; no terminal at all steps aside -------------


async def test_ctrl_d_at_a_real_terminal_is_no():
    from voice.confirm import terminal_for

    main, tty = os.openpty()
    try:
        shown = []
        terminal = terminal_for(tty, write=shown.append)

        async def press_ctrl_d_after_the_prompt():
            while not shown:  # anything typed before the question is thrown away
                await anyio.sleep(0.005)
            await anyio.sleep(0.02)
            os.write(main, b"\x04")  # Ctrl-D on an empty line: end of input

        async with anyio.create_task_group() as tg:
            tg.start_soon(press_ctrl_d_after_the_prompt)
            with anyio.fail_after(1):
                assert await terminal("Delete it?", DELETE_PROMPT) is False
    finally:
        os.close(main)
        os.close(tty)


async def test_no_terminal_at_all_steps_aside(pipe):
    from voice.confirm import terminal_for

    r, w = pipe
    os.close(w)  # like stdin at /dev/null: end of input at once
    terminal = terminal_for(r, write=quiet)
    with anyio.move_on_after(0.1) as scope:
        await terminal("Delete it?", DELETE_PROMPT)
    assert scope.cancel_called  # still waiting: the HUD or the timeout decides
