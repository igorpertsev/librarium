"""/admin routes of Library Policy: the library's rules."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import (
    ADMIN_ONLY,
    SessionDep,
    StaffUser,
)
from app.core.exceptions import ConflictError
from app.schemas.common import error_responses
from app.schemas.library_settings import LibrarySettingsRead, LibrarySettingsUpdate
from app.services import library_settings as settings_service

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get("/settings", response_model=LibrarySettingsRead)
async def admin_get_settings(session: SessionDep) -> LibrarySettingsRead:
    return LibrarySettingsRead.model_validate(await settings_service.get_library_settings(session))


@router.patch(
    "/settings",
    response_model=LibrarySettingsRead,
    responses=error_responses(409, 422),
    dependencies=ADMIN_ONLY,
)
async def admin_update_settings(
    body: LibrarySettingsUpdate, user: StaffUser, session: SessionDep
) -> LibrarySettingsRead:
    # Requiring two-step sign-in for staff would otherwise lock this administrator out.
    if body.require_staff_mfa and not user.mfa_enabled:
        raise ConflictError(
            "Turn on two-step sign-in for yourself first", code="MFA_SETUP_REQUIRED_FIRST"
        )
    row = await settings_service.update_library_settings(session, body)
    return LibrarySettingsRead.model_validate(row)
