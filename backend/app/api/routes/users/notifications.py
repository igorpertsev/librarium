"""/users routes of Notifications: the bell, Telegram and push alerts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from app.api.dependencies import CurrentUser, SessionDep, SettingsDep
from app.schemas.common import error_responses
from app.schemas.inbox import Inbox, MarkRead
from app.schemas.push import PushSubscriptionCreate
from app.schemas.user import (
    TelegramLink,
)
from app.services import (
    inbox,
    telegram,
    web_push,
)

router = APIRouter(prefix="/users")


@router.post(
    "/me/telegram/link",
    response_model=TelegramLink,
    responses=error_responses(401, 409),
    description="A one-time link that opens the library's Telegram bot; pressing Start there "
    "connects the chat (15 minutes). 409 TELEGRAM_NOT_CONFIGURED without a bot.",
)
async def link_telegram(
    user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> TelegramLink:
    url, expires = await telegram.start_link(session, settings, user)
    return TelegramLink(url=url, expires_at=expires)


@router.delete(
    "/me/telegram",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401),
)
async def unlink_telegram(user: CurrentUser, session: SessionDep) -> Response:
    """Stop sending notifications to Telegram."""
    await telegram.unlink(session, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/me/push-subscriptions",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 409, 422),
    description="Notifications on this device (Web Push): the browser's subscription. "
    "409 PUSH_NOT_CONFIGURED when the library has no push keys.",
)
async def add_push_subscription(
    body: PushSubscriptionCreate,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    await web_push.subscribe(
        session,
        settings,
        user,
        endpoint=body.endpoint,
        p256dh=body.keys.p256dh,
        auth=body.keys.auth,
        user_agent=request.headers.get("user-agent"),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/me/push-subscriptions",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 422),
)
async def remove_push_subscription(
    user: CurrentUser,
    session: SessionDep,
    endpoint: Annotated[str, Query(max_length=2048, description="The subscription's endpoint")],
) -> Response:
    """No more notifications on that device."""
    await web_push.unsubscribe(session, user, endpoint)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me/notifications",
    response_model=Inbox,
    responses=error_responses(401),
    description="The reader's latest news (up to 30 from the last 60 days), newest first, and "
    "how many are unread. The same events as the emails, even when an email could not be sent.",
)
async def my_notifications(user: CurrentUser, session: SessionDep) -> Inbox:
    return await inbox.inbox(session, user)


@router.post(
    "/me/notifications/read",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 422),
)
async def mark_notifications_read(
    user: CurrentUser, session: SessionDep, body: MarkRead | None = None
) -> Response:
    await inbox.mark_read(session, user, body.ids if body else None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
