"""The question board: what the HUD popup can claim, answer and drop."""

import anyio
import pytest

from voice.hud_confirm import HudConfirmer, QuestionBoard, yes_label_for

pytestmark = pytest.mark.anyio

DELETE_PROMPT = "Permanently delete this? [y/N]"


def test_yes_labels():
    assert yes_label_for(DELETE_PROMPT) == "Yes, delete it"
    assert yes_label_for("Move this event to the new time? [y/N]") == "Yes, move it"
    assert yes_label_for("Allow this change? [y/N]") == "Yes, allow it"


async def test_public_shape_and_inert_message():
    b = QuestionBoard()
    qid = b.open('Delete the task "<b>x</b>"?', DELETE_PROMPT, 60)
    p = b.public()
    assert p["id"] == qid
    assert p["message"] == 'Delete the task "<b>x</b>"?'
    assert p["prompt"] == "Permanently delete this?"
    assert p["yes_label"] == "Yes, delete it"
    assert p["owned"] is False
    assert 59 < p["seconds_left"] <= 60


async def test_no_question_is_none():
    assert QuestionBoard().public() is None


async def test_only_one_question_open():
    b = QuestionBoard()
    b.open("Q", DELETE_PROMPT, 60)
    with pytest.raises(RuntimeError):
        b.open("Q2", DELETE_PROMPT, 60)


async def test_claim_once():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    assert b.claim(qid)
    assert b.claim(qid) is None
    assert b.public()["owned"] is True


async def test_claim_unknown_id():
    b = QuestionBoard()
    b.open("Q", DELETE_PROMPT, 60)
    assert b.claim("nope") is None


async def test_answer_needs_owner_token():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    assert b.answer(qid, "anything", True) is False  # nobody owns it yet
    tok = b.claim(qid)
    assert b.answer(qid, "wrong", True) is False
    assert b.answer(qid, tok, True) is True
    assert b.answer(qid, tok, False) is False  # double click
    assert b.result(qid) == (True, "answered here")


async def test_answer_for_old_question_refused():
    b = QuestionBoard()
    old = b.open("Q1", DELETE_PROMPT, 60)
    tok = b.claim(old)
    b.decide(old, False, "timed out")
    new = b.open("Q2", DELETE_PROMPT, 60)
    assert b.answer(old, tok, True) is False
    assert b.public()["id"] == new
    assert b.result(new) is None


async def test_decide_is_one_shot():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    assert b.decide(qid, True, "answered in the terminal") is True
    assert b.decide(qid, False, "answered here") is False
    assert b.result(qid) == (True, "answered in the terminal")
    assert b.public() is None


async def test_drop_by_owner_is_no():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    tok = b.claim(qid)
    b.drop(qid, tok)
    assert b.result(qid) == (False, "tab closed or connection lost")


async def test_drop_by_non_owner_ignored():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    b.claim(qid)
    b.drop(qid, "someone else")
    assert b.result(qid) is None


async def test_answer_after_deadline_refused():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 0.01)
    tok = b.claim(qid)
    await anyio.sleep(0.02)
    assert b.answer(qid, tok, True) is False
    assert b.claim(qid) is None


async def test_wait_result_times_out_then_sees_result():
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 60)
    assert await b.wait_result(qid, 0.01) is None
    b.decide(qid, False, "answered in the terminal")
    assert await b.wait_result(qid, 0.01) == (False, "answered in the terminal")


async def test_hud_confirmer_returns_answer():
    b = QuestionBoard()
    hud = HudConfirmer(b, 60)

    async def click():
        while b.public() is None:
            await anyio.sleep(0.001)
        qid = b.public()["id"]
        b.answer(qid, b.claim(qid), True)

    async with anyio.create_task_group() as tg:
        tg.start_soon(click)
        with anyio.fail_after(1):
            assert await hud("Delete it?", DELETE_PROMPT) is True
    assert hud.last_reason == "answered here"


async def test_hud_confirmer_cancelled_is_timed_out():
    b = QuestionBoard()
    hud = HudConfirmer(b, 60)
    with anyio.move_on_after(0.05):
        await hud("Delete it?", DELETE_PROMPT)
    assert hud.last_reason == "timed out"
    assert b.public() is None


async def test_hud_confirmer_close_returns_actual_result():
    b = QuestionBoard()
    hud = HudConfirmer(b, 60)
    results = []

    async def terminal_answers():
        while b.public() is None:
            await anyio.sleep(0.001)
        results.append(hud.close(False, "answered in the terminal"))

    async with anyio.create_task_group() as tg:
        tg.start_soon(terminal_answers)
        with anyio.fail_after(1):
            assert await hud("Delete it?", DELETE_PROMPT) is False
    assert results == [(False, "answered in the terminal")]


async def test_hud_confirmer_close_keeps_a_click_recorded_first():
    b = QuestionBoard()
    hud = HudConfirmer(b, 60)
    results = []

    async def click_then_terminal():
        while b.public() is None:
            await anyio.sleep(0.001)
        qid = b.public()["id"]
        b.answer(qid, b.claim(qid), True)
        results.append(hud.close(False, "answered in the terminal"))

    async with anyio.create_task_group() as tg:
        tg.start_soon(click_then_terminal)
        with anyio.fail_after(1):
            assert await hud("Delete it?", DELETE_PROMPT) is True
    assert results == [(True, "answered here")]


async def test_late_yes_on_board_is_timed_out():
    # A terminal yes that reaches the board after its deadline is recorded as no.
    b = QuestionBoard()
    qid = b.open("Q", DELETE_PROMPT, 0.01)
    await anyio.sleep(0.02)
    b.decide(qid, True, "answered in the terminal")
    assert b.result(qid) == (False, "timed out")


async def test_hud_confirmer_times_out_by_itself():
    b = QuestionBoard()
    hud = HudConfirmer(b, 0.05)
    with anyio.fail_after(1):
        assert await hud("Delete it?", DELETE_PROMPT) is False
    assert hud.last_reason == "timed out"
