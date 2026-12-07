"""Note paths must stay inside the vault; odd titles must round-trip."""

import pytest

import storage.obsidian_store as store
from core.errors import ToolError
from schemas.vault_schemas import NoteCreate
from tools.vault import create_note, edit_note, get_note, remove_note


@pytest.mark.parametrize(
    ("note_type", "note_id"),
    [
        ("task", "../../server"),
        ("task", "../outside"),
        ("task", "a/b"),
        ("task", ""),
        ("../task", "abc"),
        ("memo", "abc"),
        ("task", "x" * 65),
    ],
)
def test_bad_refs_rejected_by_every_tool(isolated_data, note_type, note_id):
    for call in (
        lambda: create_note(id=note_id, note_type=note_type, title="t", content="c"),
        lambda: get_note(note_type, note_id),
        lambda: edit_note(note_type, note_id, title="t"),
        lambda: remove_note(note_type, note_id),
    ):
        with pytest.raises(ToolError):
            call()
    written = [p for p in isolated_data.rglob("*.md")]
    assert written == []


def test_note_type_traversal_is_blocked(isolated_data):
    """On main, note_type="../../pwned" wrote pwned-x.md two levels above the vault."""
    with pytest.raises(ToolError, match="note_type must be one of"):
        create_note(id="x", note_type="../../pwned", title="t", content="c")
    assert list(isolated_data.parent.glob("pwned-*.md")) == []
    assert list(isolated_data.glob("pwned-*.md")) == []


def test_valid_note_round_trips():
    create_note(
        id="ab12cd34",
        note_type="task",
        title="Hosting",
        content="Pick a VPS",
        tags=["task"],
        links=["Budget"],
    )
    note = get_note("task", "ab12cd34")
    assert (note["title"], note["content"], note["tags"], note["links"]) == (
        "Hosting",
        "Pick a VPS",
        ["task"],
        ["Budget"],
    )


@pytest.mark.parametrize(
    "title", ["Q4 --- planning", "line one\nstatus: hacked", "---"]
)
def test_awkward_titles_do_not_corrupt_frontmatter(title):
    store.write_note(NoteCreate(id="n1", note_type="task", title=title, content="body"))
    note = store.get_note_by_id("task", "n1")
    assert note is not None
    assert note.content == "body"
    assert note.status is None
    assert "\n" not in note.title


def test_archive_then_missing_note_is_readable_error():
    create_note(id="n2", note_type="event", title="Gone", content="x")
    assert remove_note("event", "n2") == {"archived": True}
    with pytest.raises(ToolError, match="No active event note"):
        edit_note("event", "n2", title="again")
