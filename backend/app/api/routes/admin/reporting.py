"""/admin routes of Reporting & Audit: reports and the activity log."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Response

from app.api.dependencies import (
    ADMIN_ONLY,
    PaginationDep,
    SessionDep,
)
from app.core.exceptions import BadRequestError
from app.schemas.audit import AuditEventRead, AuditPage
from app.schemas.common import error_responses
from app.schemas.report import CategoryLoansRead, DemandRead, MonthStatsRead, ReportSummaryRead
from app.services import (
    audit,
    reports,
)
from app.services import library_settings as settings_service

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


MAX_REPORT_DAYS = 366


def _period(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    """Default: the last 30 days up to today (both inclusive)."""
    end = date_to or datetime.now(UTC).date()
    start = date_from or end - timedelta(days=29)
    if start > end or (end - start).days >= MAX_REPORT_DAYS:
        raise BadRequestError(
            f"Choose a period of at most {MAX_REPORT_DAYS} days that ends after it starts",
            code="INVALID_PERIOD",
        )
    return start, end


@router.get(
    "/reports/summary",
    response_model=ReportSummaryRead,
    responses=error_responses(400, 422),
    description="Orders placed, loans (orders handed over) and their books, returns, revenue "
    "(orders handed over), readers and the 10 most borrowed books in the period; overdue "
    "loans right now. Default period: the last 30 days.",
)
async def admin_report_summary(
    session: SessionDep, date_from: date | None = None, date_to: date | None = None
) -> ReportSummaryRead:
    start, end = _period(date_from, date_to)
    report = await reports.summary(session, start, end)
    return ReportSummaryRead.model_validate(report, from_attributes=True)


@router.get(
    "/reports/demand",
    response_model=DemandRead,
    responses=error_responses(400, 422),
    description="What readers want: the titles with the most readers waiting and the most "
    '"want to read" saves (right now, with the number of copies), and the tags of the books '
    "lent in the period. Default period: the last 30 days.",
)
async def admin_report_demand(
    session: SessionDep, date_from: date | None = None, date_to: date | None = None
) -> DemandRead:
    start, end = _period(date_from, date_to)
    return DemandRead.model_validate(
        await reports.demand(session, start, end), from_attributes=True
    )


MonthsQuery = Annotated[int, Query(ge=1, le=36, description="How many months, up to this one")]


async def _monthly(session: SessionDep, months: int) -> list[reports.MonthStats]:
    zone = ZoneInfo((await settings_service.get_library_settings(session)).timezone)
    today = datetime.now(UTC).astimezone(zone).date()
    return await reports.monthly(session, until=today, months=months, zone=zone)


@router.get("/reports/monthly", response_model=list[MonthStatsRead], responses=error_responses(422))
async def admin_report_monthly(
    session: SessionDep, months: MonthsQuery = 12
) -> list[MonthStatsRead]:
    """Loans, returns, active and new readers per calendar month, oldest first."""
    return [
        MonthStatsRead.model_validate(m, from_attributes=True)
        for m in await _monthly(session, months)
    ]


@router.get(
    "/reports/monthly.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, **error_responses(422)},
)
async def admin_report_monthly_csv(session: SessionDep, months: MonthsQuery = 12) -> Response:
    """The monthly figures as CSV (UTF-8 with BOM for spreadsheet apps)."""
    content = "\ufeff" + reports.monthly_csv(await _monthly(session, months))
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="library-by-month-{months}.csv"'},
    )


@router.get(
    "/reports/categories",
    response_model=list[CategoryLoansRead],
    responses=error_responses(400, 422),
)
async def admin_report_categories(
    session: SessionDep, date_from: date | None = None, date_to: date | None = None
) -> list[CategoryLoansRead]:
    """Books handed over in the period by category, most first (default: the last 30 days)."""
    start, end = _period(date_from, date_to)
    found = await reports.categories(session, start, end)
    return [CategoryLoansRead.model_validate(c, from_attributes=True) for c in found]


@router.get(
    "/reports/orders.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, **error_responses(400, 422)},
    description="Orders placed in the period as CSV (UTF-8 with BOM for spreadsheet apps).",
)
async def admin_report_orders_csv(
    session: SessionDep, date_from: date | None = None, date_to: date | None = None
) -> Response:
    start, end = _period(date_from, date_to)
    content = "\ufeff" + await reports.orders_csv(session, start, end)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="orders-{start}-to-{end}.csv"',
        },
    )


@router.get(
    "/audit",
    response_model=AuditPage,
    responses=error_responses(422),
    dependencies=ADMIN_ONLY,
)
async def admin_audit_log(
    session: SessionDep, pagination: PaginationDep, actor_id: uuid.UUID | None = None
) -> AuditPage:
    """Changes made by staff, newest first (administrators only)."""
    items, total = await audit.list_events(
        session, page=pagination.page, page_size=pagination.page_size, actor_id=actor_id
    )
    return AuditPage(
        items=[AuditEventRead.model_validate(item, from_attributes=True) for item in items],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )
