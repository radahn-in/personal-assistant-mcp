from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field

from schemas.timeutil import Timestamp, now_utc


class TaskStatus(str, Enum):
    pending = "pending"
    done = "done"


class TaskCreate(BaseModel):
    """What the caller (Claude Code, via the MCP tool) sends in to create a task."""

    title: str
    notes: str | None = None


class Task(BaseModel):
    """The full stored record - what lives in tasks.json."""

    id: str = Field(default_factory=lambda: uuid4().hex[:8])
    title: str
    notes: str | None = None
    status: TaskStatus = TaskStatus.pending
    created_at: Timestamp = Field(default_factory=now_utc)
    completed_at: Timestamp | None = None


class TaskUpdate(BaseModel):
    """Partial update - e.g marking complete. All field optional."""

    status: TaskStatus | None = None
