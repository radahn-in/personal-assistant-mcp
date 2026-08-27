from datetime import datetime
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class EventCreate(BaseModel):
    """What the called sends in to create an event."""

    title: str
    start: datetime
    end: datetime
    notes: str | None = None

    @model_validator(mode="after")
    def check_times(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class Event(BaseModel):
    """The full stored record - what lives in calendar.json"""

    id: str = Field(default_factory=lambda: uuid4().hex[:8])
    title: str
    start: datetime
    end: datetime
    notes: str | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class EventUpdate(BaseModel):
    """Partial update for an existing event"""

    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    notes: str | None = None
