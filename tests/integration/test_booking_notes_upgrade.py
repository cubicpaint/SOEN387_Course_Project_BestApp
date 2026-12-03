"""Earlier booking outcomes remain replayable after the notes migration."""

from datetime import timedelta
from hashlib import sha256
import json

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, text

from app.data.appointments import appointment_snapshot
from app.data.idempotency import BOOK_OPERATION, IdempotencyRepository
from app.data.models import Appointment, Confirmation, SlotAllocation
from app.data.notifications import enqueue
from app.domain.appointments import BookingOutcome
from app.domain.types import ServiceChoice
from app.services.appointments import AppointmentService
from tests.integration.booking_helpers import ONE, START, seed_booking_data, stored_state

pytestmark = pytest.mark.integration


def test_populated_pre_notes_database_keeps_old_outcome_allocations_and_jobs(postgres_engine, session_factory):
    config = Config("alembic.ini")
    with postgres_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0003_notification_kinds")
    seed_booking_data(session_factory)
    original_request = b'{"operation":"POST /appointments","request":{"service":"haircut","slotId":"slot_alex_0"}}'
    fingerprint = sha256(original_request).hexdigest()
    with session_factory.begin() as session:
        old = session.execute(text("""INSERT INTO appointments
            (id, customer_id, barber_id, service, starts_at, ends_at)
            VALUES ('apt_before_notes', :customer, 'bar_alex', 'haircut', :start, :end)
            RETURNING *"""), {"customer": ONE.id, "start": START, "end": START + timedelta(minutes=30)}).one()
        session.add(SlotAllocation(slot_id="slot_alex_0", appointment_id=old.id))
        outcome = BookingOutcome(201, appointment_snapshot(old, "slot_alex_0"))
        IdempotencyRepository(session).store(caller_id=ONE.id, key="old-key", operation=BOOK_OPERATION,
                                            fingerprint=fingerprint, outcome=outcome)
        enqueue(session, old, START - timedelta(days=2))
    with postgres_engine.begin() as connection:
        before = dict(connection.execute(text("SELECT * FROM appointments")).mappings().one())
        jobs_before = list(connection.execute(text("SELECT * FROM confirmation_outbox ORDER BY id")).mappings())
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        after = dict(connection.execute(text("SELECT * FROM appointments")).mappings().one())
        assert after.pop("notes") == "" and after == before
        assert list(connection.execute(text("SELECT * FROM confirmation_outbox ORDER BY id")).mappings()) == jobs_before
    service = AppointmentService(session_factory, clock=lambda: START + timedelta(days=1))
    replay = service.book(ONE, slot_id="slot_alex_0", service=ServiceChoice.HAIRCUT, key="old-key")
    assert replay == outcome
    assert json.dumps(replay.body, sort_keys=True) == json.dumps(outcome.body, sort_keys=True)
    assert service.book(ONE, slot_id="slot_alex_0", service=ServiceChoice.HAIRCUT, key="old-key", notes="").body == outcome.body
    assert service.book(ONE, slot_id="slot_alex_0", service=ServiceChoice.HAIRCUT, key="old-key", notes="new note").status == 409
    assert stored_state(session_factory)["allocations"] == stored_state(session_factory)["outcomes"] == 1
    with session_factory() as session:
        assert session.get(Appointment, "apt_before_notes").notes == ""
        assert len(list(session.scalars(select(Confirmation)))) == 2
