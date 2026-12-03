"""Check implemented schemas and HTTP responses against the authored contract."""

from pathlib import Path
from datetime import UTC, date, datetime
from unittest.mock import Mock

import pytest
import yaml
from fastapi.testclient import TestClient
from fastapi.openapi.utils import get_openapi
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate

from app.config import AuthSettings, Settings
from app.main import create_app
from app.domain.availability import AvailabilityResult, AvailableStart, BarberSummary
from app.domain.appointments import BookingOutcome
from app.domain.identity import Caller
from app.domain.types import Role, ServiceChoice
from app.services.authentication import LoginResult
from app.services.errors import BarberNotFound, Forbidden, InvalidCredentials, ServiceUnavailable, Unauthenticated
from app.services.health import ReadinessService


CONTRACT = Path(__file__).resolve().parents[2] / "api" / "openapi.yaml"
HEALTH_PATHS = {"/health/live", "/health/ready"}
IMPLEMENTED_PATHS = HEALTH_PATHS | {"/auth/login", "/barbers", "/availability", "/appointments"}
MANAGEMENT_PATH = "/appointments/{appointmentId}"
REPLACEMENT_PATH = "/appointments/{appointmentId}/availability"
STAFF_AVAILABILITY_PATH = "/barbers/{barberId}/availability"
STAFF_APPOINTMENTS_PATH = "/barbers/{barberId}/appointments"
IMPLEMENTED_PATHS |= {"/barbers/{barberId}/notification-failures", MANAGEMENT_PATH, REPLACEMENT_PATH, STAFF_AVAILABILITY_PATH, STAFF_APPOINTMENTS_PATH}
APPOINTMENT = {
    "id": "apt_one", "barberId": "bar_one", "slotId": "slot_one", "service": "both",
    "durationMinutes": 60, "startTime": "2030-01-15T15:00:00Z", "endTime": "2030-01-15T16:00:00Z",
    "status": "confirmed", "createdAt": "2030-01-14T15:00:00.123456Z",
}
MANAGED_APPOINTMENT = {**APPOINTMENT, "version": 2}
STAFF_AVAILABILITY = {
    "barberId": "bar_one", "date": "2030-01-15", "timeZone": "America/Toronto",
    "ranges": [], "blocks": [], "revision": "a" * 64,
}


@pytest.fixture(scope="module")
def baseline():
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(ReadinessService, "is_ready", lambda self: True)
    settings = Settings(
        DATABASE_URL="postgresql+psycopg://bestapp:contract-test-secret@localhost:5432/bestapp",
        _env_file=None,
    )
    auth = AuthSettings(JWT_SECRET="private-contract-test-signing-key-only-12345", _env_file=None)
    with TestClient(create_app(settings, auth), raise_server_exceptions=False) as http:
        http.app.state.authentication = Mock()
        http.app.state.authentication.login.return_value = LoginResult("header.payload.signature", 1800, Caller("usr_one", Role.CUSTOMER))
        http.app.state.authentication.authenticate.return_value = Caller("usr_one", Role.CUSTOMER)
        http.app.state.appointments = Mock()
        http.app.state.appointments.book.return_value = BookingOutcome(201, APPOINTMENT)
        http.app.state.appointments.list_own.return_value = (APPOINTMENT,)
        http.app.state.appointments.detail.return_value = BookingOutcome(200, MANAGED_APPOINTMENT)
        http.app.state.appointments.reschedule.return_value = BookingOutcome(200, MANAGED_APPOINTMENT)
        http.app.state.appointments.cancel.return_value = BookingOutcome(200, {**MANAGED_APPOINTMENT, "status": "cancelled"})
        http.app.state.appointments.replacement_availability.return_value = BookingOutcome(200, {
            "barberId": "bar_one", "date": "2030-01-15", "timeZone": "America/Toronto",
            "service": "both", "durationMinutes": 60, "slots": [],
        })
        http.app.state.staff = Mock()
        http.app.state.staff.availability.return_value = STAFF_AVAILABILITY
        http.app.state.staff.replace_availability.return_value = BookingOutcome(200, STAFF_AVAILABILITY)
        http.app.state.staff.list_appointments.return_value = ({
            key: value for key, value in {**APPOINTMENT, "customerEmail": "customer@example.test"}.items()
            if key != "slotId"
        },)
        http.app.state.browsing = Mock()
        http.app.state.browsing.list_barbers.return_value = (BarberSummary("bar_one", "Alex"),)
        http.app.state.browsing.list_availability.return_value = AvailabilityResult(
            "bar_one", date(2026, 11, 17), ServiceChoice.BOTH, 60,
            (AvailableStart("slot_one", datetime(2026, 11, 17, 15, tzinfo=UTC), datetime(2026, 11, 17, 16, tzinfo=UTC)),),
        )
        yield http


