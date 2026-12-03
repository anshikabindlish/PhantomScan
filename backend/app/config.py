"""Environment-driven settings for the integrity-api service.

See design.md > Configuration. ``source_mode`` selects the ``ScanSource``
``main.py`` builds; the ``live_*`` fields configure Phase 2's ``LiveSource``
(Orthanc endpoint, provenance ledger, ML AI mode, and the per-scan cache).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> backend/
_BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Service configuration read from the environment.

    Env var names match the field names, case-insensitively (e.g.
    ``FRONTEND_PROD_URL``).
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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
    # The Orthanc endpoint and provenance ledger. Orthanc credentials come from
    # the same env the provenance poller uses (PROVENANCE_ORTHANC_*); these
    # fields only need to point LiveSource at the ledger it reads seals from.
    orthanc_base_url: str = "http://127.0.0.1:8042"
    orthanc_username: str | None = None
    orthanc_password: str | None = None
    ledger_path: str = "provenance_ledger.db"

    # ML AI mode passed to ``ml.analyze`` (off / experimental / ok).
    # Demo default: physics only. The noise classifier still false-alarms on whole scans.
    ml_ai_mode: Literal["off", "experimental", "ok"] = "off"

    # Per-scan cache (gitignored) for assembled volumes, masks, and findings so
    # each scan is assembled and analysed once.
    cache_dir: Path = _BACKEND_DIR / "cache"


def get_settings() -> Settings:
    """Build a fresh ``Settings`` from the current environment."""
    return Settings()
