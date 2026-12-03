"""A populated confirmation outbox keeps its provider identity on upgrade."""

from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, text

from app.data.models import Confirmation, SlotAllocation
from app.integrations.resend import SendResult
from app.services.notifications import ConfirmationWorker
from tests.integration.booking_helpers import ONE, START, seed_booking_data

pytestmark = pytest.mark.integration


def test_upgrade_preserves_attempted_payload_key_and_retry_schedule(postgres_engine, session_factory):
    config = Config("alembic.ini")
    with postgres_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0002_confirmations")
    seed_booking_data(session_factory)
    first_attempt = START - timedelta(days=2)
    due_at = first_attempt + timedelta(minutes=2)
    job_id = str(uuid4())
    payload = '{"from":"old@example.test","text":"original payload"}'
    with session_factory.begin() as session:
        session.execute(text("""INSERT INTO appointments
            (id, customer_id, barber_id, service, starts_at, ends_at)
            VALUES ('apt_existing', :customer, 'bar_alex', 'haircut', :start, :end)"""),
            {"customer": ONE.id, "start": START, "end": START + timedelta(minutes=30)})
        session.add(SlotAllocation(slot_id="slot_alex_0", appointment_id="apt_existing"))
        session.execute(text("""INSERT INTO confirmation_outbox
            (id, appointment_id, version, starts_at, recipient, message, sender, correlation_id,
             state, attempts, due_at, first_attempt, ambiguous, obsolete, payload)
            VALUES (:id, 'apt_existing', 1, :start, 'customer@example.test', 'original message',
                    'old@example.test', :correlation, 'queued', 1, :due, :first, true, false, :payload)"""),
            {"id": job_id, "start": START, "correlation": str(uuid4()), "due": due_at,
             "first": first_attempt, "payload": payload})
    with postgres_engine.begin() as connection:
        before = dict(connection.execute(text("SELECT * FROM confirmation_outbox")).mappings().one())
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        after = dict(connection.execute(text("SELECT * FROM confirmation_outbox")).mappings().one())
        assert after.pop("kind") == "confirmation"
        assert before == after
    provider = Mock()
    provider.send.return_value = SendResult("accepted", "original-receipt")
    worker = ConfirmationWorker(session_factory, provider, "new@example.test", lambda: due_at)
    assert worker.run_once(job_id)
    provider.send.assert_called_once_with(job_id, payload)
    with session_factory() as session:
        assert not list(session.scalars(select(Confirmation).where(Confirmation.kind == "reminder")))
        job = session.get(Confirmation, job_id)
        assert job.attempts == 2 and job.state == "accepted"
