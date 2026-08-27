from datetime import datetime

from schemas.calendar_schemas import EventCreate, EventUpdate
from storage.calendar_store import add_event, delete_event, list_events, update_event


def create_event(title: str, start: str, end: str, notes: str | None = None) -> dict:
    """Create a calendar event. start/end are ISO 8601 datetime strings.
    If it conflicts with an existing event, it will NOT be created —
    the response will list the conflicts instead."""
    payload = EventCreate(title=title, start=start, end=end, notes=notes)
    event, conflicts = add_event(payload)

    if event is None:
        return {
            "created": False,
            "reason": "conflict",
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    return {"created": True, "event": event.model_dump(mode="json")}


def get_events() -> list[dict]:
    """List all calendar events."""
    return [e.model_dump(mode="json") for e in list_events()]


def edit_event(
    event_id: str,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    notes: str | None = None,
) -> dict | None:
    """Update fields on an existing event."""
    payload = EventUpdate(title=title, start=start, end=end, notes=notes)
    event = update_event(event_id, payload)
    return event.model_dump(mode="json") if event else None


def remove_event(event_id: str) -> bool:
    """Delete an event by id."""
    return delete_event(event_id)
