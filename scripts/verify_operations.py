"""Verify an isolated clean Compose setup, durable data and API/worker logs."""

import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4
import zipfile

from dotenv import dotenv_values
import httpx


ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    identity = uuid4().hex[:10]
    project = "bestapp_audit_" + identity
    workspace = ROOT / "build" / project
    workspace.mkdir(parents=True)
    archive = subprocess.run(["git", "-c", "safe.directory=" + ROOT.as_posix(), "archive", "--format=zip", "HEAD"],
                             cwd=ROOT, capture_output=True, check=True).stdout
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        for name in bundle.namelist():
            require((workspace / name).resolve().is_relative_to(workspace.resolve()), "Archive path escaped the audit workspace.")
        bundle.extractall(workspace)
    config = dict(dotenv_values(workspace / ".env.example"))
    password = secrets.token_urlsafe(24)
    config.update(POSTGRES_PASSWORD=password, DATABASE_URL=f"postgresql+psycopg://bestapp:{password}@localhost:15432/bestapp",
                  JWT_SECRET=secrets.token_urlsafe(32), BESTAPP_DEMO_PASSWORD=secrets.token_urlsafe(24))
    (workspace / ".env").write_text("\n".join(f"{key}={value or ''}" for key, value in config.items()) + "\n", encoding="utf-8")
    compose = workspace / "compose.yaml"
    compose.write_text(compose.read_text(encoding="utf-8").replace("bestapp:local", "bestapp:audit_" + identity)
                       .replace("127.0.0.1:8000:8000", "127.0.0.1:18000:8000")
                       .replace("127.0.0.1:5432:5432", "127.0.0.1:15432:5432"), encoding="utf-8")
    env = {**os.environ, **{key: value or "" for key, value in config.items()}}

    def run(*arguments):
        result = subprocess.run(["docker", "compose", "-p", project, *arguments], cwd=workspace,
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        require(result.returncode == 0, "Isolated Compose command failed: " + " ".join(arguments[:3]))
        return result

    try:
        run("up", "-d", "--build", "--wait", "api")
        run("run", "--rm", "provision")
        with httpx.Client(base_url="http://127.0.0.1:18000", timeout=10) as http:
            require(http.get("/health/ready").status_code == 200, "Fresh database is not ready.")
            runtime = run("exec", "-T", "api", "python", "-c",
                          "import os,json; from app.main import create_app; print(json.dumps({'debug':create_app().debug,'uid':os.getuid()}))")
            settings = json.loads(runtime.stdout)
            require(not settings["debug"] and settings["uid"] != 0, "Production debug/user settings are unsafe.")
            require('id="booking-notes"' in http.get("/").text and http.get("/static/app.js").status_code == 200,
                    "Packaged UI is incomplete.")

            def login(email):
                response = http.post("/auth/login", json={"email": email, "password": config["BESTAPP_DEMO_PASSWORD"]})
                require(response.status_code == 200, "Clean provisioning/login failed.")
                return {"Authorization": "Bearer " + response.json()["accessToken"]}

            customer = login("customer.one@example.com")
            day = (datetime.now(ZoneInfo("America/Toronto")).date() + timedelta(days=1)).isoformat()
            slots = http.get("/availability", params={"barberId": "bar_demo_alex", "date": day, "service": "haircut"}).json()["slots"]
            require(bool(slots), "Clean availability browsing failed.")
            canary = "audit-note-" + identity
            body = {"slotId": slots[0]["slotId"], "service": "haircut", "notes": canary}
            headers = {**customer, "Idempotency-Key": "audit-booking"}
            booked = http.post("/appointments", json=body, headers=headers)
            require(booked.status_code == 201, "Clean booking failed.")
            apt = booked.json()["id"]
            correlation = booked.headers["X-Correlation-ID"]
            worker_code = """import sys,json
from sqlalchemy import select
from app.config import load_settings
from app.data.database import create_engine_from_settings,create_session_factory
from app.data.models import Appointment,Confirmation
from app.services.notifications import ConfirmationWorker
from app.integrations.resend import SendResult
from app.logging import configure_logging
configure_logging()
engine=create_engine_from_settings(load_settings()); sessions=create_session_factory(engine)
with sessions() as s:
 job=s.scalars(select(Confirmation).where(Confirmation.appointment_id==sys.argv[1],Confirmation.kind=='confirmation')).one()
class Provider:
 def send(self,key,payload): return SendResult('failed')
assert ConfirmationWorker(sessions,Provider(),'audit@example.test').run_once(job.id)
print(json.dumps({'jobId':job.id,'correlation':job.correlation_id}))
engine.dispose()
"""
            worker = run("run", "--rm", "--no-deps", "worker", "python", "-c", worker_code, apt)
            result = json.loads(worker.stdout.strip().splitlines()[-1])
            require(result["correlation"] == correlation, "Booking/outbox correlation was lost.")
            records = [json.loads(line) for line in worker.stderr.splitlines() if line.startswith("{")]
            require(any(row.get("event") == "notification" and row.get("correlation_id") == correlation for row in records),
                    "Worker correlation log is missing.")
            logs = run("logs", "--no-color", "api").stdout
            require(correlation in logs and '"event": "http_request"' in logs, "API correlation log is missing.")
            for private in (password, config["JWT_SECRET"], config["BESTAPP_DEMO_PASSWORD"], canary):
                require(private not in logs + worker.stdout + worker.stderr, "Private data appeared in logs.")
            staff = login("shop.staff@example.com")
            failures = http.get("/barbers/bar_demo_alex/notification-failures", headers=staff).json()["failures"]
            require(any(row["appointmentId"] == apt and row["outcome"] == "failed" for row in failures), "Staff follow-up failed.")
            require(http.get("/health/ready").status_code == 200, "Provider rejection made the API unready.")
            require(http.get("/appointments/" + apt, headers=login("customer.two@example.com")).status_code == 403,
                    "Cross-customer access was permitted.")
            run("up", "-d", "--force-recreate", "--wait", "db", "migrate", "api")
            require(http.post("/appointments", json=body, headers=headers).content == booked.content, "Durable response replay changed.")
            run("exec", "-T", "api", "python", "-c",
                         "import sys; from app.config import load_settings; from app.data.database import create_engine_from_settings,create_session_factory; from app.data.models import Appointment,Confirmation; e=create_engine_from_settings(load_settings()); s=create_session_factory(e)(); assert s.get(Appointment,sys.argv[1]).notes==sys.argv[2]; assert s.get(Confirmation,sys.argv[3]).state=='failed'; s.close(); e.dispose()", apt, canary, result["jobId"])
            run("stop", "db")
            try:
                require(http.get("/health/live").status_code == 200, "Database outage broke liveness.")
                require(http.get("/health/ready").status_code == 503, "Database outage was not reflected in readiness.")
            finally:
                run("start", "db")
            deadline = time.monotonic() + 90
            while http.get("/health/ready").status_code != 200:
                require(time.monotonic() < deadline, "Readiness did not recover.")
                time.sleep(1)
        print("PASS: clean tracked-source setup, provisioning, UI assets and production settings.")
        print("PASS: API/outbox/worker correlation and private-data exclusion from logs.")
        print("PASS: durable notes, outcomes and failures through recreation; database outage/recovery.")
    finally:
        require(project.startswith("bestapp_audit_"), "Unexpected cleanup project.")
        run("down", "-v", "--remove-orphans")


if __name__ == "__main__":
    main()
