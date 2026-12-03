# Requirements and runtime verification

Reviewed December 3, 2026 against the official SOEN 387 course-project assignment,
Sections 2, 4–6 and 8–9. R01–R19 below are the local plan's traceability labels,
not identifiers printed in the assignment. This is a technical evidence audit;
it does not certify submission, presentation, or student understanding.

## Requirement evidence

| ID | Requirement and evidence | Assessment |
| --- | --- | --- |
| R01 | Published OpenAPI 3.1: [authored contract](api/openapi.yaml), `/openapi.json`, `/docs`, [contract tests](tests/contract/test_openapi.py), and live response validation in the acceptance scripts. | Implemented and previously verified against HTTP. |
| R02 | [Interface](app/interface/), [services](app/services/), [domain](app/domain/), and [data access](app/data/) are separate. Services own authorization and transaction boundaries; domain rules cover durations, cutoffs and notes. | Reviewed; service/domain and integration coverage exists. |
| R03 | Conditional versioned block allocation, uniqueness constraints and customer locks protect complete appointment intervals. [Concurrency tests](tests/integration/test_booking_concurrency.py) reproduce the unprotected overlap race and verify protection; [live demonstration](scripts/demo_booking_concurrency.py) covers five contention/replay scenarios. | Verified in the preceding full regression and live demonstrations. |
| R04 | JWT signature/claims and current identity are checked; services enforce customer ownership and assigned-barber staff permissions. [Authorization tests](tests/unit/test_authorization.py), [authentication integration](tests/integration/test_authentication.py), and management/staff HTTP tests reject forged tokens and cross-account access. | Existing regression evidence; fresh deployment also rejected a second customer's access with 403. |
| R05 | Booking, cancellation, rescheduling and staff edits persist request fingerprints and response outcomes. Same-key retries replay; changed intent conflicts. [Booking idempotency](tests/integration/test_booking_idempotency.py) and change/concurrency tests cover sequential and concurrent requests. | Existing regression evidence; fresh deployment replayed the exact booking body after recreation. |
| R06 | [Error/behavior reference](api/contract-behavior.md), optional booking notes in 0.2.0, [preserved 0.1.0 contract](api/compatibility/openapi-0.1.0.yaml), and [earlier client](scripts/legacy_booking_client.py). | Actual old-server-to-new-server upgrade and strict earlier-client checks passed during the optional-notes compatibility work. |
| R07 | Booking and versioned confirmation/reminder intents commit together; [worker service](app/services/notifications.py) invokes [Resend adapter](app/integrations/resend.py) outside DB transactions. Stable keys/payloads, leases, retry deadlines, suppression and staff follow-up cover uncertain/ultimate failure. [Confirmation tests](tests/integration/test_confirmations.py) include process death and a blocked provider with no checked-out DB connection. | Real Resend acceptance and user-confirmed receipt recorded in README; failure/crash tests use controlled providers. Fresh follow-up/UI evidence below. |
| R08 | [Four ordered migrations](migrations/versions/), real PostgreSQL, populated upgrade tests, and Compose named storage. | Existing migration/regression evidence; fresh recreation retained notes, failed outbox state and exact response replay. |
| R09 | [Packaged minimal UI](app/static/) supports login, public service-aware browsing, booking/notes, own appointments, time changes, cancellation, assigned-barber schedules/availability and notification follow-up. | Browser coverage and frontend tests described below; no additional application UI was needed. |
| R10 | Environment-only credentials, placeholder [.env.example](.env.example), [.gitignore](.gitignore), [.dockerignore](.dockerignore), validated configuration and log allowlist. | Current tracked tree excludes private `.env`, generated folders and actual locally configured database/JWT/demo/provider secret values. This check is not a scan of all historical revisions. |
| R11 | [Dockerfile](Dockerfile), [Compose](compose.yaml) and README setup; non-root UID, no reload, debug disabled, migrations before API startup. | Fresh tracked-source deployment/provisioning verified with generated private configuration and a new volume. |
| R12 | Separate live/ready endpoints and structured API/notification events connected by persisted correlation ID. | Fresh API/outbox/worker IDs matched. DB outage yielded live 200 / ready 503, then ready 200 after recovery; provider rejection left readiness 200. |
| R13 | Strict HTTP parsing/schema limits, safe coded errors, service/domain validation and production exception handling. Contract/HTTP tests cover malformed, repeated, missing and malicious input, unsupported media and unexpected errors. | Existing regression evidence; 46 health/configuration checks passed again in this review. |
| R14 | Provider timeout, bounded durable attempts/backoff, finite idempotency window, and bounded DB connection/pool/query waits. [Provider tests](tests/unit/test_resend.py), notification integration and configuration tests. | Existing timeout/uncertainty regression evidence; bounded runtime database-outage checks passed again. |
| R15 | Contract-first evolution, unsafe-race reproduction, incremental implementation/testing and focused Git history. | Repository history and previous verification records reviewed; technical evidence exists. |
| R16 | README identity/product/stack/features/setup, OpenAPI, ignore rules and Git repository exist. | Local technical files reviewed. Instructor/TA access, Moodle URL and intended `final` tag/release remain unverified here. |
| R17 | Required approximately 5–7 page PDF report, all specified technical topics and 3–5 substantive genuine AI collaboration examples. | Not certified by this audit. Development notes are supporting material, not a completed report. |
| R18 | Approximately 10–12 minute demo/defense, integration success/failure, security rejection, concurrency, 2–3 slides, individual explanation and live modification. | Technical scenarios have evidence; slides, rehearsal, presentation and live-code understanding are not certified here. |
| R19 | Original work, understanding, and a product distinct from Encore. | BestApp-specific barber/service/duration/time rules reviewed. Authorship, academic compliance and individual understanding require the student's own review/defense. |

## Checks performed for this review

The unchanged application previously passed **843 tests in 1587.08 seconds**:
638 unit/contract checks and 205 real PostgreSQL cases. This review reuses that
record for the complete regression; it does not claim another full-suite run.
The focused reruns passed **52 frontend tests** and **46 health/configuration
tests**. The existing nonfailing Starlette TestClient/httpx deprecation warning
remains.

The existing local full Edge workflow also passed booking and notes with a
deliberately discarded committed reply, exact retry, shared-block time change,
cancellation, staff contacts, occupied-edit rejection, closure/reopening and
account privacy. Its database assertions verified one cancelled appointment at
version 3, retained notes, no remaining allocations, six durable outcomes and
preserved slot identities. Three earlier attempts failed with the helper's
generic browser-command error; an instrumented run passed with the same workflow
and assertions. The cause was not established, so this records a successful
workflow run rather than claiming the local helper is free of intermittent
failures. The helper remains an ignored local QA artifact under `build/`.

Dependency checking reported no broken requirements. The normal stack's liveness
and readiness both returned 200 after verification.

The new Windows/Edge notification UI check creates temporary users, an assigned
barber, and an appointment with both notification kinds. A controlled rejecting
provider records terminal failures through the real worker. The actual browser
logs in as assigned staff, displays both failure kinds and the customer's contact,
logs out, and checks that another customer cannot see retained staff details.
The fixture context removes its own records. No Resend request is made.
After an unsuccessful rerun, the helper gained explicit navigation/application
startup waits; the final version passed. Browser profiles remain under ignored
`build/`. These changes affect verification tooling only.

The isolated operations check archives tracked `HEAD` into ignored `build/`, uses
only that source and `.env.example`, generates private settings, builds the image,
starts a fresh PostgreSQL volume, migrates and provisions through Compose. It
checks packaged UI assets, debug disabled and a non-root runtime UID; logs in;
books with notes; processes a selected job with a controlled rejecting provider;
matches HTTP/outbox/worker correlation; and checks logs exclude the generated
passwords, signing secret and note canary. It also verifies authorized staff
follow-up and cross-customer rejection. API/database recreation retains notes,
the failed job and exact booking response replay. Stopping only its isolated DB
verifies health degradation and recovery.

The operations check uses a unique `bestapp_audit_…` Compose project, an audit
image, and localhost ports 18000/15432. It removes **only its new project's
containers and volume** afterward; the normal stack/volume are retained. The
ignored archive directory contains its temporary private `.env` and must remain
uncommitted. These are local production-mode checks, not evidence of public
hosting, TLS, backups, or a production deployment.

## Repeat the additional checks

Use the README's host development installation and a working Docker/Compose
installation. Run the following from the repository root. Keep normal email
workers stopped while running fixture-based checks.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.verify_operations
.\.venv\Scripts\python.exe -B -m scripts.verify_notification_ui
.\.venv\Scripts\python.exe -B -m pytest -q tests/unit/test_frontend.py tests/unit/test_notes_frontend.py tests/unit/test_appointment_management_frontend.py
.\.venv\Scripts\python.exe -B -m pytest -q tests/unit/test_health.py tests/unit/test_config.py tests/unit/test_auth_config.py tests/unit/test_database_settings.py
```

The operations check needs free ports 18000/15432, Git, Docker and host development
dependencies; it uses committed `HEAD`, so commit application changes before
using it to assess them. The notification UI check needs Windows PowerShell,
installed Microsoft Edge, the normal API at `127.0.0.1:8000`, and host database/JWT
configuration matching that API. Neither command uses real provider credentials
or sends email. Existing README verification commands cover the other workflows,
concurrency, migration and contract evolution evidence.

Only the two requested final-verification tasks are assessed here. Report/slides preparation,
rehearsal, access changes, publishing, tagging and submission remain separate work.
