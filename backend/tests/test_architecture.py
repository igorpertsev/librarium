"""Architecture rules that can be checked mechanically (see architecture-rules.md).

R1: every service, repository and event module belongs to one bounded context.
R2: a context queries only its own tables; Reporting may read any (read-only).
R3: contexts depend on each other without cycles. When a context must make another one act, it
    publishes a domain event (app/events/) instead of calling it; when it needs to know
    something from a context downstream of it, it declares a port that the other context
    implements (e.g. Catalog's ``Availability``). ``app.wiring`` and ``app.events.subscriptions``
    connect both sides and are the only modules allowed to import both.
"""

from __future__ import annotations

import ast
import importlib
import inspect
from collections import defaultdict
from pathlib import Path

import app
from app.core import events, personal_data
from app.core.events import DomainEvent
from app.models import Base
from app.services import account
from app.wiring import wire

APP = Path(app.__file__).parent

# The context table of architecture-rules.md (R1). Add a new module here and there.
CONTEXTS: dict[str, dict[str, set[str]]] = {
    "Circulation": {
        "services": {
            "cart",
            "orders",
            "holds",
            "waitlist",
            "reservations",
            "pickup",
            "calendar",
            "desk",
            "borrower_records",
        },
        "repositories": {"orders", "availability", "loans"},
        "events": {"circulation"},
    },
    "Catalog": {
        "services": {
            "catalog",
            "books",
            "book_import",
            "duplicates",
            "covers",
            "translations",
            "translation_lookup",
            "tag_suggestions",
            "openlibrary",
            "media_storage",
        },
        "repositories": {"books"},
        "events": {"catalog"},
    },
    "Inventory": {"services": {"stocktaking"}},
    "Identity": {
        "services": {"auth", "mfa", "passkeys", "oauth", "password_reset", "account", "users"},
        "repositories": {"users"},
    },
    "Members": {"services": {"family"}},
    "Policy": {"services": {"library_settings"}, "repositories": {"library_settings"}},
    "Notifications": {"services": {"notifications", "inbox", "telegram", "web_push"}},
    "Engagement": {
        "services": {
            "reading_list",
            "reading_log",
            "reviews",
            "challenges",
            "recommendations",
            "series_reading",
            "reader_activity",
        }
    },
    "Curation": {"services": {"collections"}},
    "Acquisitions": {"services": {"purchases"}, "events": {"acquisitions"}},
    "Reporting": {"services": {"reports", "audit", "integration_check"}},
}

# Tables (model classes) by owning context. User and Book are the shared kernel (R4): every
# context may use their identity, so they create no dependency.
MODELS: dict[str, set[str]] = {
    "Circulation": {
        "Cart",
        "CartItem",
        "Order",
        "OrderItem",
        "BookHold",
        "WaitlistEntry",
        "AdvanceReservation",
        "PickupPoint",
    },
    "Catalog": {"Series", "Tag", "book_tags", "BookTranslation"},
    "Inventory": {"Stocktake", "StocktakeCount"},
    "Identity": {"UserIdentity", "RefreshToken", "Passkey"},
    "Members": {"ChildProfile"},
    "Policy": {"LibrarySettings", "SETTINGS_ROW_ID", "DEFAULT_LIBRARY_SETTINGS"},
    "Notifications": {"Notification", "PushSubscription"},
    "Engagement": {"ReadingListEntry", "ReadingLogEntry", "Review", "Challenge", "ChallengeEntry"},
    "Curation": {"Collection", "CollectionBook"},
    "Acquisitions": {"PurchaseRequest", "PurchaseVote"},
    "Reporting": {"AuditEvent"},
}
SHARED_KERNEL = {"User", "Book"}  # plus app.models.base, app.models.enums, app.core

KINDS = ("services", "repositories", "events")


def _owner() -> dict[tuple[str, str], str]:
    return {
        (kind, module): context
        for context, parts in CONTEXTS.items()
        for kind, modules in parts.items()
        for module in modules
    }


def _model_owner() -> dict[str, str]:
    return {name: context for context, names in MODELS.items() for name in names}


def _modules(kind: str) -> set[str]:
    names = {path.stem for path in (APP / kind).glob("*.py")} - {"__init__"}
    return names - {"subscriptions"} if kind == "events" else names


def _targets(node: ast.ImportFrom) -> list[tuple[str, str]]:
    """(kind, name) pairs this import refers to: a module of a context, or a model name."""
    module = node.module or ""
    names = [alias.name for alias in node.names]
    parts = module.split(".")
    if len(parts) == 2 and parts[0] == "app" and parts[1] in KINDS:
        return [(parts[1], name) for name in names]  # from app.services import orders
    if len(parts) == 3 and parts[0] == "app" and parts[1] in KINDS:
        return [(parts[1], parts[2])]  # from app.services.orders import place_order
    if parts[:2] == ["app", "models"]:
        return [("models", name) for name in names]
    return []


