"""Customer email notifications: an outbox written with order changes, delivered later.

* ``enqueue`` is called inside the transaction that changes an order.
* ``queue_reminders`` adds due-soon / overdue reminders (run periodically).
* ``deliver_pending`` renders and sends queued emails with retries and backoff.

Messages are in the language the customer chose in the interface (users.preferred_language),
or in English followed by Russian when it is not known. They are rendered at send time,
from current order data.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.core.personal_data import PersonalDataHolder, Sections
from app.events.acquisitions import PurchaseAdded
from app.events.circulation import (
    BookAvailableToWaitingReaders,
    HoldOffered,
    LoanRenewed,
    OrderPlaced,
    OrderStatusChanged,
    ReservationReady,
)
from app.models import (
    Book,
    BookHold,
    BookTranslation,
    Notification,
    Order,
    PushSubscription,
    User,
)
from app.models.enums import (
    BookStatus,
    NotificationKind,
    NotificationStatus,
    OrderStatus,
    UiLanguage,
)
from app.repositories import orders as orders_repo
from app.repositories.availability import reserved_book_ids
from app.services.library_settings import get_library_settings
from app.services.orders import order_not_found
from app.services.telegram import Bot, TelegramError
from app.services.web_push import PushMessage, PushSender, has_subscriptions, send_to_user

MAX_ATTEMPTS = 5
MAX_AGE = timedelta(days=7)  # older queued messages are no longer useful
BASE_RETRY_DELAY = timedelta(minutes=5)

Sender = Callable[[EmailMessage], Awaitable[None]]

_MONTHS_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
_MONTHS_RU = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)  # fmt: skip


async def enqueue(
    session: AsyncSession, *, order_id: uuid.UUID, user_id: uuid.UUID, kind: NotificationKind
) -> None:
    """Queue a notification in the caller's transaction (at most once per order and kind)."""
    await session.execute(
        pg_insert(Notification)
        .values(id=uuid.uuid4(), order_id=order_id, user_id=user_id, kind=kind)
        .on_conflict_do_nothing(index_elements=[Notification.order_id, Notification.kind])
    )


MANUAL_REMINDER_INTERVAL = timedelta(hours=24)


async def queue_manual_reminder(
    session: AsyncSession, order: Order, *, today: date, now: datetime
) -> Notification:
    """A librarian asks to remind the customer now (overdue or due-soon email).

    Replaces the order's earlier reminder of the same kind, at most once per 24 hours.
    """
    kind = NotificationKind.OVERDUE if order.due_date < today else NotificationKind.DUE_SOON
    previous = await session.scalar(
        select(Notification)
        .where(Notification.order_id == order.id, Notification.kind == kind)
        .with_for_update()
    )
    if previous is not None:
        if now - previous.created_at < MANUAL_REMINDER_INTERVAL:
            raise ConflictError(
                "A reminder for this order was sent less than 24 hours ago",
                code="REMINDER_RECENTLY_SENT",
                details={"last_reminder_at": previous.created_at.isoformat()},
            )
        await session.delete(previous)
        await session.flush()
    notification = Notification(
        id=uuid.uuid4(), order_id=order.id, user_id=order.user_id, kind=kind
    )
    session.add(notification)
    await session.flush()
    return notification


async def remind_customer(session: AsyncSession, order_id: uuid.UUID) -> Notification:
    """Queue a due-date reminder for a borrowed order right away (librarians)."""
    order = await orders_repo.lock_order(session, order_id)
    if order is None:
        raise order_not_found()
    if order.status is not OrderStatus.CONFIRMED:
        raise ConflictError("Only borrowed orders can be reminded about", code="ORDER_NOT_BORROWED")
    now = datetime.now(UTC)
    notification = await queue_manual_reminder(session, order, today=now.date(), now=now)
    await session.commit()
    return notification


# --- Reactions to Circulation's events (wired in app.events.subscriptions). They run in the
# publisher's transaction, so a notice is queued only if the change that caused it commits.

