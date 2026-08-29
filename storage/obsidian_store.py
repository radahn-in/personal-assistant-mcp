import re
from datetime import datetime
from pathlib import Path

from schemas.vault_schemas import Note, NoteCreate, NoteUpdate

VAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "vault"
ARCHIVE_PATH = VAULT_PATH / "archive"


def _note_path(note_type: str, note_id: str, archived: bool = False) -> Path:
    base = ARCHIVE_PATH if archived else VAULT_PATH
    return base / f"{note_type}-{note_id}.md"


def _serialize(note: Note) -> str:
    frontmatter = [
        "---",
        f"id: {note.id}",
        f"type: {note.note_type}",
        f"title: {note.title}",
        f"status: {note.status or ''}",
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
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("malformed note: missing frontmatter delimiters")
    fm_text, body = parts[1], parts[2].strip()

    fields = {}
    for line in fm_text.strip().splitlines():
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
    now = datetime.utcnow()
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
        updated_at=datetime.utcnow(),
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
        updated_at=datetime.utcnow(),
        archived_at=datetime.utcnow(),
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
