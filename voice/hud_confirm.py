"""The question the HUD popup can answer: one at a time, owned by one tab.

The board holds the pending y/N question that `fail_closed` is waiting on. A
tab claims it by opening the held connection (it gets a one-off owner token),
and only that token, on that question, before the deadline, can answer it.
Everything is one-shot: the first decision stands, whoever makes it (a click,
the terminal, the timeout, or the owner's connection dropping), and any later
answer is ignored. Only a person clicking in the HUD may answer through it;
see the answer route in `voice.service` for the rule that keeps it that way.
"""

import secrets
import time
from dataclasses import dataclass, field

import anyio

BEAT_S = 1.0
"""How often the held connection writes, so a closed tab is noticed within ~1 s."""

DROPPED_REASON = "tab closed or connection lost"
TIMED_OUT_REASON = "timed out"

DEADLINE_MARGIN_S = 1.0
"""The board's deadline is this much earlier than `fail_closed`'s, so anything
the board accepts reaches `fail_closed` in time: one decision, made here."""

YES_LABELS = {
    "Permanently delete this? [y/N]": "Yes, delete it",
    "Move this event to the new time? [y/N]": "Yes, move it",
}
DEFAULT_YES_LABEL = "Yes, allow it"


def yes_label_for(prompt_line: str) -> str:
    """The Yes button's text, from the client's fixed prompt line, never the model."""
    return YES_LABELS.get(prompt_line, DEFAULT_YES_LABEL)


@dataclass
class PendingQuestion:
    id: str
    message: str
    prompt_line: str
    deadline: float  # time.monotonic()
    owner_token: str | None = None
    result: tuple[bool, str] | None = None
    decided: anyio.Event = field(default_factory=anyio.Event)

    def seconds_left(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    async def wait_result(self, timeout: float) -> tuple[bool, str] | None:
        with anyio.move_on_after(timeout):
            await self.decided.wait()
        return self.result


class QuestionBoard:
    """At most one open question; the last decided one is kept for its stream."""

    def __init__(self) -> None:
        self._q: PendingQuestion | None = None

    def _open_q(self, qid: str) -> PendingQuestion | None:
        q = self._q
        if q is None or q.id != qid or q.result is not None:
            return None
        return q

    def open(self, message: str, prompt_line: str, timeout: float) -> str:
        if self._q is not None and self._q.result is None:
            raise RuntimeError("a question is already open")
        qid = secrets.token_urlsafe(16)
        self._q = PendingQuestion(qid, message, prompt_line, time.monotonic() + timeout)
        return qid

    def public(self) -> dict | None:
        q = self._q
        if q is None or q.result is not None:
            return None
        return {
            "id": q.id,
            "message": q.message,
            "prompt": q.prompt_line.removesuffix(" [y/N]"),
            "yes_label": yes_label_for(q.prompt_line),
            "seconds_left": self.seconds_left(q.id),
            "owned": q.owner_token is not None,
        }

    def get(self, qid: str) -> PendingQuestion | None:
        """This question, open or decided, while it is still the board's last one.

        A held stream keeps the object, so it ends with its own result even
        after a newer question has taken the board's place.
        """
        q = self._q
        return q if q is not None and q.id == qid else None

    def seconds_left(self, qid: str) -> float:
        q = self.get(qid)
        return 0.0 if q is None else q.seconds_left()

    def claim(self, qid: str) -> str | None:
        q = self._open_q(qid)
        if q is None or q.owner_token is not None or time.monotonic() >= q.deadline:
            return None
        q.owner_token = secrets.token_urlsafe(16)
        return q.owner_token

    def answer(self, qid: str, token: str, yes: bool) -> bool:
        q = self._open_q(qid)
        if (
            q is None
            or q.owner_token is None
            or not secrets.compare_digest(q.owner_token, token)
            or time.monotonic() >= q.deadline
        ):
            return False
        return self.decide(qid, yes is True, "answered here")

    def drop(self, qid: str, token: str) -> None:
        q = self._open_q(qid)
        if q is not None and q.owner_token is not None and secrets.compare_digest(
            q.owner_token, token
        ):
            self.decide(qid, False, DROPPED_REASON)

    def decide(self, qid: str, yes: bool, reason: str) -> bool:
        """The one place a question's result is set; a yes after the deadline is no."""
        q = self._open_q(qid)
        if q is None:
            return False
        if yes and time.monotonic() >= q.deadline:
            yes, reason = False, TIMED_OUT_REASON
        q.result = (yes, reason)
        q.decided.set()
        return True

    def result(self, qid: str) -> tuple[bool, str] | None:
        q = self._q
        if q is None or q.id != qid:
            return None
        return q.result

    async def wait_result(self, qid: str, timeout: float) -> tuple[bool, str] | None:
        q = self.get(qid)
        return None if q is None else await q.wait_result(timeout)


class HudConfirmer:
    """A `Confirmer` that asks through the board and waits for its decision."""

    def __init__(self, board: QuestionBoard, timeout: float) -> None:
        self._board = board
        self._timeout = timeout
        self._qid: str | None = None
        self.last_reason: str | None = None

    async def __call__(self, message: str, prompt_line: str) -> bool:
        qid = self._board.open(message, prompt_line, self._timeout)
        self._qid = qid
        try:
            result = None
            while result is None:
                left = self._board.seconds_left(qid)
                if left <= 0:
                    self._board.decide(qid, False, TIMED_OUT_REASON)
                result = await self._board.wait_result(qid, min(BEAT_S, max(left, 0.001)))
            return result[0] is True
        finally:
            self._board.decide(qid, False, TIMED_OUT_REASON)  # no-op once decided
            result = self._board.result(qid)
            self.last_reason = result[1] if result else None

    def close(self, yes: bool, reason: str) -> tuple[bool, str]:
        """Decide the open question unless it already is; returns its actual result."""
        if self._qid is None:
            return (yes, reason)
        self._board.decide(self._qid, yes, reason)
        result = self._board.result(self._qid) or (yes, reason)
        self.last_reason = result[1]
        return result
