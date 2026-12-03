"""Book through the local API and submit one selected confirmation to Resend."""

import argparse
from datetime import UTC, datetime, timedelta
import json
import os
from uuid import uuid4
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
import httpx
from sqlalchemy import select

from app.config import load_settings
from app.data.database import create_engine_from_settings, create_session_factory
from app.data.models import Appointment, Confirmation, User
from app.integrations.resend import Resend
from app.services.notifications import ConfirmationWorker
from app.services.provisioning import provision_demo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true", required=True, help="Authorize this actual provider submission.")
    parser.add_argument("--appointment", help="Reuse an existing demo appointment after an interrupted run.")
    args = parser.parse_args()
    config = {**dotenv_values(".env"), **os.environ}
    required = ("RESEND_API_KEY", "RESEND_FROM", "BESTAPP_DEMO_EMAIL", "BESTAPP_DEMO_PASSWORD")
    if any(not config.get(name) for name in required):
        raise RuntimeError("Set the Resend and demonstration settings in the private .env.")
    engine = create_engine_from_settings(load_settings())
    sessions = create_session_factory(engine)
    try:
        appointment_id = args.appointment
        if not appointment_id:
            provision_demo(sessions, config["BESTAPP_DEMO_PASSWORD"], email_customer=config["BESTAPP_DEMO_EMAIL"])
            with httpx.Client(base_url="http://127.0.0.1:8000", timeout=10) as client:
                reply = client.post("/auth/login", json={"email": config["BESTAPP_DEMO_EMAIL"],
                                                        "password": config["BESTAPP_DEMO_PASSWORD"]})
                if reply.status_code != 200:
                    raise RuntimeError("Demo login failed.")
                token = reply.json()["accessToken"]
                tomorrow = datetime.now(UTC).astimezone(ZoneInfo("America/Toronto")).date() + timedelta(days=1)
                reply = client.get("/availability", params={"barberId": "bar_demo_alex", "date": str(tomorrow),
                                                            "service": "haircut"})
                if reply.status_code != 200 or not reply.json()["slots"]:
                    raise RuntimeError("No demonstration appointment is available tomorrow.")
                slot_id = reply.json()["slots"][0]["slotId"]
                reply = client.post("/appointments", headers={"Authorization": "Bearer " + token,
                    "Idempotency-Key": str(uuid4())}, json={"slotId": slot_id, "service": "haircut"})
                if reply.status_code != 201:
                    raise RuntimeError("Demo booking failed.")
                appointment_id = reply.json()["id"]
        with sessions() as session:
            job = session.scalars(select(Confirmation).join(Appointment, Appointment.id == Confirmation.appointment_id)
                .join(User, User.id == Appointment.customer_id).where(Appointment.id == appointment_id,
                    User.email == config["BESTAPP_DEMO_EMAIL"], Confirmation.obsolete.is_(False), Confirmation.kind == "confirmation")).one()
            job_id = job.id
            print(json.dumps({"appointmentId": appointment_id, "jobId": job.id,
                              "correlationId": job.correlation_id}), flush=True)
        worker = ConfirmationWorker(sessions, Resend(config["RESEND_API_KEY"]), config["RESEND_FROM"])
        worker.run_once(job_id)
        with sessions() as session:
            job = session.get(Confirmation, job_id)
            print(json.dumps({"state": job.state, "attempts": job.attempts, "providerId": job.provider_id}), flush=True)
            if job.state != "accepted":
                raise RuntimeError("Provider acceptance is pending. Preserve this appointment and job for investigation.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Provider and database exceptions can contain private request values.
        print("Demonstration stopped (" + type(error).__name__ + "). Inspect the recorded job before retrying.")
        raise SystemExit(1) from None
