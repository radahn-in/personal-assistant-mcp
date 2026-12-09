"""Part 4: one conversation, one turn at a time, with limits and a history."""

from contextlib import asynccontextmanager

import anyio
import numpy
import pytest
from claude_agent_sdk import AssistantMessage, ProcessError, ResultMessage, TextBlock

from tests.helpers import (
    FakeAssistant,
    FakeOpener,
    FakeTranscriber,
    form,
    tone_wav,
    wait_until,
    wav,
)
from voice.confirm import AnnouncingConfirmer, fail_closed
from voice.stt import Transcript
from voice.turns import AssistantError, SdkAssistant, VoiceSession

pytestmark = pytest.mark.anyio

GUARD_S = 5  # a bug fails a test in seconds, never hangs it


@asynccontextmanager
async def running(session: VoiceSession, open_fake: FakeOpener):
    """Run the session's worker for the duration of the block."""
    with anyio.fail_after(GUARD_S):
        async with anyio.create_task_group() as tg:
            tg.start_soon(session.run, open_fake)
            yield
            tg.cancel_scope.cancel()


def last(session: VoiceSession) -> dict:
    return session.status()["history"][-1]


# --- what reaches the assistant ----------------------------------------------


async def test_text_turn_reaches_assistant_verbatim():
    open_fake = FakeOpener(FakeAssistant(reply="You have two tasks."))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        result = await session.submit_text("  Delete  X ")
    assert open_fake.assistant.asked == ["Delete  X"]
    assert result.outcome == "reply"
    assert result.reply == "You have two tasks."
    assert result.heard == "Delete  X"


async def test_blank_text_is_dropped():
    open_fake = FakeOpener()
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        result = await session.submit_text("   ")
    assert (result.outcome, result.reason) == ("dropped", "nothing to send")
    assert open_fake.assistant.asked == []


async def test_audio_turn_returns_raw_transcript():
    open_fake = FakeOpener()
    session = VoiceSession(FakeTranscriber(" what's on Tomorrow?? "))
    async with running(session, open_fake):
        result = await session.submit_audio(tone_wav())
    assert result.outcome == "reply"
    assert result.heard == "what's on Tomorrow??"
    assert open_fake.assistant.asked == [result.heard]


async def test_quiet_and_short_clips_never_transcribed():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener()
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        quiet = await session.submit_audio(wav(numpy.zeros(16_000, numpy.int16)))
        short = await session.submit_audio(tone_wav(0.2))
    assert (quiet.outcome, quiet.reason) == ("dropped", "too quiet")
    assert (short.outcome, short.reason) == ("dropped", "too short")
    assert transcriber.calls == 0
    assert open_fake.assistant.asked == []


async def test_bad_audio_dropped():
    transcriber = FakeTranscriber()
    session = VoiceSession(transcriber)
    async with running(session, FakeOpener()):
        result = await session.submit_audio(b"junk")
    assert (result.outcome, result.reason) == ("dropped", "unreadable audio")
    assert transcriber.calls == 0


async def test_hallucination_dropped_with_heard():
    open_fake = FakeOpener()
    session = VoiceSession(FakeTranscriber("Thank you for watching."))
    async with running(session, open_fake):
        result = await session.submit_audio(tone_wav())
    assert (result.outcome, result.reason) == ("dropped", "didn't catch that")
    assert result.heard == "Thank you for watching."
    assert open_fake.assistant.asked == []


# --- one turn at a time ------------------------------------------------------


async def test_busy_while_turn_runs():
    release = anyio.Event()
    open_fake = FakeOpener(FakeAssistant(block=release))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        async with anyio.create_task_group() as tg:
            tg.start_soon(session.submit_text, "first")
            await wait_until(lambda: open_fake.assistant.asked)
            with anyio.fail_after(0.5):
                second = await session.submit_text("second")
            assert second.outcome == "busy"
            assert second.reason == "still working on the last one, say it again"
            assert open_fake.assistant.asked == ["first"]
            assert last(session)["outcome"] == "busy"
            release.set()
        assert last(session)["outcome"] == "reply"
        assert session.status()["state"] == "idle"
        assert (await session.submit_text("third")).outcome == "reply"


