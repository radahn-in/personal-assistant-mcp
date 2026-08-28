import json
from os import eventfd_write
from pathlib import Path

from schemas.calendar_schemas import Event, EventCreate, EventUpdate

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "calendar.json"


def _read_all() -> list[Event]:
    if not DATA_PATH.exists():
        return []
    content = DATA_PATH.read_text().strip()
    if not content:
        return []
    raw = json.loads(content)
    return [Event(**item) for item in raw]


def _write_all(events: list[Event]) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(
        json.dumps([e.model_dump(mode="json") for e in events], indent=2)
    )


def find_conflicts(start, end, exclude_id: str | None = None) -> list[Event]:
    """Events that overlap the given window. Excludes a given if (for updates)"""
    events = _read_all()
    conflicts = []
    for e in events:
        if exclude_id and e.id == exclude_id:
            continue
        if e.start < end and start < e.end:  # standard overlap check
            conflicts.append(e)
    return conflicts


def add_event(
    payload: EventCreate, allow_conflict: bool = False
) -> tuple[Event | None, list[Event]]:
    """Returns (created_event_or_None, conflicts). if conflicts exists and allow_conflict is False, the event is not created - Must Decide."""
    conflicts = find_conflicts(payload.start, payload.end)
    if conflicts and not allow_conflict:
        return None, conflicts

    events = _read_all()
    new_event = Event(
        title=payload.title, start=payload.start, end=payload.end, notes=payload.notes
    )
    events.append(new_event)
    _write_all(events)
    return new_event, conflicts


def list_events() -> list[Event]:
    return _read_all()


def get_event(event_id: str) -> Event | None:
    for e in _read_all():
        if e.id == event_id:
            return e
    return None


def update_event(event_id: str, payload: EventUpdate) -> Event | None:
    events = _read_all()
    for e in events:
        if e.id == event_id:
            if payload.title is not None:
                e.title = payload.title
            if payload.start is not None:
                e.start = payload.start
            if payload.end is not None:
                e.end = payload.end
            if payload.notes is not None:
                e.notes = payload.notes
            _write_all(events)
            return e
    return None


def delete_event(event_id: str) -> bool:
    events = _read_all()
    remaning = [e for e in events if e.id != event_id]
    if len(remaning) == len(events):
        return False
    _write_all(remaning)
    return True
