# BestApp

**Student Name:** Alain Yaacoub  
**Student ID:** 40260582  
**Course:** SOEN387  
**Semester:** Fall 2026

BestApp is a barbershop appointment-booking project. Customers can log in, browse service-aware availability, book a haircut, beard service, or both, view their own upcoming appointments, change appointment times, and cancel. Assigned staff can view upcoming appointments and manage dated barber availability through the same small browser interface or the API.

The runtime includes PostgreSQL, migrations, health checks, structured logs, demo provisioning, authenticated booking and management, atomic block allocation, and durable mutation retries. Booking confirmations and eligible appointment reminders use a PostgreSQL outbox and a separate Resend worker. Customers can include optional plain-text notes when booking.

Rescheduling changes time only: the original barber and service remain fixed. Staff availability edits reject the entire change if it would remove an occupied block. The verification record below describes the completed checks.

## Repository contents

| File | Purpose |
| --- | --- |
| [api/openapi.yaml](api/openapi.yaml) | OpenAPI 3.1 specification, version `0.2.0`, with request/response schemas and examples |
| [api/contract-behavior.md](api/contract-behavior.md) | Design reference for caller permissions, booking boundaries, errors, retry decisions, and required runtime checks |
| [tests/contract/test_openapi.py](tests/contract/test_openapi.py) | Tests for the specification, examples, and schema constraints |
| [requirements-dev.txt](requirements-dev.txt) | Development installation and pinned contract/HTTP test tools |
| [pyproject.toml](pyproject.toml) | Application metadata and pinned direct runtime dependencies |
| [app/](app/) | HTTP interface, services, domain types, and SQLAlchemy data access |
| [migrations/](migrations/) | Explicit Alembic migration history; initial revision `0001_core` |
| [compose.yaml](compose.yaml) | PostgreSQL, a one-off migration job, API, opt-in email worker, and provisioning command |
| [scripts/provision_demo.py](scripts/provision_demo.py) | Add demo users, barbers, staff assignments, and future availability |
| [Runtime foundation verification](scripts/verify_infrastructure.py) | Verify live health behavior, restart persistence, and database-outage recovery |
| [Authentication and browsing verification](scripts/verify_authentication_and_browsing.py) | Verify live login, public browsing, occupied intervals, and contracted errors using temporary fixtures |
| [Shared verification fixtures](scripts/booking_probe.py) | Shared temporary fixtures, authenticated HTTP requests, and response-contract checks for acceptance scripts |
| [Booking verification](scripts/verify_booking.py) | Verify booking, durable outcomes, ownership, and live conformance; optional restart/recreation checks |
| [Appointment and staff verification](scripts/verify_appointment_management.py) | Verify time changes, cancellation, staff schedules, original outcome replay, and live conformance |
| [Contract evolution verification](scripts/verify_contract_evolution.py) | Exercise the preserved 0.1.0 client, optional notes, migration and exact replay; optional upgrade/recreation checks |
| [Reminder verification](scripts/verify_reminders.py) | Verify controlled-clock reminder timing, retries, change suppression and staff follow-up; optional recreation check |
| [Operational verification](scripts/verify_operations.py) | Verify fresh tracked-source setup, correlated API/worker logs, durable data and database outage/recovery in an isolated Compose project |
| [Notification UI verification](scripts/verify_notification_ui.py) | Verify actual Edge staff follow-up and account privacy using controlled failures, without email |
| [Requirement audit](VERIFICATION.md) | Assignment-to-evidence review and reproducible verification checks |
| [scripts/demo_booking_concurrency.py](scripts/demo_booking_concurrency.py) | Demonstrate authenticated contention and simultaneous retries against the running API |
| [app/static/](app/static/) | Packaged HTML, JavaScript, and CSS for the browser workflow |

The authored specification and running service publish 15 operations across eleven API paths at `/openapi.json` and `/docs`, covering login, public browsing, booking, customer appointment management, assigned-barber staff management, and health checks. The browser page at `/` and its fixed static assets are outside the OpenAPI operation list. Native FastAPI request/response models, bearer-security declarations, and HTTP responses are checked against the authored contract; publication alone does not prove runtime behavior.

## Start with Docker Compose

Install Docker with Compose and use Linux containers. Run commands from this repository root; no files from a parent workspace are required.

Copy the placeholder configuration:

```powershell
Copy-Item .env.example .env
```

Edit `.env`: replace both database occurrences of `replace_me` with the same randomly generated URL-safe database password. Use letters, digits, `_`, and `-` so the password is safe inside the connection URL. Set `JWT_SECRET` to a separate private secret generated from at least 32 random bytes, for example with Python's `secrets.token_urlsafe(32)`. Keep `.env` private and uncommitted. There are no working credentials in `.env.example`.

```powershell
docker compose up -d --build api
docker compose ps -a
Invoke-RestMethod http://localhost:8000/health/live
Invoke-RestMethod http://localhost:8000/health/ready
```

Startup waits for healthy PostgreSQL, runs `alembic upgrade head` in a one-off migration container, then starts the API. A failed migration prevents API startup. The API itself neither creates tables nor provisions data. The container runs as a non-root user with FastAPI debug disabled and without Uvicorn reload mode.

The images use Python 3.11.18 and PostgreSQL 17.12. Host ports 8000 and 5432 bind to localhost. If either is already occupied, stop the conflicting local service before starting this stack. If Docker is not found in an older terminal, reopen the terminal after installation.

