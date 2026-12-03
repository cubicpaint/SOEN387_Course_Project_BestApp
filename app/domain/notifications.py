"""Reminder eligibility uses elapsed UTC time at the successful operation."""

from datetime import UTC, datetime, timedelta


def reminder_due_at(starts_at: datetime, decision_time: datetime) -> datetime | None:
    for value in (starts_at, decision_time):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Reminder times must include a timezone.")
    start = starts_at.astimezone(UTC)
    now = decision_time.astimezone(UTC)
    lead = timedelta(hours=24)
    if start - now < lead:
        return None
    return start - lead
