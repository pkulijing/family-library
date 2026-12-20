from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from ..db import _UNSET, DuplicateOptionError
from ..models import (
    OptionCreate,
    OptionOut,
    OptionsSummaryOut,
    OptionUpdate,
    row_to_option_out,
)

router = APIRouter(prefix="/api/options", tags=["options"])


@router.get("", response_model=OptionsSummaryOut)
def list_options(request: Request) -> OptionsSummaryOut:
    summary = request.app.state.repo.get_options_summary()
    return OptionsSummaryOut(
        shelves=[row_to_option_out(row) for row in summary["shelves"]],
        owners=[row_to_option_out(row) for row in summary["owners"]],
        sell_reasons=[row_to_option_out(row) for row in summary["sell_reasons"]],
        defaults=summary["defaults"],
        unassigned_counts=summary["unassigned_counts"],
    )


@router.post("", response_model=OptionOut, status_code=201)
def create_option(payload: OptionCreate, request: Request) -> OptionOut:
    repo = request.app.state.repo
    try:
        created = repo.create_option(
            category=payload.category,
            name=payload.name,
            is_default=payload.is_default,
        )
    except DuplicateOptionError as exc:
        raise HTTPException(status_code=409, detail="该选项已存在") from exc
    return row_to_option_out(created)


@router.patch("/{option_id}", response_model=OptionOut)
def update_option(
    option_id: int,
    payload: OptionUpdate,
    request: Request,
) -> OptionOut:
    sent = payload.model_dump(exclude_unset=True)
    if "name" in sent and payload.name is None:
        raise HTTPException(status_code=400, detail="名称不能为空")
    if "is_default" in sent and payload.is_default is None:
        raise HTTPException(status_code=400, detail="is_default 不能为空")

    repo = request.app.state.repo
    try:
        updated = repo.update_option(
            option_id,
            name=sent["name"] if "name" in sent else _UNSET,
            is_default=sent["is_default"] if "is_default" in sent else _UNSET,
            sync_books=payload.sync_books,
        )
    except DuplicateOptionError as exc:
        raise HTTPException(status_code=409, detail="已存在同名选项") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="未找到该选项")
    return row_to_option_out(updated)


@router.delete("/{option_id}", status_code=204)
def delete_option(option_id: int, request: Request) -> Response:
    deleted = request.app.state.repo.delete_option(option_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="未找到该选项")
    return Response(status_code=204)