# Emails sent when the library changes an order.
_STATUS_NOTIFICATIONS: dict[OrderStatus, NotificationKind] = {
    OrderStatus.CONFIRMED: NotificationKind.ORDER_CONFIRMED,
    OrderStatus.CANCELLED: NotificationKind.ORDER_CANCELLED,
}


async def on_order_placed(session: AsyncSession, event: OrderPlaced) -> None:
    await enqueue(
        session,
        order_id=event.order_id,
        user_id=event.user_id,
        kind=NotificationKind.ORDER_RECEIVED,
    )


async def on_order_status_changed(session: AsyncSession, event: OrderStatusChanged) -> None:
    kind = _STATUS_NOTIFICATIONS.get(event.status)
    if kind is not None:
        await enqueue(session, order_id=event.order_id, user_id=event.user_id, kind=kind)


async def on_loan_renewed(session: AsyncSession, event: LoanRenewed) -> None:
    """Reminders for the old due date are dropped, so new ones are sent for the new date."""
    await session.execute(
        delete(Notification).where(
            Notification.order_id == event.order_id,
            Notification.kind.in_([NotificationKind.DUE_SOON, NotificationKind.OVERDUE]),
        )
    )


async def on_book_available_to_waiting_readers(
    session: AsyncSession, event: BookAvailableToWaitingReaders
) -> None:
    await session.execute(
        pg_insert(Notification),
        [
            {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "book_id": book_id,
                "kind": NotificationKind.BOOK_AVAILABLE,
            }
            for user_id, book_id in event.readers
        ],
    )


async def on_hold_offered(session: AsyncSession, event: HoldOffered) -> None:
    session.add(
        Notification(
            id=uuid.uuid4(),
            user_id=event.user_id,
            book_id=event.book_id,
            kind=NotificationKind.BOOK_HELD,
        )
    )


async def on_purchase_added(session: AsyncSession, event: PurchaseAdded) -> None:
    """Everybody who voted for a suggestion hears that the library now has the book."""
    session.add_all(
        Notification(
            id=uuid.uuid4(),
            user_id=voter_id,
            book_id=event.book_id,
            kind=NotificationKind.PURCHASE_ADDED,
        )
        for voter_id in event.voter_ids
    )


async def on_reservation_ready(session: AsyncSession, event: ReservationReady) -> None:
    session.add(
        Notification(
            id=uuid.uuid4(),
            user_id=event.user_id,
            book_id=event.book_id,
            kind=NotificationKind.RESERVATION_READY,
        )
    )


async def queue_reminders(session: AsyncSession, *, today: date, due_soon_days: int) -> int:
    """Queue due-soon and overdue reminders for books that are out. Returns how many."""
    rows = (
        await session.execute(
            select(Order.id, Order.user_id, Order.due_date).where(
                Order.status == OrderStatus.CONFIRMED,
                Order.due_date <= today + timedelta(days=due_soon_days),
            )
        )
    ).all()
    values = [
        {
            "id": uuid.uuid4(),
            "order_id": order_id,
            "user_id": user_id,
            "kind": NotificationKind.OVERDUE if due < today else NotificationKind.DUE_SOON,
        }
        for order_id, user_id, due in rows
    ]
    if not values:
        return 0
    inserted = await session.execute(
        pg_insert(Notification)
        .values(values)
        .on_conflict_do_nothing(index_elements=[Notification.order_id, Notification.kind])
        .returning(Notification.id)
    )
    return len(inserted.all())


# --- Rendering -------------------------------------------------------------------------


def _date_en(value: date) -> str:
    return f"{value.day} {_MONTHS_EN[value.month - 1]} {value.year}"


def _date_ru(value: date) -> str:
    return f"{value.day} {_MONTHS_RU[value.month - 1]} {value.year} г."


Translations = dict[uuid.UUID, dict[UiLanguage, BookTranslation]]


