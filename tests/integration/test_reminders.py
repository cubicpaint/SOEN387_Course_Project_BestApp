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


@pytest.mark.parametrize("hours,eligible", [(2, False), (23.5, False), (24, True), (30, True)])
def test_reschedule_uses_new_operation_time(reminders, session_factory, hours, eligible):
    from app.data.models import AvailabilityBlock

    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    original, = reminder_jobs(session_factory)
    clock[0] = START - timedelta(hours=25)
    destination = clock[0] + timedelta(hours=hours)
    with session_factory.begin() as session:
        session.add(AvailabilityBlock(id="slot_replacement", barber_id="bar_alex", starts_at=destination,
                                      ends_at=destination + timedelta(minutes=30)))
    changed = service.reschedule(ONE, apt, slot_id="slot_replacement", expected_version=1, key="move")
    assert changed.status == 200
    assert service.reschedule(ONE, apt, slot_id="slot_replacement", expected_version=1, key="move") == changed
    rows = reminder_jobs(session_factory)
    assert rows[0].id == original.id and rows[0].obsolete and rows[0].state == "suppressed"
    assert len(rows) == 1 + int(eligible)
    if eligible:
        current = rows[1]
        assert current.version == 2 and current.starts_at == destination
        assert current.due_at == destination - timedelta(hours=24)
        assert current.id != original.id
    assert not worker.run_once(original.id)
    provider.send.assert_not_called()


def test_cancellation_suppresses_both_notification_kinds(reminders, session_factory):
    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    cancelled = service.cancel(ONE, apt, expected_version=1, key="cancel")
    assert cancelled.status == 200
    assert service.cancel(ONE, apt, expected_version=1, key="cancel") == cancelled
    with session_factory() as session:
        rows = list(session.scalars(select(Confirmation)))
        assert {job.kind for job in rows} == {"confirmation", "reminder"}
        assert all(job.obsolete and job.state == "suppressed" for job in rows)
    clock[0] = START - timedelta(hours=24)
    assert not worker.run_once()
    provider.send.assert_not_called()


def test_rejected_reschedule_preserves_original_reminder(reminders, session_factory):
    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    original, = reminder_jobs(session_factory)
    rejected = service.reschedule(ONE, apt, slot_id="slot_missing", expected_version=1, key="bad-move")
    assert rejected.status == 404
    saved, = reminder_jobs(session_factory)
    assert (saved.id, saved.due_at, saved.state, saved.obsolete) == (original.id, original.due_at, "queued", False)


def test_same_time_put_preserves_the_scheduled_reminder(reminders, session_factory):
    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    original, = reminder_jobs(session_factory)
    clock[0] = START - timedelta(hours=24)
    assert service.reschedule(ONE, apt, slot_id="slot_alex_0", expected_version=1, key="same").status == 200
    saved, = reminder_jobs(session_factory)
    assert saved.id == original.id and not saved.obsolete
    assert worker.run_once(saved.id)
    provider.send.assert_called_once()


def test_reminder_enqueue_failure_restores_original_schedule_and_jobs(reminders, session_factory, monkeypatch):
    from app.data import notifications

    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    original, = reminder_jobs(session_factory)
    enqueue = notifications.enqueue

    def fail(session, appointment, decision_time):
        enqueue(session, appointment, decision_time)
        session.flush()
        raise RuntimeError("injected failure after scheduling replacement notifications")

    monkeypatch.setattr(notifications, "enqueue", fail)
    with pytest.raises(RuntimeError):
        service.reschedule(ONE, apt, slot_id="slot_alex_2", expected_version=1, key="move")
    assert service.detail(ONE, apt).body["version"] == 1
    saved, = reminder_jobs(session_factory)
    assert saved.id == original.id and saved.state == "queued" and not saved.obsolete


