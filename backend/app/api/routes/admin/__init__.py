"""The library staff's API under /admin, one router module per bounded context.

Every route requires library staff (librarian or administrator), checked server-side; routes
with ``ADMIN_ONLY`` require an administrator. Changes are recorded in the activity log
(``audit_trail``). URLs are the same as before the split; each module owns one context's routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import audit_trail
from app.api.routes.admin import (
    acquisitions,
    catalog,
    circulation,
    curation,
    engagement,
    identity,
    inventory,
    notifications,
    policy,
    reporting,
)
from app.schemas.common import error_responses

# Each module declares the /admin prefix itself, so route templates (which the activity log
# stores and reads the record type from) stay "/admin/books/{book_id}" and the like.
router = APIRouter(
    tags=["admin"],
    dependencies=[Depends(audit_trail)],
    responses=error_responses(401, 403),
)

for part in (
    catalog,
    identity,
    circulation,
    notifications,
    reporting,
    policy,
    engagement,
    inventory,
    acquisitions,
    curation,
):
    router.include_router(part.router)
