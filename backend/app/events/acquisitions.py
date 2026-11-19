"""Events published by the Acquisitions context (readers' suggestions)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.events import DomainEvent


@dataclass(frozen=True, slots=True)
class PurchaseAdded(DomainEvent):
    """A suggested book is now in the catalogue; everybody who voted for it is to be told."""

    book_id: uuid.UUID
    voter_ids: tuple[uuid.UUID, ...]
