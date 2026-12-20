from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..db import _UNSET
from ..models import (
    OpenLibrarySettingsOut,
    OpenLibrarySettingsUpdate,
    OpenLibraryTestRequest,
    OpenLibraryTestResponse,
)
from ..services.providers.runtime import probe_openlibrary_connection

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _build_settings_out(request: Request) -> OpenLibrarySettingsOut:
    cfg = request.app.state.settings
    runtime = request.app.state.provider_runtime
    return OpenLibrarySettingsOut(
        enabled=runtime.openlibrary_enabled,
        proxy=runtime.openlibrary_proxy,
        connect_timeout=cfg.openlibrary_connect_timeout,
        env_default_enabled=cfg.openlibrary_enabled,
        env_default_proxy=cfg.openlibrary_proxy,
        active_providers=runtime.active_providers,
    )


@router.get("/openlibrary", response_model=OpenLibrarySettingsOut)
def get_openlibrary_settings(request: Request) -> OpenLibrarySettingsOut:
    return _build_settings_out(request)


@router.patch("/openlibrary", response_model=OpenLibrarySettingsOut)
async def update_openlibrary_settings(
    payload: OpenLibrarySettingsUpdate,
    request: Request,
) -> OpenLibrarySettingsOut:
    sent = payload.model_dump(exclude_unset=True)
    if "enabled" in sent and payload.enabled is None:
        raise HTTPException(status_code=400, detail="enabled 不能为空")

    runtime = request.app.state.provider_runtime
    await runtime.update_openlibrary_settings(
        enabled=payload.enabled if "enabled" in sent else _UNSET,
        proxy=payload.proxy if "proxy" in sent else _UNSET,
    )
    return _build_settings_out(request)


@router.post("/openlibrary/test", response_model=OpenLibraryTestResponse)
async def test_openlibrary_connection(
    request: Request,
    payload: OpenLibraryTestRequest | None = None,
) -> OpenLibraryTestResponse:
    cfg = request.app.state.settings
    runtime = request.app.state.provider_runtime
    if payload is not None and "proxy" in payload.model_dump(exclude_unset=True):
        target_proxy = payload.proxy
    else:
        target_proxy = runtime.openlibrary_proxy

    result = await probe_openlibrary_connection(
        proxy=target_proxy,
        request_timeout=cfg.request_timeout,
        connect_timeout=cfg.openlibrary_connect_timeout,
    )
    return OpenLibraryTestResponse(**result)
