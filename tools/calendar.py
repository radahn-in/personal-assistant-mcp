from datetime import datetime
from typing import Annotated

from mcp.server.mcpserver import Elicit, ElicitationResult, Resolve

from core.approval import check_approval
from core.audit_log import log_action
from core.confirm import (
    ConfirmDelete,
    ConfirmReschedule,
    refusal_reason,
    user_said_yes,
)
from core.errors import ToolError, parse, side_effect
from schemas.calendar_schemas import Event, EventCreate, EventUpdate
from storage.calendar_store import (
    add_event,
    delete_event,
    find_conflicts,
    get_event,
    list_events,
    update_event,
)
from tools.vault import create_note, edit_note, remove_note


def _with_warning(result: dict, warning: str | None) -> dict:
    if warning:
        result["warning"] = warning
    return result


def _when(start: datetime, end: datetime) -> str:
    """Human-readable time range, in the server's local time zone."""
    start, end = start.astimezone(), end.astimezone()
    day = start.strftime("%a %d %b %Y %H:%M")
    if start.date() == end.date():
        return f"{day}-{end.strftime('%H:%M')} {start.strftime('%Z')}".strip()
    return f"{day} to {end.strftime('%a %d %b %Y %H:%M %Z')}".strip()


def _require_event(event_id: str) -> Event:
    event = get_event(event_id)
    if event is None:
        raise ToolError(
            f"No event with id {event_id!r}. Call get_events to find the id."
        )
    return event


def _conflict_list(conflicts: list[Event]) -> str:
    return "; ".join(
        f'"{c.title}" ({c.id}, {_when(c.start, c.end)})' for c in conflicts
    )


