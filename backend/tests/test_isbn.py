"""The ISBN value object (rule L6), and its SQL twin agreeing with it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from sqlalchemy import literal, select

from app.core.isbn import Isbn, isbn_key, isbn_key_sql

SAMPLES = [
    "ISBN 978-0-306-40615-7",
    "0-306-40615-x",
    "  0306406152 ",
    "isbn: 3-16-148410-X",
    "abc",
    "",
]


def test_text_from_a_scanner_or_a_person_is_compacted() -> None:
    assert str(Isbn.from_text("ISBN 978-0-306-40615-7")) == "9780306406157"
    assert str(Isbn.from_text("0-306-40615-x")) == "030640615X"
    assert Isbn.from_text("abc") is None
    assert Isbn.from_text(None) is None


def test_strict_accepts_only_a_real_isbn_with_separators() -> None:
    assert str(Isbn.strict("978 0 306 40615 7")) == "9780306406157"
    assert str(Isbn.strict("0-306-40615-x")) == "030640615X"
    assert Isbn.strict("ISBN 9780306406157") is None  # other text around it
    assert Isbn.strict("12345") is None


@pytest.mark.parametrize(
    ("text", "well_formed"),
    [("9780306406157", True), ("030640615X", True), ("12X4567890", False), ("97803064", False)],
)
def test_well_formed_means_isbn_10_or_isbn_13(text: str, well_formed: bool) -> None:
    isbn = Isbn.from_text(text)
    assert isbn is not None
    assert isbn.is_well_formed is well_formed


def test_an_isbn_cannot_be_built_from_raw_text() -> None:
    with pytest.raises(ValueError, match="not a compact ISBN"):
        Isbn("978-0306406157")


async def test_the_sql_clean_up_matches_the_python_one(app: FastAPI) -> None:
    async with app.state.db.sessionmaker() as session:
        for text in SAMPLES:
            in_sql = await session.scalar(select(isbn_key_sql(literal(text))))
            assert (in_sql or None) == isbn_key(text), text
