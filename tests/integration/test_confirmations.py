from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import select, text

from app.data import notifications
from app.data.models import Confirmation
from app.integrations.resend import SendResult
from app.services.appointments import AppointmentService
from app.services.notifications import ConfirmationWorker, LEASE
from tests.integration.booking_helpers import ONE, TWO, START, book, seed_booking_data, stored_state

pytestmark = pytest.mark.integration


@pytest.fixture
def scenario(session_factory):
    seed_booking_data(session_factory)
    now = [START - timedelta(days=2)]
    provider = Mock()
    service = AppointmentService(session_factory, clock=lambda: now[0])
    worker = ConfirmationWorker(session_factory, provider, "shop@example.test", lambda: now[0])
    return service, worker, provider, now


def jobs(sessions):
    with sessions() as session:
        return list(session.scalars(select(Confirmation).where(Confirmation.kind == "confirmation").order_by(Confirmation.version)))


def test_atomic_intent_failure_and_replay(scenario, session_factory, monkeypatch):
    service, _, _, _ = scenario
    original = notifications.enqueue
    def fail(session, apt, decision_time):
        original(session, apt, decision_time)
        session.flush()
        raise RuntimeError("injected failure")
    with monkeypatch.context() as patch:
        patch.setattr(notifications, "enqueue", fail)
        with pytest.raises(RuntimeError):
            book(service)
    assert not jobs(session_factory)
    with session_factory() as session:
        assert session.scalar(select(Confirmation.id)) is None
    state = stored_state(session_factory)
    assert [state[key] for key in ("appointments", "allocations", "outcomes")] == [0, 0, 0]
    assert book(service) == book(service)
    assert len(jobs(session_factory)) == 1


def test_crash_after_acceptance_reuses_key_and_payload(scenario, session_factory):
    service, worker, provider, now = scenario
    book(service)
    received = {}
    def accept(key, payload):
        if key not in received:
            received[key] = payload
            raise RuntimeError("worker terminated after acceptance")
        assert payload == received[key]
        return SendResult("accepted", "same-receipt")
    provider.send.side_effect = accept
    with pytest.raises(RuntimeError):
        worker.run_once()
    restarted = ConfirmationWorker(session_factory, provider, "changed@example.test", lambda: now[0])
    assert not restarted.run_once()
    now[0] += LEASE
    assert restarted.run_once()
    job, = jobs(session_factory)
    assert (job.state, job.provider_id, job.attempts) == ("accepted", "same-receipt", 2)
    assert len(received) == 1


def test_retry_time_and_window_survive_restart(scenario, session_factory):
    service, worker, provider, now = scenario
    book(service)
    provider.send.side_effect = [SendResult("retry", retry_after=90), SendResult("ambiguous")]
    assert worker.run_once()
    now[0] += timedelta(seconds=89)
    assert not worker.run_once()
    now[0] += timedelta(seconds=1)
    assert worker.run_once()
    now[0] += timedelta(days=1)
    assert worker.run_once()
    assert jobs(session_factory)[0].state == "uncertain"
    assert provider.send.call_count == 2


def test_moves_and_cancellation_supersede_old_jobs(scenario, session_factory):
    service, worker, provider, _ = scenario
    apt = book(service).body["id"]
    assert service.reschedule(ONE, apt, slot_id="slot_alex_0", expected_version=1, key="same").status == 200
    assert len(jobs(session_factory)) == 1
    assert service.reschedule(ONE, apt, slot_id="slot_alex_2", expected_version=2, key="move").status == 200
    assert [job.state for job in jobs(session_factory)] == ["suppressed", "queued"]
    assert service.cancel(ONE, apt, expected_version=3, key="cancel").status == 200
    assert not worker.run_once()
    provider.send.assert_not_called()


def test_external_call_has_no_checked_out_connection(scenario, session_factory, postgres_engine):
    service, worker, provider, _ = scenario
    apt = book(service).body["id"]
    def slow_call(key, payload):
        assert postgres_engine.pool.checkedout() == 0
        assert book(service, TWO, slot="slot_sam_0").status == 201
        assert service.cancel(ONE, apt, expected_version=1, key="cancel").status == 200
        return SendResult("ambiguous")
    provider.send.side_effect = slow_call
    worker.run_once()
    job, = [row for row in jobs(session_factory) if row.appointment_id == apt]
    assert job.state == "uncertain" and job.obsolete


def test_exhaustion_preserves_confirmed_booking(scenario, session_factory):
    service, worker, provider, now = scenario
    apt = book(service).body["id"]
    provider.send.return_value = SendResult("retry")
    for attempt in range(5):
        assert worker.run_once()
        now[0] = jobs(session_factory)[0].due_at
    assert jobs(session_factory)[0].state == "failed"
    assert not worker.run_once()
    assert service.detail(ONE, apt).body["status"] == "confirmed"


