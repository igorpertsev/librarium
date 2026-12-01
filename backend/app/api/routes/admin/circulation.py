"""/admin routes of Circulation: orders, the scan desk, pickup points, reservations."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies import (
    ADMIN_ONLY,
    PaginationDep,
    SessionDep,
)
from app.models.enums import (
    OrderStatus,
)
from app.repositories import orders as orders_repo
from app.schemas.book import (
    DeskCopyRead,
)
from app.schemas.common import error_responses
from app.schemas.order import (
    LateFeeSettlement,
    OrderDueDateUpdate,
    OrderPage,
    OrderRead,
    OrderStatusUpdate,
)
from app.schemas.pickup import PickupPointCreate, PickupPointRead, PickupPointUpdate
from app.schemas.reservation import UpcomingReservationRead
from app.services import (
    desk,
    pickup,
    reservations,
)
from app.services import orders as orders_service

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get("/orders", response_model=OrderPage, responses=error_responses(422))
async def admin_list_orders(
    session: SessionDep,
    pagination: PaginationDep,
    order_status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    user_id: uuid.UUID | None = None,
) -> OrderPage:
    orders, total = await orders_repo.list_orders(
        session,
        user_id=user_id,
        status=order_status,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return OrderPage(
        items=[OrderRead.model_validate(o) for o in orders],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.get(
    "/copies/{book_id}/desk",
    response_model=DeskCopyRead,
    responses=error_responses(404, 422),
    description="For the scan desk: a copy and where it stands - the active order it is in "
    "(waiting to be handed over, or out on loan) and whom it is held for.",
)
async def admin_copy_at_desk(book_id: uuid.UUID, session: SessionDep) -> DeskCopyRead:
    return DeskCopyRead.model_validate(
        await desk.copy_at_desk(session, book_id), from_attributes=True
    )


@router.get("/orders/{order_id}", response_model=OrderRead, responses=error_responses(404, 422))
async def admin_get_order(order_id: uuid.UUID, session: SessionDep) -> OrderRead:
    return OrderRead.model_validate(await orders_service.get_order(session, order_id))


@router.patch(
    "/orders/{order_id}/status",
    response_model=OrderRead,
    responses=error_responses(404, 409, 422),
    description="Allowed transitions: pending → confirmed | cancelled, confirmed → returned. "
    "Returned and cancelled orders release their books.",
)
async def admin_change_order_status(
    order_id: uuid.UUID, body: OrderStatusUpdate, session: SessionDep
) -> OrderRead:
    order = await orders_service.change_status(session, order_id, body.status)
    return OrderRead.model_validate(order)


@router.patch(
    "/orders/{order_id}/due-date",
    response_model=OrderRead,
    responses=error_responses(400, 404, 409, 422),
)
async def admin_change_order_due_date(
    order_id: uuid.UUID, body: OrderDueDateUpdate, session: SessionDep
) -> OrderRead:
    order = await orders_service.change_due_date(session, order_id, body.due_date)
    return OrderRead.model_validate(order)


@router.patch(
    "/orders/{order_id}/late-fee",
    response_model=OrderRead,
    responses=error_responses(404, 409, 422),
    description="Record that the late fee was paid, or waive it (409 NO_LATE_FEE without one).",
)
async def admin_settle_late_fee(
    order_id: uuid.UUID, body: LateFeeSettlement, session: SessionDep
) -> OrderRead:
    order = await orders_service.settle_late_fee(session, order_id, waive=body.action == "waived")
    return OrderRead.model_validate(order)


@router.get("/pickup-points", response_model=list[PickupPointRead])
async def admin_list_pickup_points(session: SessionDep) -> list[PickupPointRead]:
    """Every pickup point, active ones first."""
    return [PickupPointRead.model_validate(p) for p in await pickup.list_all(session)]


@router.post(
    "/pickup-points",
    status_code=status.HTTP_201_CREATED,
    response_model=PickupPointRead,
    responses=error_responses(422),
    dependencies=ADMIN_ONLY,
)
async def admin_create_pickup_point(
    body: PickupPointCreate, session: SessionDep
) -> PickupPointRead:
    return PickupPointRead.model_validate(await pickup.create(session, body))


@router.patch(
    "/pickup-points/{point_id}",
    response_model=PickupPointRead,
    responses=error_responses(404, 422),
    dependencies=ADMIN_ONLY,
)
async def admin_update_pickup_point(
    point_id: uuid.UUID, body: PickupPointUpdate, session: SessionDep
) -> PickupPointRead:
    return PickupPointRead.model_validate(await pickup.update(session, point_id, body))


@router.delete(
    "/pickup-points/{point_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(404, 409, 422),
    dependencies=ADMIN_ONLY,
)
async def admin_delete_pickup_point(point_id: uuid.UUID, session: SessionDep) -> Response:
    """Only points no order used; switch the others off (active = false)."""
    await pickup.delete(session, point_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/reservations", response_model=list[UpcomingReservationRead])
async def admin_upcoming_reservations(session: SessionDep) -> list[UpcomingReservationRead]:
    """Titles readers reserved for a date that has not come yet (or whose copy is late)."""
    return [
        UpcomingReservationRead.model_validate(item, from_attributes=True)
        for item in await reservations.upcoming(session)
    ]