async def _translations(session: AsyncSession, book_ids: list[uuid.UUID]) -> Translations:
    found: Translations = {}
    if book_ids:
        rows = await session.scalars(
            select(BookTranslation).where(BookTranslation.book_id.in_(book_ids))
        )
        for row in rows:
            found.setdefault(row.book_id, {})[row.language] = row
    return found


def _titled(title: str, author: str, translation: BookTranslation | None) -> tuple[str, str]:
    """Title and author in the translation's language; the shelf title stays in brackets so the
    reader knows which book to look for."""
    if translation is None:
        return title, author
    shown = translation.title if translation.title == title else f"{translation.title} ({title})"
    return shown, translation.author or author


def _book_lines(order: Order, translations: Translations, language: UiLanguage) -> str:
    lines = []
    for item in order.items:
        title, author = _titled(
            item.title, item.author, translations.get(item.book_id, {}).get(language)
        )
        lines.append(f"  - {title} — {author}")
    return "\n".join(lines)


def _render(
    kind: NotificationKind,
    user: User,
    order: Order,
    app_url: str,
    translations: Translations | None = None,
    zone: ZoneInfo | None = None,
) -> tuple[str, str]:
    books_en = _book_lines(order, translations or {}, UiLanguage.EN)
    pickup_en, pickup_ru = _pickup_lines(order, zone or ZoneInfo("UTC"))
    books_ru = _book_lines(order, translations or {}, UiLanguage.RU)
    due_en, due_ru = _date_en(order.due_date), _date_ru(order.due_date)
    profile = f"{app_url}/profile"
    # Opens the profile (after signing in) and asks to extend this loan.
    extend = f"{app_url}/profile?extend={order.id}"
    texts: dict[NotificationKind, tuple[str, str, str]] = {
        NotificationKind.ORDER_RECEIVED: (
            "We received your request · Заявка получена",
            f"we have received your request for these books:\n{books_en}{pickup_en}\n\n"
            f"The library will confirm it soon. You can follow it on your profile: {profile}",
            f"мы получили вашу заявку на эти книги:\n{books_ru}{pickup_ru}\n\n"
            f"Библиотека скоро её подтвердит. Статус можно посмотреть в профиле: {profile}",
        ),
        NotificationKind.ORDER_CONFIRMED: (
            "Your books have been handed over · Книги выданы",
            f"the library has confirmed your order and handed over these books:\n{books_en}\n\n"
            f"Please return them by {due_en}.",
            f"библиотека подтвердила заказ и выдала вам эти книги:\n{books_ru}\n\n"
            # The Russian date already ends with the year abbreviation and its period.
            f"Пожалуйста, верните их до {due_ru}",
        ),
        NotificationKind.ORDER_CANCELLED: (
            "Your request was cancelled · Заявка отменена",
            f"the library has cancelled your request for these books:\n{books_en}\n\n"
            "If you think this is a mistake, please contact the library.",
            f"библиотека отменила вашу заявку на эти книги:\n{books_ru}\n\n"
            "Если это ошибка, пожалуйста, свяжитесь с библиотекой.",
        ),
        NotificationKind.DUE_SOON: (
            f"Please return your books by {due_en} · Верните книги до {due_ru}",
            f"a friendly reminder: please return these books by {due_en}:\n{books_en}\n\n"
            f"Need more time? Extend the loan, if the library allows it: {extend}",
            f"напоминаем: пожалуйста, верните эти книги до {due_ru}:\n{books_ru}\n\n"
            f"Нужно больше времени? Продлите выдачу, если библиотека это разрешает: {extend}",
        ),
        NotificationKind.OVERDUE: (
            "Your books are overdue · Срок возврата истёк",
            f"these books were due on {due_en} and have not been returned yet:\n{books_en}\n\n"
            "Please bring them back as soon as possible.",
            f"срок возврата этих книг истёк {due_ru}, но они ещё не возвращены:\n{books_ru}\n\n"
            "Пожалуйста, верните их как можно скорее.",
        ),
    }
    subject, english, russian = texts[kind]
    subject_en, subject_ru = subject.split(" · ")
    english_body = (
        f"Hello {user.full_name},\n\nOrder #{order.number}: {english}\n\n— Little Dragon library\n"
    )
    russian_body = (
        f"Здравствуйте, {user.full_name}!\n\nЗаказ №{order.number}: {russian}\n\n"
        "— Библиотека Little Dragon\n"
    )
    # The language the customer chose in the interface; both when it is unknown.
    if user.preferred_language is UiLanguage.EN:
        return f"{subject_en} (#{order.number})", english_body
    if user.preferred_language is UiLanguage.RU:
        return f"{subject_ru} (№{order.number})", russian_body
    return (
        f"{subject} (#{order.number})",
        f"{english_body}\n----------------------------------------\n\n{russian_body}",
    )


