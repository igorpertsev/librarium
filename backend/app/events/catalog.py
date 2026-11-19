"""Events published by the Catalog context."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.events import DomainEvent


@dataclass(frozen=True, slots=True)
class CopiesWithdrawn(DomainEvent):
    """Copies were taken out of the catalogue (soft-deleted); nobody can borrow them any more."""

    book_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class CopiesMarkedAvailable(DomainEvent):
    """A librarian saved copies with the status "available"; they may be free to lend."""

    book_ids: tuple[uuid.UUID, ...]
