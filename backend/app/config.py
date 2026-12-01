"""Environment-driven settings for the integrity-api service.

See design.md > Configuration. Phase 2 Orthanc/ledger/ML settings are not
added here yet.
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


def get_settings() -> Settings:
    """Build a fresh ``Settings`` from the current environment."""
    return Settings()