def _dependencies() -> dict[str, dict[str, set[str]]]:
    """context -> context it depends on -> evidence ("module -> imported name")."""
    owner, model_owner = _owner(), _model_owner()
    graph: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for kind in KINDS:
        for module in _modules(kind):
            source = owner.get((kind, module))
            if source is None:
                continue  # reported by test_every_module_belongs_to_a_context
            tree = ast.parse((APP / kind / f"{module}.py").read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                for target_kind, name in _targets(node):
                    if target_kind == "models":
                        target = model_owner.get(name)
                    else:
                        target = owner.get((target_kind, name))
                    if target is not None and target != source:
                        graph[source][target].add(f"{kind}/{module}.py -> {name}")
    return graph


def _cycles(graph: dict[str, dict[str, set[str]]]) -> list[set[str]]:
    """Strongly connected components with more than one context (Tarjan)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: list[set[str]] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for nxt in graph.get(node, {}):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            component = set()
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.add(member)
                if member == node:
                    break
            if len(component) > 1:
                found.append(component)

    for context in CONTEXTS:
        if context not in index:
            visit(context)
    return found


def test_every_module_belongs_to_a_context() -> None:
    owner = _owner()
    unassigned = sorted(
        f"app/{kind}/{module}.py"
        for kind in KINDS
        for module in _modules(kind)
        if (kind, module) not in owner
    )
    stale = sorted(
        f"app/{kind}/{module}.py" for kind, module in owner if module not in _modules(kind)
    )
    assert not unassigned, (
        f"Add these modules to a context in CONTEXTS here and in architecture-rules.md: "
        f"{unassigned}"
    )
    assert not stale, f"These modules no longer exist; remove them from CONTEXTS: {stale}"


def test_contexts_depend_on_each_other_without_cycles() -> None:
    graph = _dependencies()
    problems = []
    for component in _cycles(graph):
        edges = [
            f"  {source} -> {target}: {', '.join(sorted(graph[source][target]))}"
            for source in sorted(component)
            for target in sorted(component)
            if target in graph.get(source, {})
        ]
        problems.append(f"Cycle between {', '.join(sorted(component))}:\n" + "\n".join(edges))
    assert not problems, (
        "Break the cycle with a domain event (a context makes another act) or a port (a context "
        "needs to know something from one downstream of it):\n" + "\n".join(problems)
    )


def test_event_modules_import_no_services() -> None:
    """Events are published language: plain data, importable without pulling in a context."""
    for module in _modules("events"):
        tree = ast.parse((APP / "events" / f"{module}.py").read_text())
        imported = {
            node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        }
        assert not {m for m in imported if m.startswith(("app.services", "app.repositories"))}, (
            f"app/events/{module}.py must not import services or repositories"
        )


def test_every_published_event_has_a_subscriber() -> None:
    wire()
    published = [
        cls
        for module in (importlib.import_module(f"app.events.{name}") for name in _modules("events"))
        for _, cls in inspect.getmembers(module, inspect.isclass)
        if issubclass(cls, DomainEvent)
        and cls is not DomainEvent
        and cls.__module__ == module.__name__
    ]
    assert published
    unheard = [cls.__name__ for cls in published if not events.handlers_for(cls)]
    assert not unheard, f"Nothing subscribes to {unheard}: wire it in app.events.subscriptions"


# R2: Reporting reads other contexts' tables by design (read-only reports and the activity log).
READS_ALLOWED = {"Reporting"}

# Remaining imports of another context's tables (module, table), to shrink, never to grow. When
# you fix one, remove it here and from "Known exceptions" in architecture-rules.md.
KNOWN_TABLE_READS = {
    # Notices are worded from the order, the hold and the book's translation.
    ("services/notifications.py", "Order"),
    ("services/notifications.py", "BookHold"),
    ("services/notifications.py", "BookTranslation"),
    ("services/inbox.py", "Order"),
    # The leaderboard joins child names in SQL.
    ("services/challenges.py", "ChildProfile"),
    # Tag weights for "for you" are computed in SQL over the catalogue's tag links.
    ("services/recommendations.py", "book_tags"),
    # Type annotation of the settings passed to renewal_refusal().
    ("services/orders.py", "LibrarySettings"),
}


def _table_reads() -> set[tuple[str, str]]:
    owner, model_owner = _owner(), _model_owner()
    reads = set()
    for kind in KINDS:
        for module in _modules(kind):
            source = owner.get((kind, module))
            if source is None or source in READS_ALLOWED:
                continue
            tree = ast.parse((APP / kind / f"{module}.py").read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for target_kind, name in _targets(node):
                        if target_kind == "models" and model_owner.get(name) not in (None, source):
                            reads.add((f"{kind}/{module}.py", name))
    return reads


def test_contexts_query_only_their_own_tables() -> None:
    reads = _table_reads()
    new = sorted(reads - KNOWN_TABLE_READS)
    fixed = sorted(KNOWN_TABLE_READS - reads)
    assert not new, (
        "These modules import another context's tables; ask the owning context instead (its "
        f"service functions, or a published query such as app.repositories.loans): {new}"
    )
    assert not fixed, f"Fixed, well done: remove from KNOWN_TABLE_READS and the rules: {fixed}"


# Tables that point at a reader but are kept when the account is deleted, and why.
KEPT_ON_DELETION = {
    "audit_events": "the staff activity log names who did what",
    "stocktakes": "only staff start stocktakes",
}


def test_every_table_about_a_reader_is_exported_and_erased() -> None:
    """A new table with a users foreign key must be held by its context's PersonalDataHolder
    (or Identity's own tables), or be listed as kept on purpose."""
    wire()
    about_readers = {
        table.name
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name == "users"
    }
    held: dict[str, str] = {}
    for holder in personal_data.holders():
        for table in holder.tables:
            assert table not in held, f"{table} is held by {held[table]} and {holder.context}"
            held[table] = holder.context
    covered = set(held) | account.IDENTITY_TABLES | set(KEPT_ON_DELETION)
    missing = sorted(about_readers - covered)
    assert not missing, (
        f"These tables keep data about a reader but no PersonalDataHolder exports or erases "
        f"them: {missing}. Add them to their context's holder, or to KEPT_ON_DELETION with a "
        f"reason."
    )
    unknown = sorted(set(held) - set(Base.metadata.tables))
    assert not unknown, f"Holders name tables that do not exist: {unknown}"
