"""FastAPI app factory: CORS, router registration, source wiring.

The source is chosen by ``source_mode`` (``fixture`` in Phase 1). CORS allows the
dev URL plus the Vercel URL from env when set; methods are GET-only since the
contract is read-only. No wildcard origin.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.routes import router
from app.sources.base import ScanSource
from app.sources.fixture import FixtureSource


def _build_source(settings: Settings) -> ScanSource:
    if settings.source_mode == "fixture":
        return FixtureSource(settings.fixtures_dir)
    # Phase 2: LiveSource. Not wired yet.
    raise NotImplementedError(f"source_mode {settings.source_mode!r} not available")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="PhantomScan integrity-api")

    allow_origins = [settings.frontend_dev_url]
    if settings.frontend_prod_url:
        allow_origins.append(settings.frontend_prod_url)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    app.state.settings = settings
    app.state.source = _build_source(settings)
    app.include_router(router)
    return app


app = create_app()
