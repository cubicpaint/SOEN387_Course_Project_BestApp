# BestApp

**Company and product:** BestApp - barbershop appointment-booking service

**Founder:** Alain Yaacoub (solo project)

**Student ID:** 40260582

**Course:** SOEN 387 - Fall 2026

BestApp lets customers book appointments with a barber and lets assigned staff manage availability and follow up on notification failures. It includes a small browser interface and a published HTTP API.

Please refer to the **project report PDF submitted alongside this repository** for the architecture, data model, concurrency design, security review, failure handling, and AI collaboration examples. This README contains the setup and run instructions needed to use the repository on its own.

## Tech stack

| Area | Technology |
| --- | --- |
| API | Python 3.11, FastAPI, Pydantic, Uvicorn |
| Persistence | PostgreSQL 17, SQLAlchemy, psycopg, Alembic migrations |
| Authentication | Argon2 password hashing through pwdlib; signed JWTs through PyJWT |
| Frontend | Plain HTML, CSS, and JavaScript served by the API |
| Email | Resend adapter and a separate worker using a PostgreSQL transactional outbox |
| Runtime and verification | Docker Compose; pytest, HTTP/OpenAPI checks, and real PostgreSQL integration tests |

Direct dependency versions are pinned in [pyproject.toml](pyproject.toml) and [requirements-dev.txt](requirements-dev.txt). The Docker images use Python 3.11.18 and PostgreSQL 17.12; transitive Python dependencies are not fully locked.

## Features

- Customer/staff login with backend ownership and assigned-barber authorization.
- Availability browsing for haircut, beard (30 minutes each), or both (60 minutes).
- Booking with optional notes, own-appointment listing, time-only rescheduling, and cancellation.
- Atomic block allocation and customer-overlap protection, with durable idempotent mutation retries.
- Assigned-staff appointment views and dated availability editing; edits removing occupied blocks are rejected completely.
- Durable email confirmations and eligible 24-hour reminders, with bounded retries and failed/uncertain outcomes visible to assigned staff.
- Ordered database migrations, persistent storage, health endpoints, and correlated API/worker logs.

Booking requires at least two hours' notice. Cancellation/rescheduling require the existing appointment to be at least 24 hours away. Rescheduling preserves the original barber and service. The page warns about the online-change restriction before short-notice booking. Notes are limited to 500 characters and retained in storage through appointment changes.

## First-time setup

Run the commands below from `SOEN387_Course_Project_BestApp`, the directory containing `compose.yaml`. Examples use PowerShell.

### 1. Prepare Docker

Install and start Docker Desktop with Compose and Linux containers enabled. Ports **8000** and **5432** must be available. Docker supplies Python and PostgreSQL; host Python is only needed for the optional development/verification commands later in this README.

### 2. Create the private configuration

For a fresh setup:

```powershell
Copy-Item .env.example .env
```

Keep an existing configured `.env` rather than copying over it. Edit the new file:

| Setting | What to supply |
| --- | --- |
| `POSTGRES_PASSWORD` | A private random URL-safe database password using letters, digits, `_`, and `-`. |
| `DATABASE_URL` | Replace its password placeholder with the same password. This URL is for host commands; Compose constructs the container URL itself. |
| `JWT_SECRET` | A separate private signing secret generated from at least 32 random bytes. Keep it stable across restarts. |
| `BESTAPP_DEMO_PASSWORD` | Optional password of at least 12 characters for newly provisioned demo users; otherwise provisioning prompts privately. |

The other database/JWT defaults can remain as supplied. Resend fields may remain empty until email delivery is needed. Docker can generate a signing secret without a host Python installation:

