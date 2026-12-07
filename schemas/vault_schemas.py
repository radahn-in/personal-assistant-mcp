from pydantic import BaseModel, Field

from schemas.timeutil import Timestamp, now_utc


class NoteCreate(BaseModel):
    id: str  # the task/event id this note represents
    note_type: str  # "task" or "event"
    title: str
    content: str
    status: str | None = None  # e.g. "pending", "done", "rescheduled"
    tags: list[str] = Field(default_factory=list)
    links: list[str] = Field(
        default_factory=list
    )  # titles of other notes to [[link]] to


class Note(BaseModel):
    id: str
    note_type: str
    title: str
    content: str
    status: str | None = None
    tags: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    created_at: Timestamp = Field(default_factory=now_utc)
    updated_at: Timestamp = Field(default_factory=now_utc)
    archived_at: Timestamp | None = None


class NoteUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    status: str | None = None
    tags: list[str] | None = None
    links: list[str] | None = None
