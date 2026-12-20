from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from ..db import _UNSET, DuplicateIsbnError, InvalidSellReasonError
from ..isbn import InvalidIsbnError, canonicalize_isbn
from ..models import (
    BookBatchUpdate,
    BookBatchUpdateResponse,
    BookCreate,
    BookOut,
    BookUpdate,
    ReadingStatus,
    row_to_book_out,
    row_to_option_out,
    row_to_unresolved_out,
)

router = APIRouter(prefix="/api", tags=["books"])


@router.get("/books")
def list_books(
    request: Request,
    q: str | None = Query(default=None),
    status: ReadingStatus | None = Query(default=None),
    sell_reason: str | None = Query(default=None),
    shelf: str | None = Query(default=None),
    owner: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    rating_min: float | None = Query(default=None, ge=0.0, le=10.0),
    rating_max: float | None = Query(default=None, ge=0.0, le=10.0),
    rating_lt: float | None = Query(default=None, gt=0.0, le=10.0),
    unrated: bool | None = Query(default=None),
) -> dict:
    repo = request.app.state.repo
    rows = repo.list_books(
        q=q,
        status=status.value if status is not None else None,
        sell_reason=sell_reason,
        shelf=shelf,
        owner=owner,
        tag=tag,
        rating_min=rating_min,
        rating_max=rating_max,
        rating_lt=rating_lt,
        unrated=unrated,
    )
    items = [row_to_book_out(row) for row in rows]
    return {
        "items": items,
        "total": len(items),
        "shelves": repo.list_shelves(),
        "owners": repo.list_owners(),
        "sell_reasons": repo.list_sell_reasons(),
        "tags": repo.list_tags(),
        "stats": repo.stats(),
    }


@router.post("/books", response_model=BookOut, status_code=201)
async def create_book(payload: BookCreate, request: Request) -> BookOut | JSONResponse:
    try:
        isbn = canonicalize_isbn(payload.isbn)
    except InvalidIsbnError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    repo = request.app.state.repo
    cover_store = request.app.state.cover_store

    sent = payload.model_dump(exclude_unset=True)
    record = payload.model_dump()
    need_defaults = (
        "shelf" not in sent
        or "owner" not in sent
        or (payload.status == ReadingStatus.read_sell and "sell_reason" not in sent)
    )
    if need_defaults:
        defaults = repo.get_defaults()
        if "shelf" not in sent:
            record["shelf"] = defaults.get("shelf")
        if "owner" not in sent:
            record["owner"] = defaults.get("owner")
        if payload.status == ReadingStatus.read_sell and "sell_reason" not in sent:
            record["sell_reason"] = defaults.get("sell_reason")
    if payload.status != ReadingStatus.read_sell:
        record["sell_reason"] = None
    record["isbn"] = isbn
    record["status"] = payload.status.value
    record["source"] = payload.source or "manual"
    record["cover_file"] = None

    try:
        created = repo.create(record)
    except InvalidSellReasonError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DuplicateIsbnError as exc:
        existing_out = (
            row_to_book_out(exc.existing_book).model_dump()
            if exc.existing_book is not None
            else None
        )
        return JSONResponse(
            status_code=409,
            content={
                "detail": "这本书已在你的图书馆",
                "existing_book": existing_out,
            },
        )

    if record["source"] != "manual":
        repo.mark_unresolved_resolved_by_isbn(isbn, book_id=created["id"])
    else:
        repo.link_unresolved_book_by_isbn(isbn, book_id=created["id"])

    if payload.cover_url:
        cover_file = await cover_store.download_and_save(isbn, payload.cover_url)
        if cover_file:
            replaced = repo.replace_cover_file(created["id"], cover_file)
            if replaced is not None:
                created, replaced_cover = replaced
                if replaced_cover and replaced_cover != cover_file:
                    repo.remove_cover_if_unreferenced(cover_store, replaced_cover)
            else:
                repo.remove_cover_if_unreferenced(cover_store, cover_file)

    return row_to_book_out(created)


@router.patch("/books/batch", response_model=BookBatchUpdateResponse)
def batch_update_books(
    payload: BookBatchUpdate,
    request: Request,
) -> BookBatchUpdateResponse:
    sent = payload.model_dump(exclude_unset=True)
    if not any(key in sent for key in ("shelf", "owner", "status", "sell_reason")):
        raise HTTPException(status_code=400, detail="请至少选择一项要修改的属性")
    if "status" in sent and payload.status is None:
        raise HTTPException(status_code=400, detail="阅读状态不能为空")

    status_val = (
        payload.status.value
        if "status" in sent and payload.status is not None
        else _UNSET
    )
    try:
        updated = request.app.state.repo.batch_update_books(
            payload.book_ids,
            status=status_val,
            sell_reason=sent["sell_reason"] if "sell_reason" in sent else _UNSET,
            shelf=sent["shelf"] if "shelf" in sent else _UNSET,
            owner=sent["owner"] if "owner" in sent else _UNSET,
        )
    except (InvalidSellReasonError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BookBatchUpdateResponse(updated=updated)


@router.get("/books/{book_id}", response_model=BookOut)
def get_book(book_id: int, request: Request) -> BookOut:
    row = request.app.state.repo.get_by_id(book_id)
    if row is None:
        raise HTTPException(status_code=404, detail="未找到该书")
    return row_to_book_out(row)


@router.patch("/books/{book_id}", response_model=BookOut)
def update_book(book_id: int, payload: BookUpdate, request: Request) -> BookOut:
    patch = payload.model_dump(exclude_unset=True)
    if "status" in patch and patch["status"] is not None:
        status_val = patch["status"]
        patch["status"] = status_val.value if isinstance(status_val, ReadingStatus) else status_val

    try:
        updated = request.app.state.repo.update(book_id, patch)
    except InvalidSellReasonError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="未找到该书")
    return row_to_book_out(updated)


@router.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: int, request: Request) -> Response:
    repo = request.app.state.repo
    deleted = repo.delete(book_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="未找到该书")
    repo.remove_cover_if_unreferenced(request.app.state.cover_store, deleted.get("cover_file"))
    return Response(status_code=204)


@router.get("/export")
def export_books(request: Request) -> JSONResponse:
    snapshot = request.app.state.repo.export_snapshot()
    books = [row_to_book_out(row).model_dump() for row in snapshot["books"]]
    unresolved = [row_to_unresolved_out(row).model_dump() for row in snapshot["unresolved"]]
    shelves = [row_to_option_out(row).model_dump() for row in snapshot["shelves"]]
    owners = [row_to_option_out(row).model_dump() for row in snapshot["owners"]]
    sell_reasons = [row_to_option_out(row).model_dump() for row in snapshot["sell_reasons"]]
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "count": len(books),
        "books": books,
        "unresolved": unresolved,
        "options": {
            "shelves": shelves,
            "owners": owners,
            "sell_reasons": sell_reasons,
        },
    }
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": 'attachment; filename="family-library-export.json"',
        },
    )
