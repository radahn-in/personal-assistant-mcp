"""One place that decides what a datetime means.

Mixing naive and timezone-aware datetimes is what used to crash conflict
checks ("can't compare offset-naive and offset-aware datetimes"). Every
datetime that enters a model goes through one of the two types below, so
everything stored and compared is timezone-aware.
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def now_utc() -> datetime:
    return datetime.now(UTC)


def _as_local(value: datetime) -> datetime:
    # A naive time from the user ("3pm") means 3pm where the user is.
    # astimezone() on a naive datetime assumes the machine's local zone;
    # on an aware one it converts. Either way the result carries an offset.
    return value.astimezone()


def _as_utc(value: datetime) -> datetime:
    # System timestamps were written with utcnow() (naive but UTC), so a
    # naive value here means UTC, not local time.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UserTime = Annotated[datetime, AfterValidator(_as_local)]
"""A time the user gave us (event start/end). Naive means local time."""

Timestamp = Annotated[datetime, AfterValidator(_as_utc)]
"""A time the system recorded (created/updated/completed). Naive means UTC."""
