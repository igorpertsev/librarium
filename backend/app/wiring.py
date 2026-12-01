"""Composition root: connects bounded contexts that must not import each other.

Every entry point calls ``wire()`` once at start-up (``create_app()`` and ``app.cli.main()``).
It is idempotent. Until it has run, publishing a domain event, asking the catalogue about
availability or exporting a reader's data raises instead of silently doing nothing.
"""

from __future__ import annotations

from app.core import personal_data
from app.events import subscriptions
from app.repositories import availability
from app.repositories import books as books_repo
from app.services import borrower_records, family, notifications, purchases, reader_activity


def wire() -> None:
    # Catalog asks Circulation whether copies can be lent through its Availability port.
    books_repo.use_availability(availability)
    # Contexts react to each other's domain events.
    subscriptions.register()
    # Who keeps personal data about a reader, in erasure order: Circulation first (it hands
    # held copies to the next reader), Engagement before Members (reading-log entries of
    # children), Notifications last (erasing earlier parts may queue notices to others).
    for holder in (
        borrower_records.HOLDER,
        reader_activity.HOLDER,
        family.HOLDER,
        purchases.HOLDER,
        notifications.HOLDER,
    ):
        personal_data.register(holder)