```powershell
docker compose logs api migrate
docker compose down
docker compose up -d api
```

The `postgres_data` named volume retains data when containers stop or are recreated. **`docker compose down -v` deletes that database volume.** Changing `POSTGRES_PASSWORD` in `.env` does not change a password already stored in an initialized PostgreSQL volume.

For a manual migration or revision check:

```powershell
docker compose run --rm migrate
docker compose run --rm migrate python -m alembic current
```

## Configuration

| Setting | Purpose |
| --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Compose database initialization and the container connection URL |
| `DATABASE_URL` | Required by host Python commands; `postgresql+psycopg://user:password@localhost:5432/database` |
| `DB_CONNECT_TIMEOUT` | Connection timeout in seconds; default 3, range 1–30 |
| `DB_QUERY_TIMEOUT_MS` | Database statement timeout in milliseconds; default 2000, range 1–30000 |
| `DB_POOL_TIMEOUT` | Connection-pool wait in seconds; default 3, range 1–30 |
| `JWT_SECRET` | Required at API startup; separate private random signing secret of at least 32 bytes; placeholders are rejected |
| `JWT_ISSUER` | Expected token issuer; default `bestapp` |
| `JWT_AUDIENCE` | Expected token audience; default `bestapp-api` |
| `JWT_TTL_SECONDS` | Token lifetime in seconds; default 1800, range 1–3600 |
| `BESTAPP_DEMO_PASSWORD` | Optional password for new demo users; Compose reads it from `.env` or the process environment, local provisioning reads the process environment; otherwise prompted privately |

Host Python settings read `.env`; process environment values take precedence. Compose constructs its own `DATABASE_URL` using the `db` hostname. Use matching credentials in both places. Missing/invalid required application configuration stops startup with a field-name diagnostic, without printing its value. JWT settings are validated only when the API is constructed; database migrations and demo provisioning do not require a signing secret. The email worker alone reads the Resend credentials.

Tokens use HS256 with an explicitly allowed algorithm and required signature, issuer, audience, subject, issued-at time, and expiration checks. The signing secret is never generated again at API startup: retain the same private configuration across restarts. Changing it invalidates existing tokens.

## Provision demonstration data

After startup, run the explicit command and enter a private password of at least 12 characters:

```powershell
docker compose run --rm provision
```

For noninteractive provisioning, supply `BESTAPP_DEMO_PASSWORD` through the process environment or the ignored `.env` file. Do not pass passwords as command-line arguments. The command prints public account identifiers and counts, never passwords or hashes.

| Demo email | Role and assignment |
| --- | --- |
| `customer.one@example.com` | Customer |
| `customer.two@example.com` | Customer |
| `shop.staff@example.com` | Staff assigned to every current barber |
| `barber.staff@example.com` | Staff assigned to demo barber Alex |

The command creates demo barbers Alex and Sam, plus 30-minute blocks from 09:00 to 17:00 on the next seven Toronto dates (224 blocks for two barbers). It converts those local intervals to UTC instants.

Provisioning runs in one transaction. Rerunning it reuses existing users and slots, preserves password hashes, disabled blocks, versions, and bookings, and adds missing future blocks. A staff-edited date contains explicit enabled/disabled blocks for its complete Toronto day, so provisioning cannot reopen deliberately closed gaps. Provisioning and staff editors coordinate using barber locks. It does not reset passwords or move existing slot identities. If an existing demo identity conflicts with the required setup, it reports a controlled failure and rolls back.

## Log in

Send `POST /auth/login` with `Content-Type: application/json` and an object containing `email` and `password`. Use a provisioned account and its privately supplied demo password. Email matching is exact and case-sensitive; input is neither trimmed nor normalized. The interactive `/docs` request form can send the JSON body.

A successful response contains `accessToken`, `tokenType: "Bearer"`, `expiresIn`, and `user` (ID, role, and managed barber IDs). Unknown email and incorrect password both return `401 invalid_credentials` with the same message. Staff can log in. Public operations ignore authorization headers. No refresh-token or registration operation is provided.

The reusable bearer dependency verifies the token and reloads current database identity and staff assignments. Service-level guards enforce customer role, ownership, and staff/barber permissions independently of HTTP. Booking and own-appointment listing require a verified customer: missing, invalid, or repeated authorization returns `401`, and a valid staff caller receives `403` before any booking outcome or appointment list is disclosed.

Malformed or duplicate JSON members return `400`; unsupported media returns `415`; invalid fields or query parameters return `422`. Passwords, hashes, and tokens are excluded from application logs. The browser keeps its bearer token only in memory and clears the password field after submitting login.

## Browse barbers and availability

`GET /barbers` returns public `id` and `displayName` values, ordered by display name and then ID. An empty shop returns `{"barbers": []}`.

`GET /availability?barberId=bar_demo_alex&date=2026-11-17&service=both` illustrates the query shape; replace the date with one of the future Toronto dates provisioned on your run. Required service choices are `haircut`, `beard` (30 minutes each), or `both` (60 minutes).

The response includes `barberId`, `date`, `timeZone`, `service`, `durationMinutes`, and `slots`. Each slot has the first block's stable `slotId`, UTC `startTime`, and the entire service's UTC `endTime`, ending in `Z`. A combined service needs two consecutive enabled, unallocated blocks for the same barber. Occupied, disabled, past, too-soon, incomplete, and off-grid starts are excluded. Exactly two elapsed hours of notice is eligible.