def localized(
    user: User, subject_en: str, subject_ru: str, english: str, russian: str
) -> tuple[str, str]:
    """Subject and body in the customer's language, or English followed by Russian."""
    if user.preferred_language is UiLanguage.EN:
        return subject_en, english
    if user.preferred_language is UiLanguage.RU:
        return subject_ru, russian
    return (
        f"{subject_en} · {subject_ru}",
        f"{english}\n----------------------------------------\n\n{russian}",
    )


def _render_book_available(user: User, book: Book, app_url: str) -> tuple[str, str]:
    by_language = {item.language: item for item in book.translations}
    title_en, author_en = _titled(book.title, book.author, by_language.get(UiLanguage.EN))
    title_ru, author_ru = _titled(book.title, book.author, by_language.get(UiLanguage.RU))
    english = (
        f"Hello {user.full_name},\n\n"
        f"good news: “{title_en}” by {author_en}, which you were waiting for, is back on "
        f"the shelf. Add it to your cart before someone else does: {app_url}/\n\n"
        "This is the only email about this book; ask again on the site if you miss it.\n\n"
        "— Little Dragon library\n"
    )
    russian = (
        f"Здравствуйте, {user.full_name}!\n\n"
        f"хорошая новость: книга «{title_ru}» ({author_ru}), которую вы ждали, снова "
        f"доступна. Добавьте её в корзину, пока её не заказал кто-то другой: {app_url}/\n\n"
        "Это единственное письмо об этой книге; если не успеете, подпишитесь снова на сайте.\n\n"
        "— Библиотека Little Dragon\n"
    )
    return localized(
        user,
        f"“{title_en}” is available again",
        f"«{title_ru}» снова доступна",
        english,
        russian,
    )


def _render_purchase_added(user: User, book: Book, app_url: str) -> tuple[str, str]:
    by_language = {item.language: item for item in book.translations}
    title_en, author_en = _titled(book.title, book.author, by_language.get(UiLanguage.EN))
    title_ru, author_ru = _titled(book.title, book.author, by_language.get(UiLanguage.RU))
    link = f"{app_url}/books/{book.id}"
    english = (
        f"Hello {user.full_name},\n\n"
        f"the library has bought “{title_en}” by {author_en}, which you asked for. It is in the "
        f"catalogue now: {link}\n\n— Little Dragon library\n"
    )
    russian = (
        f"Здравствуйте, {user.full_name}!\n\n"
        f"библиотека купила книгу «{title_ru}» ({author_ru}), которую вы просили. Она уже в "
        f"каталоге: {link}\n\n— Библиотека Little Dragon\n"
    )
    return localized(
        user,
        f"“{title_en}” is in the library",
        f"«{title_ru}» теперь в библиотеке",
        english,
        russian,
    )


def _when_en(value: datetime, zone: ZoneInfo) -> str:
    """Date and time in the library's time zone ("UTC" is spelled out)."""
    local = value.astimezone(zone)
    suffix = " UTC" if zone.key == "UTC" else ""
    return f"{_date_en(local.date())}, {local:%H:%M}{suffix}"


