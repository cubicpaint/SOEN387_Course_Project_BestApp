"""Canonical validated requests keep stable, operation-bound fingerprints."""

import json

from app.data.idempotency import BOOK_OPERATION, booking_fingerprint, request_fingerprint
from app.domain.types import ServiceChoice


def test_json_whitespace_and_property_order_do_not_change_fingerprint():
    first = json.loads('{"slotId":"slot_test","service":"both"}')
    retry = json.loads('{ "service" : "both", "slotId" : "slot_test" }')
    assert booking_fingerprint(first["slotId"], ServiceChoice(first["service"])) == booking_fingerprint(
        retry["slotId"], ServiceChoice(retry["service"])
    )


def test_fingerprint_binds_slot_service_and_operation_without_normalizing_values():
    original = booking_fingerprint("slot_test", ServiceChoice.HAIRCUT)
    changed = (
        booking_fingerprint("slot_other", ServiceChoice.HAIRCUT),
        booking_fingerprint("slot_TEST", ServiceChoice.HAIRCUT),
        booking_fingerprint("slot_test", ServiceChoice.BEARD),
        booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, operation="POST /another-operation"),
    )
    assert all(value != original for value in changed)
    assert len(original) == 64
    assert all(character in "0123456789abcdef" for character in original)
    assert BOOK_OPERATION == "POST /appointments"


def test_management_fingerprint_binds_target_version_method_and_normalized_content():
    original = request_fingerprint("PUT", "apt_one", {"slotId": "slot_one", "date": "2030-01-15"}, '"1"')
    assert original == request_fingerprint("PUT", "apt_one", {"date": "2030-01-15", "slotId": "slot_one"}, '"1"')
    assert all(original != value for value in (
        request_fingerprint("DELETE", "apt_one", {"slotId": "slot_one", "date": "2030-01-15"}, '"1"'),
        request_fingerprint("PUT", "apt_two", {"slotId": "slot_one", "date": "2030-01-15"}, '"1"'),
        request_fingerprint("PUT", "apt_one", {"slotId": "slot_two", "date": "2030-01-15"}, '"1"'),
        request_fingerprint("PUT", "apt_one", {"slotId": "slot_one", "date": "2030-01-15"}, '"2"'),
    ))


def test_absent_and_empty_notes_keep_the_original_fingerprint():
    from hashlib import sha256

    original = sha256(b'{"operation":"POST /appointments","request":{"service":"haircut","slotId":"slot_test"}}').hexdigest()
    assert booking_fingerprint("slot_test", ServiceChoice.HAIRCUT) == original
    assert booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, notes="") == original


def test_notes_preserve_whitespace_and_unicode_in_request_identity():
    original = booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, notes="First visit")
    assert original == booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, notes="First visit")
    for notes in ("", "First visit ", "first visit", "First\nvisit", "\u00e9", "e\u0301"):
        assert booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, notes=notes) != original
    assert booking_fingerprint("slot_test", ServiceChoice.HAIRCUT, notes="\u00e9") != booking_fingerprint(
        "slot_test", ServiceChoice.HAIRCUT, notes="e\u0301")
