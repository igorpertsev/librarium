"""ISBNs: the one place that knows how to clean them up and recognise them (rule L6).

Books keep the ISBN as it was typed. Code that compares or looks up ISBNs goes through ``Isbn``:

- ``Isbn.from_text()`` accepts what a scanner or a person produces ("ISBN 978-0-306-40615-7")
  and keeps only digits and X. Use it to compare and to find duplicates.
- ``Isbn.strict()`` accepts only a real ISBN-10 or ISBN-13, with nothing else in it but spaces
  and hyphens. Use it before asking an outside service about the book.
- ``isbn_key_sql()`` is the same clean-up as ``from_text()``, in SQL, for stored ISBNs.

Shared kernel: Catalog, Inventory and Acquisitions all use it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func
from sqlalchemy.orm import InstrumentedAttribute

_NOT_ISBN = re.compile(r"[^0-9X]")
_SEPARATORS = re.compile(r"[\s-]")
_WELL_FORMED = re.compile(r"\d{9}[\dX]|\d{13}")


@dataclass(frozen=True, slots=True)
class Isbn:
    """An ISBN in compact form: digits, and X as the ISBN-10 check digit."""

    digits: str

    def __post_init__(self) -> None:
        if not self.digits or _NOT_ISBN.search(self.digits):
            raise ValueError(f"not a compact ISBN: {self.digits!r}")

    @classmethod
    def from_text(cls, text: str | None) -> Isbn | None:
        """Digits and X from any text; None when there are none."""
        digits = _NOT_ISBN.sub("", (text or "").upper())
        return cls(digits) if digits else None

    @classmethod
    def strict(cls, text: str | None) -> Isbn | None:
        """A well-formed ISBN-10 or ISBN-13 written with optional spaces and hyphens, else None."""
        compact = _SEPARATORS.sub("", text or "").upper()
        return cls(compact) if _WELL_FORMED.fullmatch(compact) else None

    @property
    def is_well_formed(self) -> bool:
        """Ten characters ending in a digit or X, or thirteen digits."""
        return _WELL_FORMED.fullmatch(self.digits) is not None

    def __str__(self) -> str:
        return self.digits


def isbn_key(text: str | None) -> str | None:
    """``Isbn.from_text()`` as a plain string, for sets and comparisons with ``isbn_key_sql()``."""
    isbn = Isbn.from_text(text)
    return isbn.digits if isbn else None


def isbn_key_sql(
    column: ColumnElement[str | None] | InstrumentedAttribute[str | None],
) -> ColumnElement[str]:
    """``isbn_key()`` computed by PostgreSQL on a stored ISBN."""
    return func.regexp_replace(func.upper(column), "[^0-9X]", "", "g")
