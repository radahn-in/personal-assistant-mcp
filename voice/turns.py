"""The voice session: one conversation with the assistant, one turn at a time.

The HUD's requests never touch the Claude client themselves. SDK and MCP
clients are bound to the task they were opened in, so a single worker task
(`VoiceSession.run`) owns the conversation and serves jobs from a size-1
stream; request handlers enqueue a job and wait for its result.

A turn that arrives while another runs is answered "busy" at once, never
queued. A caller that goes away doesn't stop its turn: the worker finishes it
and the result still lands in the history.
"""

import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

import anyio
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    CLIConnectionError,
    ProcessError,
    ResultMessage,
    TextBlock,
)

from voice.echo import is_echo, words
from voice.stt import Transcriber, clip_problem, decode_wav, transcript_problem

log = logging.getLogger(__name__)

Outcome = Literal["reply", "dropped", "busy", "error"]

BUSY = "still working on the last one, say it again"
UNREADABLE = "unreadable audio"
NOTHING_TO_SEND = "nothing to send"
TIMED_OUT = "timed out"
USAGE_LIMIT = "usage limit reached"
WENT_WRONG = "something went wrong; details in the terminal"
STOPPED = "voice service stopped; restart it"
ECHO = "sounded like Jarvis"

# What the HUD page says aloud besides replies; it keeps identical copies
# (tests/test_hud_page.py checks). The echo filter compares against these.
CONFIRM_PHRASE = "I need your OK in the terminal"
RESET_PHRASE = "I lost the thread and started a new conversation"
ERROR_PHRASES = {
    USAGE_LIMIT: "I couldn't reach Claude: usage limit reached",
    WENT_WRONG: "I couldn't reach Claude: something went wrong; details in the terminal",
}
FIXED_PHRASES = (CONFIRM_PHRASE, RESET_PHRASE, *ERROR_PHRASES.values())

EARLY_CUT_MAX_WORDS = 2
"""An early cut this short is treated as Jarvis even if it doesn't match: on
speakers Whisper can mishear his first word ("Okay" as "Yeah"), and that must
never reach Claude as the user's answer to his question."""

OPEN_TIMEOUT_S = 60.0
"""How long starting a conversation may take before the worker gives up."""

CLOSE_TIMEOUT_S = 10.0
"""How long to wait for a stuck conversation to shut down before moving on."""


def _ms_since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class TurnResult:
    outcome: Outcome
    heard: str | None = None
    reply: str | None = None
    reason: str | None = None
    conversation_reset: bool = False
    # Whole milliseconds per stage, on turns the worker served: whisper_ms,
    # model_ms (includes tools and any y/N wait), server_ms (submit to done).
    # None for a stage that didn't run; the whole dict is None if refused.
    timings: dict[str, int | None] | None = None
    # Early cuts (a voice within 1 s of his starting) dropped as his own echo,
    # since the last cut-in that went through to Claude. Other turns leave it
    # alone. On speakers his voice cuts him that early on every reply, so the
    # page turns headphones mode off at 2.
    echo_streak: int = 0
    at: str = field(default_factory=_now)

    def to_json(self) -> dict:
        return asdict(self)


class Assistant(Protocol):
    async def ask(self, text: str) -> str: ...


OpenAssistant = Callable[[], AbstractAsyncContextManager[Assistant]]


LIMIT_ERRORS = frozenset({"rate_limit", "billing_error"})
"""`AssistantMessage.error` kinds that mean the account can't run more turns."""


class AssistantError(Exception):
    """Claude answered with an error (usage limit, API failure, ...), not a reply.

    The SDK reports these on messages instead of raising, so `SdkAssistant`
    raises this. `str()` carries the kind and any text, for the terminal log.
    """

    def __init__(self, kind: str, detail: str = "", *, usage_limit: bool = False):
        self.kind = kind
        self.usage_limit = usage_limit
        label = "usage limit reached" if usage_limit else "Claude reported an error"
        super().__init__(f"{label} ({kind})" + (f": {detail}" if detail else ""))


def _text(message: AssistantMessage) -> str:
    return "\n".join(b.text for b in message.content if isinstance(b, TextBlock))


def _error_in(message: object) -> AssistantError | None:
    """The error a response message reports, if it reports one."""
    if isinstance(message, AssistantMessage) and message.error:
        return AssistantError(
            message.error, _text(message), usage_limit=message.error in LIMIT_ERRORS
        )
    if isinstance(message, ResultMessage) and message.is_error:
        detail = "; ".join(message.errors or []) or message.result or ""
        return AssistantError(
            message.subtype, detail, usage_limit=message.api_error_status == 429
        )
    return None


class SdkAssistant:
    """One Claude conversation through the Agent SDK."""

    def __init__(self, client: ClaudeSDKClient) -> None:
        self._client = client

    async def ask(self, text: str) -> str:
        """The reply's text; raises `AssistantError` if Claude reported one."""
        await self._client.query(text)
        parts: list[str] = []
        error: AssistantError | None = None
        # Read to the end even after an error, so nothing of this turn is
        # left over to be read as the next turn's answer.
        async for message in self._client.receive_response():
            error = error or _error_in(message)
            if isinstance(message, AssistantMessage) and not message.error:
                parts.append(_text(message))
        if error is not None:
            raise error
        return "\n".join(p for p in parts if p)


