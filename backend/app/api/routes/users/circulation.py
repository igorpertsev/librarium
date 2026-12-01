"""/users routes of Circulation: holds, advance reservations, the calendar link."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Response, status

from app.api.dependencies import CurrentUser, SessionDep, SettingsDep
from app.schemas.common import error_responses
from app.schemas.hold import HeldBookRead
from app.schemas.reservation import ReservationCreate, ReservationRead
from app.schemas.user import (
    CalendarLink,
)
from app.services import (
    calendar,
    holds,
    reservations,
)

router = APIRouter(prefix="/users")


@router.get(
    "/me/holds",
    response_model=list[HeldBookRead],
    responses=error_responses(401),
    description="Books held for the reader after they waited for them, until held_until. The "
    "reader can add the held copy to the cart; nobody else can.",
)
async def my_holds(user: CurrentUser, session: SessionDep) -> list[HeldBookRead]:
    found = await holds.list_for(session, user, datetime.now(UTC))
    return [HeldBookRead(book=item.book, held_until=item.held_until) for item in found]


@router.delete(
    "/me/holds/{book_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 422),
    description="Give up a held book: it goes to the next reader in line.",
)
async def release_hold(book_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Response:
    await holds.release(session, user, book_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/me/calendar",
    response_model=CalendarLink,
    responses=error_responses(401),
    description="A new secret link to the reader's calendar feed (due dates, pickups, holds, "
    "reservations); an earlier link stops working.",
)
async def new_calendar_link(
    user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> CalendarLink:
    return CalendarLink(url=await calendar.new_link(session, settings, user))


@router.delete(
    "/me/calendar",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401),
)
async def remove_calendar_link(user: CurrentUser, session: SessionDep) -> Response:
    """Turn the calendar feed off (its link stops working)."""
    await calendar.remove_link(session, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me/reservations",
    response_model=list[ReservationRead],
    responses=error_responses(401),
    description="Books the reader reserved for a date, soonest first.",
)
async def my_reservations(user: CurrentUser, session: SessionDep) -> list[ReservationRead]:
    found = await reservations.list_for(session, user)
    return [ReservationRead.model_validate(item, from_attributes=True) for item in found]


@router.post(
    "/me/reservations",
    status_code=status.HTTP_201_CREATED,
    response_model=ReservationRead,
    responses=error_responses(400, 401, 404, 409, 422),
    description="Reserve a title for a day from tomorrow to 90 days ahead. A copy that can be "
    "free then is set aside; on the day it is held for the reader, who gets an email. 409 "
    "NO_COPY_FOR_DATE, ALREADY_RESERVED or TOO_MANY_RESERVATIONS (5 at a time).",
)
async def reserve_ahead(
    body: ReservationCreate, user: CurrentUser, session: SessionDep
) -> ReservationRead:
    created = await reservations.create(session, user, body.book_id, body.starts_on)
    return ReservationRead.model_validate(created, from_attributes=True)


@router.delete(
    "/me/reservations/{reservation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 404, 422),
)
async def cancel_reservation(
    reservation_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> Response:
    await reservations.cancel(session, user, reservation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
