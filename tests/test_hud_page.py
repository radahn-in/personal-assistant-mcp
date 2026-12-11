"""The HUD page: loads nothing from elsewhere, and the voice panel's fixed bits."""

import re
from pathlib import Path

from voice.turns import ECHO, FIXED_PHRASES

PAGE = Path(__file__).resolve().parent.parent / "hud" / "index.html"


def page_html() -> str:
    return PAGE.read_text()


def voice_panel_script(html: str) -> str:
    """The body of the page's `<script id="voice-panel">` block."""
    match = re.search(r'<script id="voice-panel">(.*?)</script>', html, re.DOTALL)
    assert match, 'no <script id="voice-panel"> block'
    return match.group(1)


def test_page_loads_nothing_from_elsewhere():
    html = page_html()
    assert not re.search(r'<script[^>]+src=["\']https?:', html)
    assert not re.search(r'<link[^>]+href=["\']https?:', html)
    assert "innerHTML" not in voice_panel_script(html)


def test_page_has_fixed_phrases():
    html = page_html()
    for phrase in [
        "I need your OK",
        "usage limit reached",
        "something went wrong; details in the terminal",
        "I lost the thread and started a new conversation",
    ]:
        assert phrase in html


def test_confirm_phrase_names_no_place():
    from voice.turns import CONFIRM_PHRASE

    assert CONFIRM_PHRASE == "I need your OK"
    assert "in the terminal" not in CONFIRM_PHRASE
    # The page speaks the same line the echo filter drops: exactly, not a substring.
    script = voice_panel_script(page_html())
    assert f'const CONFIRM_PHRASE = "{CONFIRM_PHRASE}";' in script


def test_page_uses_only_local_voices():
    assert "localService" in voice_panel_script(page_html())


def test_page_never_parses_data_as_html():
    """Task and event titles, log details and replies come from the model. The
    page can send commands, so text from the server must never be parsed as
    HTML anywhere on it: no innerHTML except clearing, no other HTML sinks."""
    html = PAGE.read_text()
    assigned = re.findall(r"\.innerHTML\s*=\s*([^;]+);", html)
    assert all(value.strip() == '""' for value in assigned), assigned
    for sink in ("outerHTML", "insertAdjacentHTML", "document.write", "DOMParser"):
        assert sink not in html, sink


def test_page_phrases_match_server():
    """The echo filter compares against the server's copy of the page's lines."""
    script = voice_panel_script(page_html())
    for phrase in FIXED_PHRASES:
        assert phrase in script, phrase


def test_page_knows_echo_reason():
    assert ECHO in voice_panel_script(page_html())


# --- Part 5: interrupting --------------------------------------------------


def function_body(script: str, name: str) -> str:
    """The text of `function name(...)` up to the next top-level function."""
    match = re.search(
        rf"\n        (?:async )?function {name}\(.*?(?=\n        (?:async )?function |\n        // ---|\Z)",
        script,
        re.DOTALL,
    )
    assert match, f"no function {name}"
    return match.group(0)


def test_interrupt_is_guarded():
    body = function_body(voice_panel_script(page_html()), "interruptSpeech")
    assert 'phase !== "speaking"' in body
    assert "awaitingOk" in body


def test_interrupt_marks_log_and_cancels_speech():
    body = function_body(voice_panel_script(page_html()), "interruptSpeech")
    assert "(interrupted)" in body
    assert "speechSynthesis.cancel()" in body


def test_key_repeat_ignored_before_interrupt():
    script = voice_panel_script(page_html())
    handler = script[script.index('addEventListener("keydown"') :]
    assert handler.index("event.repeat") < handler.index("interruptSpeech")


def test_new_conversation_stops_speech_first():
    """A reset while he speaks would clear what the echo filter compares with."""
    script = voice_panel_script(page_html())
    handler = script[script.index('resetBtn.addEventListener("click"') :]
    assert handler.index("interruptSpeech") < handler.index("/api/voice/reset")


def test_no_turnout_left():
    assert "turnOut" not in voice_panel_script(page_html())


# --- Part 5: headphones mode -------------------------------------------------


def const_number(script: str, name: str) -> int:
    match = re.search(rf"const {name} = (\d+);", script)
    assert match, name
    return int(match.group(1))


def test_headphones_box_starts_off():
    html = page_html()
    box = re.search(r'<input[^>]*id="voice-headphones"[^>]*>', html)
    assert box and 'autocomplete="off"' in box.group(0)
    script = voice_panel_script(html)
    init = function_body(script, "initVoicePanel")
    assert "headphonesBox.checked = false" in init
    for storage in ("localStorage", "sessionStorage", "indexedDB"):
        assert storage not in html


def test_during_speech_sends_only_a_flag():
    script = voice_panel_script(page_html())
    assert '"X-During-Speech": earlyCut ? "early" : "1"' in script
    assert const_number(script, "EARLY_CUT_MS") == 1000
    assert set(re.findall(r'"(X-[\w-]+)"', script)) == {"X-During-Speech"}


