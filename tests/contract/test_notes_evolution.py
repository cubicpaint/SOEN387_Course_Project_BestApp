"""Compare the new request directly with the preserved 0.1.0 contract."""

from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def contract(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def booking_validator(document):
    return Draft202012Validator({"allOf": [{"$ref": "#/components/schemas/BookingRequest"}],
                                "components": document["components"]}, format_checker=FormatChecker())


def test_original_request_is_valid_under_both_contracts():
    old = contract("api/compatibility/openapi-0.1.0.yaml")
    new = contract("api/openapi.yaml")
    assert old["info"]["version"] == "0.1.0" and new["info"]["version"] == "0.2.0"
    body = {"slotId": "slot_example", "service": "haircut"}
    booking_validator(old).validate(body)
    booking_validator(new).validate(body)
    assert "notes" not in old["components"]["schemas"]["BookingRequest"]["properties"]
    for name in ("Appointment", "AppointmentListResponse", "ManagedAppointment", "StaffAppointmentListResponse"):
        assert old["components"]["schemas"][name] == new["components"]["schemas"][name]


def test_notes_extend_the_request_accepted_by_the_original_contract():
    body = {"slotId": "slot_example", "service": "haircut", "notes": "First visit"}
    with pytest.raises(ValidationError):
        booking_validator(contract("api/compatibility/openapi-0.1.0.yaml")).validate(body)
    booking_validator(contract("api/openapi.yaml")).validate(body)


@pytest.mark.parametrize("notes", ["", "x" * 500, "\U0001f600" * 500, "spaces  \nand lines"])
def test_new_contract_accepts_valid_notes(notes):
    booking_validator(contract("api/openapi.yaml")).validate({"slotId": "slot_example", "service": "both", "notes": notes})


@pytest.mark.parametrize("notes", [None, 1, True, [], {}, "x" * 501, "\U0001f600" * 501, "\x00", "\ud800"])
def test_new_contract_rejects_invalid_notes(notes):
    with pytest.raises(ValidationError):
        booking_validator(contract("api/openapi.yaml")).validate({"slotId": "slot_example", "service": "both", "notes": notes})