async def test_reset_refused_during_turn():
    release = anyio.Event()
    open_fake = FakeOpener(FakeAssistant(block=release))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        async with anyio.create_task_group() as tg:
            tg.start_soon(session.submit_text, "first")
            await wait_until(lambda: open_fake.assistant.asked)
            assert await session.reset() is False
            release.set()
        assert open_fake.opens == 1
        assert await session.reset() is True
        assert (open_fake.opens, open_fake.closes) == (2, 1)
        assert session.status()["state"] == "idle"


# --- failures ----------------------------------------------------------------


async def test_error_keeps_conversation():
    assistant = FakeAssistant(error=RuntimeError("Claude usage limit reached"))
    open_fake = FakeOpener(assistant)
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        result = await session.submit_text("hi")
        assert (result.outcome, result.reason) == ("error", "usage limit reached")
        assert result.heard == "hi"
        assert result.conversation_reset is False
        assert open_fake.opens == 1
        assistant.error = None
        assert (await session.submit_text("again")).outcome == "reply"


async def test_other_errors_are_generic():
    assistant = FakeAssistant(error=ValueError("boom"))
    session = VoiceSession(FakeTranscriber())
    async with running(session, FakeOpener(assistant)):
        result = await session.submit_text("hi")
    assert result.outcome == "error"
    assert result.reason == "something went wrong; details in the terminal"


async def test_timeout_rebuilds():
    assistant = FakeAssistant(block=anyio.Event())  # never set
    open_fake = FakeOpener(assistant)
    session = VoiceSession(FakeTranscriber(), turn_timeout=0.2)
    async with running(session, open_fake):
        result = await session.submit_text("hi")
        assert (result.outcome, result.reason) == ("error", "timed out")
        assert result.conversation_reset is True
        assert (open_fake.opens, open_fake.closes) == (2, 1)
        assistant.block = None
        assert (await session.submit_text("again")).outcome == "reply"
        assert session.status()["state"] == "idle"


async def test_process_death_rebuilds():
    assistant = FakeAssistant(error=ProcessError("claude exited", exit_code=1))
    open_fake = FakeOpener(assistant)
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        result = await session.submit_text("hi")
        assert result.outcome == "error"
        assert result.conversation_reset is True
        assert (open_fake.opens, open_fake.closes) == (2, 1)
        assistant.error = None
        assert (await session.submit_text("again")).outcome == "reply"


async def test_caller_cancelled_turn_still_finishes():
    release = anyio.Event()
    open_fake = FakeOpener(FakeAssistant(block=release))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        with anyio.move_on_after(0.1):
            await session.submit_text("hi")
        assert session.status()["state"] == "thinking"
        release.set()
        await wait_until(lambda: session.status()["state"] == "idle")
        assert last(session)["outcome"] == "reply"
        assert last(session)["heard"] == "hi"


async def test_history_capped():
    session = VoiceSession(FakeTranscriber(), history_size=3)
    async with running(session, FakeOpener()):
        for i in range(5):
            await session.submit_text(f"turn {i}")
    assert [h["heard"] for h in session.status()["history"]] == [
        "turn 2",
        "turn 3",
        "turn 4",
    ]


async def test_worker_crash_fails_requests_fast():
    session = VoiceSession(FakeTranscriber())
    open_fake = FakeOpener(fail=RuntimeError("claude not installed"))
    with anyio.fail_after(1):
        async with anyio.create_task_group() as tg:

            async def worker():
                with pytest.raises(RuntimeError):
                    await session.run(open_fake)

            tg.start_soon(session.submit_text, "before the crash")
            tg.start_soon(worker)
        current = last(session)
        later = await session.submit_text("after the crash")
    stopped = ("error", "voice service stopped; restart it")
    assert (current["outcome"], current["reason"]) == stopped
    assert (later.outcome, later.reason) == stopped
    assert session.status()["state"] == "idle"


# --- status and confirmations ------------------------------------------------


async def test_status_during_confirmation():
    release = anyio.Event()
    open_fake = FakeOpener(FakeAssistant(block=release))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake):
        assert session.status() == {"state": "idle", "question": None, "history": []}
        async with anyio.create_task_group() as tg:
            tg.start_soon(session.submit_text, "delete X")
            await wait_until(lambda: open_fake.assistant.asked)
            assert session.status()["state"] == "thinking"
            session.on_confirm_ask('Delete the task "X"?')
            status = session.status()
            assert status["state"] == "awaiting_confirmation"
            assert status["question"] == 'Delete the task "X"?'
            session.on_confirm_done()
            status = session.status()
            assert (status["state"], status["question"]) == ("thinking", None)
            release.set()
        assert session.status()["state"] == "idle"