Dates mean `America/Toronto`, from one local midnight to the next. Daylight-saving dates may contain 23 or 25 hours; repeated local times remain distinct UTC instants and slot IDs. A start near midnight may use a continuation block on the next local date. Results are sorted by UTC start time. A known barber without eligible starts returns `200` with `slots: []`; an unknown barber returns `404 barber_not_found`. There is no additional booking horizon.

Both operations are public and ignore authorization headers. Browsing does not reserve blocks or filter a particular customer's existing appointments. Unknown/repeated query parameters and invalid values return `422 validation_error`; database outages return controlled `503` errors. Booking independently rechecks the complete interval and the authenticated customer's existing appointments inside its transaction.

## Book and view appointments

Send `POST /appointments` with exactly one `Authorization: Bearer <token>` header, exactly one `Idempotency-Key` header, and `Content-Type: application/json`. Its body contains `slotId` and `service`, with optional `notes`, for example `{"slotId":"slot_example","service":"both"}` using a currently browsable slot. The key is case-sensitive, 1-128 characters, and matches `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`; generate a new unpredictable key for each new booking intent. The server derives the customer, barber, start, and duration. Extra customer, role, barber, and duration fields are rejected.

A successful request returns `201` with the appointment and its full 30- or 60-minute interval. A combined service allocates two consecutive blocks together. Competing barber allocations return `409 slot_unavailable`; overlapping appointments for the same customer, including different barbers, return `409 customer_overlap`. Intervals include their start and exclude their end, so back-to-back appointments are allowed. A start inside the two-hour notice boundary returns `422 booking_notice_violation`; a missing starting slot returns `404 slot_not_found`.

Retry an uncertain booking with the **same key and unchanged body**. Matching sequential and simultaneous retries return the original HTTP status and JSON result, including after the original notice boundary passes. Booking responses serialize JSON keys deterministically so the first response and its stored replay also have identical raw body bytes; each HTTP request still receives a fresh correlation header. Changed validated content under an already bound key returns `409 idempotency_key_conflict`. Each caller has an independent key scope. Successful creations and the listed booking business rejections are retained for the database's lifetime; input and authorization failures do not consume an unbound key. A new intent after a recorded rejection requires a new key. Dependency failures return retryable `503` with `Retry-After`; unexpected failures return safe retryable `500`. An uncertain response can follow a committed transaction, so neither error justifies switching keys.

`GET /appointments` requires the same customer authorization and accepts no filters. It returns only that customer's confirmed appointments whose start is greater than or equal to the trusted server time, ordered by start and ID. An empty list is valid. Responses contain the full service interval and first block's `slotId`. Confirmation records a persisted appointment; it does not indicate that an email was sent.

## Change or cancel an appointment

`GET /appointments/{appointmentId}` returns an owner's current appointment, including cancelled history, with a `version` and matching quoted numeric `ETag`, such as `"1"`. The original booking and upcoming-list response shapes remain unchanged.

To reschedule, send `PUT /appointments/{appointmentId}` with JSON containing only `slotId`. Obtain replacement choices from `GET /appointments/{appointmentId}/availability?date=YYYY-MM-DD`; this owner-only view keeps the original barber/service and allows blocks already allocated to this appointment. A 60-minute appointment can therefore move forward by 30 minutes without losing its shared block. A destination belonging to another barber returns `409 barber_change_forbidden`; injected service/barber/customer fields are rejected.

To cancel, send `DELETE /appointments/{appointmentId}` without a request body. Both writes require valid customer authorization, one `Idempotency-Key`, and one `If-Match` containing the exact ETag from the management read. Both return `200` with their recorded management snapshot and its ETag. A stale version returns `412 stale_version`; an already cancelled record cannot be changed by a new request.

The existing appointment must start at least 24 elapsed hours after the trusted server decision time. Exactly 24 hours is eligible. A replacement must satisfy the two-hour minimum notice and the full duration/customer-conflict rules. The clock is sampled once after customer, appointment, and block protection. Browser time never authorizes a change. A failed reschedule preserves the original appointment, allocations, and block versions.

Retries preserve the method, target, body, key, and precondition. A matching completed request returns its immutable original response before checking current version, state, or cutoff. Old booking/reschedule replies may describe an earlier state after a later cancellation; read the management resource or refresh upcoming appointments for current state. Cancellation retains the appointment history and releases all active blocks once.

## Staff appointments and availability

Staff may use only their assigned barbers; the shop staff account uses the same role with assignments to all barbers. `GET /barbers/{barberId}/appointments` returns upcoming confirmed appointments in start/ID order, including customer email for that barber. Staff cannot use customer-only appointment mutation routes.

`GET /barbers/{barberId}/availability?date=YYYY-MM-DD` returns that Toronto date's configured ranges, enabled/occupied blocks, revision, and quoted revision ETag. It includes occupied and disabled blocks, without applying the customer booking-notice filter. `PUT` to the same path/query replaces the complete date using `{"ranges":[{"startTime":"2030-01-15T09:00:00-05:00","endTime":"2030-01-15T12:00:00-05:00"}]}`. An empty range list closes the date. Supply one idempotency key and the ETag in `If-Match`.