```powershell
docker run --rm python:3.11.18-slim-bookworm python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste the generated value into your private `JWT_SECRET` setting. Do not commit `.env`, credentials, or tokens. Process environment values take precedence over `.env` values.

### 3. Build and start the API

```powershell
docker compose up -d --build api
docker compose ps -a
Invoke-RestMethod http://localhost:8000/health/ready
```

Compose starts PostgreSQL, waits for it to become healthy, applies migrations, and starts the API. The `migrate` container exiting successfully is expected. The API runs as a non-root user with debug/reload disabled. Readiness returns `{"status":"ready"}` when the required database/schema is available.

### 4. Provision accounts and booking availability

```powershell
docker compose run --rm provision
```

Enter a private password of at least 12 characters when prompted, unless `BESTAPP_DEMO_PASSWORD` is configured. This one-off command creates demo accounts, barbers Alex/Sam, and availability for the next seven dates. Starting the API alone does not create these records.

| Demo email | Role |
| --- | --- |
| `customer.one@example.com` | Customer |
| `customer.two@example.com` | Customer |
| `shop.staff@example.com` | Staff assigned to every current barber |
| `barber.staff@example.com` | Staff assigned to demo barber Alex |

Rerunning provisioning adds missing future availability while preserving existing passwords, bookings, and staff-edited schedules. It does not reset passwords.

### 5. Open the application

- Browser interface: **http://localhost:8000/**
- Interactive API documentation: **http://localhost:8000/docs**
- Machine-readable OpenAPI: **http://localhost:8000/openapi.json**

Log in with a demo email and the privately provisioned password. Customers can browse, book, and manage their own appointments. Staff can view assigned-barber appointments, edit availability, and choose **View notification failures**. No public registration or password-reset workflow is provided.

If a mutation reply is uncertain, use the page's retry button to preserve the original request and key. After reload, log back into the same account to recover tab-stored pending intent; tokens stay only in page memory.

## Stop, restart, and troubleshoot

```powershell
docker compose down
docker compose up -d api
```

The named database volume retains data across stops and container recreation. **Adding `-v` to `docker compose down` deletes that volume.** Editing `.env` does not change the password already stored in an initialized PostgreSQL database. Rebuild with `--build` after code changes; restart the optional email worker separately when needed.

```powershell
docker compose logs api migrate db
Invoke-RestMethod http://localhost:8000/health/live
Invoke-RestMethod http://localhost:8000/health/ready
```

Liveness checks the API process; readiness checks the database and required schema. A database outage can leave liveness at `200` while readiness returns `503`. Resend availability does not gate readiness. For a migration revision check, run `docker compose run --rm migrate python -m alembic current`.

Optional database wait settings are `DB_CONNECT_TIMEOUT`, `DB_QUERY_TIMEOUT_MS`, and `DB_POOL_TIMEOUT`; their defaults are in [.env.example](.env.example). Missing or invalid required configuration stops startup with a field-name diagnostic.

## Optional email delivery

Set these privately before enabling real delivery:

| Setting | Purpose |
| --- | --- |
| `RESEND_API_KEY` | Resend sending API key. |
| `RESEND_FROM` | Sender permitted by your Resend account/domain configuration. |
| `BESTAPP_DEMO_EMAIL` | Optional controlled recipient account created by rerunning provisioning. |

Sender/recipient permissions must allow delivery to the intended mailbox. Then start the worker:

```powershell
docker compose --profile email up -d worker
```

The worker processes **all due queued confirmations and reminders**. Without it, booking works and queued work remains stored. Stop it with `docker compose stop worker` before controlled-provider fixture checks. Staff can review failed/uncertain jobs without cancelling the appointment; check provider records before following up on uncertain acceptance.

For an intentional single-confirmation demonstration, after installing host development dependencies and configuring the four email/demo settings including `BESTAPP_DEMO_PASSWORD`:

```powershell
.\.venv\Scripts\python.exe -m scripts.demo_confirmation --send
```

This command **sends an actual email**, creates a demo booking, and retains its evidence. After interruption, use `--appointment APPOINTMENT_ID` to reuse the existing job rather than creating another booking. One real confirmation was previously accepted and its mailbox receipt confirmed; its provider reference is `01a23d13-fb68-729b-bcfd-6366bc00a5ce`. Controlled failure checks are separate evidence.

## Development and verification

Host development requires Python 3.11:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest tests/unit tests/contract -q
```

Optional JavaScript state checks require Node.js; those cases skip if it is unavailable. Offline checks do not establish real PostgreSQL behavior. To run integration tests, create a separate test database once:

```powershell
docker compose up -d --wait db
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" bestapp_test'
```

Set `TEST_DATABASE_URL` privately in the host process, using the same connection settings as `DATABASE_URL` but database name `bestapp_test`. Then run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
Remove-Item Env:TEST_DATABASE_URL
```

Integration tests require a database name ending in `_test`; each creates/migrates/removes its own schema. Without `TEST_DATABASE_URL`, integration cases skip. For local API development instead of the Compose API, stop the API container, keep `db` running, apply `.\.venv\Scripts\python.exe -m alembic upgrade head`, and run `.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log`.

### Live verification commands

Except for the isolated operations check, these need the running current API and matching host `.env` database/JWT settings. Run with `.\.venv\Scripts\python.exe -m scripts.MODULE`, using a module below. Keep the real email worker stopped for fixture checks; they use temporary records and controlled providers where relevant.

| Module | Purpose |
| --- | --- |
| `verify_authentication_and_browsing` | Login, public browsing and live response conformance. |
| `verify_booking` | Booking, ownership and durable replay. |
| `verify_appointment_management` | Rescheduling, cancellation, staff schedules and retries. |
| `verify_confirmations` | Controlled confirmation rejection and staff follow-up. |
| `verify_reminders` | Controlled reminder timing, retries and obsolete-job handling. |
| `verify_contract_evolution` | Preserved earlier client and optional-notes compatibility. |
| `demo_booking_concurrency` | Five simultaneous booking/retry scenarios. |
| `verify_operations` | Fresh tracked-HEAD setup in an isolated Compose project, correlation, persistence and outage recovery; needs free ports 18000/15432. |
| `verify_notification_ui` | Actual Edge staff-failure/privacy check; requires Windows PowerShell and installed Edge. |
| `verify_infrastructure` | Main-stack health, persistence and outage/recovery; builds/recreates containers. |

For example:

```powershell
.\.venv\Scripts\python.exe -m scripts.demo_booking_concurrency
```

The booking, management, confirmation, reminder, and contract-evolution modules accept `--restart` for retained-volume recreation checks. Run these and infrastructure/outage checks separately from tests or other demos because they interrupt database connections. Contract evolution's `--upgrade` mode specifically requires the earlier server image; use its default mode against the current server.

Recorded full regression evidence is **843 passing tests** (638 unit/contract and 205 PostgreSQL cases), followed by focused verification. The existing nonfailing Starlette TestClient/httpx warning and local browser-helper limitations are discussed in the project report. These are prior results, not a claim that a new checkout has been tested.

## Reference files

| File | Purpose |
| --- | --- |
| [api/openapi.yaml](api/openapi.yaml) | Published contract, version `0.2.0`. |
| [api/contract-behavior.md](api/contract-behavior.md) | Detailed API permissions, business boundaries, errors and retry rules. |
| [api/compatibility/README.md](api/compatibility/README.md) | Preserved `0.1.0` contract/client provenance and compatibility demonstration. |
| [compose.yaml](compose.yaml), [Dockerfile](Dockerfile), [.env.example](.env.example) | Runtime and configuration. |
| [migrations/](migrations/), [tests/](tests/), [scripts/](scripts/) | Schema history, automated coverage and runnable demonstrations. |