async def test_announcing_confirmer_clears_on_every_ending():
    events: list[str] = []

    def wrap(inner):
        return AnnouncingConfirmer(
            inner, lambda m: events.append(f"ask {m}"), lambda: events.append("done")
        )

    def answer(value):
        async def inner(message, prompt_line):
            return value

        return inner

    assert await wrap(answer(True))("q?", "[y/N]") is True
    assert await wrap(answer(False))("q?", "[y/N]") is False

    async def raises(message, prompt_line):
        raise OSError("terminal gone")

    with pytest.raises(OSError):
        await wrap(raises)("q?", "[y/N]")

    async def hangs(message, prompt_line):
        await anyio.sleep_forever()

    with anyio.move_on_after(0.05):
        await wrap(hangs)("q?", "[y/N]")

    assert events == ["ask q?", "done"] * 4


async def test_late_true_through_wrapper_is_no():
    done: list[bool] = []

    async def late_yes(message, prompt_line):
        with anyio.CancelScope(shield=True):
            await anyio.sleep(0.3)
        return True

    callback = fail_closed(
        AnnouncingConfirmer(late_yes, lambda m: None, lambda: done.append(True)),
        timeout=0.1,
    )
    with anyio.fail_after(GUARD_S):
        result = await callback(None, form())
    assert result.action == "cancel"
    assert done == [True]


# --- starting a conversation can't hang the session ---------------------------


async def test_rebuild_that_hangs_stops_the_service():
    assistant = FakeAssistant(block=anyio.Event())  # never set
    open_fake = FakeOpener(assistant)
    session = VoiceSession(FakeTranscriber(), turn_timeout=0.1, open_timeout=0.1)
    with anyio.fail_after(1):
        async with anyio.create_task_group() as tg:

            async def worker():
                with pytest.raises(TimeoutError):
                    await session.run(open_fake)

            tg.start_soon(worker)
            await wait_until(lambda: open_fake.opens == 1)
            open_fake.hang = True
            current = await session.submit_text("hi")
        later = await session.submit_text("again")
    stopped = ("error", "voice service stopped; restart it")
    assert (current.outcome, current.reason) == stopped
    assert (later.outcome, later.reason) == stopped


async def test_reset_that_hangs_stops_the_service():
    open_fake = FakeOpener()
    session = VoiceSession(FakeTranscriber(), open_timeout=0.1)
    with anyio.fail_after(1):
        async with anyio.create_task_group() as tg:

            async def worker():
                with pytest.raises(TimeoutError):
                    await session.run(open_fake)

            tg.start_soon(worker)
            await wait_until(lambda: open_fake.opens == 1)
            open_fake.hang = True
            assert await session.reset() is False
        later = await session.submit_text("again")
    assert (later.outcome, later.reason) == (
        "error",
        "voice service stopped; restart it",
    )
    assert session.status()["state"] == "idle"


# --- the real SDK's error reporting -------------------------------------------


class StubClient:
    """Stands in for `ClaudeSDKClient`: records queries, replays scripted messages."""

    def __init__(self, *messages):
        self.messages = messages
        self.queries: list[str] = []

    async def query(self, text):
        self.queries.append(text)

    async def receive_response(self):
        for message in self.messages:
            yield message


def said(*texts, error=None):
    return AssistantMessage(
        content=[TextBlock(t) for t in texts], model="claude", error=error
    )


def result(is_error=False, **fields):
    return ResultMessage(
        subtype=fields.pop("subtype", "success"),
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="s",
        **fields,
    )


async def sdk_turn(client: StubClient, text: str = "hi"):
    @asynccontextmanager
    async def open_stub():
        yield SdkAssistant(client)

    session = VoiceSession(FakeTranscriber())
    async with running(session, open_stub):
        return await session.submit_text(text)


async def test_sdk_reply_joins_text():
    client = StubClient(
        said("You have two tasks."), said("Both are due Friday."), result()
    )
    got = await sdk_turn(client, "what's pending?")
    assert client.queries == ["what's pending?"]
    assert got.outcome == "reply"
    assert got.reply == "You have two tasks.\nBoth are due Friday."


async def test_sdk_rate_limit_is_usage_limit_and_keeps_conversation():
    client = StubClient(
        said("You've hit your limit", error="rate_limit"), result(is_error=True)
    )
    got = await sdk_turn(client)
    assert (got.outcome, got.reason) == ("error", "usage limit reached")
    assert got.conversation_reset is False