def resolve(spec, item):
    while "$ref" in item:
        item_reference = item["$ref"]
        assert item_reference.startswith("#/")
        item = spec
        for part in item_reference[2:].split("/"):
            item = item[part.replace("~1", "/").replace("~0", "~")]
    return item


def validate_response(baseline, path, response, method="get"):
    declared = resolve(baseline, baseline["paths"][path][method]["responses"][str(response.status_code)])
    schema = declared["content"]["application/json"]["schema"]
    validator = Draft202012Validator(
        {"allOf": [schema], "components": baseline["components"]},
        format_checker=FormatChecker(),
    )
    validator.validate(response.json())
    assert response.headers["content-type"].startswith("application/json")
    for name, header_reference in declared["headers"].items():
        header = resolve(baseline, header_reference)
        assert name in response.headers
        value = response.headers[name]
        if header["schema"].get("type") == "integer":
            value = int(value)
        Draft202012Validator(
            {"allOf": [header["schema"]], "components": baseline["components"]},
            format_checker=FormatChecker(),
        ).validate(value)


def test_runtime_contract_publishes_only_implemented_operations(client, baseline):
    response = client.get("/openapi.json")

    assert response.status_code == 200
    runtime = response.json()
    validate(runtime)
    assert runtime["openapi"] == "3.1.0"
    assert runtime["info"]["version"] == client.app.version == baseline["info"]["version"]
    assert set(runtime["paths"]) == IMPLEMENTED_PATHS
    assert runtime["paths"] == {path: baseline["paths"][path] for path in IMPLEMENTED_PATHS}
    for name in ("LivenessResponse", "ReadinessResponse", "Error"):
        assert runtime["components"]["schemas"][name] == baseline["components"]["schemas"][name]
    for name in ("ValidationError", "InternalError", "ServiceUnavailable"):
        assert runtime["components"]["responses"][name] == baseline["components"]["responses"][name]


def test_native_health_response_models_match_the_authored_schemas(client, baseline):
    native = get_openapi(title="BestApp API", version=client.app.version, routes=client.app.routes)

    def without_titles(value):
        if isinstance(value, dict):
            return {key: without_titles(item) for key, item in value.items() if key != "title"}
        if isinstance(value, list):
            return [without_titles(item) for item in value]
        return value

    assert set(native["paths"]) == IMPLEMENTED_PATHS
    for path in HEALTH_PATHS:
        generated = native["paths"][path]["get"]
        authored = baseline["paths"][path]["get"]
        assert generated["operationId"] == authored["operationId"]
        generated_schema = generated["responses"]["200"]["content"]["application/json"]["schema"]
        authored_schema = authored["responses"]["200"]["content"]["application/json"]["schema"]
        assert without_titles(resolve(native, generated_schema)) == resolve(baseline, authored_schema)


def schema_constraints(spec, value):
    """Compare validation constraints after expanding refs and removing prose."""
    if isinstance(value, dict):
        value = resolve(spec, value)
        return {
            key: schema_constraints(spec, item)
            for key, item in value.items()
            if key not in {"title", "description", "examples", "example"}
        }
    if isinstance(value, list):
        return [schema_constraints(spec, item) for item in value]
    return value