def test_cancel_after_claim_before_dispatch(scenario, session_factory, monkeypatch):
    service, worker, provider, _ = scenario
    apt = book(service).body["id"]
    original = worker._claim
    def interleaved(job_id):
        claim = original(job_id)
        service.cancel(ONE, apt, expected_version=1, key="cancel")
        return claim
    monkeypatch.setattr(worker, "_claim", interleaved)
    worker.run_once()
    provider.send.assert_not_called()
    assert jobs(session_factory)[0].state == "suppressed"


def test_crash_before_send_and_concurrent_claim(scenario, session_factory):
    service, worker, provider, now = scenario
    book(service)
    assert worker._claim(None)
    restarted = ConfirmationWorker(session_factory, provider, "shop@example.test", lambda: now[0])
    assert not restarted.run_once()
    now[0] += LEASE
    provider.send.return_value = SendResult("accepted", "receipt")
    assert restarted.run_once()
    provider.send.assert_called_once()
    assert jobs(session_factory)[0].attempts == 2


def test_upgrade_populated_pre_outbox_database_preserves_booking(postgres_engine, session_factory):
    from alembic import command
    from alembic.config import Config
    from app.data.models import SlotAllocation
    from app.domain.types import ServiceChoice
    from app.data.idempotency import IdempotencyRepository, booking_fingerprint, BOOK_OPERATION
    from app.domain.appointments import BookingOutcome

    config = Config("alembic.ini")
    with postgres_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0001_core")
    seed_booking_data(session_factory)
    with session_factory.begin() as session:
        apt = session.execute(text("""INSERT INTO appointments
            (id, customer_id, barber_id, service, starts_at, ends_at)
            VALUES ('apt_existing', :customer, 'bar_alex', 'haircut', :start, :end)
            RETURNING *"""),
            {"customer": ONE.id, "start": START, "end": START + timedelta(minutes=30)}).one()
        session.add(SlotAllocation(slot_id="slot_alex_0", appointment_id=apt.id))
        from app.data.appointments import appointment_snapshot
        outcome = BookingOutcome(201, appointment_snapshot(apt, "slot_alex_0"))
        IdempotencyRepository(session).store(caller_id=ONE.id, key="booking-one", operation=BOOK_OPERATION,
            fingerprint=booking_fingerprint("slot_alex_0", ServiceChoice.HAIRCUT), outcome=outcome)
    with postgres_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    assert book(AppointmentService(session_factory)) == outcome
    assert stored_state(session_factory)["allocations"] == 1 and not jobs(session_factory)


def test_old_worker_cannot_overwrite_recovered_acceptance(scenario, session_factory):
    service, worker, provider, now = scenario
    book(service)
    recovered_provider = Mock()
    recovered_provider.send.return_value = SendResult("accepted", "original")
    def delayed_reply(key, payload):
        now[0] += LEASE
        recovered = ConfirmationWorker(session_factory, recovered_provider, "new@example.test", lambda: now[0])
        assert recovered.run_once()
        recovered_provider.send.assert_called_once_with(key, payload)
        return SendResult("ambiguous")
    provider.send.side_effect = delayed_reply
    assert worker.run_once()
    job, = jobs(session_factory)
    assert (job.attempts, job.state, job.provider_id) == (2, "accepted", "original")


def _crash_worker():
    import json
    import os
    import sys
    from sqlalchemy import create_engine
    from app.data.database import create_session_factory

    class AcceptAndCrash:
        def send(self, key, payload):
            print(json.dumps([key, payload]), flush=True)
            os._exit(24)

    url, schema = json.loads(sys.stdin.readline())
    engine = create_engine(url, connect_args={"connect_timeout": 3, "options": f"-c search_path={schema} -c statement_timeout=4000"})
    ConfirmationWorker(create_session_factory(engine), AcceptAndCrash(), "shop@example.test",
                       lambda: START - timedelta(days=2)).run_once()


def test_process_death_after_provider_acceptance(scenario, postgres_engine, session_factory):
    import json
    import subprocess
    import sys
    from sqlalchemy import text

    service, _, provider, now = scenario
    book(service)
    with postgres_engine.connect() as connection:
        schema = connection.scalar(text("SELECT current_schema()"))
    process = subprocess.run(
        [sys.executable, "-B", "-c", "from tests.integration.test_confirmations import _crash_worker; _crash_worker()"],
        input=json.dumps([postgres_engine.url.render_as_string(hide_password=False), schema]) + "\n",
        text=True, capture_output=True, timeout=35,
    )
    assert process.returncode == 24, "Worker did not terminate at the simulated acceptance point"
    accepted = json.loads(process.stdout)
    now[0] += LEASE
    provider.send.return_value = SendResult("accepted", "receipt")
    assert ConfirmationWorker(session_factory, provider, "other@example.test", lambda: now[0]).run_once()
    provider.send.assert_called_once_with(*accepted)
    assert jobs(session_factory)[0].state == "accepted"
