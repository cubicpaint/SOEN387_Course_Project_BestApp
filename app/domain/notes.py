"""Bounded plain-text booking notes, shared by HTTP and service callers."""

import re


MAX_NOTES_LENGTH = 500
NOTES_PATTERN = r"^[^\u0000\uD800-\uDFFF]*$"


class InvalidNotes(ValueError):
    """Notes must be bounded Unicode text that can be persisted as UTF-8."""


def validate_notes(value: str) -> str:
    if not isinstance(value, str) or len(value) > MAX_NOTES_LENGTH or re.fullmatch(NOTES_PATTERN, value) is None:
        raise InvalidNotes("Use plain-text notes of at most 500 characters.")
    return value
