"""Loan history, as Circulation publishes it to other contexts.

Other contexts ask who borrowed which copy, and when, through these queries instead of joining
``orders`` and ``order_items`` themselves. Circulation can then change its tables, or what counts
as "borrowed", in one place.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from sqlalchemy import Subquery, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem
from app.models.enums import OrderStatus

BORROWED: Final = frozenset({OrderStatus.CONFIRMED, OrderStatus.RETURNED})
"""Handed over to the reader at some point: out now, or back."""

ORDERED: Final = frozenset(set(OrderStatus) - {OrderStatus.CANCELLED})
"""Ordered and not cancelled: waiting to be handed over, out, or back."""


def loans(statuses: Collection[OrderStatus] = BORROWED, *, name: str = "loans") -> Subquery:
    """One row per copy per order in one of ``statuses``.

    Columns: ``user_id``, ``book_id``, ``order_id``, ``ordered_at``. Use a different ``name``
    when one statement needs the history twice.
    """
    return (
        select(
            Order.user_id.label("user_id"),
            OrderItem.book_id.label("book_id"),
            Order.id.label("order_id"),
            Order.created_at.label("ordered_at"),
        )
        .select_from(OrderItem)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status.in_(tuple(statuses)))
        .subquery(name)
    )


@dataclass(frozen=True, slots=True)
class ActiveLoan:
    """A copy a reader has at home now."""

    user_id: uuid.UUID
    order_id: uuid.UUID
    book_id: uuid.UUID
    title: str
    author: str
    cover_url: str | None
    borrowed_at: datetime | None
    due_date: date


async def active_loans(session: AsyncSession, user_ids: Iterable[uuid.UUID]) -> list[ActiveLoan]:
    """Copies handed over to these readers and not yet returned, soonest due first."""
    ids = list(user_ids)
    if not ids:
        return []
    rows = await session.execute(
        select(
            Order.user_id,
            Order.id,
            OrderItem.book_id,
            OrderItem.title,
            OrderItem.author,
            OrderItem.cover_url,
            Order.confirmed_at,
            Order.due_date,
        )
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(Order.user_id.in_(ids), Order.status == OrderStatus.CONFIRMED)
        .order_by(Order.due_date, OrderItem.position)
    )
    return [ActiveLoan(*row) for row in rows]


async def order_numbers(
    session: AsyncSession, order_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The number readers and staff know each order by (#1001, ...)."""
    ids = list(order_ids)
    if not ids:
        return {}
    rows = await session.execute(select(Order.id, Order.number).where(Order.id.in_(ids)))
    return {row.id: row.number for row in rows}
