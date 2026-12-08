"""The HUD page: loads nothing from elsewhere, and the voice panel's fixed bits."""

import re
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "hud" / "index.html"


def page_html() -> str:
    return PAGE.read_text()


def voice_panel_script(html: str) -> str:
    """The body of the page's `<script id="voice-panel">` block."""
    match = re.search(r'<script id="voice-panel">(.*?)</script>', html, re.DOTALL)
    assert match, "no <script id=\"voice-panel\"> block"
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
