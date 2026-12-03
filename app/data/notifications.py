"""Outbox writes share the booking service transaction."""

from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.data.models import Appointment, Barber, Confirmation, User
from app.domain.notifications import reminder_due_at
from app.logging import request_correlation


def enqueue(session, appointment: Appointment, decision_time):
    recipient = session.get(User, appointment.customer_id).email
    barber = session.get(Barber, appointment.barber_id).display_name
    local = appointment.starts_at.astimezone(ZoneInfo("America/Toronto"))
    correlation = request_correlation.get() or str(uuid4())
    events = [("confirmation", None)]
    reminder_at = reminder_due_at(appointment.starts_at, decision_time)
    if reminder_at is not None:
        events.append(("reminder", reminder_at))
    for kind, due_at in events:
        introduction = "Your" if kind == "confirmation" else "Reminder: your"
        job = Confirmation(
            id=str(uuid4()), appointment_id=appointment.id, version=appointment.version, kind=kind,
            starts_at=appointment.starts_at, recipient=recipient,
            correlation_id=correlation,
            message=f"{introduction} {appointment.service} appointment with {barber} is scheduled for "
                    f"{local:%Y-%m-%d %H:%M %Z}. Booking reference: {appointment.id}.",
        )
        if due_at is not None:
            job.due_at = due_at
        session.add(job)


def supersede(session, appointment_id):
    jobs = session.scalars(select(Confirmation).where(
        Confirmation.appointment_id == appointment_id, Confirmation.obsolete.is_(False)
    ).with_for_update())
    for job in jobs:
        job.obsolete = True
        if job.state == "queued":
            job.state = "uncertain" if job.ambiguous else "suppressed"
