"""/users routes of Members & Family: children."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.api.dependencies import CurrentUser, SessionDep
from app.schemas.common import error_responses
from app.schemas.family import ChildCreate, ChildRead, ChildUpdate
from app.services import (
    family,
)

router = APIRouter(prefix="/users")


# A child profile of the account ("?child=<id>"); without it, the reader themselves.
@router.get("/me/children", response_model=list[ChildRead], responses=error_responses(401))
async def my_children(user: CurrentUser, session: SessionDep) -> list[ChildRead]:
    return [ChildRead.model_validate(c) for c in await family.list_children(session, user)]


@router.post(
    "/me/children",
    status_code=status.HTTP_201_CREATED,
    response_model=ChildRead,
    responses=error_responses(401, 409, 422),
    description="Add a child profile (up to 6): they get their own reading log and badges, and "
    "orders can say they are for them.",
)
async def add_child(body: ChildCreate, user: CurrentUser, session: SessionDep) -> ChildRead:
    child = await family.add_child(session, user, name=body.name, birth_year=body.birth_year)
    return ChildRead.model_validate(child)


@router.patch(
    "/me/children/{child_id}",
    response_model=ChildRead,
    responses=error_responses(401, 404, 422),
)
async def update_child(
    child_id: uuid.UUID, body: ChildUpdate, user: CurrentUser, session: SessionDep
) -> ChildRead:
    return ChildRead.model_validate(
        await family.update_child(session, user, child_id, body.changes())
    )


@router.delete(
    "/me/children/{child_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 404, 422),
)
async def remove_child(child_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Response:
    """Their reading log goes too; orders keep the name they were placed for."""
    await family.remove_child(session, user, child_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