def _when_ru(value: datetime, zone: ZoneInfo) -> str:
    local = value.astimezone(zone)
    suffix = " UTC" if zone.key == "UTC" else ""
    return f"{_date_ru(local.date())}, {local:%H:%M}{suffix}"


def _pickup_lines(order: Order, zone: ZoneInfo) -> tuple[str, str]:
    """Where and when the reader collects the order (empty without a pickup point)."""
    point, at = order.pickup_point, order.pickup_at
    if point is None or at is None:
        return "", ""
    place = f"{point.name}, {point.address}"
    return (
        f"\n\nPick them up at {place} on {_when_en(at, zone)}.",
        f"\n\nЗабрать книги: {place}, {_when_ru(at, zone)}.",
    )


def _render_book_held(
    user: User,
    book: Book,
    held_until: datetime,
    app_url: str,
    zone: ZoneInfo,
    *,
    reserved: bool = False,
) -> tuple[str, str]:
    by_language = {item.language: item for item in book.translations}
    title_en, author_en = _titled(book.title, book.author, by_language.get(UiLanguage.EN))
    title_ru, author_ru = _titled(book.title, book.author, by_language.get(UiLanguage.RU))
    profile = f"{app_url}/profile"
    why_en = "which you reserved, is ready" if reserved else "which you were waiting for, is back"
    why_ru = "которую вы забронировали, готова" if reserved else "которую вы ждали, вернулась"
    english = (
        f"Hello {user.full_name},\n\n"
        f"“{title_en}” by {author_en}, {why_en}, and we are keeping "
        f"it for you until {_when_en(held_until, zone)}. Add it to your cart from your profile: "
        f"{profile}\n\n"
        "If you don't take it by then, it goes to the next reader in line. You can also give "
        "it up on your profile.\n\n— Little Dragon library\n"
    )
    russian = (
        f"Здравствуйте, {user.full_name}!\n\n"
        f"книга «{title_ru}» ({author_ru}), {why_ru}, и мы держим её для вас "
        f"до {_when_ru(held_until, zone)}. Добавьте её в корзину в профиле: {profile}\n\n"
        "Если не успеете, книга перейдёт следующему читателю в очереди. Отказаться от неё "
        "тоже можно в профиле.\n\n— Библиотека Little Dragon\n"
    )
    return localized(
        user,
        f"“{title_en}” is held for you",
        f"«{title_ru}» отложена для вас",
        english,
        russian,
    )


async def _book_still_available(session: AsyncSession, book: Book) -> bool:
    """Some copy of the title can still be ordered."""
    group = book.copy_group_id or book.id
    copies = (
        await session.scalars(
            select(Book.id).where(
                func.coalesce(Book.copy_group_id, Book.id) == group,
                Book.is_active,
                Book.status == BookStatus.AVAILABLE,
            )
        )
    ).all()
    return bool(set(copies) - await reserved_book_ids(session, copies))


def build_message(settings: Settings, *, user: User, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = formataddr((user.full_name, user.email))
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="little-dragon.library")
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(body)
    return message


# --- Delivery --------------------------------------------------------------------------


@dataclass
class DeliveryReport:
    sent: int = 0
    retried: int = 0
    failed: int = 0
    expired: int = 0

    @property
    def total(self) -> int:
        return self.sent + self.retried + self.failed + self.expired


async def _compose_book_news(
    session: AsyncSession, notification: Notification, user: User, app_url: str
) -> tuple[str, str] | None:
    book = await session.get(Book, notification.book_id) if notification.book_id else None
    if book is None:
        return None
    if notification.kind is NotificationKind.PURCHASE_ADDED:
        return _render_purchase_added(user, book, app_url)
    # Someone else may have ordered it in the meantime: then the news is stale.
    if not await _book_still_available(session, book):
        return None
    return _render_book_available(user, book, app_url)


