"""Is this clip Jarvis hearing himself?

In headphones mode the mic stays open while Jarvis speaks. If the box is ticked
but the sound actually comes from speakers, the mic picks up his voice and
Whisper turns it into text that would be sent as a new turn: it costs usage
and could act on his words ("I can add a task for that" heard as a request).
So a clip recorded while he spoke is compared with what he was saying, and
dropped if it matches.

The comparison text always comes from the server (its own last reply and the
page's fixed lines), never from the page.

- Short clips (up to `SHORT_CLIP_WORDS` words): an echo only if the words
  appear next to each other in his speech. Real interruptions are often short
  and reuse his words ("and tomorrow?"), but rarely as an exact run.
- Longer clips: an echo if at least `LONG_CLIP_SHARE` of the clip's content
  words (not `STOP_WORDS`) line up with his.
"""

import re
from collections.abc import Iterable
from difflib import SequenceMatcher

SHORT_CLIP_WORDS = 3
LONG_CLIP_SHARE = 0.6

STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "the",
        "to",
        "of",
        "in",
        "on",
        "at",
        "for",
        "is",
        "it",
        "its",
        "it's",
        "you",
        "your",
        "i",
        "i'm",
        "me",
        "my",
        "we",
        "be",
        "are",
        "was",
        "do",
        "does",
        "did",
        "that",
        "this",
        "with",
        "or",
        "but",
        "so",
        "not",
        "no",
        "yes",
    ]
)


def words(text: str) -> list[str]:
    """Lowercase words: letters, digits and apostrophes (curly ones included)."""
    text = text.replace("’", "'").replace("‘", "'").lower()
    return re.findall(r"[a-z0-9']+", text)


def _contiguous(needle: list[str], haystack: list[str]) -> bool:
    n = len(needle)
    return any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def _matches(clip: list[str], spoken: list[str]) -> bool:
    if len(clip) <= SHORT_CLIP_WORDS:
        return _contiguous(clip, spoken)
    content = [w for w in clip if w not in STOP_WORDS]
    if not content:
        return _contiguous(clip, spoken)
    theirs = [w for w in spoken if w not in STOP_WORDS]
    blocks = SequenceMatcher(
        None, content, theirs, autojunk=False
    ).get_matching_blocks()
    return sum(b.size for b in blocks) / len(content) >= LONG_CLIP_SHARE


def is_echo(transcript: str, spoken: Iterable[str]) -> bool:
    """True if `transcript` matches any of the texts Jarvis was speaking."""
    clip = words(transcript)
    if not clip:
        return False
    return any(_matches(clip, words(text)) for text in spoken)
