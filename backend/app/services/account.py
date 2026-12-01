"""A reader's own data: download everything stored about them, or delete the account.

Every context that keeps data about the reader registers a holder (``app.core.personal_data``)
that exports and erases its part; this module asks them all and handles Identity's own data:
the profile, sessions and sign-in methods. Deleting keeps the orders (the library's lending
records) without the reader's name and contacts, and anonymises the user row instead of
removing it, because orders reference it.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import personal_data
from app.core.exceptions import BadRequestError, ConflictError
from app.core.personal_data import DELETED_NAME, anonymous_email
from app.core.security import hash_password, verify_password
from app.models import Passkey, RefreshToken, User, UserIdentity
from app.models.enums import UserRole

__all__ = ["DELETED_NAME", "IDENTITY_TABLES", "delete_account", "export_data"]

# Identity's own tables with the reader's data (the users row itself is anonymised).
IDENTITY_TABLES = frozenset({"users", "refresh_tokens", "user_identities", "passkeys"})

# Order of the sections in the download; sections a new holder adds come after these.
SECTION_ORDER = (
    "exported_at",
    "profile",
    "orders",
    "waiting_list",
    "want_to_read",
    "children",
    "purchase_votes",
    "reading_log",
    "reservations",
    "reviews",
    "challenges",
    "emails",
    "devices",
    "sessions",
    "sign_in",
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def _identity_sections(session: AsyncSession, user: User) -> dict[str, Any]:
    tokens = (
        await session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id))
    ).all()
    linked = (
        await session.scalars(select(UserIdentity).where(UserIdentity.user_id == user.id))
    ).all()
    passkeys = (await session.scalars(select(Passkey).where(Passkey.user_id == user.id))).all()
    return {
        "profile": {
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role.value,
            "registered_at": _iso(user.created_at),
            "whatsapp": user.whatsapp,
            "telegram": user.telegram,
            "instagram": user.instagram,
            "phone": user.phone,
            "preferred_contact_method": (
                user.preferred_contact_method.value if user.preferred_contact_method else None
            ),
            "preferred_language": user.preferred_language.value
            if user.preferred_language
            else None,
        },
        "sessions": [
            {
                "signed_in_at": _iso(token.created_at),
                "expires_at": _iso(token.expires_at),
                "revoked_at": _iso(token.revoked_at),
                "browser": token.user_agent,
                "ip_address": token.ip_address,
            }
            for token in tokens
        ],
        "sign_in": {
            "linked_accounts": [
                {"provider": link.provider, "email": link.email, "linked_at": _iso(link.created_at)}
                for link in linked
            ],
            "passkeys": [
                {
                    "name": key.name,
                    "added_at": _iso(key.created_at),
                    "last_used_at": _iso(key.last_used_at),
                }
                for key in passkeys
            ],
        },
    }


async def export_data(session: AsyncSession, user: User) -> dict[str, Any]:
    sections: dict[str, Any] = {"exported_at": datetime.now(UTC).isoformat()}
    sections.update(await _identity_sections(session, user))
    for holder in personal_data.holders():
        sections.update(await holder.export(session, user))
    order = {name: index for index, name in enumerate(SECTION_ORDER)}
    return dict(sorted(sections.items(), key=lambda item: order.get(item[0], len(order))))


async def delete_account(session: AsyncSession, user: User, password: str) -> None:
    if not await verify_password(user.password_hash, password):
        raise BadRequestError("Current password is incorrect", code="INVALID_CURRENT_PASSWORD")
    if user.role is not UserRole.CUSTOMER:
        raise ConflictError(
            "Library staff cannot delete their own account; ask an administrator",
            code="ADMIN_ACCOUNT",
        )
    holders = personal_data.holders()
    for holder in holders:
        if holder.check_erasable is not None:
            await holder.check_erasable(session, user)

    for holder in holders:
        await holder.erase(session, user)
    for table in (RefreshToken, UserIdentity, Passkey):
        await session.execute(delete(table).where(table.user_id == user.id))
    user.email = anonymous_email(user.id)
    user.full_name = DELETED_NAME
    user.whatsapp = user.telegram = user.instagram = user.phone = None
    user.telegram_chat_id = None
    user.telegram_link_code = None
    user.telegram_link_expires_at = None
    user.calendar_token_hash = None  # the private calendar link stops working
    user.mfa_secret = user.mfa_pending_secret = None
    user.mfa_enabled_at = None
    user.mfa_last_step = None
    user.mfa_recovery_hashes = []
    user.preferred_contact_method = None
    user.preferred_language = None
    user.password_hash = await hash_password(secrets.token_urlsafe(32))  # nobody knows it
    user.is_active = False
    await session.commit()
