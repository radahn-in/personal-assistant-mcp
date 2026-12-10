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
  words (not `STOP_WORDS`) are covered by runs of at least `MIN_RUN` of his
  content words in a row. Echoes come as runs; corrections reuse single words
  ("move the dentist to Friday"). A correction that repeats his phrase
  ("cancel the dentist tomorrow") is a known miss: it's said twice.
  With fewer than `MIN_RUN` content words, the short-clip rule applies.

When unsure, dropping is the safer mistake: a wrong drop costs the user one
repeat (said while he's silent, so it isn't checked), while a wrong pass can
turn his own question ("Okay, want me to add it?") into their answer.
"""

import re
from collections.abc import Iterable
from difflib import SequenceMatcher

SHORT_CLIP_WORDS = 3
LONG_CLIP_SHARE = 0.6
MIN_RUN = 2  # long clips: only runs of this many of his words in a row count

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
        "am",
        "will",
        "would",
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


# Whisper and the reply often spell the same speech differently.
NUMBER_WORDS = {
    w: str(n)
    for n, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
} | {"thirty": "30", "forty": "40", "fifty": "50"}
SPELLINGS = {"ok": "okay", "can't": "can not", "won't": "will not"}
SUFFIXES = (
    ("n't", " not"),
    ("'re", " are"),
    ("'ve", " have"),
    ("'ll", " will"),
    ("'d", " would"),
    ("'m", " am"),
)


def _canonical(word: str) -> list[str]:
    word = word.strip("'")
    word = SPELLINGS.get(word, word)
    for suffix, expansion in SUFFIXES:
        if word.endswith(suffix) and len(word) > len(suffix):
            word = word[: -len(suffix)] + expansion
            break
    return [NUMBER_WORDS.get(w, w) for w in word.split()]


def _drop_thanks(ws: list[str]) -> list[str]:
    """Whisper's favourite invention, "Thank you", tacked onto a clip."""
    out: list[str] = []
    i = 0
    while i < len(ws):
        if ws[i] == "thanks":
            i += 1
        elif ws[i] == "thank" and i + 1 < len(ws) and ws[i + 1] == "you":
            i += 2
        else:
            out.append(ws[i])
            i += 1
    return out


def words(text: str) -> list[str]:
    """Lowercase words in one spelling: letters, digits and inner apostrophes;
    curly quotes, contractions, "OK" and number words (up to fifty) unified."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").lower()
    out = [w for raw in re.findall(r"[a-z0-9']+", text) for w in _canonical(raw)]
    return _drop_thanks([w for w in out if w])


def _contiguous(needle: list[str], haystack: list[str]) -> bool:
    n = len(needle)
    return any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def _matches(clip: list[str], spoken: list[str]) -> bool:
    if len(clip) <= SHORT_CLIP_WORDS:
        return _contiguous(clip, spoken)
    content = [w for w in clip if w not in STOP_WORDS]
    if len(content) < MIN_RUN:
        return _contiguous(clip, spoken)
    theirs = [w for w in spoken if w not in STOP_WORDS]
    blocks = SequenceMatcher(
        None, content, theirs, autojunk=False
    ).get_matching_blocks()
    covered = sum(b.size for b in blocks if b.size >= MIN_RUN)
    return covered / len(content) >= LONG_CLIP_SHARE


def is_echo(transcript: str, spoken: Iterable[str]) -> bool:
    """True if `transcript` matches any of the texts Jarvis was speaking."""
    clip = words(transcript)
    if not clip:
        return False
    return any(_matches(clip, words(text)) for text in spoken)
