from __future__ import annotations

import re


class InvalidIsbnError(ValueError):
    """Raised when a string is not a valid ISBN-10 or ISBN-13."""


_PREFIX_RE = re.compile(r"^\s*isbn(?:[-\s]?(?:10|13))?\s*[:：]?\s*", re.IGNORECASE)
_CLEAN_RE = re.compile(r"[\s-]+")


def normalize_isbn(raw: str) -> str:
    """Strip optional ISBN prefix, remove spaces/hyphens, and uppercase trailing 'x'."""
    without_prefix = _PREFIX_RE.sub("", raw or "")
    return _CLEAN_RE.sub("", without_prefix).upper()


def _isbn10_check_digit(first_nine: str) -> str:
    total = sum((10 - idx) * int(ch) for idx, ch in enumerate(first_nine))
    rem = (11 - (total % 11)) % 11
    return "X" if rem == 10 else str(rem)


def _isbn13_check_digit(first_twelve: str) -> str:
    total = sum((1 if idx % 2 == 0 else 3) * int(ch) for idx, ch in enumerate(first_twelve))
    rem = (10 - (total % 10)) % 10
    return str(rem)


def is_valid_isbn10(isbn: str) -> bool:
    norm = normalize_isbn(isbn)
    if len(norm) != 10 or not norm[:9].isdigit():
        return False
    if norm[9] not in "0123456789X":
        return False
    return _isbn10_check_digit(norm[:9]) == norm[9]


def is_valid_isbn13(isbn: str) -> bool:
    norm = normalize_isbn(isbn)
    if len(norm) != 13 or not norm.isdigit():
        return False
    if not norm.startswith(("978", "979")):
        return False
    return _isbn13_check_digit(norm[:12]) == norm[12]


def isbn10_to_isbn13(isbn10: str) -> str:
    norm = normalize_isbn(isbn10)
    if not is_valid_isbn10(norm):
        raise InvalidIsbnError(f"无效的 ISBN-10: {isbn10}")
    prefix = "978" + norm[:9]
    return prefix + _isbn13_check_digit(prefix)


def isbn13_to_isbn10(isbn: str) -> str | None:
    """Convert a valid ISBN-10 or 978-prefixed ISBN-13 to ISBN-10, else None."""
    norm = normalize_isbn(isbn)
    if is_valid_isbn10(norm):
        return norm
    if is_valid_isbn13(norm) and norm.startswith("978"):
        body = norm[3:12]
        return body + _isbn10_check_digit(body)
    return None


def canonicalize_isbn(raw: str) -> str:
    """Normalize, validate, and canonicalize ISBN-10/13 into ISBN-13."""
    norm = normalize_isbn(raw)
    if is_valid_isbn13(norm):
        return norm
    if is_valid_isbn10(norm):
        return isbn10_to_isbn13(norm)
    raise InvalidIsbnError(f"无效的 ISBN: {raw}")