async def _compose(
    session: AsyncSession,
    notification: Notification,
    user: User,
    app_url: str,
    now: datetime,
    zone: ZoneInfo,
) -> tuple[str, str] | None:
    """Subject and body of the email, or None when its news is stale."""
    if notification.kind in {NotificationKind.BOOK_HELD, NotificationKind.RESERVATION_READY}:
        hold = await session.get(BookHold, notification.book_id) if notification.book_id else None
        book = await session.get(Book, notification.book_id) if notification.book_id else None
        # Taken, released or expired before the email went out: nothing to announce.
        if hold is None or book is None or hold.user_id != user.id or hold.held_until <= now:
            return None
        return _render_book_held(
            user,
            book,
            hold.held_until,
            app_url,
            zone,
            reserved=notification.kind is NotificationKind.RESERVATION_READY,
        )
    if notification.kind in {NotificationKind.BOOK_AVAILABLE, NotificationKind.PURCHASE_ADDED}:
        return await _compose_book_news(session, notification, user, app_url)
    order = (
        await orders_repo.get_order(session, notification.order_id)
        if notification.order_id
        else None
    )
    if order is None:  # pragma: no cover - every order kind has an order
        return None
    translations = await _translations(session, [item.book_id for item in order.items])
    return _render(notification.kind, user, order, app_url, translations, zone)


def _failed(notification: Notification, error: str, now: datetime, report: DeliveryReport) -> None:
    """Count a failed attempt: try again later with a growing delay, or give up."""
    notification.attempts += 1
    notification.last_error = error[:500]
    if notification.attempts >= MAX_ATTEMPTS:
        notification.status = NotificationStatus.FAILED
        report.failed += 1
    else:
        notification.next_attempt_at = now + BASE_RETRY_DELAY * 2 ** (notification.attempts - 1)
        report.retried += 1


async def _to_telegram(
    telegram: Bot | None, notification: Notification, user: User, text: str, now: datetime
) -> str | None:
    """Send it to the reader's Telegram chat once; returns an error message, if any."""
    if telegram is None or user.telegram_chat_id is None or notification.telegram_sent_at:
        return None
    try:
        await telegram.send(user.telegram_chat_id, text)
    except TelegramError as exc:
        return f"Telegram: {exc}"
    notification.telegram_sent_at = now
    return None


def _push_link(notification: Notification, app_url: str) -> str:
    if notification.book_id is not None:
        return f"{app_url}/books/{notification.book_id}"
    return f"{app_url}/profile"


async def _to_push(
    session: AsyncSession,
    push: PushSender | None,
    notification: Notification,
    user: User,
    message: tuple[str, str, str],
    now: datetime,
) -> str | None:
    """Send it to the reader's browsers once (Web Push); returns an error message, if any."""
    if push is None or notification.push_sent_at or not await has_subscriptions(session, user.id):
        return None
    title, body, url = message
    error = await send_to_user(session, push, user.id, PushMessage(title, body, url), now)
    if error is None:
        notification.push_sent_at = now
    return error


