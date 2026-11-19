"""Whether a copy can be lent, and when it is expected back (Circulation).

Loans, holds and advance reservations decide it. Circulation's services use these queries
directly; Catalog reaches them only through its ``Availability`` port
(``app.repositories.books``), wired at start-up, so that Catalog does not depend on Circulation.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date

from sqlalchemy import ColumnElement, Date, Exists, ScalarSelect, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.models import AdvanceReservation, BookHold, LibrarySettings, Order, OrderItem
from app.models.enums import ACTIVE_ORDER_STATUSES, ReservationStatus
from app.models.library_settings import SETTINGS_ROW_ID


def active_reservation_exists(book_id: InstrumentedAttribute[uuid.UUID]) -> Exists:
    """EXISTS(an order in an ACTIVE status contains this copy)."""
    return exists().where(
        OrderItem.book_id == book_id,
        OrderItem.order_id == Order.id,
        Order.status.in_(ACTIVE_ORDER_STATUSES),
    )


def active_reservation_due_date(book_id: InstrumentedAttribute[uuid.UUID]) -> ScalarSelect[date]:
    """Due date of the active order holding this copy; NULL when the copy is free.

    Every active order has a due date, so this also answers "is the copy reserved?".
    """
    return (
        select(Order.due_date)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(OrderItem.book_id == book_id, Order.status.in_(ACTIVE_ORDER_STATUSES))
        .order_by(Order.due_date.desc())
        .limit(1)
        .scalar_subquery()
    )


def active_hold_until(book_id: InstrumentedAttribute[uuid.UUID]) -> ScalarSelect[date]:
    """Last day of an unexpired hold on this copy for the next reader; NULL when none."""
    return (
        select(cast(BookHold.held_until, Date))
        .where(BookHold.book_id == book_id, BookHold.held_until > func.now())
        .scalar_subquery()
    )


def active_hold_exists(book_id: InstrumentedAttribute[uuid.UUID]) -> Exists:
    return exists().where(BookHold.book_id == book_id, BookHold.held_until > func.now())


def _loan_days() -> ScalarSelect[int]:
    return (
        select(LibrarySettings.loan_period_days)
        .where(LibrarySettings.id == SETTINGS_ROW_ID)
        .scalar_subquery()
    )


def _kept_for_reservation(book_id: InstrumentedAttribute[uuid.UUID]) -> list[ColumnElement[bool]]:
    """An active reservation of this copy whose date is less than a loan period away: from
    then on nobody else may borrow the copy (it would not be back in time)."""
    return [
        AdvanceReservation.book_id == book_id,
        AdvanceReservation.status == ReservationStatus.ACTIVE,
        AdvanceReservation.starts_on - _loan_days() <= func.current_date(),
    ]


def reserved_ahead_exists(book_id: InstrumentedAttribute[uuid.UUID]) -> Exists:
    return exists().where(*_kept_for_reservation(book_id))


def reserved_ahead_until(book_id: InstrumentedAttribute[uuid.UUID]) -> ScalarSelect[date]:
    """A copy kept for a reservation is expected back one loan period after its date."""
    return (
        select(func.min(AdvanceReservation.starts_on + _loan_days()))
        .where(*_kept_for_reservation(book_id))
        .scalar_subquery()
    )


def copy_taken(book_id: InstrumentedAttribute[uuid.UUID]) -> ColumnElement[bool]:
    """In an active order, held for a reader, or kept for a reader's reservation."""
    return (
        active_reservation_exists(book_id)
        | active_hold_exists(book_id)
        | reserved_ahead_exists(book_id)
    )


def unavailable_until(book_id: InstrumentedAttribute[uuid.UUID]) -> ColumnElement[date]:
    """When the copy is expected to be free again: the due date of the order holding it, the
    end of a hold for another reader, or after a reservation; NULL when it is free."""
    return func.coalesce(
        active_reservation_due_date(book_id),
        active_hold_until(book_id),
        reserved_ahead_until(book_id),
    )


async def reserved_book_ids(session: AsyncSession, book_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    ids = list(book_ids)
    if not ids:
        return set()
    stmt = (
        select(OrderItem.book_id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.book_id.in_(ids), Order.status.in_(ACTIVE_ORDER_STATUSES))
    )
    return set((await session.scalars(stmt)).all())
