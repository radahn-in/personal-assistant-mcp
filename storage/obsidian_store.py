import re
from pathlib import Path

from schemas.timeutil import now_utc
from schemas.vault_schemas import Note, NoteCreate, NoteUpdate

VAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "vault"
ARCHIVE_PATH = VAULT_PATH / "archive"


NOTE_TYPES = frozenset({"task", "event"})
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class InvalidNoteRef(ValueError):
    """note_type/id that can't safely become a file name inside the vault."""


def _note_path(note_type: str, note_id: str, archived: bool = False) -> Path:
    # note_type and note_id come straight from tool arguments, i.e. from the
    # model. Unchecked, id="../../server" would write outside the vault.
    if note_type not in NOTE_TYPES:
        raise InvalidNoteRef(
            f"note_type must be one of {sorted(NOTE_TYPES)}, got {note_type!r}"
        )
    if not _ID_RE.fullmatch(note_id):
        raise InvalidNoteRef(
            "note id may only contain letters, digits, '-' and '_' "
            f"(max 64 chars), got {note_id!r}"
        )
    base = ARCHIVE_PATH if archived else VAULT_PATH
    path = base / f"{note_type}-{note_id}.md"
    # Belt and braces: the regex already rules out separators and '..'.
    if not path.resolve().is_relative_to(base.resolve()):
        raise InvalidNoteRef(f"note path escapes the vault: {path}")
    return path


def _one_line(value: str) -> str:
    # Frontmatter is one field per line; a newline in a title would let it
    # inject extra fields (or a fake '---' terminator).
    return " ".join(value.splitlines()).strip()


def _serialize(note: Note) -> str:
    frontmatter = [
        "---",
        f"id: {note.id}",
        f"type: {note.note_type}",
        f"title: {_one_line(note.title)}",
        f"status: {_one_line(note.status or '')}",
        f"created: {note.created_at.isoformat()}",
        f"updated: {note.updated_at.isoformat()}",
    ]
    if note.archived_at:
        frontmatter.append(f"archived: {note.archived_at.isoformat()}")
    if note.tags:
        frontmatter.append(f"tags: [{', '.join(note.tags)}]")
    frontmatter.append("---")

    body_lines = [note.content]
    if note.links:
        body_lines.append("")
        body_lines.append("## Links")
        for link in note.links:
            body_lines.append(f"- [[{link}]]")

    return "\n".join(frontmatter) + "\n\n" + "\n".join(body_lines) + "\n"


def _deserialize(text: str) -> dict:
    """Pull fields out of frontmatter + body without a YAML dependency."""
    # Split on delimiter *lines*, not on any "---" substring, so a title or
    # body containing "---" doesn't break parsing.
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("malformed note: missing opening frontmatter delimiter")
    try:
        close = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        raise ValueError("malformed note: missing closing frontmatter delimiter")
    fm_lines, body = lines[1:close], "\n".join(lines[close + 1 :]).strip()

    fields = {}
    for line in fm_lines:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()

    tags = []
    if fields.get("tags"):
        tags = [t.strip() for t in fields["tags"].strip("[]").split(",") if t.strip()]

    links = re.findall(r"\[\[([^\]]+)\]\]", body)
    content = body.split("## Links")[0].strip()

    return {
        "id": fields.get("id", ""),
        "note_type": fields.get("type", ""),
        "title": fields.get("title", ""),
        "status": fields.get("status") or None,
        "created_at": fields.get("created"),
        "updated_at": fields.get("updated"),
        "archived_at": fields.get("archived") or None,
        "tags": tags,
        "links": links,
        "content": content,
    }


def write_note(payload: NoteCreate) -> Note:
    now = now_utc()
    note = Note(
        id=payload.id,
        note_type=payload.note_type,
        title=payload.title,
        content=payload.content,
        status=payload.status,
        tags=payload.tags,
        links=payload.links,
        created_at=now,
        updated_at=now,
    )
    VAULT_PATH.mkdir(parents=True, exist_ok=True)
    _note_path(note.note_type, note.id).write_text(_serialize(note))
    return note


def get_note_by_id(note_type: str, note_id: str) -> Note | None:
    path = _note_path(note_type, note_id)
    if not path.exists():
        path = _note_path(note_type, note_id, archived=True)
        if not path.exists():
            return None
    raw = _deserialize(path.read_text())
    return Note(
        **{k: v for k, v in raw.items() if v is not None}
        | {"id": raw["id"], "note_type": raw["note_type"]}
    )


def update_note(note_type: str, note_id: str, payload: NoteUpdate) -> Note | None:
    path = _note_path(note_type, note_id)
    if not path.exists():
        return None
    raw = _deserialize(path.read_text())

    if payload.title is not None:
        raw["title"] = payload.title
    if payload.content is not None:
        raw["content"] = payload.content
    if payload.status is not None:
        raw["status"] = payload.status
    if payload.tags is not None:
        raw["tags"] = payload.tags
    if payload.links is not None:
        raw["links"] = payload.links

    note = Note(
        id=raw["id"],
        note_type=raw["note_type"],
        title=raw["title"],
        content=raw["content"],
        status=raw["status"],
        tags=raw["tags"],
        links=raw["links"],
        created_at=raw["created_at"],
        updated_at=now_utc(),
        archived_at=raw["archived_at"],
    )
    path.write_text(_serialize(note))
    return note


def archive_note(note_type: str, note_id: str) -> bool:
    src = _note_path(note_type, note_id)
    if not src.exists():
        return False
    raw = _deserialize(src.read_text())
    note = Note(
        id=raw["id"],
        note_type=raw["note_type"],
        title=raw["title"],
        content=raw["content"],
        status=raw["status"],
        tags=raw["tags"],
        links=raw["links"],
        created_at=raw["created_at"],
        updated_at=now_utc(),
        archived_at=now_utc(),
    )
    ARCHIVE_PATH.mkdir(parents=True, exist_ok=True)
    _note_path(note_type, note_id, archived=True).write_text(_serialize(note))
    src.unlink()
    return True


def list_notes(include_archived: bool = False) -> list[dict]:
    results = []
    for path in VAULT_PATH.glob("*.md"):
        try:
            raw = _deserialize(path.read_text())
        except ValueError:
            continue  # skip files that aren't valid structured notes
        results.append(raw)
    if include_archived and ARCHIVE_PATH.exists():
        for path in ARCHIVE_PATH.glob("*.md"):
            try:
                raw = _deserialize(path.read_text())
            except ValueError:
                continue
            results.append(raw)
    return results


def search_notes(query: str, include_archived: bool = False) -> list[dict]:
    query_lower = query.lower()
    results = []
    for raw in list_notes(include_archived=include_archived):
        haystack = f"{raw['title']} {raw['content']}".lower()
        if query_lower in haystack:
            results.append(raw)
    return results


def find_dangling_links() -> list[dict]:
    """Notes whose [[links]] point at titles no active note has."""
    active = list_notes(include_archived=False)
    active_titles = {n["title"] for n in active}
    dangling = []
    for note in active:
        broken = [link for link in note["links"] if link not in active_titles]
        if broken:
            dangling.append(
                {
                    "note_title": note["title"],
                    "note_id": note["id"],
                    "broken_links": broken,
                }
            )
    return dangling
