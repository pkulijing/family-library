import pytest

from app.isbn import (
    InvalidIsbnError,
    canonicalize_isbn,
    is_valid_isbn10,
    is_valid_isbn13,
    isbn10_to_isbn13,
    isbn13_to_isbn10,
    normalize_isbn,
)


def test_normalize_isbn_strips_hyphens_spaces_and_uppercases_x():
    assert normalize_isbn(" 978-7-111-54493-7 ") == "9787111544937"
    assert normalize_isbn("0-201-63361-x") == "020163361X"
    assert normalize_isbn("ISBN 7-302-05490-8") == "7302054908"
    assert normalize_isbn("ISBN-13: 978-7-111-54493-7") == "9787111544937"


def test_valid_isbn13():
    assert is_valid_isbn13("9787111544937")
    assert is_valid_isbn13("978-7-5442-9117-0")
    assert is_valid_isbn13("9780131103627")
    assert not is_valid_isbn13("9787111544938")  # bad check digit
    assert not is_valid_isbn13("6901234567892")  # non-ISBN EAN prefix
    assert not is_valid_isbn13("978711154493")  # too short


def test_valid_isbn10_and_conversion():
    # Classic ISBN-10 ending with X: 0-8044-2957-X
    assert is_valid_isbn10("0-8044-2957-x")
    assert isbn10_to_isbn13("080442957x") == "9780804429573"
    # C Programming Language 2nd ed: 0-13-110362-8 -> 9780131103627
    assert is_valid_isbn10("0-13-110362-8")
    assert isbn10_to_isbn13("0-13-110362-8") == "9780131103627"
    assert not is_valid_isbn10("0-13-110362-9")


def test_isbn13_to_isbn10():
    assert isbn13_to_isbn10("9780131103627") == "0131103628"
    assert isbn13_to_isbn10("9780804429573") == "080442957X"
    assert isbn13_to_isbn10("0-8044-2957-x") == "080442957X"
    assert isbn13_to_isbn10("9791090636071") is None
    assert isbn13_to_isbn10("not-an-isbn") is None


def test_canonicalize_isbn():
    assert canonicalize_isbn("978-7-111-54493-7") == "9787111544937"
    assert canonicalize_isbn("0-13-110362-8") == "9780131103627"
    assert canonicalize_isbn("0-8044-2957-x") == "9780804429573"
    with pytest.raises(InvalidIsbnError):
        canonicalize_isbn("12345")
    with pytest.raises(InvalidIsbnError):
        canonicalize_isbn("9787111544930")
