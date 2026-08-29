from datetime import datetime

from core.approval import check_approval
from core.audit_log import log_action
from schemas.calendar_schemas import EventCreate, EventUpdate
from storage.calendar_store import (
    add_event,
    delete_event,
    find_conflicts,
    list_events,
    update_event,
)
from tools.vault import create_note, edit_note, remove_note


def create_event(
    title: str,
    start: str,
    end: str,
    notes: str | None = None,
) -> dict:
    """Create a calendar event. start/end are ISO 8601 datetime strings."""
    payload = EventCreate(title=title, start=start, end=end, notes=notes)  # type: ignore[arg-type]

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
        "add_event should always return an event when allow_conflict=True"
    )
    log_action("create", "create_event", payload.model_dump(mode="json"), "success")

    try:
        create_note(
            id=event.id,
            note_type="event",
            title=event.title,
            content=f"{notes or event.title}\n\nWhen: {event.start} to {event.end}",
            status="scheduled",
            tags=["event"],
        )
    except Exception:
        pass

    return {"created": True, "event": event.model_dump(mode="json")}


def get_events() -> list[dict]:
    return [e.model_dump(mode="json") for e in list_events()]


def edit_event(
    event_id: str,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    notes: str | None = None,
) -> dict:
    """Update an event. Title/notes-only edits apply immediately. If start or
    end is provided (a reschedule), this will NOT apply the change — it only
    reports the request and any conflicts. To actually reschedule, call
    confirm_reschedule_event only after the user has explicitly said yes."""
    is_reschedule = start is not None or end is not None
    payload = EventUpdate(title=title, start=start, end=end, notes=notes)  # type: ignore[arg-type]

    if is_reschedule:
        conflicts = (
            find_conflicts(payload.start, payload.end, exclude_id=event_id)
            if payload.start and payload.end
            else []
        )
        log_action(
            "update",
            "edit_event",
            {"event_id": event_id, **payload.model_dump(mode="json")},
            "blocked",
            {
                "reason": "reschedules require explicit confirmation",
                "conflicts": [c.model_dump(mode="json") for c in conflicts],
            },
        )
        return {
            "updated": False,
            "reason": "reschedules require explicit confirmation",
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    event = update_event(event_id, payload)
    log_action(
        "update",
        "edit_event",
        {"event_id": event_id, **payload.model_dump(mode="json")},
        "success" if event else "not_found",
    )

    if event:
        try:
            note_updates = {}
            if title is not None:
                note_updates["title"] = title
            if notes is not None:
                note_updates["content"] = (
                    f"{notes}\n\nWhen: {event.start} to {event.end}"
                )
            if note_updates:
                edit_note("event", event_id, **note_updates)
        except Exception:
            pass

    return {
        "updated": event is not None,
        "event": event.model_dump(mode="json") if event else None,
    }


def remove_event(event_id: str) -> dict:
    """Request deletion of an event. This ALWAYS requires confirmation and
    will NOT delete anything. To actually delete, call confirm_delete_event
    only after the user has explicitly said yes in this conversation."""
    decision = check_approval(
        "delete", "remove_event", {"event_id": event_id}, confirmed=False
    )
    log_action(
        "delete",
        "remove_event",
        {"event_id": event_id},
        "blocked",
        {"reason": decision.reason},
    )
    return {"deleted": False, "reason": decision.reason, "event_id": event_id}


def confirm_delete_event(event_id: str) -> dict:
    """Actually delete an event. ONLY call this after the user has explicitly
    confirmed deletion in this conversation — never call this as a first step."""
    deleted = delete_event(event_id)
    log_action(
        "delete",
        "confirm_delete_event",
        {"event_id": event_id},
        "success" if deleted else "not_found",
    )

    if deleted:
        try:
            remove_note("event", event_id)
        except Exception:
            pass

    return {"deleted": deleted}


def confirm_reschedule_event(event_id: str, start: str, end: str) -> dict:
    """Actually move an event to a new start/end time. ONLY call this after
    the user has explicitly confirmed the reschedule in this conversation."""
    payload = EventUpdate(start=start, end=end)  # type: ignore[arg-type]

    conflicts = find_conflicts(payload.start, payload.end, exclude_id=event_id)
    if conflicts:
        log_action(
            "update",
            "confirm_reschedule_event",
            {"event_id": event_id, **payload.model_dump(mode="json")},
            "blocked",
            {
                "reason": "still conflicts with existing event",
                "conflicts": [c.model_dump(mode="json") for c in conflicts],
            },
        )
        return {
            "updated": False,
            "reason": "still conflicts with existing event",
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    event = update_event(event_id, payload)
    log_action(
        "update",
        "confirm_reschedule_event",
        {"event_id": event_id, **payload.model_dump(mode="json")},
        "success" if event else "not_found",
    )

    if event:
        try:
            edit_note(
                "event",
                event_id,
                status="rescheduled",
                content=f"{event.notes or event.title}\n\nWhen: {event.start} to {event.end}",
            )
        except Exception:
            pass

    return {
        "updated": event is not None,
        "event": event.model_dump(mode="json") if event else None,
    }
