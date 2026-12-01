"""What Circulation keeps about a reader, for the account download and deletion.

Orders stay, because they are the library's lending records, but they lose the reader's name and
contacts. The waiting list, the cart, holds and reservations are deleted; copies held or set
aside for the reader go to the next reader in line.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ConflictError
from app.core.personal_data import (
    DELETED_NAME,
    PersonalDataHolder,
    Sections,
    anonymous_email,
)
from app.models import AdvanceReservation, Book, BookHold, Cart, Order, User, WaitlistEntry
from app.models.enums import ACTIVE_ORDER_STATUSES
from app.services import waitlist


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def check_erasable(session: AsyncSession, user: User) -> None:
    active = await session.scalar(
        select(Order.id)
        .where(Order.user_id == user.id, Order.status.in_(ACTIVE_ORDER_STATUSES))
        .limit(1)
    )
    if active is not None:
        raise ConflictError(
            "Return or cancel your current orders before deleting the account",
            code="ACTIVE_ORDERS",
        )


async def export(session: AsyncSession, user: User) -> Sections:
    orders = (
        await session.scalars(
            select(Order)
            .where(Order.user_id == user.id)
            .options(selectinload(Order.items))
            .order_by(Order.created_at)
        )
    ).all()
    waiting = (
        await session.execute(
            select(Book.title, Book.author, WaitlistEntry.created_at)
            .join(Book, Book.id == WaitlistEntry.book_id)
            .where(WaitlistEntry.user_id == user.id)
        )
    ).all()
    reserved = (
        await session.execute(
            select(Book.title, Book.author, AdvanceReservation.starts_on, AdvanceReservation.status)
            .join(Book, Book.id == AdvanceReservation.book_id)
            .where(AdvanceReservation.user_id == user.id)
            .order_by(AdvanceReservation.starts_on)
        )
    ).all()
    order_rows: list[dict[str, Any]] = [
        {
            "number": order.number,
            "status": order.status.value,
            "requested_at": _iso(order.created_at),
            "confirmed_at": _iso(order.confirmed_at),
            "returned_at": _iso(order.returned_at),
            "cancelled_at": _iso(order.cancelled_at),
            "due_date": order.due_date.isoformat(),
            "renewals": order.renewal_count,
            "total": f"{order.total_amount} {order.currency}",
            "books": [
                {"title": item.title, "author": item.author, "isbn": item.isbn}
                for item in order.items
            ],
        }
        for order in orders
    ]
    return {
        "orders": order_rows,
        "waiting_list": [
            {"title": title, "author": author, "since": _iso(since)}
            for title, author, since in waiting
        ],
        "reservations": [
            {
                "title": title,
                "author": author,
                "from": starts_on.isoformat(),
                "status": reservation_status.value,
            }
            for title, author, starts_on, reservation_status in reserved
        ],
    }


async def erase(session: AsyncSession, user: User) -> None:
    await session.execute(
        update(Order)
        .where(Order.user_id == user.id)
        .values(
            contact_name=DELETED_NAME,
            contact_email=anonymous_email(user.id),
            contact_whatsapp=None,
            contact_telegram=None,
            contact_instagram=None,
            contact_phone=None,
            contact_preferred_method=None,
        )
    )
    # The reader leaves the waiting lists first, so their own copies are not offered to them.
    await session.execute(delete(WaitlistEntry).where(WaitlistEntry.user_id == user.id))
    await session.execute(delete(Cart).where(Cart.user_id == user.id))
    released = (
        await session.scalars(
            delete(BookHold).where(BookHold.user_id == user.id).returning(BookHold.book_id)
        )
    ).all()
    set_aside = (
        await session.scalars(
            delete(AdvanceReservation)
            .where(AdvanceReservation.user_id == user.id)
            .returning(AdvanceReservation.book_id)
        )
    ).all()
    await waitlist.notify_waiting_readers(session, [*released, *set_aside])


HOLDER = PersonalDataHolder(
    context="Circulation",
    tables=frozenset({"orders", "waitlist_entries", "carts", "book_holds", "advance_reservations"}),
    export=export,
    erase=erase,
    check_erasable=check_erasable,
)
