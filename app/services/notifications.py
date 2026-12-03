"""Claim, dispatch and record in separate units of work."""

import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.data.models import Appointment, Confirmation

logger = logging.getLogger("bestapp.worker")
DELAYS = (30, 120, 600, 3600)
WINDOW = timedelta(hours=23)
LEASE = timedelta(seconds=60)


class ConfirmationWorker:
    def __init__(self, sessions, provider, sender, clock=lambda: datetime.now(UTC)):
        self.sessions = sessions
        self.provider = provider
        self.sender = sender
        self.clock = clock

    def _claim(self, job_id):
        with self.sessions.begin() as session:
            due = select(Confirmation).where(
                Confirmation.state.in_(("queued", "sending")), Confirmation.due_at <= self.clock()
            )
            if job_id is not None:
                due = due.where(Confirmation.id == job_id)
            job = session.scalar(due.order_by(Confirmation.due_at, Confirmation.id).limit(1).with_for_update(skip_locked=True))
            if job is None:
                return None
            now = self.clock()
            if job.state == "sending":
                job.ambiguous = True
            appointment = session.get(Appointment, job.appointment_id)
            obsolete = job.obsolete or appointment.status != "confirmed" or appointment.starts_at != job.starts_at
            if job.kind == "reminder" and now >= job.starts_at:
                obsolete = True
            if obsolete:
                job.state = "uncertain" if job.ambiguous else "suppressed"
            elif job.attempts > len(DELAYS) or (job.first_attempt and now + LEASE >= job.first_attempt + WINDOW):
                job.state = "uncertain" if job.ambiguous else "failed"
            else:
                if job.first_attempt is None:
                    job.first_attempt = now
                    job.sender = self.sender
                    job.payload = json.dumps({"from": self.sender, "to": [job.recipient],
                                              "subject": "BestApp appointment " + job.kind, "text": job.message})
                job.state = "sending"
                job.attempts += 1
                job.claim = str(uuid4())
                job.due_at = now + LEASE
                return job.id, job.claim, job.payload
            self._log(job)
            return ()

    @staticmethod
    def _log(job):
        logger.info("notification", extra={"notification_type": job.kind,"job_id": job.id, "correlation_id": job.correlation_id,
                                          "attempt": job.attempts, "outcome": job.state})

    def run_once(self, job_id=None):
        claim = self._claim(job_id)
        if not claim:
            return claim is not None
        key, token, payload = claim
        # A change can commit between claiming and dispatch. Recheck the lease
        # and invalidation flag in a fresh snapshot, then release the connection.
        with self.sessions.begin() as session:
            job = session.get(Confirmation, key, with_for_update=True)
            if not job or job.claim != token or job.due_at <= self.clock():
                return True
            if job.obsolete or (job.kind == "reminder" and self.clock() >= job.starts_at):
                job.state = "uncertain" if job.ambiguous else "suppressed"
                self._log(job)
                return True
        result = self.provider.send(key, payload)
        with self.sessions.begin() as session:
            job = session.get(Confirmation, key, with_for_update=True)
            if not job or job.claim != token or job.state != "sending":
                return True
            job.ambiguous |= result.outcome == "ambiguous"
            if result.outcome == "accepted":
                job.state = "accepted"
                job.provider_id = result.provider_id
            elif result.outcome == "uncertain":
                job.state = "uncertain"
            elif job.obsolete:
                job.state = "uncertain" if job.ambiguous else "suppressed"
            elif result.outcome == "failed" or job.attempts > len(DELAYS):
                job.state = "uncertain" if job.ambiguous else "failed"
            else:
                delay = max(result.retry_after, DELAYS[job.attempts - 1])
                job.due_at = self.clock() + timedelta(seconds=delay)
                outside_window = job.due_at + LEASE >= job.first_attempt + WINDOW
                after_start = job.kind == "reminder" and job.due_at >= job.starts_at
                if outside_window or after_start:
                    job.state = "uncertain" if job.ambiguous else "failed"
                else:
                    job.state = "queued"
            self._log(job)
        return True
