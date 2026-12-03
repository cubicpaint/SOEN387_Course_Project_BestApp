"""Reminder eligibility and scheduling use UTC elapsed time across DST."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.domain.notifications import reminder_due_at


@pytest.mark.parametrize("offset,eligible", [(-1, True), (0, True), (1, False)])
def test_reminder_boundary_is_inclusive(offset, eligible):
    start = datetime(2030, 1, 15, 15, tzinfo=UTC)
    now = start - timedelta(hours=24) + timedelta(microseconds=offset)
    expected = start - timedelta(hours=24) if eligible else None
    assert reminder_due_at(start, now) == expected


@pytest.mark.parametrize("now,start,eligible", [
    ("2026-03-07T09:00:00", "2026-03-08T09:00:00", False),
    ("2026-03-07T09:00:00", "2026-03-08T10:00:00", True),
    ("2026-10-31T09:00:00", "2026-11-01T09:00:00", True),
    ("2026-03-07T23:30:00", "2026-03-09T00:00:00", False),
    ("2026-03-07T22:30:00", "2026-03-09T00:00:00", True),
])
def test_local_calendar_dates_use_elapsed_hours(now, start, eligible):
    zone = ZoneInfo("America/Toronto")
    operation = datetime.fromisoformat(now).replace(tzinfo=zone)
    appointment = datetime.fromisoformat(start).replace(tzinfo=zone)
    due = reminder_due_at(appointment, operation)
    if eligible:
        assert due == appointment.astimezone(UTC) - timedelta(hours=24)
        assert due >= operation.astimezone(UTC)
        assert due.tzinfo == UTC
    else:
        assert due is None


@pytest.mark.parametrize("naive_start", [True, False])
def test_reminder_rule_rejects_naive_time(naive_start):
    aware = datetime(2030, 1, 15, tzinfo=UTC)
    naive = aware.replace(tzinfo=None)
    with pytest.raises(ValueError):
        reminder_due_at(naive if naive_start else aware, aware if naive_start else naive)