Ranges require real Toronto offsets (`-05:00` or `-04:00` for current winter/summer dates), positive intervals, half-hour boundaries, and no overlap. End midnight may belong to the following date. Nonexistent spring times and incorrect offsets are rejected; explicit offsets distinguish repeated autumn times. Adjacent ranges are normalized together. Date edits materialize 46, 48, or 50 half-hour blocks across daylight-saving changes, keeping existing slot identities. Removing any occupied block rejects the whole request with `409 availability_occupied`. Stale forms return `412 stale_version`; concurrent block changes can return `409 availability_conflict`. These business outcomes replay durably; current staff authorization is required even for replay.

## Browser interface

Open `http://localhost:8000/` after starting the API and provisioning demo accounts. Customers can browse/book, refresh their appointments, select **Reschedule or cancel**, find replacement times, and review the cutoff before confirming. The appointment's barber and service stay fixed. Staff see an assigned-barber selector, upcoming appointments, and a simple dated range editor. Saving replaces the selected date; closing an occupied date is rejected.

Times display in the shop's local time (`America/Toronto`) without a timezone name or GMT offset. Appointment and staff schedule ranges show the date once, for example `Nov 18, 2026, 09:00 to 09:30`; ranges crossing midnight also show the end date. Staff range fields use local `YYYY-MM-DD HH:mm` values; the browser adds the correct offset when saving. Unchanged existing times retain their original instant, including repeated autumn times; newly entered repeated times use the first occurrence. Invalid calendar dates and nonexistent spring times are rejected before saving. The warning before booking or rescheduling explains that a replacement less than 24 hours ahead cannot later be changed online. Uncertain booking and management replies retain their original requests and keys in tab-scoped storage; tokens remain only in memory. Log back into the same account and use the corresponding retry button. Historical replies trigger fresh reads instead of overwriting current appointment state.

Tokens stay in page memory and are cleared on logout or reload. Only pending-booking metadata (customer ID, original body, retry key, and display summary) is kept in tab-scoped `sessionStorage`; passwords and tokens are not stored there. After reload or token expiry, log in as the same customer to recover a pending result. Other customers do not see that pending selection. While a result is uncertain, the page preserves the original selection/key and offers **Retry the same booking** instead of creating another intent. Keep the tab open until the result is resolved; if storage is unavailable, a reload cannot preserve its pending state.

The page uses plain HTML, CSS, and JavaScript served by FastAPI. Its assets are included in the installed Python package and Docker image. Running the interface requires no frontend build or Node runtime.

## Local Python development

Use Python 3.11. Run these commands from the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
```

Calling the virtual environment's Python directly avoids requiring shell activation or a PowerShell execution-policy change. The `.venv` directory is ignored by Git.

Direct dependencies are pinned in `pyproject.toml` and `requirements-dev.txt`; transitive dependencies are not fully locked. The `tzdata` package supplies `America/Toronto` timezone data, including on Windows.

To use PostgreSQL in Docker while running the API locally:

```powershell
docker compose up -d --wait db
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Stop the Compose API first if it already occupies port 8000. For local provisioning, run `.\.venv\Scripts\python.exe -m scripts.provision_demo`; its optional password environment variable comes from the process environment, otherwise it prompts privately.

## Layers and durable data

`app/interface` validates HTTP shapes/media/headers, serves the minimal page, and translates service results. `app/services` coordinates authentication, authorization, browsing, booking, own appointments, readiness, and provisioning. `app/domain` contains trusted caller/value types and pure duration, interval, notice, and timezone rules. `app/data` contains SQLAlchemy mappings, sessions, database probes, and focused repositories, including appointments and idempotency. `app/main.py` connects them. SQL and scheduling rules remain outside handlers; services own transactions.

The first migration creates `users`, `barbers`, `staff_barbers`, `availability_blocks`, `appointments`, `slot_allocations`, and `idempotency_records`. Foreign keys, service/duration checks, unique barber/start intervals, unique active block allocations, and caller-scoped key uniqueness provide foundational integrity. Timestamps are timezone-aware PostgreSQL values; slot IDs remain attached to their original barber/interval.

Booking uses the existing schema in one explicitly `READ COMMITTED` transaction. It first locks the customer's user row, serializing that customer's booking attempts across all barbers and keys. A fresh statement after acquiring that lock sees the preceding transaction's completed outcome and appointments. Each required block is claimed with a conditional update that checks its version, enabled state, and lack of allocation, then increments its version. Blocks are claimed in time order; another customer's stale claim fails instead of overwriting a winner. The unique allocation primary key remains a final database guard.

The booking decision runs inside a savepoint. If either block claim, notice, or customer-overlap check fails, that savepoint rolls back every claim and version change before the outer transaction stores the business rejection. For success, the appointment, all allocations, and the completed idempotency response commit together. A transient or unexpected failure rolls back the unfinished transaction rather than recording a transient outcome; retrying the original key discovers any outcome that committed before its reply was lost. The trusted decision clock is sampled once after customer and block waits. The confirmation intent commits in this same transaction. Migration `0002_confirmations` adds its outbox. Migration `0003_notification_kinds` allows a confirmation and reminder per appointment version while preserving earlier provider payloads and keys. Existing bookings receive no automatic reminder backfill. Migration `0004_booking_notes` adds optional booking notes with an empty value for earlier appointments.

Appointment changes take the same customer lock, protect the owned appointment/version, and update the union of source/destination blocks in barber/start/ID order. Shared allocations stay attached to the appointment; only new/obsolete allocations are added/released. Cancellation uses the same protection and retains the cancelled row. Staff writes lock their caller and barber before editing blocks; the barber's `FOR NO KEY UPDATE` lock serializes schedule writers while allowing booking's foreign-key checks to proceed. Block version checks prevent an edit from disabling a concurrent booking. No network calls occur inside these transactions.

