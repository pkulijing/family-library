from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..models import ReadingStatus, StatsResponseOut

router = APIRouter(prefix="/api", tags=["stats"])


@router.get("/stats", response_model=StatsResponseOut)
def get_stats(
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
) -> StatsResponseOut:
    repo = request.app.state.repo
    result = repo.get_statistics_snapshot(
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
    return StatsResponseOut(**result)
