from contextlib import contextmanager

from core.audit_log import log_action
from core.errors import ToolError, parse
from schemas.vault_schemas import NoteCreate, NoteUpdate
from storage.obsidian_store import (
    InvalidNoteRef,
    archive_note,
    find_dangling_links,
    get_note_by_id,
    list_notes,
    search_notes,
    update_note,
    write_note,
)


@contextmanager
def _note_ref():
    """Report a bad note_type/id (e.g. a path-traversal attempt) as a ToolError."""
    try:
        yield
    except InvalidNoteRef as exc:
        raise ToolError(str(exc)) from None


def create_note(
    id: str,
    note_type: str,
    title: str,
    content: str,
    status: str | None = None,
    tags: list[str] | None = None,
    links: list[str] | None = None,
) -> dict:
    """Create a vault note. id/note_type should match the task or event
    this note represents (e.g. note_type='task', id=the task's own id)."""
    payload = parse(
        NoteCreate,
        id=id,
        note_type=note_type,
        title=title,
        content=content,
        status=status,
        tags=tags or [],
        links=links or [],
    )
    with _note_ref():
        note = write_note(payload)
    log_action("create", "create_note", payload.model_dump(mode="json"), "success")
    return note.model_dump(mode="json")


def get_note(note_type: str, id: str) -> dict:
    """Fetch a note by its type and id."""
    with _note_ref():
        note = get_note_by_id(note_type, id)
    if note is None:
        raise ToolError(f"No {note_type} note with id {id!r}.")
    return note.model_dump(mode="json")


def edit_note(
    note_type: str,
    id: str,
    title: str | None = None,
    content: str | None = None,
    status: str | None = None,
    tags: list[str] | None = None,
    links: list[str] | None = None,
) -> dict:
    """Update fields on an existing note."""
    payload = NoteUpdate(
        title=title, content=content, status=status, tags=tags, links=links
    )
    with _note_ref():
        note = update_note(note_type, id, payload)
    log_action(
        "update",
        "edit_note",
        {
            "note_type": note_type,
            "id": id,
            **payload.model_dump(mode="json", exclude_none=True),
        },
        "success" if note else "not_found",
    )
    if note is None:
        raise ToolError(f"No active {note_type} note with id {id!r}.")
    return note.model_dump(mode="json")


def remove_note(note_type: str, id: str) -> dict:
    """Archive a note (moves it to the vault's archive/ folder, doesn't delete it)."""
    with _note_ref():
        archived = archive_note(note_type, id)
    log_action(
        "archive",
        "remove_note",
        {"note_type": note_type, "id": id},
        "success" if archived else "not_found",
    )
    return {"archived": archived}


def find_notes(query: str, include_archived: bool = False) -> list[dict]:
    """Search all vault notes (title + content) for a text query."""
    return search_notes(query, include_archived=include_archived)


def list_all_notes(include_archived: bool = False) -> list[dict]:
    """List all vault notes."""
    return list_notes(include_archived=include_archived)


def check_links() -> list[dict]:
    """Find notes whose [[links]] point at titles that no longer exist as active notes."""
    return find_dangling_links()
