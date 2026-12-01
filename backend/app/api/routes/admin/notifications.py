"""/admin routes of Notifications: remind a reader now."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from app.api.dependencies import (
    SessionDep,
)
from app.schemas.common import error_responses
from app.schemas.order import (
    ReminderQueued,
)
from app.services import (
    notifications,
)

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.post(
    "/orders/{order_id}/remind",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReminderQueued,
    responses=error_responses(404, 409, 422),
    description="Emails the customer a reminder (overdue, or due soon) with the next notifier "
    "run. Only for borrowed orders, at most once per 24 hours (409 REMINDER_RECENTLY_SENT).",
)
async def admin_remind_customer(order_id: uuid.UUID, session: SessionDep) -> ReminderQueued:
    notification = await notifications.remind_customer(session, order_id)
    return ReminderQueued(kind=notification.kind, queued_at=notification.created_at)
