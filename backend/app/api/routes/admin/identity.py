"""/admin routes of Identity & Access: staff manage users and roles."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import (
    ADMIN_ONLY,
    AdminUser,
    PaginationDep,
    SessionDep,
)
from app.schemas.common import error_responses
from app.schemas.user import AdminUserPage, AdminUserUpdate, UserRead
from app.services import users as users_service

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get("/users", response_model=AdminUserPage, responses=error_responses(422))
async def admin_list_users(
    session: SessionDep,
    pagination: PaginationDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> AdminUserPage:
    items, total = await users_service.list_users_with_loans(
        session, q=q.strip() if q else None, page=pagination.page, page_size=pagination.page_size
    )
    return AdminUserPage(
        items=items, total=total, page=pagination.page, page_size=pagination.page_size
    )


@router.patch(
    "/users/{user_id}",
    response_model=UserRead,
    responses=error_responses(404, 409, 422),
    dependencies=ADMIN_ONLY,
)
async def admin_update_user(
    user_id: uuid.UUID, body: AdminUserUpdate, admin: AdminUser, session: SessionDep
) -> UserRead:
    user = await users_service.admin_update_user(session, admin, user_id, body)
    return UserRead.model_validate(user)
