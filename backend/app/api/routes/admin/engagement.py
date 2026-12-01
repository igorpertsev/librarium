"""/admin routes of Reader Engagement: review moderation and reading challenges."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies import (
    PaginationDep,
    SessionDep,
    StaffUser,
)
from app.api.routes.challenges import challenge_read
from app.models.enums import (
    ReviewStatus,
)
from app.schemas.challenge import (
    ChallengeCreate,
    ChallengeParticipant,
    ChallengeRead,
    ChallengeUpdate,
)
from app.schemas.common import error_responses
from app.schemas.review import (
    ModerateReview,
    ModerationReviewPage,
    ModerationReviewRead,
    ReviewRead,
)
from app.services import (
    challenges,
    reviews,
)

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get(
    "/reviews",
    response_model=ModerationReviewPage,
    responses=error_responses(422),
    description="Reviews by status (default: waiting for moderation), oldest first.",
)
async def admin_list_reviews(
    session: SessionDep,
    pagination: PaginationDep,
    review_status: Annotated[ReviewStatus, Query(alias="status")] = ReviewStatus.PENDING,
) -> ModerationReviewPage:
    items, total = await reviews.for_moderation(
        session, review_status, page=pagination.page, page_size=pagination.page_size
    )
    return ModerationReviewPage(
        items=[
            ModerationReviewRead(
                id=item.review.id,
                rating=item.review.rating,
                text=item.review.text,
                status=item.review.status,
                created_at=item.review.created_at,
                updated_at=item.review.updated_at,
                book_id=item.review.book_id,
                book_title=item.book_title,
                reader_name=item.reader_name,
                reader_email=item.reader_email,
            )
            for item in items
        ],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.patch(
    "/reviews/{review_id}",
    response_model=ReviewRead,
    responses=error_responses(404, 422),
    description="Publish or reject a review.",
)
async def admin_moderate_review(
    review_id: uuid.UUID, body: ModerateReview, session: SessionDep
) -> ReviewRead:
    return ReviewRead.model_validate(await reviews.moderate(session, review_id, body.status))


@router.delete(
    "/reviews/{review_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(404, 422),
)
async def admin_delete_review(review_id: uuid.UUID, session: SessionDep) -> Response:
    await reviews.delete(session, review_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/challenges", response_model=list[ChallengeRead])
async def admin_list_challenges(_: StaffUser, session: SessionDep) -> list[ChallengeRead]:
    """Every challenge, newest first, with how many take part and reached the goal."""
    return [challenge_read(v) for v in await challenges.everything(session)]


@router.post(
    "/challenges",
    response_model=ChallengeRead,
    status_code=201,
    responses=error_responses(422),
)
async def admin_create_challenge(
    body: ChallengeCreate, _: StaffUser, session: SessionDep
) -> ChallengeRead:
    return challenge_read(await challenges.create(session, body.model_dump()))


@router.patch(
    "/challenges/{challenge_id}",
    response_model=ChallengeRead,
    responses=error_responses(404, 409, 422),
)
async def admin_update_challenge(
    challenge_id: uuid.UUID, body: ChallengeUpdate, _: StaffUser, session: SessionDep
) -> ChallengeRead:
    return challenge_read(await challenges.update(session, challenge_id, body.changes()))


@router.delete(
    "/challenges/{challenge_id}",
    status_code=204,
    response_class=Response,
    responses=error_responses(404),
)
async def admin_delete_challenge(
    challenge_id: uuid.UUID, _: StaffUser, session: SessionDep
) -> Response:
    """Remove a challenge and who took part (the reading logs stay)."""
    await challenges.remove(session, challenge_id)
    return Response(status_code=204)


@router.get(
    "/challenges/{challenge_id}/participants",
    response_model=list[ChallengeParticipant],
    responses=error_responses(404),
)
async def admin_challenge_participants(
    challenge_id: uuid.UUID, _: StaffUser, session: SessionDep
) -> list[ChallengeParticipant]:
    """Who takes part and how far they are, most books first (to hand out prizes)."""
    found = await challenges.participants(session, challenge_id)
    return [ChallengeParticipant.model_validate(p, from_attributes=True) for p in found]
