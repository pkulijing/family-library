from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, load_settings
from .db import BookRepository
from .routers import books as books_router
from .routers import lookup as lookup_router
from .routers import options as options_router
from .routers import unresolved as unresolved_router
from .services.cover_store import CoverStore
from .services.providers.base import MetadataProvider
from .services.providers.chain import ProviderChain
from .services.providers.douban import DoubanProvider
from .services.providers.isbn_work import IsbnWorkProvider
from .services.providers.openlibrary import OpenLibraryProvider

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _build_default_providers(settings: Settings, client: httpx.AsyncClient) -> ProviderChain:
    providers: list[MetadataProvider] = []
    if settings.isbn_work_api_key:
        providers.append(IsbnWorkProvider(client, settings.isbn_work_api_key))
    if settings.douban_enabled:
        providers.append(DoubanProvider(client, min_interval=settings.douban_min_interval))
    if settings.openlibrary_enabled:
        providers.append(OpenLibraryProvider(client))
    return ProviderChain(providers)


def create_app(
    settings: Settings | None = None,
    provider_chain: ProviderChain | None = None,
    cover_store: CoverStore | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.covers_dir.mkdir(parents=True, exist_ok=True)

    repo = BookRepository(cfg.db_path)
    owns_http_client = provider_chain is None or cover_store is None
    http_client = httpx.AsyncClient(timeout=cfg.request_timeout) if owns_http_client else None

    active_chain = provider_chain or _build_default_providers(cfg, http_client)  # type: ignore[arg-type]
    active_cover_store = cover_store or CoverStore(
        cfg.covers_dir,
        timeout=cfg.request_timeout,
        client=http_client,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        repo.close()
        if http_client is not None:
            await http_client.aclose()

    application = FastAPI(title="家庭图书馆", version="0.2.0", lifespan=lifespan)
    application.state.settings = cfg
    application.state.repo = repo
    application.state.provider_chain = active_chain
    application.state.cover_store = active_cover_store

    @application.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "providers": active_chain.provider_names,
        }

    application.include_router(lookup_router.router)
    application.include_router(books_router.router)
    application.include_router(options_router.router)
    application.include_router(unresolved_router.router)

    application.mount("/covers", StaticFiles(directory=str(cfg.covers_dir)), name="covers")

    js_dir = STATIC_DIR / "js"
    if js_dir.is_dir():
        application.mount("/js", StaticFiles(directory=str(js_dir)), name="js")

    vendor_dir = STATIC_DIR / "vendor"
    if vendor_dir.is_dir():
        application.mount("/vendor", StaticFiles(directory=str(vendor_dir)), name="vendor")

    @application.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @application.get("/styles.css", include_in_schema=False)
    def serve_styles() -> FileResponse:
        return FileResponse(STATIC_DIR / "styles.css", media_type="text/css")

    @application.get("/manifest.json", include_in_schema=False)
    def serve_manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    @application.get("/icon.svg", include_in_schema=False)
    def serve_icon() -> FileResponse:
        return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")

    return application


app = create_app()
