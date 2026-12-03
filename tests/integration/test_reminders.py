"""Durable reminder timing, change invalidation and provider recovery."""

from datetime import timedelta
import json
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.data.models import Confirmation
from app.integrations.resend import SendResult
from app.services.appointments import AppointmentService
from app.services.notifications import ConfirmationWorker, LEASE
from tests.integration.booking_helpers import ONE, START, book, seed_booking_data

pytestmark = pytest.mark.integration


@pytest.fixture
def reminders(session_factory):
    seed_booking_data(session_factory, count=8)
    clock = [START - timedelta(days=2)]
    service = AppointmentService(session_factory, clock=lambda: clock[0])
    provider = Mock()
    provider.send.return_value = SendResult("accepted", "receipt")
    worker = ConfirmationWorker(session_factory, provider, "shop@example.test", lambda: clock[0])
    return service, worker, provider, clock


def reminder_jobs(sessions):
    with sessions() as session:
        return list(session.scalars(select(Confirmation).where(Confirmation.kind == "reminder")
                                    .order_by(Confirmation.version)))


@pytest.mark.parametrize("offset,eligible", [(-1, True), (0, True), (1, False)])
def test_booking_atomically_schedules_only_eligible_reminder(reminders, session_factory, offset, eligible):
    service, worker, provider, clock = reminders
    clock[0] = START - timedelta(hours=24) + timedelta(microseconds=offset)
    created = book(service)
    assert created.status == 201 and book(service) == created
    rows = reminder_jobs(session_factory)
    assert len(rows) == int(eligible)
    with session_factory() as session:
        confirmation = session.scalars(select(Confirmation).where(Confirmation.kind == "confirmation")).one()
        assert confirmation.state == "queued"
        if eligible:
            assert rows[0].appointment_id == created.body["id"]
            assert rows[0].due_at == START - timedelta(hours=24)
            assert rows[0].correlation_id == confirmation.correlation_id
            assert rows[0].id != confirmation.id
    provider.send.assert_not_called()


def test_reminder_waits_until_due_and_has_separate_payload_and_key(reminders, session_factory):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at - timedelta(microseconds=1)
    assert not worker.run_once(reminder.id)
    provider.send.assert_not_called()
    clock[0] = reminder.due_at
    assert worker.run_once(reminder.id)
    key, payload = provider.send.call_args.args
    assert key == reminder.id
    assert json.loads(payload)["subject"] == "BestApp appointment reminder"
    assert "Reminder: your" in json.loads(payload)["text"]
    assert not worker.run_once(reminder.id)
    provider.send.assert_called_once()


def test_reminder_survives_new_worker_and_database_connections(reminders, session_factory, postgres_engine):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    postgres_engine.dispose()
    restarted = ConfirmationWorker(session_factory, provider, "shop@example.test", lambda: clock[0])
    assert not restarted.run_once(reminder.id)
    clock[0] = reminder.due_at
    assert restarted.run_once(reminder.id)
    saved, = reminder_jobs(session_factory)
    assert saved.state == "accepted" and saved.provider_id == "receipt"
