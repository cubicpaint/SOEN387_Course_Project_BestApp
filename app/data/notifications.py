"""Outbox writes share the booking service transaction."""

from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.data.models import Appointment, Barber, Confirmation, User
from app.logging import request_correlation


def enqueue(session, appointment: Appointment):
    recipient = session.get(User, appointment.customer_id).email
    barber = session.get(Barber, appointment.barber_id).display_name
    local = appointment.starts_at.astimezone(ZoneInfo("America/Toronto"))
    session.add(Confirmation(
        id=str(uuid4()), appointment_id=appointment.id, version=appointment.version,
        starts_at=appointment.starts_at, recipient=recipient,
        correlation_id=request_correlation.get() or str(uuid4()),
        message=f"Your {appointment.service} appointment with {barber} is confirmed for "
                f"{local:%Y-%m-%d %H:%M %Z}. Booking reference: {appointment.id}.",
    ))


def supersede(session, appointment_id):
    jobs = session.scalars(select(Confirmation).where(
        Confirmation.appointment_id == appointment_id, Confirmation.obsolete.is_(False)
    ).with_for_update())
    for job in jobs:
        job.obsolete = True
        if job.state == "queued":
            job.state = "uncertain" if job.ambiguous else "suppressed"