async def test_sdk_error_result_is_generic():
    got = await sdk_turn(
        StubClient(
            said("partial"), result(is_error=True, subtype="error_during_execution")
        )
    )
    assert (got.outcome, got.reason) == (
        "error",
        "something went wrong; details in the terminal",
    )


async def test_sdk_server_error_is_generic_even_if_text_says_limit():
    got = await sdk_turn(
        StubClient(said("Rate limited upstream", error="server_error"), result())
    )
    assert (got.outcome, got.reason) == (
        "error",
        "something went wrong; details in the terminal",
    )


# --- the echo filter (Part 5) ------------------------------------------------

DENTIST = "You have the dentist tomorrow at 10."


def hears(transcriber: FakeTranscriber, text: str) -> None:
    transcriber.transcript = Transcript(text, (0.1,))


async def test_echo_during_speech_is_dropped_before_ask():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "the dentist tomorrow at 10")
        result = await session.submit_audio(tone_wav(), during_speech=True)
    assert (result.outcome, result.reason) == ("dropped", "sounded like Jarvis")
    assert result.heard == "the dentist tomorrow at 10"
    assert open_fake.assistant.asked == ["what's tomorrow"]


async def test_real_interruption_during_speech_goes_through():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "what about Friday")
        result = await session.submit_audio(tone_wav(), during_speech=True)
    assert result.outcome == "reply"
    assert open_fake.assistant.asked == ["what's tomorrow", "what about Friday"]


async def test_no_filter_without_flag():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "the dentist tomorrow at 10")
        result = await session.submit_audio(tone_wav())
    assert result.outcome == "reply"
    assert open_fake.assistant.asked[-1] == "the dentist tomorrow at 10"


async def test_echo_of_fixed_phrase_on_first_turn():
    transcriber = FakeTranscriber("I need your OK in the terminal")
    open_fake = FakeOpener()
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        echo = await session.submit_audio(tone_wav(), during_speech=True)
        hears(transcriber, "what's on tomorrow")
        real = await session.submit_audio(tone_wav(), during_speech=True)
    assert (echo.outcome, echo.reason) == ("dropped", "sounded like Jarvis")
    assert real.outcome == "reply"
    assert open_fake.assistant.asked == ["what's on tomorrow"]


async def test_echo_of_error_phrase():
    transcriber = FakeTranscriber()
    limited = AssistantError("rate_limit", usage_limit=True)
    open_fake = FakeOpener(FakeAssistant(error=limited))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        first = await session.submit_text("hi")
        hears(transcriber, "I couldn't reach Claude usage limit reached")
        echo = await session.submit_audio(tone_wav(), during_speech=True)
    assert first.reason == "usage limit reached"
    assert (echo.outcome, echo.reason) == ("dropped", "sounded like Jarvis")
    assert open_fake.assistant.asked == ["hi"]


async def test_after_reset_only_fixed_phrases_count():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        assert await session.reset()
        hears(transcriber, "the dentist tomorrow at 10")
        old = await session.submit_audio(tone_wav(), during_speech=True)
        hears(transcriber, "I lost the thread and started a new conversation")
        fixed = await session.submit_audio(tone_wav(), during_speech=True)
    assert old.outcome == "reply"
    assert (fixed.outcome, fixed.reason) == ("dropped", "sounded like Jarvis")


# --- timings (Part 5) --------------------------------------------------------


class SlowAssistant(FakeAssistant):
    async def ask(self, text: str) -> str:
        await anyio.sleep(0.05)
        return await super().ask(text)


async def test_timings_for_audio_reply():
    session = VoiceSession(FakeTranscriber())
    async with running(session, FakeOpener(SlowAssistant())):
        result = await session.submit_audio(tone_wav())
    t = result.timings
    assert all(isinstance(t[k], int) for k in ("whisper_ms", "model_ms", "server_ms"))
    assert t["model_ms"] >= 50
    assert t["server_ms"] >= t["model_ms"] + t["whisper_ms"]


async def test_timings_for_text_turn():
    session = VoiceSession(FakeTranscriber())
    async with running(session, FakeOpener()):
        result = await session.submit_text("hi")
    assert result.timings["whisper_ms"] is None
    assert isinstance(result.timings["model_ms"], int)


