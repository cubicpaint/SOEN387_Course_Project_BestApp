"""A client using only the preserved 0.1.0 booking contract."""

from pathlib import Path
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker
import yaml


CONTRACT = Path(__file__).resolve().parents[1] / "api/compatibility/openapi-0.1.0.yaml"


class LegacyBookingClient:
    def __init__(self, http, token):
        self.http = http
        self.token = token
        self.document = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))

    def _validate(self, schema, value):
        Draft202012Validator(
            {"allOf": [schema], "components": self.document["components"]},
            format_checker=FormatChecker(),
        ).validate(value)

    def _response(self, response, method, status):
        if response.status_code != status:
            raise RuntimeError("The server rejected the legacy client operation.")
        schema = self.document["paths"]["/appointments"][method]["responses"][str(status)]["content"]["application/json"]["schema"]
        self._validate(schema, response.json())
        assert response.headers["Cache-Control"] == "no-store"
        UUID(response.headers["X-Correlation-ID"])
        return response

    def book(self, slot_id, service, key):
        body = {"slotId": slot_id, "service": service}
        schema = self.document["paths"]["/appointments"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        self._validate(schema, body)
        response = self.http.post("/appointments", json=body,
            headers={"Authorization": "Bearer " + self.token, "Idempotency-Key": key})
        return self._response(response, "post", 201)

    def list_own(self):
        response = self.http.get("/appointments", headers={"Authorization": "Bearer " + self.token})
        return self._response(response, "get", 200)