## Health, errors, and logs

| Operation | Behavior |
| --- | --- |
| `GET /health/live` | `200 {"status":"alive"}`; no database or provider call |
| `GET /health/ready` | `200 {"status":"ready"}` when PostgreSQL, revision `0004_booking_notes`, and required tables/columns are present; otherwise controlled `503` |

Both operations are public and ignore authorization headers. Query parameters are rejected with `422 validation_error`. Responses carry a fresh UUID `X-Correlation-ID` and `Cache-Control: no-store`. Dependency failures use the contract's `service_unavailable` error with `retryable: true` and `Retry-After: 5`; unexpected failures return a safe `500 internal_error` without a traceback.

Application request logs are JSON records containing an event, correlation ID, method, route, HTTP status, and elapsed time. They exclude request bodies, query values, authorization headers, passwords, and database URLs. Uvicorn's separate access log is disabled by the documented run commands.

To demonstrate an outage after startup:

```powershell
docker compose stop db
curl.exe -i http://localhost:8000/health/live
curl.exe -i http://localhost:8000/health/ready
docker compose start db
```

Liveness stays `200`, readiness returns `503`, and readiness recovers when PostgreSQL is available again.

## Validate the contract

For a quick check that `api/openapi.yaml` is a valid OpenAPI document, run:

```powershell
.\.venv\Scripts\python.exe -m openapi_spec_validator api/openapi.yaml
```

The tests in `tests/contract/test_openapi.py` run offline against `api/openapi.yaml`. They check the YAML document's structure, schemas, references, examples, and declared constraints. They do not send HTTP requests or contact a live server or database. No running API server is required.

To run the full document and schema test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/contract -q
```

The test suite includes OpenAPI validation, so you can run the pytest command on its own for all document and schema checks. It also checks:

- Local references and declared examples, including date/time formats.
- Operation and authentication declarations in the contract.
- Required fields and rejection of unsupported booking fields.
- Service choices, duration constraints, and consistency of example intervals.
- Response-specific error codes, retry flags, and HTTP status declarations.
- Availability example ordering, distinct slot IDs, and Toronto local dates across timezone transitions.
- Idempotency-key format, response-header declarations, and placeholder credentials.

Authored/native/runtime checks cover management/staff schemas, query/header constraints, bearer security, scoped errors, ETags, and the original 14 operations' HTTP bodies and headers using the ASGI test client. These use controlled dependencies; separate unit, real PostgreSQL, and live acceptance checks provide authentication, booking, concurrency, rollback, and retry evidence.

Example credentials are nonfunctional placeholders. Example dates illustrate request and response formats and are not live availability.

## Test the application

Run checks that do not require PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit tests/contract -q
```

For real PostgreSQL integration checks, wait for `db` and create a separate test database once:

```powershell
docker compose up -d --wait db
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" bestapp_test'
```

Set `TEST_DATABASE_URL` using the same local credentials as `DATABASE_URL`, but with database name `bestapp_test`. For example, after copying the actual private connection URL into a PowerShell variable:

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://bestapp:YOUR_PRIVATE_PASSWORD@localhost:5432/bestapp_test'
.\.venv\Scripts\python.exe -m pytest tests -q
Remove-Item Env:TEST_DATABASE_URL
```

Integration fixtures require a database name ending in `_test`. Each test creates, migrates, and finally removes its own randomly named schema, without resetting application tables. Tests cover migrations/model consistency, database constraints and isolation, rollback, readiness, provisioning, real login/current permissions, availability, all booking services, ownership, sequential/concurrent retries, and competing transactions. Fault-injection checks verify no partial allocations or version changes survive rejection or persistence failure. Event/barrier checks exercise notice boundaries around customer/block protection; a separate genuine PostgreSQL lock-timeout check verifies retryable failures do not bind a key. Without `TEST_DATABASE_URL`, these tests explicitly skip; a passing offline suite is not PostgreSQL evidence.

The isolated unsafe control deliberately omits the customer lock and synchronizes two overlap reads. It demonstrates two overlapping customer appointments across different barbers with the existing schema; it does not claim to bypass the allocation primary key and double-sell one block. The protected counterpart allows one booking. Run it only against the configured test database:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/integration/test_booking_concurrency.py -k unsafe -q
```

Optional JavaScript state checks use an installed `node` executable through a small DOM/fetch substitute. They cover lost replies, same-key retry, pending-state restoration, account switches, stale availability/list responses, token expiry, and login while browsing. They are not full-browser automation. Without Node those cases explicitly skip, while Python asset/HTML/package checks still run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -k frontend -q
```

For the running-container acceptance check:

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_infrastructure
```

Run this separately from the integration suite. It builds/starts this Compose stack, checks live health responses and the published contract, inserts a uniquely named temporary barber, verifies it survives restarts and container recreation with the same volume, and briefly stops PostgreSQL to verify liveness/readiness and recovery. It then removes only its own temporary record and leaves the API/database running. Existing application data is retained.

For authentication and browsing acceptance, start the API with the current build and run:

```powershell
docker compose up -d --build api
.\.venv\Scripts\python.exe -m scripts.verify_authentication_and_browsing
```

