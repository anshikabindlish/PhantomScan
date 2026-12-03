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
    # Phase 2: real data from Orthanc + provenance ledger + ml.analyze. Imported
    # lazily so fixture-mode runs (and tests) never import the live stack.
    from app.sources.live import LiveSource
    from provenance.ledger import SqliteLedger
    from provenance.orthanc import OrthancClient
    from provenance.sealer import Sealer
    from provenance.signer import Signer

    orthanc = OrthancClient(
        settings.orthanc_base_url,
        username=settings.orthanc_username,
        password=settings.orthanc_password,
    )
    ledger = SqliteLedger(str(settings.resolved_ledger_path))
    signer = _kms_signer(settings)
    sealer = Sealer(ledger, signer)
    return LiveSource(
        orthanc,
        sealer,
        settings.cache_dir,
        ai_mode=settings.ml_ai_mode,
        settings=settings,
    )


def _kms_signer(settings: Settings):  # pragma: no cover - requires AWS
    """Build the KMS-backed signer for live verification.

    Kept out of ``_build_source``'s import path so fixture mode never imports
    boto3/KMS. Verification only needs the public key, which the signer fetches
    from KMS by the key id stored on each ledger record.
    """
    import boto3

    from provenance.config import get_settings as get_provenance_settings
    from provenance.kms import KmsSigner

    prov = get_provenance_settings()
    kms_client = boto3.client("kms", region_name=prov.aws_region)
    return KmsSigner(key_id=prov.kms_key_id, kms_client=kms_client)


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
