"""Environment-driven settings for the integrity-api service.

See design.md > Configuration. ``source_mode`` selects the ``ScanSource``
``main.py`` builds; the ``live_*`` fields configure Phase 2's ``LiveSource``
(Orthanc endpoint, provenance ledger, ML AI mode, and the per-scan cache).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from provenance.config import resolve_ledger_path

# backend/app/config.py -> backend/
_BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Service configuration read from the environment.

    Env var names match the field names, case-insensitively (e.g.
    ``FRONTEND_PROD_URL``).
    """

    # Repo-root .env (shared with docker compose), then a cwd .env, which wins.
    model_config = SettingsConfigDict(
        env_file=(_BACKEND_DIR.parent / ".env", ".env"), extra="ignore"
    )

    frontend_dev_url: str = "http://localhost:3000"
    frontend_prod_url: str | None = None
    fixtures_dir: Path = _BACKEND_DIR / "fixtures"
    source_mode: Literal["fixture", "live"] = "fixture"

    # --- Bedrock report path (requirement 10) -----------------------------
    # Model id for the plain-English report via Amazon Bedrock Converse. When
    # unset, the service uses the template report from ``build_report``.
    bedrock_model_id: str | None = None
    # AWS region for the ``bedrock-runtime`` client.
    aws_region: str = "us-east-1"

    # --- Phase 2 (LiveSource) ---------------------------------------------
    # The Orthanc endpoint and provenance ledger. These read the SAME env the
    # provenance sealer uses (``PROVENANCE_*`` via ``provenance/config.py``), so
    # the API and the sealer can never point at different Orthancs or ledgers.
    # ``AliasChoices`` keeps the legacy ``ORTHANC_*`` / ``LEDGER_PATH`` names
    # working for existing deployments while preferring the PROVENANCE_ names.
    orthanc_base_url: str = Field(
        default="http://127.0.0.1:8042",
        validation_alias=AliasChoices(
            "PROVENANCE_ORTHANC_BASE_URL", "ORTHANC_BASE_URL"
        ),
    )
    orthanc_username: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "PROVENANCE_ORTHANC_USERNAME", "ORTHANC_USERNAME"
        ),
    )
    orthanc_password: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "PROVENANCE_ORTHANC_PASSWORD", "ORTHANC_PASSWORD"
        ),
    )
    ledger_path: str = Field(
        default="data/provenance_ledger.db",
        validation_alias=AliasChoices("PROVENANCE_LEDGER_PATH", "LEDGER_PATH"),
    )

    # ML AI mode passed to ``ml.analyze`` (off / experimental / ok).
    # Demo default: physics only. The noise classifier still false-alarms on whole scans.
    ml_ai_mode: Literal["off", "experimental", "ok"] = "off"

    # Per-scan cache (gitignored) for assembled volumes, masks, and findings so
    # each scan is assembled and analysed once.
    cache_dir: Path = _BACKEND_DIR / "cache"

    @property
    def resolved_ledger_path(self) -> Path:
        """Absolute ledger path, so the API opens the sealer's ledger file."""
        return resolve_ledger_path(self.ledger_path)


def get_settings() -> Settings:
    """Build a fresh ``Settings`` from the current environment."""
    return Settings()
