"""Time zones: naive and aware datetimes must never meet unconverted."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

import storage.calendar_store as cal
from core.errors import ToolError
from schemas.calendar_schemas import EventCreate
from tools.calendar import create_event, get_events


def test_naive_then_aware_used_to_crash(local_tz):
    """The original bug: TypeError: can't compare offset-naive and offset-aware datetimes."""
    local_tz("Europe/Berlin")
    assert create_event("Naive", "2026-12-10T09:00:00", "2026-12-10T10:00:00")[
        "created"
    ]
    # Same instant as 09:30 Berlin, written in UTC: must be seen as a conflict.
    result = create_event("Aware", "2026-12-10T08:30:00Z", "2026-12-10T09:30:00Z")
    assert result["created"] is False
    assert result["conflicts"][0]["title"] == "Naive"


def test_naive_input_means_local_time(local_tz):
    local_tz("America/New_York")
    ev = EventCreate(title="x", start="2026-12-10T09:00:00", end="2026-12-10T10:00:00")
    assert ev.start.utcoffset() == timedelta(hours=-5)
    assert ev.start.astimezone(UTC).hour == 14


def test_different_offsets_same_instant_conflict():
    create_event("A", "2026-12-10T12:00:00+00:00", "2026-12-10T13:00:00+00:00")
    result = create_event("B", "2026-12-10T14:30:00+02:00", "2026-12-10T15:30:00+02:00")
    assert result["created"] is False


def test_legacy_naive_rows_in_calendar_json_still_load(local_tz):
    """Rows written by part 1 (naive start/end, naive utcnow created_at)."""
    local_tz("UTC")
    cal.DATA_PATH.write_text(
        json.dumps(
            [
                {
                    "id": "old00001",
                    "title": "Old",
                    "notes": None,
                    "start": "2026-12-10T09:00:00",
                    "end": "2026-12-10T10:00:00",
                    "created_at": "2026-08-28T10:00:00",
                }
            ]
        )
    )
    [old] = get_events()
    assert old["created_at"].endswith("Z") or old["created_at"].endswith("+00:00")
    result = create_event(
        "New", "2026-12-10T09:30:00+00:00", "2026-12-10T09:45:00+00:00"
    )
    assert result["created"] is False  # compared fine, and found the overlap


def test_stored_datetimes_are_always_aware():
    create_event("A", "2026-12-10T12:00:00", "2026-12-10T13:00:00")
    [ev] = cal.list_events()
    assert ev.start.tzinfo and ev.end.tzinfo and ev.created_at.tzinfo


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (
            "tomorrow at 3",
            "2026-12-10T10:00:00",
            "start: Input should be a valid datetime",
        ),
        ("2026-12-10T10:00:00Z", "2026-12-10T09:00:00Z", "end must be after start"),
    ],
)
def test_bad_times_give_one_readable_line(start, end, expected):
    with pytest.raises(ToolError) as exc:
        create_event("x", start, end)
    message = str(exc.value)
    assert expected in message
    assert "\n" not in message and "pydantic" not in message


def test_dst_offset_tracks_the_date(local_tz):
    local_tz("Europe/London")
    winter = EventCreate(
        title="w", start="2026-01-10T09:00:00", end="2026-01-10T10:00:00"
    )
    summer = EventCreate(
        title="s", start="2026-07-10T09:00:00", end="2026-07-10T10:00:00"
    )
    assert winter.start.utcoffset() == timedelta(0)
    assert summer.start.utcoffset() == timedelta(hours=1)
    assert isinstance(summer.start.tzinfo, timezone)
    assert datetime  # imported for readers following along