def test_speakers_auto_off_reads_server_streak():
    script = voice_panel_script(page_html())
    assert const_number(script, "ECHO_LIMIT") == 2
    assert "result.echo_streak >= ECHO_LIMIT" in script
    assert "sounds like speakers; headphones mode off" in script


def test_echo_drop_is_shown_with_a_tone_not_spoken():
    script = voice_panel_script(page_html())
    assert "didn't catch that, it sounded like me; say it again" in script
    assert "speak(ECHO_NOTE" not in script
    # Shorter than the onset the detector needs, so the tone can't start a clip.
    assert const_number(script, "TONE_MS") < const_number(script, "MIN_SPEECH_MS")


# --- Part 5: the timing line -------------------------------------------------


def test_timing_line_labels():
    body = function_body(voice_panel_script(page_html()), "formatTimings")
    for label in (
        '"timing: "',
        '"end-of-speech "',
        '"upload "',
        '"whisper "',
        '"model+tools (incl. y/N wait) "',
        '"speech starts "',
        '" ms"',
    ):
        assert label in body, label


def test_timing_line_only_for_live_turns():
    script = voice_panel_script(page_html())
    assert "formatTimings(" in function_body(script, "runTurn")
    assert "formatTimings(" not in function_body(script, "initVoicePanel")
    assert "formatTimings(" not in function_body(script, "resumeRunningTurn")


def test_tap_to_interrupt_sends_no_clip():
    """A quick press that only cuts him off mustn't post a too-short clip
    (the server would drop anything under 0.4 s)."""
    script = voice_panel_script(page_html())
    assert const_number(script, "MIN_HOLD_MS") == 400
    assert "MIN_HOLD_MS" in function_body(script, "finishHold")


def test_timing_line_never_shows_nan():
    body = function_body(voice_panel_script(page_html()), "formatTimings")
    assert '"—"' in body
    assert "Number.isFinite" in body


# --- Part 6: the confirm popup ---------------------------------------------------


def test_popup_yes_needs_pointer_click():
    script = voice_panel_script(page_html())
    # Space or Enter on a focused button fires a click with detail 0: never a yes.
    assert re.search(
        r'yesBtn\.addEventListener\("click", \(event\) => \{\s*if \(event\.detail > 0\) sendAnswer\(true\);',
        script,
    )


def test_popup_escape_means_no():
    script = voice_panel_script(page_html())
    assert re.search(r'event\.key === "Escape"[^}]*sendAnswer\(false\)', script, re.DOTALL)


def test_popup_uses_hold_and_answer_routes_by_post():
    script = voice_panel_script(page_html())
    assert "/hold`" in script and "/answer`" in script
    assert script.count('method: "POST"') >= 2


def test_popup_owned_text():
    assert "Answer it in the other HUD tab or in the terminal." in page_html()


def test_popup_lost_connection_text():
    assert "connection lost: counted as no" in voice_panel_script(page_html())


def test_popup_unreached_hold_is_not_called_a_no():
    """A hold that never reached the server decided nothing: don't say "no"."""
    script = voice_panel_script(page_html())
    assert "couldn't reach the server: the terminal or the timeout decides" in script
    hold = script.split("async function holdQuestion", 1)[1]
    fetch_fail = hold.split("} catch {", 1)[1].split("return;", 1)[0]
    assert "UNREACHED_TEXT" in fetch_fail and "LOST_TEXT" not in fetch_fail


def test_popup_result_shown_for_3_s():
    assert const_number(voice_panel_script(page_html()), "POPUP_RESULT_MS") == 3000


def test_popup_markup():
    html = page_html()
    for el in ('id="confirm-popup"', 'id="confirm-message"', 'id="confirm-no"', 'id="confirm-yes"'):
        assert el in html, el


def test_question_line_shows_the_message():
    body = function_body(voice_panel_script(page_html()), "showQuestion")
    assert "question.message" in body


def test_popup_ignores_old_style_questions():
    # An older server sends the question as a string: no popup, no hold for it.
    body = function_body(voice_panel_script(page_html()), "showQuestion")
    assert 'typeof question === "object"' in body


def test_popup_never_reholds_a_failed_question():
    script = voice_panel_script(page_html())
    assert "failedHolds.has(question.id)" in function_body(script, "openPopup")
    assert "failedHolds.add(p.qid)" in function_body(script, "holdQuestion")


def test_popup_yes_waits_before_it_can_be_clicked():
    script = voice_panel_script(page_html())
    assert const_number(script, "YES_DELAY_MS") >= 400
    assert "YES_DELAY_MS" in function_body(script, "onHoldLine")


def test_popup_yes_is_a_different_colour_from_no():
    match = re.search(r"#confirm-yes\s*\{([^}]*)\}", page_html())
    assert match, "no style for #confirm-yes"
    assert "var(--danger)" in match.group(1)
    assert "#confirm-no" not in match.group(0)
