from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

from .config import Settings, load_settings
from .db import BookRepository
from .routers import books as books_router
from .routers import lookup as lookup_router
from .routers import options as options_router
from .routers import settings as settings_router
from .routers import stats as stats_router
from .routers import unresolved as unresolved_router
from .services.cover_store import CoverStore
from .services.providers.chain import ProviderChain
from .services.providers.runtime import ProviderRuntime

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class _NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "no-cache"
        return response


def _compute_static_asset_version(static_dir: Path) -> str:
    digest = hashlib.sha256()
    candidates = [
        static_dir / "index.html",
        static_dir / "styles.css",
        static_dir / "manifest.json",
    ]
    js_dir = static_dir / "js"
    if js_dir.is_dir():
        candidates.extend(sorted(p for p in js_dir.glob("*.js") if p.is_file()))
    for path in sorted(candidates, key=lambda p: p.relative_to(static_dir).as_posix()):
        if not path.is_file():
            continue
        digest.update(path.relative_to(static_dir).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:10]


def _render_index_html(static_dir: Path, asset_version: str) -> str:
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    return html.replace(
        'href="/styles.css"', f'href="/styles.css?v={asset_version}"'
    ).replace(
        'src="/js/app.js"', f'src="/js/app.js?v={asset_version}"'
    )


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

    application = FastAPI(title="家庭图书馆", version="0.2.0")

    def _on_chain_updated(new_chain: ProviderChain) -> None:
        application.state.provider_chain = new_chain

    runtime = ProviderRuntime(
        settings=cfg,
        repo=repo,
        default_client=http_client,
        custom_provider_chain=provider_chain,
        on_chain_updated=_on_chain_updated,
    )
    active_cover_store = cover_store or CoverStore(
        cfg.covers_dir,
        timeout=cfg.request_timeout,
        client=http_client,
        openlibrary_client_provider=runtime.acquire_openlibrary_client,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        repo.close()
        await runtime.aclose()

    application.router.lifespan_context = lifespan
    application.state.settings = cfg
    application.state.repo = repo
    application.state.provider_runtime = runtime
    application.state.provider_chain = runtime.provider_chain
    application.state.cover_store = active_cover_store

    @application.get("/api/health")
    def health(request: Request) -> dict:
        return {
            "status": "ok",
            "providers": request.app.state.provider_chain.provider_names,
        }

    application.include_router(lookup_router.router)
    application.include_router(books_router.router)
    application.include_router(stats_router.router)
    application.include_router(options_router.router)
    application.include_router(settings_router.router)
    application.include_router(unresolved_router.router)

    application.mount("/covers", StaticFiles(directory=str(cfg.covers_dir)), name="covers")

    js_dir = STATIC_DIR / "js"
    if js_dir.is_dir():
        application.mount("/js", _NoCacheStaticFiles(directory=str(js_dir)), name="js")

    vendor_dir = STATIC_DIR / "vendor"
    if vendor_dir.is_dir():
        application.mount("/vendor", StaticFiles(directory=str(vendor_dir)), name="vendor")

    asset_version = _compute_static_asset_version(STATIC_DIR)
    index_html = _render_index_html(STATIC_DIR, asset_version)

    @application.get("/", include_in_schema=False)
    def serve_index() -> HTMLResponse:
        return HTMLResponse(content=index_html, headers={"Cache-Control": "no-cache"})

    @application.get("/styles.css", include_in_schema=False)
    def serve_styles() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "styles.css",
            media_type="text/css",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/manifest.json", include_in_schema=False)
    def serve_manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/icon.svg", include_in_schema=False)
    def serve_icon() -> FileResponse:
        return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")

    return application


app = create_app()