@asynccontextmanager
async def open_sdk_assistant(
    options: ClaudeAgentOptions,
) -> AsyncIterator[SdkAssistant]:
    async with ClaudeSDKClient(options=options) as client:
        yield SdkAssistant(client)


def _spoken_for(result: TurnResult) -> str | None:
    """What the page reads aloud for a result (as `spokenFor` in the page),
    or None if it says nothing."""
    parts = []
    if result.outcome == "reply" and result.reply:
        parts.append(result.reply)
    if result.outcome == "error":
        reason = result.reason or "unknown"
        parts.append(ERROR_PHRASES.get(reason, "Voice error: " + reason))
    if result.conversation_reset:
        parts.append(RESET_PHRASE)
    return ". ".join(parts) or None


@dataclass
class _Job:
    kind: Literal["audio", "text", "reset"]
    payload: bytes | str | None = None
    during_speech: bool = False  # recorded while the page was speaking
    early_cut: bool = False  # ...and it cut him off within 1 s of his starting
    timings: dict[str, int | None] = field(
        default_factory=lambda: dict.fromkeys(("whisper_ms", "model_ms", "server_ms"))
    )
    done: anyio.Event = field(default_factory=anyio.Event)
    result: TurnResult | bool | None = None


class _Conversation:
    """The open assistant, which the worker can throw away and reopen."""

    def __init__(self, open_assistant: OpenAssistant, open_timeout: float) -> None:
        self._open = open_assistant
        self._open_timeout = open_timeout
        self._context: AbstractAsyncContextManager[Assistant] | None = None
        self.assistant: Assistant | None = None

    async def open(self) -> None:
        context = self._open()
        # A hang here would leave the session busy forever; a TimeoutError
        # instead stops the worker, and every caller hears it stopped.
        with anyio.fail_after(self._open_timeout):
            self.assistant = await context.__aenter__()
        self._context = context

    async def close(self) -> None:
        context, self._context, self.assistant = self._context, None, None
        if context is None:
            return
        with anyio.move_on_after(CLOSE_TIMEOUT_S, shield=True):
            try:
                await context.__aexit__(None, None, None)
            except Exception:
                log.exception("closing the conversation failed")

    async def rebuild(self) -> None:
        await self.close()
        await self.open()


