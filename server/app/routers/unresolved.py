from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from ..db import _UNSET, InvalidSellReasonError
from ..isbn import InvalidIsbnError, canonicalize_isbn, isbn13_to_isbn10
from ..models import (
    BookMetadataOut,
    UnresolvedAttachBookRequest,
    UnresolvedCreateResponse,
    UnresolvedEnrichRequest,
    UnresolvedIsbnCreate,
    UnresolvedIsbnOut,
    UnresolvedIsbnUpdate,
    UnresolvedRetryResponse,
    row_to_book_out,
    row_to_unresolved_out,
)

router = APIRouter(prefix="/api/unresolved", tags=["unresolved"])


def _sanitize_tsv_cell(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(str(value).replace("\t", " ").splitlines()).strip()


@router.get("")
def list_unresolved(
    request: Request,
    status: Literal["pending", "resolved", "all"] = Query(default="pending"),
    q: str | None = Query(default=None),
) -> dict:
    repo = request.app.state.repo
    rows = repo.list_unresolved(status=status, q=q)
    items = [row_to_unresolved_out(row) for row in rows]
    return {
        "items": items,
        "total": len(items),
        "stats": repo.unresolved_stats(),
    }


@router.get("/export")
def export_unresolved(
    request: Request,
    status: Literal["pending", "resolved", "all"] = Query(default="pending"),
    format: Literal["json", "txt"] = Query(default="json"),
) -> Response:
    rows = request.app.state.repo.list_unresolved(status=status)
    items = [row_to_unresolved_out(row).model_dump() for row in rows]

    if format == "txt":
        lines = ["isbn13\tisbn10\traw_isbn\ttitle\tnote"]
        for item in items:
            lines.append(
                "\t".join(
                    [
                        _sanitize_tsv_cell(item.get("isbn")),
                        _sanitize_tsv_cell(item.get("isbn10")),
                        _sanitize_tsv_cell(item.get("raw_isbn")),
                        _sanitize_tsv_cell(item.get("title") or item.get("book_title")),
                        _sanitize_tsv_cell(item.get("note")),
                    ]
                )
            )
        return PlainTextResponse(
            content="\n".join(lines) + "\n",
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="unresolved-isbns.txt"',
            },
        )

    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "count": len(items),
        "items": items,
    }
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": 'attachment; filename="unresolved-isbns.json"',
        },
    )


@router.post("", response_model=UnresolvedCreateResponse, status_code=201)
def record_unresolved(
    payload: UnresolvedIsbnCreate,
    request: Request,
) -> UnresolvedCreateResponse:
    try:
        isbn = canonicalize_isbn(payload.isbn)
    except InvalidIsbnError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    isbn10 = isbn13_to_isbn10(isbn)
    raw_val = payload.raw_isbn or payload.isbn.strip()
    repo = request.app.state.repo

    if payload.add_to_library and not payload.title:
        raise HTTPException(status_code=400, detail="加入书库时书名不能为空")

    sent = payload.model_dump(exclude_unset=True)
    shelf_val = sent["shelf"] if "shelf" in sent else _UNSET
    owner_val = sent["owner"] if "owner" in sent else _UNSET

    item_row, book_row = repo.record_unresolved_with_book(
        isbn=isbn,
        raw_isbn=raw_val,
        isbn10=isbn10,
        title=payload.title,
        shelf=shelf_val,
        owner=owner_val,
        note=payload.note,
        status=payload.status.value,
        provider_errors=payload.provider_errors,
        add_to_library=payload.add_to_library,
        apply_defaults=True,
    )
    return UnresolvedCreateResponse(
        item=row_to_unresolved_out(item_row),
        book=row_to_book_out(book_row) if book_row is not None else None,
    )


@router.post("/{item_id}/book", response_model=UnresolvedCreateResponse)
def attach_book_to_unresolved(
    item_id: int,
    payload: UnresolvedAttachBookRequest,
    request: Request,
) -> UnresolvedCreateResponse:
    sent = payload.model_dump(exclude_unset=True)
    result = request.app.state.repo.attach_manual_book_to_unresolved(
        item_id,
        title=payload.title,
        shelf=sent["shelf"] if "shelf" in sent else _UNSET,
        owner=sent["owner"] if "owner" in sent else _UNSET,
        note=sent["note"] if "note" in sent else _UNSET,
        status=payload.status.value,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")
    item_row, book_row = result
    return UnresolvedCreateResponse(
        item=row_to_unresolved_out(item_row),
        book=row_to_book_out(book_row),
    )


@router.patch("/{item_id}", response_model=UnresolvedIsbnOut)
def update_unresolved(
    item_id: int,
    payload: UnresolvedIsbnUpdate,
    request: Request,
) -> UnresolvedIsbnOut:
    patch = payload.model_dump(exclude_unset=True)
    if "status" in patch and patch["status"] is None:
        raise HTTPException(status_code=400, detail="状态不能为空")
    updated = request.app.state.repo.update_unresolved(item_id, patch)
    if updated is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")
    return row_to_unresolved_out(updated)


@router.post("/{item_id}/retry", response_model=UnresolvedRetryResponse)
async def retry_unresolved(
    item_id: int,
    request: Request,
) -> UnresolvedRetryResponse:
    repo = request.app.state.repo
    item = repo.get_unresolved_by_id(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")

    chain = request.app.state.provider_chain
    metadata, errors = await chain.lookup(item["isbn"])

    updated_item = repo.bump_unresolved_attempt(
        item_id,
        last_tried_at=int(time.time() * 1000),
        provider_errors=errors,
    )
    if updated_item is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")
    existing_book = repo.find_by_isbn(updated_item["isbn"])

    return UnresolvedRetryResponse(
        found=metadata is not None,
        item=row_to_unresolved_out(updated_item),
        metadata=(
            BookMetadataOut(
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
            )
            if metadata is not None
            else None
        ),
        existing_book=row_to_book_out(existing_book) if existing_book is not None else None,
        provider_errors=errors,
    )


@router.post("/{item_id}/enrich", response_model=UnresolvedCreateResponse)
async def enrich_unresolved(
    item_id: int,
    payload: UnresolvedEnrichRequest,
    request: Request,
) -> UnresolvedCreateResponse:
    repo = request.app.state.repo
    cover_store = request.app.state.cover_store
    data = payload.model_dump(exclude_unset=True)
    data["title"] = payload.title
    if "source" in data:
        data["source"] = payload.source
    if "status" in data and data["status"] is not None:
        data["status"] = payload.status.value

    try:
        result = repo.enrich_unresolved_and_book(
            item_id,
            data,
            default_status=payload.status.value,
        )
    except InvalidSellReasonError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")
    item_row, book_row = result

    if payload.cover_url:
        cover_file = await cover_store.download_and_save(book_row["isbn"], payload.cover_url)
        if cover_file:
            replaced = repo.replace_cover_file(book_row["id"], cover_file)
            if replaced is not None:
                book_row, replaced_cover = replaced
                if replaced_cover and replaced_cover != cover_file:
                    repo.remove_cover_if_unreferenced(cover_store, replaced_cover)
            else:
                repo.remove_cover_if_unreferenced(cover_store, cover_file)

    return UnresolvedCreateResponse(
        item=row_to_unresolved_out(item_row),
        book=row_to_book_out(book_row),
    )


@router.delete("/{item_id}", status_code=204)
def delete_unresolved(item_id: int, request: Request) -> Response:
    deleted = request.app.state.repo.delete_unresolved(item_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="未找到该待补全记录")
    return Response(status_code=204)