def test_native_login_models_match_the_authored_contract(client, baseline):
    native = get_openapi(title="BestApp API", version=client.app.version, routes=client.app.routes)
    generated = native["paths"]["/auth/login"]["post"]
    authored = baseline["paths"]["/auth/login"]["post"]
    assert generated["operationId"] == authored["operationId"]
    assert schema_constraints(native, generated["requestBody"]) == schema_constraints(baseline, authored["requestBody"])
    generated_schema = generated["responses"]["200"]["content"]["application/json"]["schema"]
    authored_schema = authored["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema_constraints(native, generated_schema) == schema_constraints(baseline, authored_schema)


def test_native_appointment_models_headers_and_security_match_authored_contract(client, baseline):
    native = get_openapi(title="BestApp API", version=client.app.version, routes=client.app.routes)
    assert schema_constraints(native, native["components"]["securitySchemes"]["bearerAuth"]) == schema_constraints(
        baseline, baseline["components"]["securitySchemes"]["bearerAuth"],
    )
    for method, status in (("post", "201"), ("get", "200")):
        generated = native["paths"]["/appointments"][method]
        authored = baseline["paths"]["/appointments"][method]
        assert generated["operationId"] == authored["operationId"]
        assert generated["security"] == authored["security"]
        generated_schema = generated["responses"][status]["content"]["application/json"]["schema"]
        authored_schema = authored["responses"][status]["content"]["application/json"]["schema"]
        assert schema_constraints(native, generated_schema) == schema_constraints(baseline, authored_schema)
        generated_parameters = generated.get("parameters", [])
        authored_parameters = authored.get("parameters", [])
        assert len(generated_parameters) == len(authored_parameters)
        for actual, expected in zip(generated_parameters, authored_parameters):
            assert (actual["name"], actual["in"], actual["required"]) == (expected["name"], expected["in"], expected["required"])
            assert schema_constraints(native, actual["schema"]) == schema_constraints(baseline, expected["schema"])
    assert schema_constraints(native, native["paths"]["/appointments"]["post"]["requestBody"]) == schema_constraints(
        baseline, baseline["paths"]["/appointments"]["post"]["requestBody"],
    )


@pytest.mark.parametrize("method", ["get", "post"])
def test_appointment_success_responses_conform(client, baseline, method):
    response = client.request(method, "/appointments", headers={"Authorization": "Bearer token", "Idempotency-Key": "one"},
                              **({"json": {"slotId": "slot_one", "service": "both"}} if method == "post" else {}))
    assert response.status_code == (201 if method == "post" else 200)
    validate_response(baseline, "/appointments", response, method)


@pytest.mark.parametrize("status,code", [
    (404, "slot_not_found"), (409, "slot_unavailable"), (409, "customer_overlap"),
    (409, "idempotency_key_conflict"), (422, "booking_notice_violation"),
])
def test_recorded_booking_rejection_responses_conform(client, baseline, status, code):
    client.app.state.appointments.book.return_value = BookingOutcome(status, {
        "error": {"code": code, "message": "A safe business rejection.", "retryable": False},
    })
    response = client.post("/appointments", json={"slotId": "slot_one", "service": "both"},
                           headers={"Authorization": "Bearer token", "Idempotency-Key": "one"})
    assert response.status_code == status
    validate_response(baseline, "/appointments", response, "post")


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("failure,status", [(Unauthenticated(), 401), (Forbidden(), 403),
                                           (ServiceUnavailable(), 503), (RuntimeError("private details"), 500)])
def test_appointment_failure_responses_conform(client, baseline, method, failure, status):
    operation = client.app.state.appointments.book if method == "post" else client.app.state.appointments.list_own
    operation.side_effect = failure
    response = client.request(method, "/appointments", headers={"Authorization": "Bearer token", "Idempotency-Key": "one"},
                              **({"json": {"slotId": "slot_one", "service": "both"}} if method == "post" else {}))
    assert response.status_code == status
    validate_response(baseline, "/appointments", response, method)


@pytest.mark.parametrize("body,media,status", [
    ("{", "application/json", 400), ("{}", "text/plain", 415), ("{}", "application/json", 422),
])
def test_appointment_input_error_responses_conform(client, baseline, body, media, status):
    response = client.post("/appointments", content=body, headers={
        "Content-Type": media, "Authorization": "Bearer token", "Idempotency-Key": "one",
    })
    assert response.status_code == status
    validate_response(baseline, "/appointments", response, "post")


@pytest.mark.parametrize("path", ["/barbers", "/availability"])
def test_native_browsing_schemas_and_queries_match_the_authored_contract(client, baseline, path):
    native = get_openapi(title="BestApp API", version=client.app.version, routes=client.app.routes)
    generated = native["paths"][path]["get"]
    authored = baseline["paths"][path]["get"]
    assert generated["operationId"] == authored["operationId"]
    generated_schema = generated["responses"]["200"]["content"]["application/json"]["schema"]
    authored_schema = authored["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema_constraints(native, generated_schema) == schema_constraints(baseline, authored_schema)
    generated_parameters = {p["name"]: p for p in generated.get("parameters", [])}
    authored_parameters = {p["name"]: p for p in authored.get("parameters", [])}
    assert generated_parameters.keys() == authored_parameters.keys()
    for name, parameter in generated_parameters.items():
        expected = authored_parameters[name]
        assert (parameter["in"], parameter["required"]) == (expected["in"], expected["required"])
        assert schema_constraints(native, parameter["schema"]) == schema_constraints(baseline, expected["schema"])


@pytest.mark.parametrize("method,path,body", [
    ("post", "/auth/login", {"email": "customer@example.test", "password": "private test password"}),
    ("get", "/barbers", None),
    ("get", "/availability?barberId=bar_one&date=2026-11-17&service=both", None),
])
def test_login_and_browsing_success_http_responses_conform(client, baseline, method, path, body):
    response = client.request(method, path, json=body) if body is not None else client.get(path)
    assert response.status_code == 200
    validate_response(baseline, path.split("?")[0], response, method)


@pytest.mark.parametrize("path,component,operation,failure,status", [
    ("/auth/login", "authentication", "login", InvalidCredentials(), 401),
    ("/auth/login", "authentication", "login", ServiceUnavailable(), 503),
    ("/barbers", "browsing", "list_barbers", ServiceUnavailable(), 503),
    ("/availability", "browsing", "list_availability", BarberNotFound(), 404),
    ("/availability", "browsing", "list_availability", ServiceUnavailable(), 503),
    ("/availability", "browsing", "list_availability", RuntimeError("private error"), 500),
])
def test_login_and_browsing_service_errors_conform(client, baseline, path, component, operation, failure, status):
    getattr(getattr(client.app.state, component), operation).side_effect = failure
    if path == "/auth/login":
        response = client.post(path, json={"email": "customer@example.test", "password": "private test password"})
        method = "post"
    else:
        query = "?barberId=bar_one&date=2026-11-17&service=both" if path == "/availability" else ""
        response = client.get(path + query)
        method = "get"
    assert response.status_code == status
    validate_response(baseline, path, response, method)


@pytest.mark.parametrize("body,media,status", [
    ("{", "application/json", 400),
    ('{"email":"one@example.test","email":"two@example.test"}', "application/json", 400),
    ("{}", "text/plain", 415),
    ("{}", "application/json", 422),
])
def test_login_input_errors_conform(client, baseline, body, media, status):
    response = client.post("/auth/login", content=body, headers={"Content-Type": media})
    assert response.status_code == status
    validate_response(baseline, "/auth/login", response, "post")


@pytest.mark.parametrize("path", sorted(HEALTH_PATHS))
def test_successful_health_http_responses_conform_to_authored_contract(client, baseline, path):
    response = client.get(path)

    assert response.status_code == 200
    validate_response(baseline, path, response)


@pytest.mark.parametrize("path", sorted(HEALTH_PATHS))
def test_invalid_health_query_responses_conform_to_authored_contract(client, baseline, path):
    response = client.get(path + "?unknown=value")

    assert response.status_code == 422
    validate_response(baseline, path, response)


def test_unavailable_readiness_response_conforms_to_authored_contract(client, baseline, monkeypatch):
    monkeypatch.setattr(ReadinessService, "is_ready", lambda self: False)

    response = client.get("/health/ready")

    assert response.status_code == 503
    validate_response(baseline, "/health/ready", response)


def test_unexpected_health_error_conforms_to_authored_contract(client, baseline, monkeypatch):
    def fail(self):
        raise RuntimeError("A failure used only by this test")

    monkeypatch.setattr(ReadinessService, "is_ready", fail)

    response = client.get("/health/ready")

    assert response.status_code == 500
    validate_response(baseline, "/health/ready", response)


MANAGEMENT_OPERATIONS = [
    (MANAGEMENT_PATH, "get"), (MANAGEMENT_PATH, "put"), (MANAGEMENT_PATH, "delete"),
    (REPLACEMENT_PATH, "get"), (STAFF_AVAILABILITY_PATH, "get"),
    (STAFF_AVAILABILITY_PATH, "put"), (STAFF_APPOINTMENTS_PATH, "get"),
]


@pytest.mark.parametrize("path,method", MANAGEMENT_OPERATIONS)
def test_native_management_models_parameters_and_security_match_authored_contract(client, baseline, path, method):
    native = get_openapi(title="BestApp API", version=client.app.version, routes=client.app.routes)
    generated = native["paths"][path][method]
    authored = baseline["paths"][path][method]
    assert generated["operationId"] == authored["operationId"]
    assert generated["security"] == authored["security"]
    generated_schema = generated["responses"]["200"]["content"]["application/json"]["schema"]
    authored_schema = authored["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema_constraints(native, generated_schema) == schema_constraints(baseline, authored_schema)
    generated_parameters = {(parameter["in"], parameter["name"]): parameter for parameter in generated.get("parameters", [])}
    authored_parameters = {(parameter["in"], parameter["name"]): parameter for parameter in authored.get("parameters", [])}
    assert generated_parameters.keys() == authored_parameters.keys()
    for name, parameter in generated_parameters.items():
        expected = authored_parameters[name]
        assert parameter["required"] == expected["required"]
        assert schema_constraints(native, parameter["schema"]) == schema_constraints(baseline, expected["schema"])
    assert schema_constraints(native, generated.get("requestBody", {})) == schema_constraints(
        baseline, authored.get("requestBody", {}),
    )


def management_request(client, path, method, **options):
    """Use a valid trusted caller and request envelope for each new route."""
    if path.startswith("/barbers/"):
        client.app.state.authentication.authenticate.return_value = Caller("usr_staff", Role.STAFF, ("bar_one",))
    headers = {"Authorization": "Bearer token"}
    if method in {"put", "delete"}:
        headers.update({"Idempotency-Key": "one", "If-Match": '"' + "a" * 64 + '"' if path.startswith("/barbers/") else '"2"'})
    headers.update(options.pop("headers", {}))
    url = path.replace("{appointmentId}", "apt_one").replace("{barberId}", "bar_one")
    if path in {REPLACEMENT_PATH, STAFF_AVAILABILITY_PATH}:
        url += "?date=2030-01-15"
    if method == "put" and not options:
        options["json"] = {"ranges": []} if path == STAFF_AVAILABILITY_PATH else {"slotId": "slot_next"}
    return client.request(method, url, headers=headers, **options)


@pytest.mark.parametrize("path,method", MANAGEMENT_OPERATIONS)
def test_management_success_http_responses_conform(client, baseline, path, method):
    response = management_request(client, path, method)
    assert response.status_code == 200
    validate_response(baseline, path, response, method)
    if path == MANAGEMENT_PATH:
        assert response.headers["ETag"] == '"2"'
    if path == STAFF_AVAILABILITY_PATH:
        assert response.headers["ETag"] == '"' + "a" * 64 + '"'


@pytest.mark.parametrize("path,method,component,operation", [
    (MANAGEMENT_PATH, "get", "appointments", "detail"),
    (MANAGEMENT_PATH, "put", "appointments", "reschedule"),
    (MANAGEMENT_PATH, "delete", "appointments", "cancel"),
    (REPLACEMENT_PATH, "get", "appointments", "replacement_availability"),
    (STAFF_AVAILABILITY_PATH, "get", "staff", "availability"),
    (STAFF_AVAILABILITY_PATH, "put", "staff", "replace_availability"),
    (STAFF_APPOINTMENTS_PATH, "get", "staff", "list_appointments"),
])
@pytest.mark.parametrize("failure,status", [
    (Forbidden(), 403), (ServiceUnavailable(), 503), (RuntimeError("private error"), 500),
])
def test_management_service_errors_conform(client, baseline, path, method, component, operation, failure, status):
    getattr(getattr(client.app.state, component), operation).side_effect = failure
    response = management_request(client, path, method)
    assert response.status_code == status
    validate_response(baseline, path, response, method)


@pytest.mark.parametrize("path,method,operation,status,code", [
    (MANAGEMENT_PATH, "get", "detail", 404, "appointment_not_found"),
    (MANAGEMENT_PATH, "put", "reschedule", 404, "slot_not_found"),
    (MANAGEMENT_PATH, "put", "reschedule", 409, "barber_change_forbidden"),
    (MANAGEMENT_PATH, "put", "reschedule", 409, "slot_unavailable"),
    (MANAGEMENT_PATH, "put", "reschedule", 409, "customer_overlap"),
    (MANAGEMENT_PATH, "put", "reschedule", 412, "stale_version"),
    (MANAGEMENT_PATH, "put", "reschedule", 422, "change_cutoff_violation"),
    (MANAGEMENT_PATH, "put", "reschedule", 422, "booking_notice_violation"),
    (MANAGEMENT_PATH, "delete", "cancel", 409, "appointment_not_confirmed"),
    (MANAGEMENT_PATH, "delete", "cancel", 412, "stale_version"),
    (MANAGEMENT_PATH, "delete", "cancel", 422, "change_cutoff_violation"),
    (REPLACEMENT_PATH, "get", "replacement_availability", 409, "appointment_not_confirmed"),
    (REPLACEMENT_PATH, "get", "replacement_availability", 422, "change_cutoff_violation"),
    (STAFF_AVAILABILITY_PATH, "put", "replace_availability", 409, "availability_occupied"),
    (STAFF_AVAILABILITY_PATH, "put", "replace_availability", 409, "availability_conflict"),
    (STAFF_AVAILABILITY_PATH, "put", "replace_availability", 409, "idempotency_key_conflict"),
    (STAFF_AVAILABILITY_PATH, "put", "replace_availability", 412, "stale_version"),
])
def test_management_business_rejection_responses_conform(client, baseline, path, method, operation, status, code):
    component = client.app.state.staff if path.startswith("/barbers/") else client.app.state.appointments
    getattr(component, operation).return_value = BookingOutcome(status, {
        "error": {"code": code, "message": "A safe business rejection.", "retryable": False},
    })
    response = management_request(client, path, method)
    assert response.status_code == status
    validate_response(baseline, path, response, method)
    assert "ETag" not in response.headers


@pytest.mark.parametrize("path", [MANAGEMENT_PATH, STAFF_AVAILABILITY_PATH])
@pytest.mark.parametrize("content,media,status", [
    ("{", "application/json", 400), ("{}", "text/plain", 415), ("{}", "application/json", 422),
])
def test_management_json_errors_conform(client, baseline, path, content, media, status):
    response = management_request(client, path, "put", content=content, headers={"Content-Type": media})
    assert response.status_code == status
    validate_response(baseline, path, response, "put")


def raw_management_request(client, path, method, *, omit=None, duplicate=None, extra_query="", content=None):
    """Keep duplicate header lines intact for strict HTTP boundary checks."""
    if path.startswith("/barbers/"):
        client.app.state.authentication.authenticate.return_value = Caller("usr_staff", Role.STAFF, ("bar_one",))
    headers = [("Authorization", "Bearer token")]
    if method in {"put", "delete"}:
        match = '"' + "a" * 64 + '"' if path.startswith("/barbers/") else '"2"'
        headers.extend([("Idempotency-Key", "one"), ("If-Match", match)])
    headers = [(name, value) for name, value in headers if name != omit]
    if duplicate:
        headers.extend([(name, value) for name, value in headers if name == duplicate])
    url = path.replace("{appointmentId}", "apt_one").replace("{barberId}", "bar_one")
    if path in {REPLACEMENT_PATH, STAFF_AVAILABILITY_PATH}:
        url += "?date=2030-01-15"
    if extra_query:
        url += ("&" if "?" in url else "?") + extra_query
    options = {}
    if content is not None:
        options["content"] = content
    elif method == "put":
        options["json"] = {"ranges": []} if path == STAFF_AVAILABILITY_PATH else {"slotId": "slot_next"}
    return client.request(method, url, headers=headers, **options)


@pytest.mark.parametrize("path,method", MANAGEMENT_OPERATIONS)
@pytest.mark.parametrize("mode", ["missing", "duplicate"])
def test_management_rejects_missing_and_duplicate_bearer_headers(client, baseline, path, method, mode):
    options = {"omit": "Authorization"} if mode == "missing" else {"duplicate": "Authorization"}
    response = raw_management_request(client, path, method, **options)
    assert response.status_code == 401
    validate_response(baseline, path, response, method)


MUTATIONS = [(MANAGEMENT_PATH, "put"), (MANAGEMENT_PATH, "delete"), (STAFF_AVAILABILITY_PATH, "put")]


@pytest.mark.parametrize("path,method", MUTATIONS)
@pytest.mark.parametrize("header,mode", [
    ("If-Match", "missing"), ("If-Match", "duplicate"),
    ("Idempotency-Key", "missing"), ("Idempotency-Key", "duplicate"),
])
def test_management_requires_exactly_one_key_and_precondition(client, baseline, path, method, header, mode):
    options = {"omit": header} if mode == "missing" else {"duplicate": header}
    response = raw_management_request(client, path, method, **options)
    assert response.status_code == 422
    validate_response(baseline, path, response, method)


@pytest.mark.parametrize("path,method", MUTATIONS)
@pytest.mark.parametrize("match", ["*", 'W/"2"', "2", '"2", "3"'])
def test_management_rejects_weak_wildcard_and_multiple_preconditions(client, baseline, path, method, match):
    response = management_request(client, path, method, headers={"If-Match": match})
    assert response.status_code == 422
    validate_response(baseline, path, response, method)


@pytest.mark.parametrize("path,method", MANAGEMENT_OPERATIONS)
def test_management_rejects_unknown_query_parameters(client, baseline, path, method):
    response = raw_management_request(client, path, method, extra_query="customerId=usr_other")
    assert response.status_code == 422
    validate_response(baseline, path, response, method)


def test_cancellation_rejects_a_body(client, baseline):
    response = raw_management_request(client, MANAGEMENT_PATH, "delete", content='{"service":"beard"}')
    assert response.status_code == 422
    validate_response(baseline, MANAGEMENT_PATH, response, "delete")


@pytest.mark.parametrize("path,method", MUTATIONS)
def test_management_snapshot_replay_keeps_bytes_and_etag_with_new_correlation(client, baseline, path, method):
    first = management_request(client, path, method)
    second = management_request(client, path, method)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert first.headers["ETag"] == second.headers["ETag"]
    assert first.headers["X-Correlation-ID"] != second.headers["X-Correlation-ID"]
    validate_response(baseline, path, first, method)
    validate_response(baseline, path, second, method)