class VoiceSession:
    def __init__(
        self,
        transcriber: Transcriber,
        *,
        turn_timeout: float = 240.0,
        history_size: int = 50,
        open_timeout: float = OPEN_TIMEOUT_S,
    ) -> None:
        self._transcriber = transcriber
        self._open_timeout = open_timeout
        self._turn_timeout = turn_timeout
        self._history: deque[TurnResult] = deque(maxlen=history_size)
        self._send, self._receive = anyio.create_memory_object_stream[_Job](1)
        self._busy = False
        self._broken = False
        self._job: _Job | None = None
        self._state = "idle"
        self._question: str | None = None
        self._last_spoken: str | None = None  # what the page last read aloud
        self._echo_streak = 0

    # --- the worker ---------------------------------------------------------

    async def run(self, open_assistant: OpenAssistant) -> None:
        """Own the conversation and serve jobs, one at a time, forever."""
        try:
            conversation = _Conversation(open_assistant, self._open_timeout)
            await conversation.open()
            try:
                async with self._receive:
                    async for job in self._receive:
                        try:
                            job.result = await self._serve(job, conversation)
                            if isinstance(job.result, TurnResult):
                                job.result.timings = job.timings
                                self._count_echo(job, job.result)
                        finally:
                            if job.result is not None:
                                self._finish(job)
            finally:
                await conversation.close()
        finally:
            self._broken = True
            job = self._job
            if job is not None and not job.done.is_set():
                job.result = False if job.kind == "reset" else self._stopped()
                self._finish(job)

    async def _serve(self, job: _Job, conversation: _Conversation) -> TurnResult | bool:
        if job.kind == "reset":
            await conversation.rebuild()
            self._last_spoken = None
            return True
        heard: str | TurnResult | None = None
        try:
            if job.kind == "audio":
                assert isinstance(job.payload, bytes)
                heard = await self._listen(job.payload, job)
            else:
                assert isinstance(job.payload, str)
                heard = job.payload.strip() or TurnResult(
                    "dropped", reason=NOTHING_TO_SEND
                )
            if isinstance(heard, TurnResult):
                return heard
            if job.during_speech and self._sounds_like_jarvis(heard, job.early_cut):
                return TurnResult("dropped", heard=heard, reason=ECHO)
            assert conversation.assistant is not None
            self._state = "thinking"
            try:
                started = time.monotonic()
                try:
                    with anyio.fail_after(self._turn_timeout):
                        reply = await conversation.assistant.ask(heard)
                finally:
                    job.timings["model_ms"] = _ms_since(started)
                return TurnResult("reply", heard=heard, reply=reply)
            except TimeoutError:
                log.exception("voice turn timed out; starting a new conversation")
                lost = TurnResult("error", heard=heard, reason=TIMED_OUT)
            except (CLIConnectionError, ProcessError):
                log.exception("Claude Code stopped; starting a new conversation")
                lost = TurnResult("error", heard=heard, reason=WENT_WRONG)
        except Exception as e:
            log.exception("voice turn failed")
            if isinstance(e, AssistantError):
                limited = e.usage_limit
            else:
                limited = "limit" in str(e).lower()
            reason = USAGE_LIMIT if limited else WENT_WRONG
            return TurnResult(
                "error", heard=heard if isinstance(heard, str) else None, reason=reason
            )
        # Outside the handler above: if a new conversation can't be opened,
        # the worker stops and the session reports it.
        await conversation.rebuild()
        lost.conversation_reset = True
        return lost

    async def _listen(self, wav: bytes, job: _Job) -> str | TurnResult:
        """The transcript to send, or why the clip was dropped."""
        try:
            samples = decode_wav(wav)
        except ValueError:
            return TurnResult("dropped", reason=UNREADABLE)
        problem = clip_problem(samples)
        if problem:
            return TurnResult("dropped", reason=problem)
        self._state = "transcribing"
        started = time.monotonic()
        transcript = await anyio.to_thread.run_sync(
            self._transcriber.transcribe, samples
        )
        job.timings["whisper_ms"] = _ms_since(started)
        heard = transcript.text.strip()
        problem = transcript_problem(transcript)
        if problem:
            return TurnResult("dropped", heard=heard, reason=problem)
        return heard

    def _sounds_like_jarvis(self, heard: str, early_cut: bool) -> bool:
        if early_cut and len(words(heard)) <= EARLY_CUT_MAX_WORDS:
            return True
        return is_echo(heard, self._spoken_texts())

    def _count_echo(self, job: _Job, result: TurnResult) -> None:
        if job.early_cut and result.reason == ECHO:
            self._echo_streak += 1
        elif job.during_speech and result.outcome in ("reply", "error"):
            self._echo_streak = 0  # a cut-in went through: not speakers
        result.echo_streak = self._echo_streak

    def _spoken_texts(self) -> list[str]:
        """What the page may have been saying: the last thing it read aloud
        (none on the first turn or after a reset), plus its fixed lines."""
        texts = list(FIXED_PHRASES)
        if self._last_spoken:
            texts.insert(0, self._last_spoken)
        return texts

    def _finish(self, job: _Job) -> None:
        """End a job: record it, free the session, wake the caller."""
        if isinstance(job.result, TurnResult):
            self._history.append(job.result)
            spoken = _spoken_for(job.result)
            if spoken is not None:
                self._last_spoken = spoken
        self._busy = False
        self._state = "idle"
        self._question = None
        job.done.set()

    # --- the request side ---------------------------------------------------

    def _stopped(self) -> TurnResult:
        return TurnResult("error", reason=STOPPED)

    async def _submit(self, job: _Job) -> TurnResult | bool:
        refused = self._refusal()
        if refused is not None:
            if job.kind == "reset":
                return False
            self._history.append(refused)
            return refused
        started = time.monotonic()
        self._busy = True
        self._job = job
        try:
            self._send.send_nowait(job)
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            job.result = False if job.kind == "reset" else self._stopped()
            self._finish(job)
        # Waiting is all a caller does: if it's cancelled, the turn goes on.
        await job.done.wait()
        assert job.result is not None
        if isinstance(job.result, TurnResult) and job.result.timings is not None:
            job.result.timings["server_ms"] = _ms_since(started)
        return job.result

    def _refusal(self) -> TurnResult | None:
        """Why a new job can't start right now, if it can't."""
        if self._broken:
            return self._stopped()
        if self._busy:
            return TurnResult("busy", reason=BUSY)
        return None

    async def submit_audio(
        self, wav: bytes, *, during_speech: bool = False, early_cut: bool = False
    ) -> TurnResult:
        """`during_speech`: the clip began while the page was speaking, so it
        is dropped if it sounds like Jarvis himself (see `voice.echo`).
        `early_cut`: it cut him off within 1 s of his starting."""
        job = _Job("audio", wav, during_speech=during_speech, early_cut=early_cut)
        result = await self._submit(job)
        assert isinstance(result, TurnResult)
        return result

    async def submit_text(self, text: str) -> TurnResult:
        result = await self._submit(_Job("text", text))
        assert isinstance(result, TurnResult)
        return result

    async def reset(self) -> bool:
        """Start a new conversation. `False` while a turn runs."""
        return await self._submit(_Job("reset")) is True

    def status(self) -> dict:
        return {
            "state": self._state,
            "question": self._question,
            "history": [r.to_json() for r in self._history],
        }

    # --- for AnnouncingConfirmer --------------------------------------------

    def on_confirm_ask(self, message: str) -> None:
        self._state = "awaiting_confirmation"
        self._question = message

    def on_confirm_done(self) -> None:
        self._question = None
        if self._state == "awaiting_confirmation":
            self._state = "thinking"
