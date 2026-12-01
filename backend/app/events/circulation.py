"""Events published by the Circulation context (the core domain: lending)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.events import DomainEvent
from app.models.enums import OrderStatus


@dataclass(frozen=True, slots=True)
class OrderPlaced(DomainEvent):
    """A reader ordered complete batches; the copies are reserved for the order."""

    order_id: uuid.UUID
    user_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class OrderStatusChanged(DomainEvent):
    """The library moved an order on: handed over, returned or cancelled."""

    order_id: uuid.UUID
    user_id: uuid.UUID
    status: OrderStatus


@dataclass(frozen=True, slots=True)
class LoanRenewed(DomainEvent):
    """A reader extended a loan; the due date moved."""

    order_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class DueDateChanged(DomainEvent):
    """The library set a new due date for a loan."""

    order_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class BookAvailableToWaitingReaders(DomainEvent):
    """Readers waiting for a title were taken off the waiting list because a copy is free
    (libraries without holds: everybody waiting is told, the first to order gets it)."""

    readers: tuple[tuple[uuid.UUID, uuid.UUID], ...]  # (user_id, book_id) per reader


@dataclass(frozen=True, slots=True)
class HoldOffered(DomainEvent):
    """A free copy is held for the reader who has waited longest."""

    user_id: uuid.UUID
    book_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ReservationReady(DomainEvent):
    """The day of an advance reservation came; the copy is held for the reader."""

    user_id: uuid.UUID
    book_id: uuid.UUID
