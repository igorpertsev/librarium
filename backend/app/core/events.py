"""In-process domain events.

A context announces something that happened by publishing an event; other contexts react in
handlers. Handlers run at once, in the publisher's database session and transaction, in the order
they were subscribed. A reaction therefore commits or rolls back together with the change that
caused it, exactly as a direct call would, but the publisher no longer imports the contexts that
react to it. That is what keeps the dependencies between contexts free of cycles.

Subscriptions are listed in one place, ``app.events.subscriptions``, and wired by
``app.wiring.wire()``, which every entry point calls at start-up (``create_app()`` and
``app.cli.main()``). Publishing before that raises instead of silently skipping the reactions.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession


class DomainEvent:
    """Something that happened, named in the past tense. Subclasses are frozen dataclasses."""

    __slots__ = ()


_Handler = Callable[[AsyncSession, Any], Awaitable[None]]

_handlers: defaultdict[type[DomainEvent], list[_Handler]] = defaultdict(list)
_wired = False


def subscribe[E: DomainEvent](
    event_type: type[E], handler: Callable[[AsyncSession, E], Awaitable[None]]
) -> None:
    """Run ``handler`` whenever an event of exactly ``event_type`` is published (once per pair)."""
    if handler not in _handlers[event_type]:
        _handlers[event_type].append(handler)


def mark_wired() -> None:
    """Called by ``app.events.subscriptions.register()`` once every subscription is in place."""
    global _wired  # noqa: PLW0603 - one registry per process
    _wired = True


def handlers_for(event_type: type[DomainEvent]) -> list[_Handler]:
    return list(_handlers.get(event_type, ()))


async def publish(session: AsyncSession, event: DomainEvent) -> None:
    """Run every handler of ``event`` in the caller's session; the caller commits."""
    if not _wired:
        raise RuntimeError(
            "Domain event handlers are not wired: call app.wiring.wire() when the process starts"
        )
    for handler in _handlers.get(type(event), ()):
        await handler(session, event)
