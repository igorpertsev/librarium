"""/admin routes of Catalog: books, copies, covers, tags, series, ISBN lookup, translations."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, UploadFile, status

from app.api.dependencies import (
    MediaStorageDep,
    OpenLibraryDep,
    PaginationDep,
    SessionDep,
    SettingsDep,
    TranslationLookupDep,
)
from app.api.routes.books import LanguageQuery, TagsQuery, tag_slugs
from app.models.enums import (
    BookCategory,
    BookStatus,
)
from app.repositories import books as books_repo
from app.repositories.books import BookFilters
from app.schemas.book import (
    AddCopies,
    BookCreate,
    BookPage,
    BookRead,
    BookSort,
    BookStats,
    BookUpdate,
    BulkBookUpdate,
    BulkResult,
    QualityIssue,
    QualitySummary,
)
from app.schemas.book_import import BookImportRequest, BookImportResult, BookLookup, LookupSeries
from app.schemas.catalog import (
    MergeInto,
    SeriesCreate,
    SeriesRead,
    SeriesUpdate,
    TagBrief,
    TagCreate,
    TagRead,
    TagUpdate,
)
from app.schemas.common import error_responses
from app.schemas.translation import TranslationSuggestion, TranslationSuggestRequest
from app.services import (
    book_import,
    catalog,
    covers,
    duplicates,
)
from app.services import books as books_service
from app.services.tag_suggestions import suggest_tags

# Staff only, and recorded in the activity log: see app/api/routes/admin/__init__.py.
# Routes with ADMIN_ONLY require an administrator.

router = APIRouter(prefix="/admin")


@router.get("/books", response_model=BookPage, responses=error_responses(422))
async def admin_list_books(
    session: SessionDep,
    pagination: PaginationDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    category: BookCategory | None = None,
    book_status: Annotated[BookStatus | None, Query(alias="status")] = None,
    available: bool | None = None,
    include_inactive: bool = False,
    tags: TagsQuery = None,
    series: uuid.UUID | None = None,
    language: LanguageQuery = None,
    quality: Annotated[
        QualityIssue | None,
        Query(description="Titles with this gap (one entry per title, like the catalogue)"),
    ] = None,
    sort: BookSort = BookSort.CREATED_AT,
) -> BookPage:
    items, total = await books_service.list_books(
        session,
        BookFilters(
            q=q.strip() if q else None,
            category=category,
            status=book_status,
            available=available,
            include_inactive=include_inactive,
            tags=tag_slugs(tags),
            series_id=series,
            language=language,
            quality=quality,
        ),
        sort=sort,
        page=pagination.page,
        page_size=pagination.page_size,
        group_copies=quality is not None,
    )
    return BookPage(items=items, total=total, page=pagination.page, page_size=pagination.page_size)


@router.get(
    "/books/quality",
    response_model=QualitySummary,
    description="How many titles lack a cover, description, tags, ISBN or translation, and how "
    "many have machine translations nobody has checked. List them with GET "
    "/admin/books?quality=<issue>.",
)
async def admin_book_quality(session: SessionDep) -> QualitySummary:
    titles, issues = await books_repo.quality_counts(session)
    return QualitySummary(titles=titles, issues=issues)


@router.get(
    "/books/duplicates",
    response_model=list[BookRead],
    responses=error_responses(422),
    description="Titles that look like this book: the same ISBN (hyphens ignored) or the same "
    "title and author (any case). For a warning before adding a duplicate.",
)
async def admin_find_duplicates(
    session: SessionDep,
    isbn: Annotated[str | None, Query(max_length=32)] = None,
    title: Annotated[str | None, Query(max_length=500)] = None,
    author: Annotated[str | None, Query(max_length=300)] = None,
) -> list[BookRead]:
    return await duplicates.find(session, isbn=isbn, title=title, author=author)


@router.get("/books/stats", response_model=BookStats)
async def admin_book_stats(session: SessionDep) -> BookStats:
    return await books_service.stats(session)


@router.post(
    "/books",
    status_code=status.HTTP_201_CREATED,
    response_model=BookRead,
    responses=error_responses(422),
)
async def admin_create_book(body: BookCreate, session: SessionDep) -> BookRead:
    return await books_service.create_book(session, body)


@router.post(
    "/books/import",
    response_model=BookImportResult,
    responses=error_responses(422),
    description="Creates books from CSV text (header row; required columns title, author, "
    "category). All or nothing: with any invalid row nothing is created and `errors` lists "
    "them by line. `dry_run=true` only validates. At most 500 books per import.",
)
async def admin_import_books(
    body: BookImportRequest, session: SessionDep, dry_run: bool = False
) -> BookImportResult:
    result = await book_import.import_books(session, body.csv, dry_run=dry_run)
    return BookImportResult.model_validate(result, from_attributes=True)


@router.post(
    "/translations/suggest",
    response_model=TranslationSuggestion,
    responses=error_responses(422),
    description="Title, author and description of a book in another interface language, for "
    "the librarian to review: the official name of the work from Wikidata (found by the ISBN's "
    "Open Library work), the Wikipedia summary (keep source_url for attribution), and machine "
    "translation of what is still missing when it is set up (machine_available). Saves nothing.",
)
async def admin_suggest_translation(
    body: TranslationSuggestRequest, lookup: TranslationLookupDep
) -> TranslationSuggestion:
    return await lookup.suggest(body)


@router.get(
    "/isbn/{isbn}",
    response_model=BookLookup,
    responses=error_responses(404, 502),
    description="Title, author, description, year, language, cover, series and suggested tags "
    "for an ISBN, from Open "
    "Library. 404 ISBN_NOT_FOUND, 502 LOOKUP_UNAVAILABLE.",
)
async def admin_lookup_isbn(
    isbn: str, openlibrary: OpenLibraryDep, session: SessionDep
) -> BookLookup:
    details = await openlibrary.lookup(isbn)
    series = None
    if details.series_name:
        existing = await catalog.find_series(
            session, name=details.series_name, openlibrary_key=details.series_key
        )
        series = LookupSeries(
            id=existing.id if existing else None,
            name=existing.name if existing else details.series_name,
            openlibrary_key=details.series_key,
            position=details.series_position,
        )
    suggested = await suggest_tags(session, details.subjects)
    return BookLookup(
        isbn=details.isbn,
        title=details.title,
        author=details.author,
        description=details.description,
        publication_year=details.publication_year,
        cover_url=details.cover_url,
        language=details.language,
        series=series,
        suggested_tags=[TagBrief.model_validate(tag) for tag in suggested],
    )


@router.post(
    "/books/{book_id}/copies",
    status_code=status.HTTP_201_CREATED,
    response_model=list[BookRead],
    responses=error_responses(404, 422),
    description="Adds copies of a title (same catalogue data, status available). The catalogue "
    "lists the title once and counts its copies.",
)
async def admin_add_copies(
    book_id: uuid.UUID, body: AddCopies, session: SessionDep
) -> list[BookRead]:
    return await books_service.add_copies(session, book_id, body.count)


@router.post(
    "/books/bulk",
    response_model=BulkResult,
    responses=error_responses(400, 404, 422),
    description="One change (status, category, condition, tags to add or remove, or removal "
    "from the catalogue) for every copy of up to 200 titles, all or nothing.",
)
async def admin_bulk_update_books(body: BulkBookUpdate, session: SessionDep) -> BulkResult:
    return await books_service.bulk_update(session, body)


@router.post(
    "/books/{book_id}/cover",
    response_model=BookRead,
    responses=error_responses(400, 404, 413, 422),
    description="Upload a cover (JPEG, PNG or WebP, at most 5 MB) for every copy of the title. "
    "It is stored as WebP in three sizes; cover_url becomes /media/covers/<name>-L.webp.",
)
async def admin_upload_cover(
    book_id: uuid.UUID,
    file: UploadFile,
    session: SessionDep,
    settings: SettingsDep,
    storage: MediaStorageDep,
) -> BookRead:
    data = await file.read(settings.max_cover_bytes + 1)
    return await covers.upload(
        session,
        book_id,
        data,
        storage=storage,
        max_bytes=settings.max_cover_bytes,
    )


@router.get("/books/{book_id}", response_model=BookRead, responses=error_responses(404, 422))
async def admin_get_book(book_id: uuid.UUID, session: SessionDep) -> BookRead:
    return await books_service.get_book(session, book_id, include_inactive=True)


@router.patch("/books/{book_id}", response_model=BookRead, responses=error_responses(404, 422))
async def admin_update_book(book_id: uuid.UUID, body: BookUpdate, session: SessionDep) -> BookRead:
    return await books_service.update_book(session, book_id, body)


@router.delete(
    "/books/{book_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(404, 422),
    description="Soft delete: the book disappears from the catalogue and from carts, while "
    "existing orders keep referencing it.",
)
async def admin_delete_book(book_id: uuid.UUID, session: SessionDep) -> Response:
    await books_service.deactivate_book(session, book_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/tags",
    status_code=status.HTTP_201_CREATED,
    response_model=TagRead,
    responses=error_responses(400, 409, 422),
)
async def admin_create_tag(body: TagCreate, session: SessionDep) -> TagRead:
    tag = await catalog.create_tag(session, body)
    return TagRead(id=tag.id, slug=tag.slug, name_en=tag.name_en, name_ru=tag.name_ru)


@router.patch("/tags/{tag_id}", response_model=TagRead, responses=error_responses(404, 409, 422))
async def admin_update_tag(tag_id: uuid.UUID, body: TagUpdate, session: SessionDep) -> TagRead:
    await catalog.update_tag(session, tag_id, body)
    return next(t for t in await catalog.list_tags(session) if t.id == tag_id)


@router.delete(
    "/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT, responses=error_responses(404, 422)
)
async def admin_delete_tag(tag_id: uuid.UUID, session: SessionDep) -> Response:
    """The tag disappears from every book."""
    await catalog.delete_tag(session, tag_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/tags/{tag_id}/merge",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(400, 404, 422),
    description="Books with this tag get the tag `into_id` instead; this tag is deleted.",
)
async def admin_merge_tag(tag_id: uuid.UUID, body: MergeInto, session: SessionDep) -> Response:
    await catalog.merge_tags(session, tag_id, body.into_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/series",
    status_code=status.HTTP_201_CREATED,
    response_model=SeriesRead,
    responses=error_responses(409, 422),
)
async def admin_create_series(body: SeriesCreate, session: SessionDep) -> SeriesRead:
    return await catalog.create_series(session, body)


@router.patch(
    "/series/{series_id}", response_model=SeriesRead, responses=error_responses(404, 409, 422)
)
async def admin_update_series(
    series_id: uuid.UUID, body: SeriesUpdate, session: SessionDep
) -> SeriesRead:
    return await catalog.update_series(session, series_id, body)


@router.delete(
    "/series/{series_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(404, 422),
    description="Deletes the series; its books stay in the catalogue without a series.",
)
async def admin_delete_series(series_id: uuid.UUID, session: SessionDep) -> Response:
    await catalog.delete_series(session, series_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/series/{series_id}/merge",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(400, 404, 422),
    description="Moves the books to the series `into_id` (keeping their volume numbers) and "
    "deletes this series.",
)
async def admin_merge_series(
    series_id: uuid.UUID, body: MergeInto, session: SessionDep
) -> Response:
    await catalog.merge_series(session, series_id, body.into_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
