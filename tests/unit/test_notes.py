"""Notes retain exact content while rejecting unsupported text and types."""

import pytest

from app.domain.notes import InvalidNotes, validate_notes


@pytest.mark.parametrize("value", ["", "First visit", "  keep spacing  ", "line one\nline two\t", "x" * 500, "\U0001f600" * 500])
def test_notes_preserve_valid_text(value):
    assert validate_notes(value) == value


@pytest.mark.parametrize("value", [None, 1, True, [], {}, "x" * 501, "\U0001f600" * 501, "bad\x00text", "\ud800", "\udfff"])
def test_invalid_notes_are_rejected(value):
    with pytest.raises(InvalidNotes):
        validate_notes(value)
