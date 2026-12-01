"""/users routes of Reader Engagement: reading log, recommendations, next in series."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.api.dependencies import ChildQuery, CurrentUser, SessionDep
from app.schemas.book import BookRead
from app.schemas.common import error_responses
from app.schemas.reading_log import MarkFinished, ReadingLogRead
from app.services import (
    reading_log,
    recommendations,
    series_reading,
)

router = APIRouter(prefix="/users")


@router.get(
    "/me/next-in-series",
    response_model=list[BookRead],
    responses=error_responses(401),
    description="For each series the reader has borrowed from, the first volume after the "
    "furthest one they borrowed that they have not borrowed yet.",
)
async def my_next_in_series(user: CurrentUser, session: SessionDep) -> list[BookRead]:
    return await series_reading.next_for_reader(session, user)


@router.get(
    "/me/recommendations",
    response_model=list[BookRead],
    responses=error_responses(401),
    description="Up to 8 titles the reader has not borrowed or saved, ranked by the tags of the "
    "titles they borrowed and saved.",
)
async def my_recommendations(user: CurrentUser, session: SessionDep) -> list[BookRead]:
    return await recommendations.for_reader(session, user.id)


@router.get(
    "/me/reading-log",
    response_model=ReadingLogRead,
    responses=error_responses(401),
    description="Titles the reader has finished (newest first), counts, badges and borrowed "
    "titles not logged yet.",
)
async def my_reading_log(
    user: CurrentUser, session: SessionDep, child: ChildQuery = None
) -> ReadingLogRead:
    log = await reading_log.reading_log(session, user, child)
    return ReadingLogRead.model_validate(log, from_attributes=True)


@router.put(
    "/me/reading-log/{book_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(400, 401, 404, 422),
    description="Log the title as finished (finished_on defaults to today; not in the future).",
)
async def mark_finished(
    book_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    body: MarkFinished | None = None,
    child: ChildQuery = None,
) -> Response:
    await reading_log.mark_read(session, user, book_id, body.finished_on if body else None, child)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/me/reading-log/{book_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 422),
)
async def unmark_finished(
    book_id: uuid.UUID, user: CurrentUser, session: SessionDep, child: ChildQuery = None
) -> Response:
    await reading_log.unmark(session, user, book_id, child)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
