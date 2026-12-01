"""Who reacts to which domain event: the one place that knows both sides.

Publishers import only the event classes; the contexts that react are wired here.
``app.wiring.wire()`` calls ``register()`` at start-up; it is idempotent. Handlers of one event
run in the order listed.
"""

from __future__ import annotations

from app.core import events
from app.events.acquisitions import PurchaseAdded
from app.events.catalog import CopiesMarkedAvailable, CopiesWithdrawn
from app.events.circulation import (
    BookAvailableToWaitingReaders,
    DueDateChanged,
    HoldOffered,
    LoanRenewed,
    OrderPlaced,
    OrderStatusChanged,
    ReservationReady,
)
from app.services import cart, notifications, waitlist


def register() -> None:
    # Catalog -> Circulation
    events.subscribe(CopiesWithdrawn, cart.drop_withdrawn_copies)
    events.subscribe(CopiesMarkedAvailable, waitlist.offer_copies_marked_available)

    # Circulation -> Notifications
    events.subscribe(OrderPlaced, notifications.on_order_placed)
    events.subscribe(OrderStatusChanged, notifications.on_order_status_changed)
    events.subscribe(LoanRenewed, notifications.on_loan_renewed)
    events.subscribe(DueDateChanged, notifications.on_due_date_changed)
    events.subscribe(
        BookAvailableToWaitingReaders, notifications.on_book_available_to_waiting_readers
    )
    events.subscribe(HoldOffered, notifications.on_hold_offered)
    events.subscribe(ReservationReady, notifications.on_reservation_ready)

    # Acquisitions -> Notifications
    events.subscribe(PurchaseAdded, notifications.on_purchase_added)

    events.mark_wired()