@pytest.mark.parametrize("outcome", ["retry", "ambiguous"])
def test_reminder_retry_keeps_exact_payload_and_provider_key(reminders, session_factory, outcome):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at
    provider.send.side_effect = [SendResult(outcome), SendResult("accepted", "receipt")]
    assert worker.run_once(reminder.id)
    first = provider.send.call_args.args
    saved, = reminder_jobs(session_factory)
    assert saved.state == "queued" and saved.attempts == 1
    clock[0] = saved.due_at - timedelta(microseconds=1)
    assert not worker.run_once(reminder.id)
    clock[0] = saved.due_at
    restarted = ConfirmationWorker(session_factory, provider, "changed@example.test", lambda: clock[0])
    assert restarted.run_once(reminder.id)
    assert provider.send.call_args.args == first
    saved, = reminder_jobs(session_factory)
    assert saved.state == "accepted" and saved.attempts == 2


def test_lost_reminder_acceptance_recovers_after_claim_expiry(reminders, session_factory):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at
    accepted = {}

    def send(key, payload):
        if key not in accepted:
            accepted[key] = payload
            raise RuntimeError("crash after provider acceptance")
        assert accepted[key] == payload
        return SendResult("accepted", "original-receipt")

    provider.send.side_effect = send
    with pytest.raises(RuntimeError):
        worker.run_once(reminder.id)
    restarted = ConfirmationWorker(session_factory, provider, "shop@example.test", lambda: clock[0])
    assert not restarted.run_once(reminder.id)
    clock[0] += LEASE
    assert restarted.run_once(reminder.id)
    assert len(accepted) == 1
    saved, = reminder_jobs(session_factory)
    assert saved.provider_id == "original-receipt" and saved.state == "accepted"


@pytest.mark.parametrize("late_seconds", [0, 1])
def test_overdue_unsent_reminder_is_suppressed(reminders, session_factory, late_seconds):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = START + timedelta(seconds=late_seconds)
    assert worker.run_once(reminder.id)
    provider.send.assert_not_called()
    saved, = reminder_jobs(session_factory)
    assert saved.state == "suppressed" and saved.attempts == 0


def test_expired_retry_retains_uncertainty_after_appointment_start(reminders, session_factory):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at
    provider.send.return_value = SendResult("ambiguous")
    assert worker.run_once(reminder.id)
    clock[0] = START
    assert worker.run_once(reminder.id)
    provider.send.assert_called_once()
    assert reminder_jobs(session_factory)[0].state == "uncertain"


def test_claimed_reminder_is_suppressed_before_changed_schedule_dispatch(reminders, session_factory, monkeypatch):
    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at
    claim = worker._claim

    def change_after_claim(job_id):
        result = claim(job_id)
        changed = service.reschedule(ONE, apt, slot_id="slot_alex_2", expected_version=1, key="move")
        assert changed.status == 200
        return result

    monkeypatch.setattr(worker, "_claim", change_after_claim)
    assert worker.run_once(reminder.id)
    provider.send.assert_not_called()
    original, replacement = reminder_jobs(session_factory)
    assert original.state == "suppressed" and original.obsolete
    assert replacement.due_at == START - timedelta(hours=23)


def test_in_flight_reminder_uncertainty_survives_cancellation(reminders, session_factory, postgres_engine):
    service, worker, provider, clock = reminders
    apt = book(service).body["id"]
    reminder, = reminder_jobs(session_factory)
    clock[0] = reminder.due_at

    def send(key, payload):
        assert postgres_engine.pool.checkedout() == 0
        assert service.cancel(ONE, apt, expected_version=1, key="cancel").status == 200
        return SendResult("ambiguous")

    provider.send.side_effect = send
    assert worker.run_once(reminder.id)
    saved, = reminder_jobs(session_factory)
    assert saved.state == "uncertain" and saved.obsolete
    assert not worker.run_once(reminder.id)
    provider.send.assert_called_once()


@pytest.mark.parametrize("result,seconds_left,expected", [
    (SendResult("retry", retry_after=60), 60, "failed"),
    (SendResult("ambiguous"), 20, "uncertain"),
])
def test_reminder_retry_stops_at_appointment_start(reminders, session_factory, result, seconds_left, expected):
    service, worker, provider, clock = reminders
    book(service)
    reminder, = reminder_jobs(session_factory)
    clock[0] = START - timedelta(seconds=seconds_left)
    provider.send.return_value = result
    assert worker.run_once(reminder.id)
    saved, = reminder_jobs(session_factory)
    assert saved.state == expected and saved.attempts == 1
    clock[0] = START
    assert not worker.run_once(reminder.id)
    provider.send.assert_called_once()