This command needs the host development dependencies and the same database/JWT configuration as the API. It inserts a uniquely named temporary customer, barber, four blocks, and an occupied interval; checks real login/token issuance, public browsing, complete service durations, and negative responses against OpenAPI; then removes only its own fixtures. It preserves demonstration data and never prints passwords or tokens. Run the foundation restart/outage checks separately from PostgreSQL integration tests.

Token tests cover signature/algorithm/required claims, issuer/audience, exact expiry, and malformed/duplicate bearer headers. Service tests reject unauthorized callers without HTTP routing. Availability checks cover occupied/disabled/missing blocks, the exact two-hour boundary, UTC/local date differences, midnight continuation, both daylight-saving changes, stable slot IDs, and calendar limits.

For booking acceptance and the authenticated concurrency demonstration:

```powershell
docker compose up -d --build api
.\.venv\Scripts\python.exe -m scripts.verify_booking
.\.venv\Scripts\python.exe -m scripts.demo_booking_concurrency
```

Both scripts require the host development dependencies, a running current API, and matching private database/JWT configuration. Their shared probe creates uniquely named temporary customers, a staff identity, barbers, and blocks; it logs in through HTTP, validates responses against OpenAPI, and removes only its own fixtures. They preserve provisioned demo data and do not print passwords, tokens, or keys. The concurrency script uses independent authenticated HTTP requests and checks both responses and committed row counts for same-slot competition, 60/30-minute competition, cross-barber customer overlap, identical retries, and conflicting retries. Its bounded start barrier launches competitors together; isolated integration barriers provide the more controlled race reproduction.

To also verify appointments, allocations, and recorded outcomes across API/database restarts and container recreation with the retained named volume:

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_booking --restart
```

Run restart/outage acceptance separately from integration tests or other demos, because those checks restart shared containers. No script enables unsafe behavior in the deployed API.

## Verify appointment and staff management

Run the current container, then the live management acceptance check:

```powershell
docker compose up -d --build api
.\.venv\Scripts\python.exe -m scripts.verify_appointment_management
```

It authenticates temporary customers and assigned staff, validates the 14 booking and appointment/staff management operations against OpenAPI, and verifies time-only rescheduling, a retained shared block, failed-move rollback, production cutoff rejection, cancellation history/release, staff scope, occupied-edit rejection, date closure/reopening, and byte-identical historical replays with the original ETags. Fixtures are several days ahead for successful changes, with separate short-notice records for the production cutoff. Only its temporary records are removed; demonstration data is retained.

For retained-volume persistence of an active reschedule, cancelled history, allocations, staff revisions, and every recorded binding:

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_appointment_management --restart
```

The optional mode restarts and recreates the API/database containers. Run it separately from integration tests, browser checks, and other demonstrations. It does not change the server clock.

Unit and PostgreSQL boundary tests inject an aware UTC clock through the service constructor or application test dependency. They check 24-hour and two-hour cutoffs at the boundary and one microsecond on either side. Real lock/event tests advance that injected time while a request waits for customer, appointment, or block protection. No test waits for real hours, and the deployed API exposes no clock-control operation.

The full suite includes real PostgreSQL races for same-version reschedules, cancellation/rescheduling, simultaneous identical/conflicting retries, full-duration destination competition, customer overlap across barbers, released-slot booking, staff edits, and genuine lock timeouts. Fault injection verifies rollback after allocation changes, appointment writes, and outcome persistence. Additional tests cover DST, extreme timestamps, revoked staff assignments, rerun provisioning, and browser account/retry state.

## Durable booking confirmations

A successful booking queues one confirmation. An identical API retry replays the response. A real time change queues a replacement. Cancellation and rescheduling invalidate obsolete work in the same transaction. A change after dispatch can overlap an email already in flight.

The worker commits its claim before making a five-second Resend request and records the result in a second transaction. It persists the exact JSON payload and uses the job UUID as the provider key. Expired one-minute leases are recoverable. Five attempts use delays of 30 seconds, two minutes, ten minutes, and one hour, honoring longer rate-limit waits. A conservative 23-hour deadline from the first attempt bounds retries within Resend's 24-hour key retention. An accepted response records the provider email ID. Inbox receipt requires separate evidence.

In the staff panel, select an assigned barber and choose **View notification failures**. The API is `GET /barbers/{barberId}/notification-failures`. Staff see the notification type, current appointment status, customer contact, and failed or uncertain outcome. For an uncertain attempt, check provider records before contacting the customer. Notification failure preserves the appointment.

### Local verification with a controlled provider

With the API and database running, execute `python -m scripts.verify_confirmations` from the activated development environment. This checks booking, correlation, a controlled permanent rejection and authorized follow-up through live HTTP. Keep the email worker stopped during ordinary fixture-based testing. Add `--restart` to verify the retry payload, first-attempt timestamp, next-attempt timestamp and booking replay survive API and database recreation on the existing volume. Run this variant separately from PostgreSQL tests because recreation interrupts other connections.

### Live Resend demonstration

