"""Verify durable reminders against the local API using a controlled clock and provider."""

import argparse
from datetime import timedelta

from sqlalchemy import select

from app.data.database import create_session_factory
from app.data.models import Confirmation
from app.integrations.resend import SendResult
from app.services.notifications import ConfirmationWorker
from scripts.verify_appointment_management import AppointmentManagementProbe, require
from scripts.verify_booking import compose
from scripts.verify_infrastructure import wait_ready


class ControlledProvider:
    def __init__(self):
        self.requests = []

    def send(self, key, payload):
        self.requests.append((key, payload))
        if len(self.requests) == 1:
            return SendResult("retry")
        return SendResult("failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart", action="store_true", help="Verify pending reminder retry state across retained-volume recreation.")
    args = parser.parse_args()
    with AppointmentManagementProbe() as probe:
        probe.check_publication()
        booked = probe.book(0, key="reminder-booking")
        sessions = create_session_factory(probe.engine)
        with sessions() as session:
            reminder = session.scalars(select(Confirmation).where(
                Confirmation.appointment_id == booked.body["id"], Confirmation.kind == "reminder")).one()
            require(reminder.due_at == probe.start - timedelta(hours=24), "Reminder has the wrong due time.")
        clock = [reminder.due_at - timedelta(microseconds=1)]
        provider = ControlledProvider()
        worker = ConfirmationWorker(sessions, provider, "shop@example.test", lambda: clock[0])
        require(not worker.run_once(reminder.id) and not provider.requests, "Reminder was dispatched early.")
        clock[0] = reminder.due_at
        require(worker.run_once(reminder.id), "Due reminder was lost.")
        with sessions() as session:
            retry = session.get(Confirmation, reminder.id)
            snapshot = retry.payload, retry.first_attempt, retry.due_at, retry.attempts
            require(retry.state == "queued" and retry.attempts == 1, "Retry was not durable.")
        if args.restart:
            probe.engine.dispose()
            compose("up", "-d", "--force-recreate", "db", "migrate", "api")
            wait_ready()
            with sessions() as session:
                saved = session.get(Confirmation, reminder.id)
                require(saved.state == "queued" and
                        (saved.payload, saved.first_attempt, saved.due_at, saved.attempts) == snapshot,
                        "Reminder retry state changed during recreation.")
        clock[0] = snapshot[2]
        restarted = ConfirmationWorker(sessions, provider, "changed@example.test", lambda: clock[0])
        require(restarted.run_once(reminder.id), "Reminder retry was lost.")
        require(provider.requests[0] == provider.requests[1], "Reminder retry changed its provider key or payload.")
        failures = probe.check(f"/barbers/{probe.barbers[0]}/notification-failures", account=2).body["failures"]
        require(any(row["appointmentId"] == booked.body["id"] and row["notificationType"] == "reminder"
                    and row["outcome"] == "failed" and row["appointmentStatus"] == "confirmed" for row in failures),
                "Staff cannot follow up the failed reminder.")
        short = probe.book(1000, key="short-notice")
        with sessions() as session:
            require(not session.scalar(select(Confirmation.id).where(
                Confirmation.appointment_id == short.body["id"], Confirmation.kind == "reminder")),
                "Short-notice booking created a reminder.")
        cancelled = probe.book(2, key="cancel-reminder")
        probe.check(f'/appointments/{cancelled.body["id"]}', method="delete", account=0, key="cancel",
                    headers=[("If-Match", '"1"')])
        moved = probe.book(4, key="move-reminder")
        probe.check(f'/appointments/{moved.body["id"]}', method="put", account=0, key="move",
                    headers=[("If-Match", '"1"')], body={"slotId": probe.slot(0, 5)})
        with sessions() as session:
            cancelled_job = session.scalars(select(Confirmation).where(
                Confirmation.appointment_id == cancelled.body["id"], Confirmation.kind == "reminder")).one()
            moved_jobs = list(session.scalars(select(Confirmation).where(
                Confirmation.appointment_id == moved.body["id"], Confirmation.kind == "reminder")
                .order_by(Confirmation.version)))
            require(cancelled_job.state == "suppressed", "Cancellation left a queued reminder.")
            require(len(moved_jobs) == 2 and moved_jobs[0].state == "suppressed" and
                    moved_jobs[1].state == "queued" and
                    moved_jobs[1].due_at == probe.start + timedelta(minutes=150) - timedelta(hours=24),
                    "Rescheduling did not replace the obsolete reminder.")
        print("PASS: due timing, durable retries, immutable provider requests and staff follow-up.")
        print("PASS: short-notice eligibility, cancellation and rescheduling through the running API.")
        if args.restart:
            print("PASS: pending reminder retry survives retained-volume container recreation.")


if __name__ == "__main__":
    main()
