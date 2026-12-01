# Architecture rules

Rules for where code goes in Little Dragon and how the parts may depend on each other. They
apply Henning Schwentner's catalogue of
[Domain-Driven Refactorings](https://hschwentner.io/domain-driven-refactorings/) (from Carola
Lilienthal and Henning Schwentner, *Domain-Driven Transformation*) to this codebase. The context
map they build on is in the architecture overview
(<https://claude.ai/artifact/JiDc2HaoAGcXFbn1pFdNBm>; private until you share it).

**How to use this file**

- **MUST** rules hold for every change. **SHOULD** rules hold unless the pull request says why not.
- Existing code that breaks a rule is listed under [Known exceptions](#known-exceptions). Don't add
  new exceptions. Shrink the list when you work in that area anyway; there is no big-bang rewrite.
- Each rule names the refactoring from the catalogue that fixes a violation. Follow its mechanics
  in small steps, keeping `pnpm check` green after each one.
- Snapshot: `main` at 61561e6 (19 Nov 2026). Counts below were measured then.

---

## 1. Bounded contexts

### R1. Every module and table belongs to exactly one context (MUST)

The application is a modular monolith with eleven bounded contexts. Each owns its tables, and its
service modules are the only code that writes them.

| Context | Type | Service modules (`backend/app/services/`) | Tables it owns |
| --- | --- | --- | --- |
| **Circulation** | core | `cart`, `orders`, `holds`, `waitlist`, `reservations`, `pickup`, `calendar`, `desk` | `carts`, `cart_items`, `orders`, `order_items`, `book_holds`, `waitlist_entries`, `advance_reservations`, `pickup_points` |
| **Catalog** | supporting | `catalog`, `books`, `book_import`, `duplicates`, `covers`, `translations`, `translation_lookup`, `tag_suggestions`, `openlibrary`, `media_storage` | `books` (title fields), `series`, `tags`, `book_tags`, `book_translations` |
| **Inventory** | supporting | `stocktaking` | `books` (copy fields), `stocktakes`, `stocktake_counts` |
| **Identity & Access** | generic | `auth`, `mfa`, `passkeys`, `oauth`, `password_reset`, `account`, `users` | `users` (credentials), `user_identities`, `refresh_tokens`, `passkeys` |
| **Members & Family** | supporting | `family` | `users` (profile, contacts), `child_profiles` |
| **Library Policy** | supporting | `library_settings` | `library_settings` |
| **Notifications** | generic | `notifications`, `inbox`, `telegram`, `web_push` | `notifications`, `push_subscriptions` |
| **Reader Engagement** | supporting | `reading_list`, `reading_log`, `reviews`, `challenges`, `recommendations`, `series_reading` | `reading_list_entries`, `reading_log_entries`, `reviews`, `challenges`, `challenge_entries` |
| **Curation & Discovery** | supporting | `collections` | `collections`, `collection_books` |
| **Acquisitions** | supporting | `purchases` | `purchase_requests`, `purchase_votes` |
| **Reporting & Audit** | supporting | `reports`, `audit`, `integration_check` | `audit_events` |

Repositories and events belong to contexts too: `repositories/orders.py`,
`repositories/availability.py` and `repositories/loans.py` to Circulation, `repositories/books.py`
to Catalog, `repositories/library_settings.py` to Library Policy, `repositories/users.py` to
Identity, and `events/<context>.py` to the context that publishes them. The scan desk (`desk`)
belongs to Circulation: it hands orders over and takes them back. Inventory only prints the labels
it scans.

A new service module or table is added to this table in the same pull request, and to `CONTEXTS`
in `backend/tests/test_architecture.py`; that test fails while a module belongs to no context. If
it doesn't fit any context, discuss it first: either a context is missing, or the module is doing
two jobs.

### R2. A context reads other contexts through their services, not their tables (MUST, checked by `tests/test_architecture.py`)

Code in one context may call another context's service functions and published queries. It must
not import another context's models to query or change them, apart from the shared kernel (R4).
When a context needs another's data in a new shape, add a function or a published query to the
owner and call that. Published queries so far:

| Owner | Module | What it answers |
| --- | --- | --- |
| Circulation | `repositories/loans.py` | Who borrowed which copy and when (`loans()`, with `BORROWED` and `ORDERED`), readers' current loans, order numbers |
| Circulation | `repositories/availability.py` | Whether a copy can be lent and when it is back |
| Library Policy | `repositories/library_settings.py` | Rules as SQL expressions (the loan period) |

**Reporting may read every context's tables, read-only.** Reports and the activity log aggregate
across contexts by nature; moving each aggregation into its owner would only relocate it. Reporting
never writes another context's tables.

The architecture test fails when a module imports another context's tables and is not in its list
of known exceptions, and also when an exception has been fixed but is still listed.

*Why:* when six contexts query `order_items` directly, renaming one of its columns touches all of
them. A function in the owner's module is one place to change.

*Fix a violation with:* **Extract Specialized Service**. Move the query into the owning context and
leave a forwarding call until every caller has switched.

### R3. No dependency cycles between contexts (MUST, checked by `tests/test_architecture.py`)

Dependencies between contexts point one way. Catalog depends on no other context. Circulation
depends on Catalog, Members and Library Policy. Notifications, Engagement, Inventory, Reporting
and the rest depend on those. When something has to flow the other way:

- **An upstream context makes a downstream one act:** it publishes a domain event and the
  downstream context subscribes (R6). Example: Catalog publishes `CopiesWithdrawn`, and
  Circulation drops those copies from carts.
- **An upstream context needs to know something only a downstream context knows:** it declares a
  port (a `Protocol`) and the downstream context provides it. Example: Catalog's `Availability`
  port in `repositories/books.py`, provided by Circulation's `repositories/availability.py`.
- **`app/wiring.py` is the composition root.** It is the only code allowed to import both sides,
  together with `app/events/subscriptions.py`, which it calls. Every entry point calls `wire()` at
  start-up.

The architecture test fails on any cycle and lists the imports that form it.

*Fix a violation with:* **Replace Method Call with Domain Event.** Name the event after what
happened, not after the call it replaces. The catalogue's own example of this is the switch "from
giving an order to another object to informing the other object."

### R4. The shared kernel is small and written down (MUST)

Only these are shared by every context:

- `User`: its `id`, `role` and `is_active` as provided by the auth dependencies. Contexts don't
  read credentials, the TOTP secret, contact details or the Telegram chat id. Those belong to
  Identity, Members and Notifications.
- `Book`: its `id` and the copy-group id (the title a copy belongs to).
- `app/models/base.py`, `app/models/enums.py`, `app/core/*`.

Adding a column to `users` or `books` needs a reason that applies to more than one context. A
field that only one context needs goes into that context's own table.

*Fix a violation with:* **Extract Shared Kernel.** Give the shared types their own module, then
continue with **Extract Bounded Context** for the rest.

### R5. Split monolithic tables when you change them (SHOULD)

Two tables serve several contexts at once:

- `books` is both a **title** (title, author, description, translations, tags, series) and a
  **physical copy** (condition, shelf status, `is_active`). Titles exist only as `copy_group_id`.
- `users` holds credentials (Identity), the member profile and contacts (Members), and the
  Telegram chat and calendar token (Notifications).

When a change touches one of these splits, do **Extract Specialized Table** together with
**Extract Specialized Anemic Entity**:

1. In one Alembic migration, create the context's table, copy the columns that move, and copy the
   data.
2. In the same release, switch the code to the new table and entity.
3. In a later migration, drop the old columns once nothing reads them.

The catalogue keeps old and new tables in sync with triggers during a transition. This app doesn't
need them: one codebase and one deploy write both tables, so the switch happens in a single
release.

### R6. Side effects in another context go through domain events (MUST)

When something happens in one context that others react to, the context publishes a domain event
with `app.core.events.publish()`.

- **Handlers run at once, in the publisher's session and transaction.** A reaction commits or
  rolls back together with the change that caused it, as a direct call would, but the publisher
  doesn't import the contexts that react.
- **Events live in `app/events/<context>.py`.** They are the publishing context's published
  language: frozen dataclasses with no service imports.
- **`app/events/subscriptions.py` lists who reacts to what.** The architecture test fails if a
  published event has no subscriber.

Event names are past tense, in the library's words. Every event carries the data its consumers
need, so they don't read the producer's tables to fill gaps.

| Published by | Events |
| --- | --- |
| Catalog | `CopiesWithdrawn`, `CopiesMarkedAvailable` |
| Circulation | `OrderPlaced`, `OrderStatusChanged`, `LoanRenewed`, `DueDateChanged`, `BookAvailableToWaitingReaders`, `HoldOffered`, `ReservationReady` |
| Acquisitions | `PurchaseAdded` |

Events are not stored. The notices they lead to are stored already, as rows the notifier delivers
later. A stored event outbox becomes worth having only when a reaction has to run outside the
publisher's transaction.

*Fix a violation with:* **Replace Method Call with Domain Event.**

### R7. External systems sit behind an anticorruption layer (MUST)

Only adapter modules talk to an external system, and they translate its data into our types at
the border:

| External system | Adapter |
| --- | --- |
| Open Library | `services/openlibrary.py` |
| Wikidata, Wikipedia, Anthropic | `services/translation_lookup.py` |
| Google, Apple sign-in | `services/oauth.py` |
| Telegram Bot API | `services/telegram.py` |
| Web Push services | `services/web_push.py` |
| SMTP | `notifications.make_smtp_sender()` |
| S3-compatible storage | `services/media_storage.py` |

No other module imports `httpx`, `smtplib` or `minio`, apart from `app/core/http.py`, which builds
the shared HTTP client the adapters receive. `integration_check.py` is the one exception among
services: it is an operations tool whose job is to contact every service.

In the web app, `src/api/mappers.ts` is the anticorruption layer towards the API. Pages and
contexts use UI models from `src/app/types.ts`; only the mappers and `src/api/` know the API's
field names.

### R8. Stay one deployable; give teams whole contexts (MUST)

Contexts are packages inside one application and one database, not separate services. A checkout
locks a cart and its copies in one transaction, and nothing here needs independent scaling. The
notifier is the one separate process, and it runs the same code.

If a second team joins, give it whole contexts (**Assign Bounded Context to Existing Team**), never
a layer such as "the frontend" or "the database". A layer team has to coordinate with everyone for
every feature. Generic contexts (Identity, Notifications) are the first candidates to hand over.

### R9. Each context exports and erases the reader's data it keeps (MUST, checked by `tests/test_architecture.py`)

A reader can download everything stored about them and delete their account. Identity owns the
account, but it doesn't know other contexts' tables. Instead, each context that keeps data about a
reader registers a `PersonalDataHolder` (`app/core/personal_data.py`). The holder exports that
context's sections of the download and erases or anonymises its rows. It can also refuse the
deletion, as Circulation does while books are still out. `app/wiring.py` registers the holders
in erasure order, and `services/account.py` asks them all and handles Identity's own tables.

| Context | Holder | Tables |
| --- | --- | --- |
| Circulation | `services/borrower_records.py` | `orders` (kept, anonymised), `waitlist_entries`, `carts`, `book_holds`, `advance_reservations` |
| Engagement | `services/reader_activity.py` | `reading_list_entries`, `reading_log_entries`, `reviews`, `challenge_entries` |
| Members | `services/family.py` | `child_profiles` |
| Acquisitions | `services/purchases.py` | `purchase_votes`, `purchase_requests` (kept, no longer naming the reader) |
| Notifications | `services/notifications.py` | `notifications`, `push_subscriptions` |
| Identity | `services/account.py` itself | `users` (anonymised), `refresh_tokens`, `user_identities`, `passkeys` |

The architecture test fails when a table with a foreign key to `users` is in none of these and not
in its short list of tables kept on purpose: the staff activity log and stocktakes.

---

## 2. Inside a context

### L1. Routers stay thin (MUST)

A router parses and validates input (Pydantic request models), applies the auth dependencies,
calls one service function and returns a response schema. It holds no business rules and runs no
queries. Today this holds: the only query in `api/routes/` is `SELECT 1` in the health check.

Routers that serve several contexts under one URL prefix are packages with one module per
context: `api/routes/admin/` (catalog, identity, circulation, notifications, reporting, policy,
engagement, inventory, acquisitions, curation) and `api/routes/users/` (identity, engagement,
circulation, members, notifications). Each module declares the prefix itself, so route templates
stay `/admin/books/{book_id}` and the like; the activity log stores them and reads the record
type from them. The package's `__init__.py` adds what applies to all of them: tags, the staff
check and activity log for `/admin`, and the shared error responses.

*Fix a violation with:* **Extract Service from Smart UI.** A rule that ended up in a router or a
React component is the "smart UI" this refactoring removes.

### L2. The API decides; the web app displays (MUST)

Decisions about availability, complete batches, prices, renewals, permissions and statuses are
made by the API. The web app may compute the same thing to show it sooner (for example, whether a
cart batch is complete), but the API never trusts that result. `place_order` reads nothing
price-related from the client, and that stays so.

Helpers in `src/app/utils/` format and present data. They do not decide anything the API also
decides.

### L3. Behaviour that concerns one entity lives on that entity (SHOULD)

Behaviour that reads or changes only one entity goes on the entity. Service functions keep what
spans several entities or needs the session or an adapter; they pass the clock and the library's
rules in (`order.take_back(now, late_fee_per_day=...)`), so the entity stays testable without a
database. `tests/test_entity_rules.py` checks these rules directly.

| Entity | Behaviour |
| --- | --- |
| `Order` | `hand_over()`, `take_back()` (with the late fee), `cancel()`, `withdraw()` (the reader, only before hand-over), `can_move_to()` |
| `AdvanceReservation` | `fulfil()`, `cancel()` (only while active) |
| `Notification` | `mark_sent()`, `record_failed_attempt()` (retries with doubling delay, gives up after `MAX_ATTEMPTS`), `expire()` |
| `PurchaseRequest` | `mark_ordered()`, `mark_added(book_id)`, `decline()`, `reopen()` |
| `Review` | `write()` (a text waits for moderation), `moderate()` |

*Fix a violation with:* **Heal Entity Anemia**, done as **Move Logic from Service to Entity**
followed by **Replace Setter**.

### L4. State changes use domain verbs, not assignments (MUST for new code)

Code outside an entity must not assign to `status` or other state fields directly
(`order.status = ...`). It calls a method named after the business action, which checks that the
change is allowed. A plain label that a librarian picks in a form, where any value may follow any
other (a copy's availability label, `books.py`), is a field edit rather than a state change, and
may be assigned.

*Fix a violation with:* **Replace Setter.** Find the right verb with whoever knows the library
process: a librarian "hands over" books; nobody "sets the status to confirmed". Remove the
assignment once nothing uses it (**Remove Setter**).

### L5. Preconditions are explicit and named (SHOULD)

A business operation states what must be true before it runs. It checks that up front and raises
one of the domain errors from `app/core/exceptions.py`, with a stable `code`. Don't use `assert`:
Python removes asserts under `-O`, and they don't produce the API's error envelope. When a
condition has a name in the domain, give it a predicate (`order.can_renew()`, `copy.is_on_shelf()`)
that callers can ask in advance; `orders.renewal_refusal()` is the pattern to follow.

*Fix a violation with:* **Introduce Contract.**

### L6. Domain values are value objects, not bare strings (SHOULD)

A value with its own rules gets its own immutable type (`@dataclass(frozen=True, slots=True)`)
that validates and normalises itself. Store it through a SQLAlchemy `TypeDecorator` or composite,
and accept it at the API through a Pydantic type.

| Value | Today | Why it matters |
| --- | --- | --- |
| **ISBN** | Done: `app/core/isbn.py`. `Isbn.from_text()` (lenient), `Isbn.strict()` (only a real ISBN-10/13), `isbn_key_sql()` (the same clean-up in SQL, checked against the Python one in `tests/test_isbn.py`). Books still store the ISBN as typed. | It replaced six Python and three SQL copies that could disagree; the web app keeps its own in `src/app/utils/isbn.ts` |
| **Money** | `Decimal` amount and a separate `currency` string, on `orders` and `order_items` | Amount and currency must travel together; totals add only within one currency |
| **Age range** | `str` on `books` and `order_items` | Validated and compared in several places for the child-profile filter |
| **Copy group (title id)** | bare `UUID` in four tables | A typed id stops a copy id being passed where a title id is expected |

*Fix a violation with:* **Replace Primitive with Value Object.** Make it immutable, replace the
uses one by one, then move validation and arithmetic into it.

### L7. Code uses the library's words (MUST)

Names in classes, functions, columns, API fields and UI text use the glossary below. When the team
learns that a word is wrong, rename it everywhere it appears: code, Alembic migration, API (with a
versioned change if clients depend on it) and UI. A mismatch between what a librarian says and
what the code says is a bug.

*Fix a violation with:* **Enforce Ubiquitous Language** (Rename Class, Rename Field, Rename
Column, then the UI).

**Glossary**

| Term | Meaning | Context |
| --- | --- | --- |
| Batch | A fixed number of books borrowed together; an order contains whole batches | Circulation |
| Hand over | The library gives the books to the reader; the due date starts | Circulation |
| Return | The books come back; waiting readers may be offered a hold | Circulation |
| Hold | A returned copy kept for the next reader on the waiting list for a set number of hours | Circulation |
| Waiting list | Readers waiting for a title to become available | Circulation |
| Advance reservation | A copy reserved for a future date; on that date it becomes a hold | Circulation |
| Pickup slot | A pickup point and a time slot with limited capacity | Circulation |
| Title | All copies of one book (today: the copy group) | Catalog |
| Copy | One physical book with its condition and place on the shelf | Inventory |
| Stocktake | Counting the shelves by ISBN; copies not counted can be marked missing | Inventory |
| Child profile | A child a parent borrows for and enrols in challenges | Members |
| Suggestion | A book readers ask the library to buy and vote on | Acquisitions |
| Book of the month | The title the library features this month | Curation |
| Collection | A curated, ordered list of titles | Curation |
| Challenge | A reading goal for a period, joined by a reader or a child | Engagement |

**Known mismatches to rename when the code is next touched**

- `Book` is a copy, not a book; the title has no class of its own (see R5).
- `OrderStatus.CONFIRMED` means "handed over"; the UI and the people say "hand over".
- `OrderItem.reservation_active` means "this copy is out on this order". It has nothing to do with
  advance reservations, and the name suggests it does.
- `pick` / `pick_group_id` means "book of the month".

### L8. Repositories where the core domain needs them (SHOULD, Circulation only)

Services may query the ORM directly for simple reads. Use a repository (`app/repositories/`) for
an aggregate when the same loading or locking logic is needed in more than one place, as
`lock_order()` in `repositories/orders.py` already is. In Circulation, the core domain, a repository may become a
`Protocol` in the context with the SQLAlchemy implementation beside it
(**Split Repository into Interface and Implementation**). Do that when the lending rules need tests
without a database; elsewhere the extra layer costs more than it gives.

---

## 3. Target layout

Code is grouped by layer today (`api/routes/`, `services/`, `models/`). The target is one package
per context, with the layers inside it:

```text
backend/app/
  shared/                 # shared kernel: base model, enums, User and Book identity
  circulation/
    api.py                # routers (L1)
    service.py            # application functions
    model.py              # entities with behaviour (L3, L4)
    events.py             # domain events this context publishes (R6)
    repository.py         # where needed (L8)
  catalog/ ...
  notifications/
    adapters/             # SMTP, Telegram, Web Push (R7)
```

Move one context at a time with **Extract Bounded Context**. Suggested order:

1. **Notifications**: generic, clear boundary, and the event outbox (R6) lands there.
2. **Catalog together with Inventory**: needs the `books` split (R5) and breaks the cycle with
   Circulation (R3).
3. **Circulation**: the core domain, moved last, when the contexts around it no longer read its
   tables (R2).

---

## 4. Checking the rules

### Architecture test (runs with the backend tests)

`backend/tests/test_architecture.py` reads the imports of every service, repository and event
module and maps each to its context. It fails when:

- a module belongs to no context (R1);
- contexts depend on each other in a cycle (R3); the failure lists the imports that form it;
- an event module imports services or repositories (R6);
- a published event has nobody subscribed (R6).

### Import contracts (to add to CI)

[import-linter](https://import-linter.readthedocs.io/) can enforce R2, R3 and L1 on every push.
Start with a contract that lists today's exceptions in `ignore_imports`. That makes it fail on any
new violation, and each fixed exception comes off the list. The layers contract below matches
today's imports (checked with grep; import-linter itself is not set up yet).

```ini
[importlinter]
root_package = app

[importlinter:contract:layers]
name = Routers, services, data access
type = layers
layers =
    app.api
    app.services
    app.repositories
    app.models

[importlinter:contract:engagement-reads-circulation-through-services]
name = Engagement does not import Circulation models
type = forbidden
source_modules =
    app.services.reading_list
    app.services.reading_log
    app.services.reviews
    app.services.challenges
    app.services.recommendations
    app.services.series_reading
forbidden_modules =
    app.models.order
    app.models.cart
    app.models.hold
    app.models.waitlist
    app.models.reservation
```

Today services import models from the package (`from app.models import Order`), and the linter
records that as an import of `app.models`. For the forbidden contracts to see anything, import
from the defining module instead (`from app.models.order import Order`). Switching the imports is
mechanical and is the first step.

### Quick searches

Each search should return nothing in new code:

```bash
grep -rn "Notification(" backend/app/services | grep -v services/notifications.py
```

```bash
grep -rn "\.status = " backend/app/services  # books.py only (a form label)
```

```bash
grep -rln "import httpx\|smtplib\|minio" backend/app/services | grep -v "openlibrary\|translation_lookup\|oauth\|telegram\|web_push\|media_storage\|notifications\|integration_check"
```

```bash
grep -rn "select(\|session\.execute" backend/app/api/routes | grep -v health.py
```

### Review questions

- Which context does this change belong to? Does it touch another context's tables (R2)?
- Does it add a call from a context that is already called by the other one (R3)?
- Is a new column on `users` or `books` needed by more than one context (R4)?
- Does a state change go through a named method (L4), and are its preconditions explicit (L5)?
- Are the new names in the glossary, and do the code, the database and the UI use the same word (L7)?

---

## Known exceptions

Existing violations, largest first. Fix one when you work in that area; never add to the list.

| Rule | Where | Refactoring |
| --- | --- | --- |
| R5 | `books` is both title and copy; titles exist only as `copy_group_id` (13 uses in services) | Extract Specialized Table + Extract Specialized Anemic Entity (`titles`, `copies`) |
| R2 | Notifications reads `Order`, `BookHold` and `BookTranslation` to word messages (`notifications.py`, `inbox.py`) | Events carry what the message needs (R6) |
| R2 | `challenges.py` joins `ChildProfile` for leaderboard names; `recommendations.py` weighs tags through `book_tags` | Published queries in Members and Catalog |
| R2 | `orders.py` imports `LibrarySettings` to annotate a parameter | A type exported by Library Policy's service |
| R4, R5 | `users` mixes credentials, profile, contacts, Telegram chat and calendar token | Extract Specialized Table when Members or Notifications change |
| R4 | `library_settings` holds Circulation rules, `require_staff_mfa` (Identity) and `pick_group_id` (Curation) | Move each setting to its owner |
| L6 | Money as a bare amount plus a separate currency; age range and copy-group id as bare values | Replace Primitive with Value Object |
| L7 | `Book` (a copy), `CONFIRMED` (handed over), `reservation_active`, `pick` | Enforce Ubiquitous Language |

---

## Sources

From Henning Schwentner's [Domain-Driven Refactorings](https://hschwentner.io/domain-driven-refactorings/)
catalogue, which the site describes as unfinished work in progress:

- Strategic: [Extract Bounded Context](https://hschwentner.io/domain-driven-refactorings/strategic/extract-bounded-context),
  [Extract Shared Kernel](https://hschwentner.io/domain-driven-refactorings/strategic/extract-shared-kernel)
- Supporting the strategic ones:
  [Extract Specialized Service](https://hschwentner.io/domain-driven-refactorings/tactical-for-strategic/extract-specialized-service),
  [Extract Specialized Entity](https://hschwentner.io/domain-driven-refactorings/tactical-for-strategic/extract-specialized-entity),
  [Extract Specialized Anemic Entity](https://hschwentner.io/domain-driven-refactorings/tactical-for-strategic/extract-specialized-anemic-entity),
  [Extract Specialized Table](https://hschwentner.io/domain-driven-refactorings/tactical-for-strategic/extract-specialized-table),
  [Replace Method Call with Domain Event](https://hschwentner.io/domain-driven-refactorings/tactical-for-strategic/replace-method-call-with-domain-event)
- Strengthening domain knowledge:
  [Enforce Ubiquitous Language](https://hschwentner.io/domain-driven-refactorings/tactical/enforce-ubiquitous-language),
  [Replace Primitive with Value Object](https://hschwentner.io/domain-driven-refactorings/tactical/replace-primitive-with-value-object),
  [Heal Entity Anemia](https://hschwentner.io/domain-driven-refactorings/tactical/heal-entity-anemia),
  [Replace Setter](https://hschwentner.io/domain-driven-refactorings/tactical/replace-setter),
  [Remove Setter](https://hschwentner.io/domain-driven-refactorings/tactical/remove-setter),
  [Move Logic from Service to Entity](https://hschwentner.io/domain-driven-refactorings/tactical/move-logic-from-service-to-entity),
  [Introduce Contract](https://hschwentner.io/domain-driven-refactorings/tactical/introduce-contract),
  [Split Repository into Interface and Implementation](https://hschwentner.io/domain-driven-refactorings/tactical/split-repository-into-interface-and-implementation),
  [Extract Service from Smart UI](https://hschwentner.io/domain-driven-refactorings/tactical/extract-service-from-smart-ui)
- Socio-technical: [Assign Bounded Context to Existing Team](https://hschwentner.io/domain-driven-refactorings/socio-technical/assign-context-to-existing-team)

The catalogue gives each refactoring's motivation and mechanics. The rules, the context table and
the exceptions above apply them to this repository.