1. Set `RESEND_API_KEY` and `RESEND_FROM` privately in the local Compose environment. Use a sending-access key and a verified sender domain, or use `onboarding@resend.dev` to send to the address registered to your Resend account. Set `BESTAPP_DEMO_EMAIL` to that controlled recipient.
2. Start the API and run `docker compose run --rm provision` as described above. Log in as the dedicated email customer and book a future appointment. Record its appointment ID and HTTP correlation ID.
3. For an explicit end-to-end demonstration, run `python -m scripts.demo_confirmation --send` from the activated host development environment. This provisions the controlled demo customer, logs in through HTTP, books tomorrow's first available demo haircut and processes only its confirmation. It prints appointment/job/correlation IDs followed by the persisted provider ID and state. It keeps the appointment and outbox row for inspection. After an interrupted run, use `--appointment APPOINTMENT_ID` to reuse that job. Check the existing job before making a new booking or attempting another real send. To send a separately booked job through the container, run `docker compose run --rm worker python -m app.worker --job JOB_UUID`.
4. For normal continuous delivery, `docker compose --profile email up -d worker` processes **all** due confirmations. Default API startup leaves this worker off and queued jobs persist. API readiness depends on the migrated database and stays independent of the provider.

### Appointment reminders

New bookings made at least 24 elapsed hours before start also persist a reminder due at start minus 24 hours. Exactly 24 hours is eligible and immediately due. Short-notice bookings still receive a confirmation.

A real time change suppresses outstanding jobs and schedules a new confirmation plus a reminder when the replacement starts at least 24 hours after the rescheduling decision. Cancellation suppresses queued reminders. Repeating the same completed request creates no additional jobs. An unchanged-time update preserves the scheduled message. Eligibility uses the service's decision clock after concurrency protection. UTC elapsed time governs the rule across Toronto daylight-saving transitions.

The existing worker sends due reminders using their own stable keys and immutable payloads. It suppresses an unsent reminder once the appointment starts. If an earlier attempt might have been accepted, staff see an uncertain outcome. Retry scheduling stops before the appointment starts and retains the existing provider-window limit. A message already in flight when an appointment changes may still be accepted. Existing attempted confirmation payloads and keys survive the migration. Earlier bookings are eligible for new reminder scheduling when actually rescheduled.

For a repeatable demonstration through the running API, execute:

```powershell
.\.venv\Scripts\python.exe -B -m scripts.verify_reminders
.\.venv\Scripts\python.exe -B -m scripts.verify_reminders --restart
```

The demonstration controls only its local worker clock and provider. It verifies the due boundary, a persisted retry, staff failure visibility and appointment changes using temporary fixtures. The optional mode recreates API/database containers with the retained volume. Run that mode separately from PostgreSQL integration tests. The API exposes no clock-control operation. This command sends no email. The email worker's normal environment setup and opt-in Compose profile are the same for confirmations and reminders.

### Actual Resend evidence

On December 3, 2026, the explicit demonstration created appointment `apt_a73a882dcbe34a7f90bfd33065242182` through the running API. Its confirmation `3a274128-9359-4442-b25e-d359ca21436d` was accepted on the first attempt with provider ID `01a23d13-fb68-729b-bcfd-6366bc00a5ce`. The user confirmed receipt in the configured mailbox. The booking and accepted outbox row are retained for inspection. This evidence is separate from the controlled provider failure tests.

## Compatible booking notes

Contract 0.2.0 accepts optional `notes` on `POST /appointments`. Notes are saved with the appointment and retained through time changes and cancellation. The booking interface has a small optional notes field. Appointment and staff response schemas validate against the preserved contract.

```json
{"slotId": "slot_example", "service": "haircut", "notes": "First visit"}
```

Notes may contain up to 500 Unicode characters, including whitespace and newlines. Their exact content participates in the idempotency fingerprint. Omitted notes and an empty string have the original request identity. Null, non-string values, oversized text, NUL and unpaired surrogates produce `422 validation_error`. After an uncertain reply, retry the original notes with the original key. An empty field submits the original two-field request. The pending tab-scoped request includes notes when present, so reload and retry preserve their exact value. Account transitions clear the visible input.

The [preserved 0.1.0 contract](api/compatibility/openapi-0.1.0.yaml) and [original client](scripts/legacy_booking_client.py) supply independent compatibility evidence. The client uses the earlier slot/service request and validates responses against the earlier strict schemas, including a list containing newer bookings with notes. Its [provenance](api/compatibility/README.md) identifies the original commit and normalized contract hash. Current application/contract version is 0.2.0.

For the running 0.2.0 API:

```powershell
.\.venv\Scripts\python.exe -B -m scripts.verify_contract_evolution
.\.venv\Scripts\python.exe -B -m scripts.verify_contract_evolution --restart
```

