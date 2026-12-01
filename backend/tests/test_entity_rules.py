"""Rules that live on the entities themselves (architecture rules L3-L5), checked without HTTP."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core.exceptions import ConflictError
from app.models import AdvanceReservation, Notification, Order
from app.models.enums import NotificationStatus, OrderStatus, ReservationStatus
from app.models.notification import MAX_ATTEMPTS

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _order(status: OrderStatus = OrderStatus.PENDING) -> Order:
    return Order(status=status, due_date=date(2026, 12, 10))


def test_a_late_return_owes_the_fee_for_every_day_late() -> None:
    order = _order()
    order.hand_over(NOW)
    order.take_back(datetime(2026, 12, 13, 9, 0, tzinfo=UTC), late_fee_per_day=Decimal("0.50"))
    assert (order.status, order.late_fee) == (OrderStatus.RETURNED, Decimal("1.50"))
    assert order.confirmed_at == NOW


def test_an_order_returned_on_time_owes_nothing() -> None:
    order = _order(OrderStatus.CONFIRMED)
    order.take_back(datetime(2026, 12, 10, 18, 0, tzinfo=UTC), late_fee_per_day=Decimal("1"))
    assert order.late_fee is None


@pytest.mark.parametrize(
    ("status", "move"),
    [
        (OrderStatus.RETURNED, "cancel"),
        (OrderStatus.CANCELLED, "hand_over"),
        (OrderStatus.PENDING, "take_back"),
    ],
)
def test_orders_move_only_along_their_lifecycle(status: OrderStatus, move: str) -> None:
    order = _order(status)
    moves = {
        "cancel": lambda: order.cancel(NOW),
        "hand_over": lambda: order.hand_over(NOW),
        "take_back": lambda: order.take_back(NOW, late_fee_per_day=Decimal("0")),
    }
    with pytest.raises(ConflictError) as refused:
        moves[move]()
    assert refused.value.code == "INVALID_STATUS_TRANSITION"
    assert order.status is status


def test_readers_may_withdraw_only_before_hand_over() -> None:
    waiting = _order()
    waiting.withdraw(NOW)
    assert (waiting.status, waiting.cancelled_at) == (OrderStatus.CANCELLED, NOW)
    handed_over = _order(OrderStatus.CONFIRMED)
    with pytest.raises(ConflictError):
        handed_over.withdraw(NOW)
    assert handed_over.status is OrderStatus.CONFIRMED


def test_a_notice_is_retried_with_growing_delays_then_given_up() -> None:
    notice = Notification(status=NotificationStatus.PENDING, attempts=0)
    delays = []
    for _ in range(MAX_ATTEMPTS - 1):
        assert notice.record_failed_attempt("SMTP down", NOW) is False
        delays.append(notice.next_attempt_at - NOW)
    assert delays == sorted(delays)
    assert delays[1] == 2 * delays[0]
    assert notice.record_failed_attempt("SMTP down", NOW) is True
    assert (notice.status, notice.last_error) == (NotificationStatus.FAILED, "SMTP down")


def test_only_an_active_reservation_can_be_fulfilled_or_cancelled() -> None:
    reservation = AdvanceReservation(status=ReservationStatus.ACTIVE)
    reservation.fulfil()
    with pytest.raises(ConflictError) as refused:
        reservation.cancel()
    assert refused.value.code == "RESERVATION_NOT_ACTIVE"
    assert reservation.status is ReservationStatus.FULFILLED