async def test_timings_for_dropped_clips():
    transcriber = FakeTranscriber("I need your OK in the terminal")
    session = VoiceSession(transcriber)
    async with running(session, FakeOpener()):
        quiet = await session.submit_audio(wav(numpy.zeros(16_000, numpy.int16)))
        echo = await session.submit_audio(tone_wav(), during_speech=True)
    assert quiet.timings["whisper_ms"] is None and quiet.timings["model_ms"] is None
    assert echo.reason == "sounded like Jarvis"
    assert isinstance(echo.timings["whisper_ms"], int)
    assert echo.timings["model_ms"] is None


async def test_busy_has_no_timings():
    release = anyio.Event()
    open_fake = FakeOpener(FakeAssistant(block=release))
    session = VoiceSession(FakeTranscriber())
    async with running(session, open_fake), anyio.create_task_group() as tg:
        tg.start_soon(session.submit_text, "first")
        await wait_until(lambda: open_fake.assistant.asked == ["first"])
        busy = await session.submit_text("second")
        release.set()
    assert busy.outcome == "busy"
    assert busy.timings is None


async def test_echo_of_error_followed_by_reset_phrase():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(block=anyio.Event()))
    session = VoiceSession(transcriber, turn_timeout=0.05)
    async with running(session, open_fake):
        lost = await session.submit_text("hi")
        hears(transcriber, "timed out I lost the thread")
        echo = await session.submit_audio(tone_wav(), during_speech=True)
    assert lost.conversation_reset
    assert (echo.outcome, echo.reason) == ("dropped", "sounded like Jarvis")


# --- the echo streak behind headphones auto-off (Part 5) ---------------------
#
# Only early cuts (the page heard a voice within 1 s of his starting) that were
# dropped as echo count; on speakers his own voice cuts him that fast, every
# time. Turns in between leave the count alone; a cut-in that goes through
# resets it.

OKAY_QUESTION = "Okay, want me to add it?"


async def test_late_corrections_never_switch_headphones_off():
    """Dropped, repeated while he's silent and passed, dropped again: real
    corrections cut in late, so the streak stays 0 and headphones stay on."""
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "the dentist tomorrow at 10")
        first = await session.submit_audio(tone_wav(), during_speech=True)
        repeat = await session.submit_audio(tone_wav())
        again = await session.submit_audio(tone_wav(), during_speech=True)
    assert first.reason == again.reason == "sounded like Jarvis"
    assert repeat.outcome == "reply"
    assert (first.echo_streak, repeat.echo_streak, again.echo_streak) == (0, 0, 0)


async def test_speakers_switch_headphones_off_after_two_replies():
    """On speakers: his reply is cut early and dropped, you ask again (not
    checked), the next reply is cut early and dropped: the streak reaches 2."""
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "you have the dentist")
        first = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
        hears(transcriber, "what's on Friday")
        ask = await session.submit_audio(tone_wav())
        hears(transcriber, "you have the dentist")
        second = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
    assert (first.echo_streak, ask.echo_streak, second.echo_streak) == (1, 1, 2)


async def test_cut_in_that_goes_through_resets_streak():
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("what's tomorrow")
        hears(transcriber, "you have the dentist")
        first = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
        hears(transcriber, "what about Friday then")
        real = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
    assert first.echo_streak == 1
    assert (real.outcome, real.echo_streak) == ("reply", 0)


async def test_early_cut_misheard_short_fragment_is_echo():
    """Whisper hears his "Okay" as "Yeah": no match, but an early cut of one
    or two words is treated as him, so it never answers his own question."""
    transcriber = FakeTranscriber()
    open_fake = FakeOpener(FakeAssistant(reply=OKAY_QUESTION))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        await session.submit_text("remind me to call mom")
        hears(transcriber, "Yeah")
        early = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
        late = await session.submit_audio(tone_wav(), during_speech=True)
    assert (early.outcome, early.reason, early.echo_streak) == (
        "dropped",
        "sounded like Jarvis",
        1,
    )
    assert late.outcome == "reply"  # a late "Yeah" isn't his word: it's yours
    assert open_fake.assistant.asked == ["remind me to call mom", "Yeah"]


async def test_early_cut_three_words_not_his_go_through():
    transcriber = FakeTranscriber("what about Friday")
    open_fake = FakeOpener(FakeAssistant(reply=DENTIST))
    session = VoiceSession(transcriber)
    async with running(session, open_fake):
        result = await session.submit_audio(
            tone_wav(), during_speech=True, early_cut=True
        )
    assert result.outcome == "reply"
