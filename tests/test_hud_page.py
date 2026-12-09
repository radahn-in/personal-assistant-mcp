"""The HUD page: loads nothing from elsewhere, and the voice panel's fixed bits."""

import re
from pathlib import Path

import pytest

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
        "I need your OK in the terminal",
        "usage limit reached",
        "something went wrong; details in the terminal",
        "I lost the thread and started a new conversation",
    ]:
        assert phrase in html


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


@pytest.mark.xfail(strict=True, reason="the page learns ECHO in Task 5")
def test_page_knows_echo_reason():
    assert ECHO in voice_panel_script(page_html())