def create_event(
    title: str,
    start: str,
    end: str,
    notes: str | None = None,
) -> dict:
    """Create a calendar event. start/end are ISO 8601 datetimes. Include a
    UTC offset (e.g. 2026-12-09T14:00:00+01:00); a time without one is taken
    as the server's local time."""
    payload = parse(EventCreate, title=title, start=start, end=end, notes=notes)

    conflicts = find_conflicts(payload.start, payload.end)
    decision = check_approval(
        "create",
        "create_event",
        payload.model_dump(mode="json"),
        has_conflict=bool(conflicts),
    )

    if not decision.approved:
        log_action(
            "create",
            "create_event",
            payload.model_dump(mode="json"),
            "blocked",
            {
                "reason": decision.reason,
                "conflicts": [c.model_dump(mode="json") for c in conflicts],
            },
        )
        return {
            "created": False,
            "reason": decision.reason,
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    event, _ = add_event(payload, allow_conflict=True)  # already checked above
    assert event is not None, (
        "add_event always returns an event when allow_conflict=True"
    )
    log_action("create", "create_event", payload.model_dump(mode="json"), "success")

    warning = side_effect(
        create_note,
        id=event.id,
        note_type="event",
        title=event.title,
        content=f"{notes or event.title}\n\nWhen: {_when(event.start, event.end)}",
        status="scheduled",
        tags=["event"],
    )
    return _with_warning(
        {"created": True, "event": event.model_dump(mode="json")}, warning
    )


def get_events() -> list[dict]:
    """List all calendar events."""
    return [e.model_dump(mode="json") for e in list_events()]


def edit_event(
    event_id: str,
    title: str | None = None,
    notes: str | None = None,
) -> dict:
    """Change an event's title and/or notes. Applies immediately. To change
    when an event happens, use reschedule_event instead."""
    _require_event(event_id)
    payload = parse(EventUpdate, title=title, notes=notes)
    event = update_event(event_id, payload)
    assert event is not None
    log_action(
        "update",
        "edit_event",
        {"event_id": event_id, **payload.model_dump(mode="json", exclude_none=True)},
        "success",
    )

    note_updates = {}
    if title is not None:
        note_updates["title"] = title
    if notes is not None:
        note_updates["content"] = f"{notes}\n\nWhen: {_when(event.start, event.end)}"
    warning = (
        side_effect(edit_note, "event", event_id, **note_updates)
        if note_updates
        else None
    )

    return _with_warning(
        {"updated": True, "event": event.model_dump(mode="json")}, warning
    )


def ask_to_delete_event(event_id: str) -> Elicit[ConfirmDelete]:
    """Resolver: runs before remove_event's body and asks the *user*."""
    event = _require_event(event_id)
    return Elicit(
        f'Delete the event "{event.title}" ({_when(event.start, event.end)})? '
        "This can't be undone.",
        ConfirmDelete,
    )


def remove_event(
    event_id: str,
    answer: Annotated[ElicitationResult[ConfirmDelete], Resolve(ask_to_delete_event)],
) -> dict:
    """Delete an event. The user is asked to confirm directly by their MCP
    client before anything is deleted; just call this once, no separate
    confirmation step is needed. If the user says no, don't retry."""
    decision = check_approval(
        "delete",
        "remove_event",
        {"event_id": event_id},
        confirmed=user_said_yes(answer),
    )
    if not decision.approved:
        reason = refusal_reason(answer)
        log_action(
            "delete",
            "remove_event",
            {"event_id": event_id},
            "blocked",
            {"reason": reason},
        )
        return {"deleted": False, "event_id": event_id, "reason": reason}

    deleted = delete_event(event_id)
    log_action(
        "delete",
        "remove_event",
        {"event_id": event_id},
        "success" if deleted else "not_found",
        {"reason": "confirmed by user via elicitation"},
    )
    warning = side_effect(remove_note, "event", event_id) if deleted else None
    return _with_warning({"deleted": deleted, "event_id": event_id}, warning)


def ask_to_reschedule(event_id: str, start: str, end: str) -> Elicit[ConfirmReschedule]:
    """Resolver: validates the move, refuses conflicts, then asks the *user*.

    Conflicts are refused before asking: a double booking has to be resolved,
    not clicked through (same rule as core/approval.py).
    """
    event = _require_event(event_id)
    new = parse(EventCreate, title=event.title, start=start, end=end)
    conflicts = find_conflicts(new.start, new.end, exclude_id=event_id)
    if conflicts:
        raise ToolError(
            f"Not rescheduled: {_when(new.start, new.end)} overlaps "
            f"{_conflict_list(conflicts)}. Pick another time or move that event first."
        )
    return Elicit(
        f'Move "{event.title}" from {_when(event.start, event.end)} '
        f"to {_when(new.start, new.end)}?",
        ConfirmReschedule,
    )


def reschedule_event(
    event_id: str,
    start: str,
    end: str,
    answer: Annotated[ElicitationResult[ConfirmReschedule], Resolve(ask_to_reschedule)],
) -> dict:
    """Move an event to a new start/end (ISO 8601, include a UTC offset).
    The user is asked to confirm directly by their MCP client before the
    event moves; just call this once. Conflicting times are refused."""
    payload = parse(EventUpdate, start=start, end=end)
    assert payload.start is not None and payload.end is not None
    # Re-check: the calendar may have changed while the user was deciding.
    conflicts = find_conflicts(payload.start, payload.end, exclude_id=event_id)
    decision = check_approval(
        "update",
        "reschedule_event",
        {"event_id": event_id},
        has_conflict=bool(conflicts),
        is_reschedule=True,
        confirmed=user_said_yes(answer),
    )
    if not decision.approved:
        reason = (
            f"now overlaps {_conflict_list(conflicts)}"
            if conflicts
            else refusal_reason(answer)
        )
        log_action(
            "update",
            "reschedule_event",
            {
                "event_id": event_id,
                **payload.model_dump(mode="json", exclude_none=True),
            },
            "blocked",
            {"reason": reason},
        )
        return {"updated": False, "event_id": event_id, "reason": reason}

    event = update_event(event_id, payload)
    log_action(
        "update",
        "reschedule_event",
        {"event_id": event_id, **payload.model_dump(mode="json", exclude_none=True)},
        "success" if event else "not_found",
        {"reason": "confirmed by user via elicitation"},
    )
    if event is None:
        raise ToolError(
            f"Event {event_id!r} was deleted while waiting for confirmation."
        )

    warning = side_effect(
        edit_note,
        "event",
        event_id,
        status="rescheduled",
        content=f"{event.notes or event.title}\n\nWhen: {_when(event.start, event.end)}",
    )
    return _with_warning(
        {"updated": True, "event": event.model_dump(mode="json")}, warning
    )
