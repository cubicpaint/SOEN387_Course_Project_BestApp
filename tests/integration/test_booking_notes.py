"""Notes participate in booking atomicity, authorization and retry identity."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.data.idempotency import IdempotencyRepository
from app.data.models import Appointment, Confirmation
from app.domain.notes import InvalidNotes
from app.domain.types import ServiceChoice
from app.services.appointments import AppointmentService
from app.services.errors import ServiceUnavailable
from scripts.legacy_booking_client import LegacyBookingClient
from tests.integration.booking_helpers import ONE, START, seed_booking_data, stored_state
from tests.integration.test_booking_http import client, headers

pytestmark = pytest.mark.integration


@pytest.fixture
def notes_service(session_factory):
    seed_booking_data(session_factory)
    return AppointmentService(session_factory, clock=lambda: START - timedelta(days=2))


def create(service, notes="", key="notes-booking"):
    return service.book(ONE, slot_id="slot_alex_0", service=ServiceChoice.HAIRCUT, key=key, notes=notes)


@pytest.mark.parametrize("notes", ["First visit", "  exact spacing\nand lines  ", "x" * 500, "\U0001f600" * 500])
def test_notes_persist_exactly_and_replay_after_cutoff(notes_service, session_factory, notes):
    first = create(notes_service, notes)
    assert first.status == 201
    notes_service.clock = lambda: START + timedelta(days=1)
    assert create(notes_service, notes) == first
    changed = notes[:-1] + "!"
    assert create(notes_service, changed).status == 409
    with session_factory() as session:
        assert session.get(Appointment, first.body["id"]).notes == notes
        assert len(list(session.scalars(select(Confirmation)))) == 2
    assert stored_state(session_factory)["outcomes"] == 1


def test_empty_and_omitted_notes_replay_one_binding(notes_service, session_factory):
    first = notes_service.book(ONE, slot_id="slot_alex_0", service=ServiceChoice.HAIRCUT, key="same")
    assert create(notes_service, "", key="same") == first
    assert stored_state(session_factory)["appointments"] == 1
    with session_factory() as session:
        assert session.get(Appointment, first.body["id"]).notes == ""


@pytest.mark.parametrize("notes", [None, "x" * 501, "bad\x00text"])
def test_invalid_service_notes_leave_no_binding(notes_service, session_factory, notes):
    with pytest.raises(InvalidNotes):
        create(notes_service, notes)
    assert stored_state(session_factory)["outcomes"] == 0
    assert create(notes_service, "corrected").status == 201


def test_time_changes_and_cancellation_retain_original_notes(notes_service, session_factory):
    apt = create(notes_service, "First visit").body["id"]
    assert notes_service.reschedule(ONE, apt, slot_id="slot_alex_2", expected_version=1, key="move").status == 200
    assert notes_service.cancel(ONE, apt, expected_version=2, key="cancel").status == 200
    with session_factory() as session:
        saved = session.get(Appointment, apt)
        assert saved.notes == "First visit" and saved.version == 3 and saved.status == "cancelled"


def test_outcome_failure_rolls_back_notes_and_notifications(notes_service, session_factory, monkeypatch):
    original = IdempotencyRepository.store

    def fail(repository, **kwargs):
        original(repository, **kwargs)
        raise OperationalError("injected failure", None, Exception("simulated"))

    monkeypatch.setattr(IdempotencyRepository, "store", fail)
    with pytest.raises(ServiceUnavailable):
        create(notes_service, "First visit")
    state = stored_state(session_factory)
    assert state["appointments"] == state["allocations"] == state["outcomes"] == 0
    with session_factory() as session:
        assert session.scalar(select(Confirmation.id)) is None


@pytest.mark.parametrize("different", [False, True])
def test_concurrent_notes_requests_have_one_binding(notes_service, session_factory, different):
    barrier = Barrier(2)

    def submit(notes):
        barrier.wait(timeout=10)
        return create(notes_service, notes)

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit, notes) for notes in ("first", "second" if different else "first")]
        results = [future.result(timeout=15) for future in futures]
    assert sorted(result.status for result in results) == ([201, 409] if different else [201, 201])
    state = stored_state(session_factory)
    assert state["appointments"] == state["allocations"] == state["outcomes"] == 1


@pytest.mark.parametrize("invalid", [None, "x" * 501])
def test_database_rejects_invalid_stored_notes(notes_service, session_factory, invalid):
    apt = create(notes_service, "original").body["id"]
    with pytest.raises(IntegrityError):
        with session_factory.begin() as session:
            session.execute(update(Appointment).where(Appointment.id == apt).values(notes=invalid))
    with session_factory() as session:
        assert session.get(Appointment, apt).notes == "original"


def test_http_notes_and_original_client_coexist(client, session_factory):
    legacy = LegacyBookingClient(client, headers()["Authorization"].split()[1])
    original = legacy.book("slot_alex_0", "haircut", "old-client")
    body = {"slotId": "slot_alex_1", "service": "haircut", "notes": "First visit"}
    supplied = headers(key="with-notes")
    current = client.post("/appointments", json=body, headers=supplied)
    assert current.status_code == 201
    replay = client.post("/appointments", json=body, headers=supplied)
    assert replay.content == current.content
    assert client.post("/appointments", json={**body, "notes": "changed"}, headers=supplied).status_code == 409
    listed = legacy.list_own().json()["appointments"]
    assert {row["id"] for row in listed} == {original.json()["id"], current.json()["id"]}
    assert legacy.book("slot_alex_0", "haircut", "old-client").content == original.content
    with session_factory() as session:
        assert session.get(Appointment, current.json()["id"]).notes == body["notes"]


def test_invalid_http_notes_can_be_corrected_with_the_same_key(client, session_factory):
    body = {"slotId": "slot_alex_0", "service": "haircut", "notes": None}
    supplied = headers(key="correct-notes")
    assert client.post("/appointments", json=body, headers=supplied).status_code == 422
    assert stored_state(session_factory)["outcomes"] == 0
    assert client.post("/appointments", json={**body, "notes": "valid"}, headers=supplied).status_code == 201
