"""/admin routes of Acquisitions: readers' suggestions."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import (
    SessionDep,
    StaffUser,
)
from app.models.enums import (
    PurchaseStatus,
)
from app.schemas.common import error_responses
from app.schemas.purchase import PurchaseRequestRead, PurchaseRequestUpdate
from app.services import (
    purchases,
)

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get("/purchase-requests", response_model=list[PurchaseRequestRead])
async def admin_list_purchase_requests(
    user: StaffUser,
    session: SessionDep,
    status_: Annotated[list[PurchaseStatus] | None, Query(alias="status")] = None,
) -> list[PurchaseRequestRead]:
    """Readers' suggestions, most votes first (default: every status)."""
    found = await purchases.list_requests(session, user, tuple(status_) if status_ else None)
    return [PurchaseRequestRead.model_validate(r, from_attributes=True) for r in found]


@router.patch(
    "/purchase-requests/{request_id}",
    response_model=PurchaseRequestRead,
    responses=error_responses(404, 409, 422),
    description="Mark a suggestion ordered, added or declined, with an optional note for "
    'readers. "added" needs the book in the catalogue (same ISBN, or title and author; 409 '
    "BOOK_NOT_IN_CATALOGUE) and emails everyone who voted.",
)
async def admin_update_purchase_request(
    request_id: uuid.UUID, body: PurchaseRequestUpdate, user: StaffUser, session: SessionDep
) -> PurchaseRequestRead:
    view = await purchases.update(
        session,
        user,
        request_id,
        status=body.status,
        librarian_note=body.librarian_note,
        note_given="librarian_note" in body.model_fields_set,
    )
    return PurchaseRequestRead.model_validate(view, from_attributes=True)
