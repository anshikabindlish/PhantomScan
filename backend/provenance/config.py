"""Environment-driven configuration for provenance sealing.

All deployment inputs (Orthanc endpoint and credentials, KMS key id, AWS region,
ledger path, poll interval) come from the environment, never from code
(requirements 2.2, 6.1). Credentials and the KMS key id have no defaults so a
missing secret fails loudly rather than silently using a placeholder.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/provenance/config.py -> backend/
_BACKEND_DIR = Path(__file__).resolve().parent.parent


def resolve_ledger_path(ledger_path: str) -> Path:
    """Resolve a ledger path to an absolute path anchored at ``backend/``.

    The API and the sealer both default ``PROVENANCE_LEDGER_PATH`` to the
    relative ``provenance_ledger.db``. Resolving a relative value against the
    same fixed ``backend/`` directory (not each process's cwd) guarantees both
    sides open the one ledger file even when launched from different working
    directories. An absolute path is returned unchanged.
    """
    path = Path(ledger_path)
    if not path.is_absolute():
        path = _BACKEND_DIR / path
    return path.resolve()


class ProvenanceSettings(BaseSettings):
    """Provenance configuration read from the environment.

    Env vars are prefixed ``PROVENANCE_`` (e.g. ``PROVENANCE_KMS_KEY_ID``).
    """

    model_config = SettingsConfigDict(
        # Repo-root .env (shared with docker compose), then a cwd .env, which wins.
        env_file=(_BACKEND_DIR.parent / ".env", ".env"),
        env_prefix="PROVENANCE_",
        extra="ignore",
    )

    orthanc_base_url: str = "http://127.0.0.1:8042"
    orthanc_username: str | None = None
    orthanc_password: str | None = None

    kms_key_id: str = Field(..., description="KMS signing key id/ARN (required)")
    aws_region: str = "us-east-1"

    ledger_path: str = "data/provenance_ledger.db"
    poll_interval_seconds: float = 10.0
    poll_state_path: str = "data/provenance_poll_state.db"

    @property
    def resolved_ledger_path(self) -> Path:
        """Absolute ledger path, shared with the API via ``resolve_ledger_path``."""
        return resolve_ledger_path(self.ledger_path)


def get_settings() -> ProvenanceSettings:
    """Build a fresh ``ProvenanceSettings`` from the current environment."""
    return ProvenanceSettings()
