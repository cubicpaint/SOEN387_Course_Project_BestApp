"""Verify staff notification follow-up in local Edge, without sending email."""

import json
from pathlib import Path
import subprocess
import sys

from sqlalchemy import select

from app.data.database import create_session_factory
from app.data.models import Confirmation
from app.integrations.resend import SendResult
from app.services.notifications import ConfirmationWorker
from scripts.verify_appointment_management import AppointmentManagementProbe, require


class RejectingProvider:
    def send(self, key, payload):
        return SendResult("failed")


def main():
    with AppointmentManagementProbe() as probe:
        booked = probe.book(0, key="ui-failures")
        sessions = create_session_factory(probe.engine)
        with sessions() as session:
            jobs = list(session.scalars(select(Confirmation).where(
                Confirmation.appointment_id == booked.body["id"])))
        require({job.kind for job in jobs} == {"confirmation", "reminder"}, "Notification jobs missing.")
        for job in jobs:
            worker = ConfirmationWorker(sessions, RejectingProvider(), "audit@example.test", lambda: job.due_at)
            require(worker.run_once(job.id), "Controlled rejection was not recorded.")
        fixture = {
            "url": "http://127.0.0.1:8000/", "password": probe.password,
            "email": probe.emails[0], "customerTwoEmail": probe.emails[1],
            "staffEmail": probe.emails[2], "barberId": probe.barbers[0],
            "appointmentId": booked.body["id"],
        }
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(Path(__file__).with_suffix(".ps1"))],
            input=json.dumps(fixture), capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            # The helper reports fixed stage labels only, never fixture values.
            print(result.stdout.strip(), file=sys.stderr)
        require(result.returncode == 0, "Real-browser failure visibility/privacy check failed.")
        print("PASS: real Edge confirmation/reminder failures, staff contacts and logout/customer privacy.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("FAIL: notification UI verification failed; private fixture values were not printed.", file=sys.stderr)
        raise SystemExit(1) from None
