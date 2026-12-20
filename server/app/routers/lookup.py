from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..isbn import InvalidIsbnError, canonicalize_isbn, isbn13_to_isbn10
from ..models import BookMetadataOut, LookupResponse, row_to_book_out, row_to_unresolved_out
from ..services.cover_store import DisallowedCoverHostError

router = APIRouter(prefix="/api", tags=["lookup"])


@router.get("/lookup/{raw_isbn}", response_model=LookupResponse)
async def lookup_isbn(raw_isbn: str, request: Request) -> LookupResponse:
    try:
        isbn = canonicalize_isbn(raw_isbn)
    except InvalidIsbnError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cleaned_raw = raw_isbn.strip()
    isbn10 = isbn13_to_isbn10(isbn)
    repo = request.app.state.repo
    existing = repo.find_by_isbn(isbn)
    if existing is not None:
        return LookupResponse(
            status="already_exists",
            isbn=isbn,
            raw_isbn=cleaned_raw,
            isbn10=isbn10,
            book=row_to_book_out(existing),
        )

    chain = request.app.state.provider_chain
    metadata, errors = await chain.lookup(isbn)
    if metadata is None:
        existing_unresolved = repo.find_unresolved_by_isbn(isbn)
        return LookupResponse(
            status="not_found",
            isbn=isbn,
            raw_isbn=cleaned_raw,
            isbn10=isbn10,
            unresolved=(
                row_to_unresolved_out(existing_unresolved)
                if existing_unresolved is not None
                else None
            ),
            provider_errors=errors,
        )

    return LookupResponse(
        status="fetched",
        isbn=isbn,
        raw_isbn=cleaned_raw,
        isbn10=isbn10,
        metadata=BookMetadataOut(
            isbn=metadata.isbn,
            title=metadata.title,
            subtitle=metadata.subtitle,
            author=metadata.author,
            translator=metadata.translator,
            publisher=metadata.publisher,
            pub_date=metadata.pub_date,
            pages=metadata.pages,
            price=metadata.price,
            description=metadata.description,
            douban_rating=metadata.douban_rating,
            douban_url=metadata.douban_url,
            cover_url=metadata.cover_url,
            tags=metadata.tags,
            source=metadata.source,
        ),
        provider_errors=errors,
    )


@router.get("/cover-proxy")
async def cover_proxy(
    request: Request,
    url: str = Query(..., min_length=1, description="Allowlisted cover image URL"),
) -> Response:
    cover_store = request.app.state.cover_store
    try:
        result = await cover_store.fetch_bytes(url)
    except DisallowedCoverHostError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result is None:
        raise HTTPException(status_code=502, detail="封面图片拉取失败")

    data, content_type = result
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )
