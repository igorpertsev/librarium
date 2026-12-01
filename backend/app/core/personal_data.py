"""A reader's personal data, kept by many contexts.

Identity owns the account, but every context keeps its own data about the reader: loans,
reviews, children, votes, notices. Each such context registers a holder that exports its part
(for the reader's download) and erases it (when the reader deletes the account).
``app.services.account`` asks every holder, so it no longer needs to know other contexts' tables.

``app.wiring.wire()`` registers the holders at start-up. ``tests/test_architecture.py`` checks that
every table pointing at ``users`` is covered by a holder, or deliberately kept.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models import User

DELETED_NAME = "Deleted user"
"""What a deleted reader is called in the records that are kept (orders)."""


def anonymous_email(user_id: uuid.UUID) -> str:
    """A unique address that reaches nobody, for records that need one."""
    return f"deleted-{user_id}@deleted.invalid"


Sections = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class PersonalDataHolder:
    """One context's part of a reader's personal data."""

    context: str
    tables: frozenset[str]
    """Tables holding the reader's data that this holder exports and erases (or anonymises)."""
    export: Callable[[AsyncSession, User], Awaitable[Sections]]
    """Sections of the reader's download, e.g. ``{"orders": [...]}``."""
    erase: Callable[[AsyncSession, User], Awaitable[None]]
    """Delete or anonymise the reader's data, in the caller's transaction."""
    check_erasable: Callable[[AsyncSession, User], Awaitable[None]] | None = None
    """Raise when the account cannot be deleted yet (e.g. books still out)."""


_holders: list[PersonalDataHolder] = []


def register(holder: PersonalDataHolder) -> None:
    """Add a holder (once). Holders erase in the order they were registered."""
    if holder not in _holders:
        _holders.append(holder)


def holders() -> tuple[PersonalDataHolder, ...]:
    if not _holders:
        raise RuntimeError(
            "Personal data holders are not registered: call app.wiring.wire() at start-up"
        )
    return tuple(_holders)
