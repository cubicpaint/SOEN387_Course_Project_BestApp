"""Exercise the live HTTP API with a fixture-scoped worker and controlled provider."""

import argparse
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.data.database import create_session_factory
from app.data.models import Confirmation
from app.integrations.resend import SendResult
from app.services.notifications import ConfirmationWorker
from scripts.verify_booking import compose
from scripts.verify_infrastructure import wait_ready
from scripts.verify_appointment_management import AppointmentManagementProbe, require


class RejectingProvider:
    def send(self, key, payload):
        return SendResult("failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart", action="store_true", help="Recreate the API and database on their retained volume.")
    args = parser.parse_args()
    with AppointmentManagementProbe() as probe:
        probe.check_publication()
        booked = probe.book(0, key="confirmation-demo")
        sessions = create_session_factory(probe.engine)
        with sessions() as session:
            job = session.scalars(select(Confirmation).where(
                Confirmation.appointment_id == booked.body["id"], Confirmation.kind == "confirmation")).one()
            require(job.correlation_id == booked.correlation_id, "Missing booking correlation.")
        now = datetime.now(UTC)
        if args.restart:
            class BusyProvider:
                def send(self, key, payload):
                    return SendResult("retry", retry_after=120)

            first = ConfirmationWorker(sessions, BusyProvider(), "shop@example.test", lambda: now)
            require(first.run_once(job.id), "Initial attempt was not recorded.")
            with sessions() as session:
                original = session.get(Confirmation, job.id)
                snapshot = original.payload, original.due_at, original.first_attempt
            probe.engine.dispose()
            compose("up", "-d", "--force-recreate", "db", "migrate", "api")
            wait_ready()
            with sessions() as session:
                saved = session.get(Confirmation, job.id)
                require(saved.state == "queued" and saved.attempts == 1 and
                        (saved.payload, saved.due_at, saved.first_attempt) == snapshot,
                        "The durable retry changed during recreation.")
            replay = probe.book(0, key="confirmation-demo")
            require(replay.body == booked.body, "Booking replay changed after recreation.")
            now += timedelta(seconds=120)
        worker = ConfirmationWorker(sessions, RejectingProvider(), "shop@example.test", lambda: now)
        require(worker.run_once(job.id), "Confirmation was not due.")
        path = f"/barbers/{probe.barbers[0]}/notification-failures"
        probe.check(path, account=0, status=403, code="forbidden")
        failure, = probe.check(path, account=2).body["failures"]
        require(failure["appointmentStatus"] == "confirmed" and failure["outcome"] == "failed"
                and failure["appointmentId"] == booked.body["id"], "Staff follow-up missing.")
        print("Verified booking correlation, controlled rejection, confirmed appointment and assigned staff follow-up.")


if __name__ == "__main__":
    main()