async def deliver_pending(
    session: AsyncSession,
    settings: Settings,
    send: Sender | None,
    *,
    telegram: Bot | None = None,
    push: PushSender | None = None,
    now: datetime | None = None,
    limit: int = 50,
) -> DeliveryReport:
    """Send due notifications by email (and to linked Telegram chats and subscribed browsers).
    Without email (``send`` is None) only readers with Telegram or push are served; the rest
    wait for SMTP. SKIP LOCKED lets several workers run without double sends."""
    now = now or datetime.now(UTC)
    report = DeliveryReport()
    stmt = (
        select(Notification)
        .where(
            Notification.status == NotificationStatus.PENDING,
            Notification.next_attempt_at <= now,
        )
        .order_by(Notification.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True, of=Notification)
    )
    if send is None:
        reachable: list[ColumnElement[bool]] = [User.telegram_chat_id.is_not(None)]
        if push is not None:
            reachable.append(
                select(PushSubscription.id).where(PushSubscription.user_id == User.id).exists()
            )
        stmt = stmt.join(User, User.id == Notification.user_id).where(or_(*reachable))
    batch = (await session.scalars(stmt)).all()
    zone = ZoneInfo((await get_library_settings(session)).timezone if batch else "UTC")

    for notification in batch:
        user = await session.get(User, notification.user_id)
        composed = (
            None
            if now - notification.created_at > MAX_AGE or user is None or not user.is_active
            else await _compose(session, notification, user, settings.app_base_url, now, zone)
        )
        if user is None or composed is None:
            notification.status = NotificationStatus.EXPIRED
            report.expired += 1
            continue
        subject, body = composed
        notification.recipient = user.email
        notification.subject = subject[:300]
        telegram_error = await _to_telegram(
            telegram, notification, user, f"{subject}\n\n{body}", now
        )
        link = _push_link(notification, settings.app_base_url)
        push_error = await _to_push(session, push, notification, user, (subject, body, link), now)
        if send is None:
            # A channel that worked is not repeated on the retry (its *_sent_at is set).
            if telegram_error or push_error:
                _failed(notification, telegram_error or push_error or "", now, report)
            else:
                notification.status = NotificationStatus.SENT
                notification.sent_at = now
                report.sent += 1
            continue
        try:
            await send(build_message(settings, user=user, subject=subject, body=body))
        except (smtplib.SMTPException, OSError) as exc:
            _failed(notification, f"{type(exc).__name__}: {exc}", now, report)
        else:
            notification.status = NotificationStatus.SENT
            notification.sent_at = now
            report.sent += 1

    await session.commit()
    return report


def make_smtp_sender(settings: Settings) -> Sender | None:
    """SMTP sender for the configured server, or None when SMTP_HOST is not set."""
    host = settings.smtp_host
    if not host:
        return None

    def send_sync(message: EmailMessage) -> None:
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if settings.smtp_ssl:
            smtp = smtplib.SMTP_SSL(host, settings.smtp_port, timeout=20, context=context)
        else:
            smtp = smtplib.SMTP(host, settings.smtp_port, timeout=20)
        with smtp:
            if settings.smtp_starttls and not settings.smtp_ssl:
                smtp.starttls(context=context)
            if settings.smtp_username and settings.smtp_password:
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(message)

    async def send(message: EmailMessage) -> None:
        await asyncio.to_thread(send_sync, message)  # smtplib is blocking

    return send


# --- The reader's personal data (account download and deletion) ---


async def export_personal_data(session: AsyncSession, user: User) -> Sections:
    notices = (
        await session.scalars(select(Notification).where(Notification.user_id == user.id))
    ).all()
    devices = (
        await session.scalars(select(PushSubscription).where(PushSubscription.user_id == user.id))
    ).all()
    return {
        "emails": [
            {
                "kind": notice.kind.value,
                "status": notice.status.value,
                "subject": notice.subject,
                "queued_at": notice.created_at.isoformat() if notice.created_at else None,
                "sent_at": notice.sent_at.isoformat() if notice.sent_at else None,
            }
            for notice in notices
        ],
        "devices": [
            {
                "browser": device.user_agent,
                "subscribed_at": device.created_at.isoformat(),
                "last_alert_at": device.last_sent_at.isoformat() if device.last_sent_at else None,
            }
            for device in devices
        ],
    }


async def erase_personal_data(session: AsyncSession, user: User) -> None:
    """Queued notices and the reader's devices for push alerts."""
    await session.execute(delete(Notification).where(Notification.user_id == user.id))
    await session.execute(delete(PushSubscription).where(PushSubscription.user_id == user.id))


HOLDER = PersonalDataHolder(
    context="Notifications",
    tables=frozenset({"notifications", "push_subscriptions"}),
    export=export_personal_data,
    erase=erase_personal_data,
)
