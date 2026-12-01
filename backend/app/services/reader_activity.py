"""What Reader Engagement keeps about a reader, for the account download and deletion: the
reading list, the reading log (also for their children), reviews and challenge entries."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.personal_data import PersonalDataHolder, Sections
from app.models import (
    Book,
    Challenge,
    ChallengeEntry,
    ReadingListEntry,
    ReadingLogEntry,
    Review,
    User,
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def export(session: AsyncSession, user: User) -> Sections:
    saved = (
        await session.execute(
            select(Book.title, Book.author, ReadingListEntry.created_at)
            .join(Book, Book.id == ReadingListEntry.book_id)
            .where(ReadingListEntry.user_id == user.id)
        )
    ).all()
    finished = (
        await session.execute(
            select(Book.title, Book.author, ReadingLogEntry.finished_on)
            .join(Book, Book.id == ReadingLogEntry.book_id)
            .where(ReadingLogEntry.user_id == user.id)
            .order_by(ReadingLogEntry.finished_on)
        )
    ).all()
    reviews = (
        await session.execute(
            select(Book.title, Review.rating, Review.text, Review.status, Review.created_at)
            .join(Book, Book.id == Review.book_id)
            .where(Review.user_id == user.id)
        )
    ).all()
    challenges = (
        await session.execute(
            select(Challenge.name_en, ChallengeEntry.joined_at, ChallengeEntry.child_id)
            .join(Challenge, Challenge.id == ChallengeEntry.challenge_id)
            .where(ChallengeEntry.user_id == user.id)
            .order_by(ChallengeEntry.joined_at)
        )
    ).all()
    return {
        "want_to_read": [
            {"title": title, "author": author, "since": _iso(since)}
            for title, author, since in saved
        ],
        "reading_log": [
            {"title": title, "author": author, "finished_on": day.isoformat()}
            for title, author, day in finished
        ],
        "reviews": [
            {
                "title": title,
                "rating": rating,
                "text": text,
                "status": review_status.value,
                "written_at": _iso(written),
            }
            for title, rating, text, review_status, written in reviews
        ],
        "challenges": [
            {"challenge": name, "joined_at": _iso(joined), "for_a_child": child is not None}
            for name, joined, child in challenges
        ],
    }


async def erase(session: AsyncSession, user: User) -> None:
    for table in (ReadingListEntry, ReadingLogEntry, Review, ChallengeEntry):
        await session.execute(delete(table).where(table.user_id == user.id))


HOLDER = PersonalDataHolder(
    context="Engagement",
    tables=frozenset(
        {"reading_list_entries", "reading_log_entries", "reviews", "challenge_entries"}
    ),
    export=export,
    erase=erase,
)
