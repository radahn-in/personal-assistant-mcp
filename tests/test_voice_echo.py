"""Part 5: telling Jarvis's own words (heard through speakers) from a real interruption."""

import pytest

from voice.echo import is_echo, words

REPLY = "You have the dentist tomorrow at 10, and nothing on Friday morning."


@pytest.mark.parametrize("clip", ["and tomorrow?", "stop", "what about Friday"])
def test_real_interruptions_pass(clip):
    assert not is_echo(clip, [REPLY])


@pytest.mark.parametrize(
    "clip",
    [
        "You have",  # short, contiguous
        "the dentist tomorrow at 10",  # long, all content words his
        "You have the dentist tomorrow at 10 and nothing",
    ],
)
def test_echo_fragments_dropped(clip):
    assert is_echo(clip, [REPLY])


def test_short_clip_needs_adjacent_words():
    assert not is_echo("dentist Friday", [REPLY])  # both his, not adjacent


def test_curly_apostrophe_matches():
    assert words("I don’t") == ["i", "do", "not"]
    assert is_echo("I don’t see", ["I don't see anything on Friday."])


def test_stop_words_ignored_in_long_clips():
    # Shares "and", "the", "at" with the reply, but its content words
    # ("plumber", "house") are new: 0 % covered.
    assert not is_echo("and the plumber at the house", [REPLY])


def test_any_candidate_can_match():
    fixed = "I need your OK in the terminal"
    assert is_echo("I need your OK in the terminal", [REPLY, fixed])


def test_empty_inputs():
    assert not is_echo("", [REPLY])
    assert not is_echo("...", [REPLY])
    assert not is_echo("you have", [])


# --- after the early review --------------------------------------------------


def test_quoted_title_echo_is_dropped():
    assert words("‘Call mom’ 'x'") == ["call", "mom", "x"]
    assert is_echo(
        "I added call mom to your tasks", ["I added ‘Call mom’ to your tasks."]
    )


@pytest.mark.parametrize(
    ("clip", "spoken"),
    [
        ("tomorrow at ten", "You have the dentist tomorrow at 10."),
        ("okay you have", "OK, you have two tasks."),
        ("I have added", "I've added it."),
        ("you do not have", "You don't have anything."),
        ("You have. Thank you.", "You have two tasks."),
    ],
)
def test_whisper_spelling_differences_still_match(clip, spoken):
    assert is_echo(clip, [spoken])


# --- the user's table (2026-12-10): the spec for the long-clip rule ----------

DENTIST_REPLY = "You have the dentist tomorrow at 10, and nothing on Friday morning."


@pytest.mark.parametrize(
    ("clip", "spoken", "dropped"),
    [
        # reuses single words of his, so it's a real correction
        ("move the dentist to Friday", DENTIST_REPLY, False),
        # repeats his phrase "dentist tomorrow": a known miss, say it twice
        ("cancel the dentist tomorrow", DENTIST_REPLY, True),
        # one-word clips that are his words are dropped: an echoed "okay" must
        # never answer his own question
        ("Friday", "Thursday or Friday?", True),
        ("stop", "I can stop the timer.", True),
        ("okay", "Okay, want me to add it?", True),
    ],
)
def test_users_table(clip, spoken, dropped):
    assert is_echo(clip, [spoken]) is dropped


def test_long_clip_with_one_content_word_needs_a_run():
    assert is_echo("at the dentist and the", ["You're at the dentist and the gym."])
    assert not is_echo("and the dentist at the", [DENTIST_REPLY])