During the initial development upgrade, `--upgrade --restart` first booked against the real running 0.1.0 image, built/migrated 0.2.0, and verified the original raw response, original fingerprint and outbox records. That mode requires the older image to be running. The default command repeats client compatibility against the current API. The isolated PostgreSQL migration test reproduces a populated pre-notes schema on demand:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/integration/test_booking_notes_upgrade.py
```

Set `TEST_DATABASE_URL` as described in the test setup. Recreation commands interrupt other database connections and should run separately from integration tests. Verification creates unique temporary fixtures, removes its own fixtures and sends no email.

## Verification results

The [requirement audit](VERIFICATION.md) maps assignment requirements to implemented evidence and identifies submission/defense items that remain unverified. The additional isolated setup and Windows/Edge notification checks can be repeated with:

```powershell
.\.venv\Scripts\python.exe -B -m scripts.verify_operations
.\.venv\Scripts\python.exe -B -m scripts.verify_notification_ui
```

The operations check uses committed `HEAD`, a new Compose project/volume and free localhost ports 18000/15432; it removes only that project and volume afterward. The UI check requires Edge, Windows PowerShell, the normal API at port 8000, and matching host database/JWT settings. Both use controlled providers and send no email. Keep continuous email workers stopped during fixture-based checks. See the audit for detailed prerequisites and actual results.

Optional-notes verification on December 3, 2026 passed **all 843 tests in one full run** (1587.08 seconds), comprising 638 unit/contract and 205 real PostgreSQL cases. Coverage includes legacy fingerprints, strict original-client response validation, notes persistence and validation, concurrent retries, rollback, populated migration, and browser retry/privacy behavior. Dependency checking passed. The existing nonfailing Starlette warning remains.

The live upgrade demonstration booked against 0.1.0, migrated to 0.2.0 and preserved the original response, fingerprint and outbox. Exact old/new replay and stored notes survived retained-volume recreation. Earlier HTTP workflows, all five contention demonstrations and controlled confirmation/reminder checks passed. Real Edge verified notes through lost-reply retry, time changes, cancellation and logout. Verification sent no email.


Reminder verification on December 3, 2026 established **773 unique passing tests**, comprising 585 unit/contract and 188 real PostgreSQL cases. One full run passed 771 tests in 1424.30 seconds. Two appointment-start deadline cases added after collection passed separately with an already-counted rollback regression. Coverage includes UTC/DST boundaries, the approved rescheduling rule, immutable reminder retries, rollback, cancellation and rescheduling interleavings, stale work, provider uncertainty and staff privacy. The existing nonfailing Starlette warning remains. Dependency checking found no broken requirements.

The final image passed the earlier authentication, browsing, booking, appointment-management and confirmation acceptance checks, all five booking contention demonstrations, the controlled reminder demonstration and the existing headless Edge workflow. The reminder recreation command preserved its exact payload, first-attempt time, next attempt and count on the retained volume. Reminder verification uses a controlled provider; the separate actual Resend confirmation evidence above remains the live email evidence.


Durable confirmation verification on December 3, 2026 passed **738 tests in one full run** (1259.13 seconds), comprising 575 unit/contract checks and 163 real PostgreSQL cases. Coverage includes atomic intent rollback, populated-schema migration, unchanged booking replays, exact provider payload/key reuse, retry deadlines, obsolete-job suppression, a worker process exiting after simulated acceptance, stale-claim recovery, staff authorization and account privacy. A blocked provider test verifies another HTTP booking can finish while the worker holds no database connection. One existing Starlette deprecation warning remains nonfailing. Dependency checking found no broken requirements.

The new live acceptance script passed assigned staff follow-up after a controlled rejection and retained-volume API/database recreation with the exact durable retry state and booking replay. Earlier authentication, booking and appointment/staff acceptance, five contention scenarios and the existing headless Edge workflow also passed. Separate actual Resend submission and user-confirmed mailbox receipt are recorded above.

### Earlier verification evidence

Verification on November 16, 2026 covered **712 unique passing tests: 562 unit/contract checks and 150 real PostgreSQL cases**. The full regression run passed 711 tests in 1146.90 seconds before one later frontend privacy regression was collected. The final unit/contract run passed all 562, including that new case, in 38.90 seconds; collection confirms 712. OpenAPI validation and `pip check` passed. The existing nonfailing Starlette TestClient warning remains.

The rebuilt container passed login/browsing, booking, and appointment/staff management acceptance, plus all five authenticated booking contention scenarios. Real headless Edge exercised visible booking, the shared-block move, cancellation, staff views, whole-edit occupied rejection, date closure/reopening, account privacy, and retries after deliberately discarding committed replies. Database checks confirmed one cancelled appointment at version 3, unchanged barber/service, the moved start, no allocations, six durable outcomes and preserved slot identities. These are actual browser checks in addition to the optional Node state tests; their local helper stays ignored under `build/`.

Foundation acceptance passed retained-data/revision restart/recreation checks and actual database outage recovery, with liveness staying `200`, readiness returning `503`, and readiness recovering afterward. Management restart checks passed persistence of active reschedules, cancelled history, allocations, staff revisions and all outcome bindings, including exact body/status/ETag replay after both restart and container recreation. Temporary live accounts and isolated test schemas were removed; liveness and readiness returned `200`.

## Demonstration workflow

1. Start the current Compose build, check `/health/ready`, and run `docker compose run --rm provision`. Open `http://localhost:8000/` and log in as `customer.one@example.com` with the private provisioned password.
2. Choose a future Toronto date, barber, and **Haircut and beard**. Browse starts, read the change-cutoff warning, and confirm. Show the 60-minute appointment in the customer's upcoming list.
3. Log out and log in as `customer.two@example.com`. Show that the first customer's appointment is absent. Use `/docs` or the acceptance script to demonstrate a protected operation rejecting missing/forged authorization or a valid staff account.
4. Run `.\.venv\Scripts\python.exe -m scripts.demo_booking_concurrency` to show one winner under contention, full-duration allocation, identical replay, and conflicting key reuse. With `TEST_DATABASE_URL` configured, run the isolated `-k unsafe` command above to contrast the reproduced customer-overlap race with the protected API behavior.
5. Run `.\.venv\Scripts\python.exe -m scripts.verify_appointment_management --restart` to demonstrate appointment changes, staff schedules, persisted appointments and recorded outcomes. Refresh the browser list afterward. Use the Durable booking confirmations section above to exercise the email integration.
