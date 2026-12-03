"""Verify the preserved client and optional notes against the local API."""

import argparse

import httpx
from sqlalchemy import select, text

from app.data.database import create_session_factory
from app.data.models import Appointment, Confirmation, IdempotencyRecord
from scripts.legacy_booking_client import LegacyBookingClient
from scripts.verify_appointment_management import AppointmentManagementProbe, require
from scripts.verify_infrastructure import compose, wait_ready


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upgrade", action="store_true", help="Book against a running 0.1.0 image, then build and migrate to 0.2.0.")
    parser.add_argument("--restart", action="store_true", help="Also recreate the API/database on the retained volume.")
    args = parser.parse_args()
    with AppointmentManagementProbe() as probe, httpx.Client(base_url="http://127.0.0.1:8000", timeout=10) as http:
        version = http.get("/openapi.json").json()["info"]["version"]
        if args.upgrade:
            require(version == "0.1.0", "Run --upgrade while the earlier 0.1.0 server is running.")
        client = LegacyBookingClient(http, probe.tokens[0])
        original = client.book(probe.slot(0, 0), "haircut", "legacy-evolution")
        appointment_id = original.json()["id"]
        with probe.engine.connect() as connection:
            before = dict(connection.execute(text("SELECT * FROM appointments WHERE id = :id"), {"id": appointment_id}).mappings().one())
            jobs = list(connection.execute(select(Confirmation).where(Confirmation.appointment_id == appointment_id)).mappings())
            fingerprint = connection.scalar(select(IdempotencyRecord.fingerprint).where(
                IdempotencyRecord.caller_id == probe.users[0], IdempotencyRecord.key == "legacy-evolution"))
        if args.upgrade:
            print("Created a real booking against 0.1.0; building and migrating the new API.", flush=True)
            compose("up", "-d", "--build", "api")
            wait_ready()
            probe.engine.dispose()
        require(http.get("/openapi.json").json()["info"]["version"] == "0.2.0", "Start the 0.2.0 API before this verification.")
        probe.check_publication()
        replay = client.book(probe.slot(0, 0), "haircut", "legacy-evolution")
        require(replay.content == original.content, "The original creation response changed after upgrade.")
        with probe.engine.connect() as connection:
            after = dict(connection.execute(text("SELECT * FROM appointments WHERE id = :id"), {"id": appointment_id}).mappings().one())
            if args.upgrade:
                require(after.pop("notes") == "" and after == before, "The migration changed existing appointment data.")
            require(list(connection.execute(select(Confirmation).where(Confirmation.appointment_id == appointment_id)).mappings()) == jobs,
                    "The migration or replay changed the original notification jobs.")
            require(connection.scalar(select(IdempotencyRecord.fingerprint).where(
                IdempotencyRecord.caller_id == probe.users[0], IdempotencyRecord.key == "legacy-evolution")) == fingerprint,
                "The original request binding changed.")
        client.book(probe.slot(0, 1), "haircut", "fresh-legacy")
        body = {"slotId": probe.slot(0, 2), "service": "haircut", "notes": "First visit. Keep this exact text."}
        current = probe.check("/appointments", method="post", body=body, account=0, key="new-notes", status=201)
        retried = probe.check("/appointments", method="post", body=body, account=0, key="new-notes", status=201)
        require(retried.raw == current.raw, "Notes retry changed its stored response.")
        probe.check("/appointments", method="post", body={**body, "notes": "changed"}, account=0, key="new-notes",
                    status=409, code="idempotency_key_conflict")
        listed = client.list_own().json()["appointments"]
        require(len(listed) == 3, "The preserved client could not read old and new bookings together.")
        sessions = create_session_factory(probe.engine)
        with sessions() as session:
            require(session.get(Appointment, current.body["id"]).notes == body["notes"], "Optional notes were not stored.")
        if args.restart:
            probe.engine.dispose()
            compose("up", "-d", "--force-recreate", "db", "migrate", "api")
            wait_ready()
            require(client.book(probe.slot(0, 0), "haircut", "legacy-evolution").content == original.content,
                    "The original client replay changed after recreation.")
            require(probe.check("/appointments", method="post", body=body, account=0, key="new-notes", status=201).raw == current.raw,
                    "The notes binding changed after recreation.")
            with sessions() as session:
                require(session.get(Appointment, current.body["id"]).notes == body["notes"], "Stored notes were lost.")
        print("PASS: original client booking, exact replay and strict original response validation.")
        print("PASS: optional notes persistence, conflicting retry rejection and mixed appointment listing.")
        if args.upgrade:
            print("PASS: a real 0.1.0 booking, request binding and outbox survived the 0.2.0 migration.")
        if args.restart:
            print("PASS: old and new requests replay exactly after retained-volume recreation.")


if __name__ == "__main__":
    main()
