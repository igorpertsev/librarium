"""Composition root: connects bounded contexts that must not import each other.

Every entry point calls ``wire()`` once at start-up (``create_app()`` and ``app.cli.main()``).
It is idempotent. Until it has run, publishing a domain event or asking the catalogue about
availability raises instead of silently doing nothing.
"""

from __future__ import annotations

from app.events import subscriptions
from app.repositories import availability
from app.repositories import books as books_repo


def wire() -> None:
    # Catalog asks Circulation whether copies can be lent through its Availability port.
    books_repo.use_availability(availability)
    # Contexts react to each other's domain events.
    subscriptions.register()
