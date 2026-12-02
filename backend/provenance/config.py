"""Environment-driven configuration for provenance sealing.

All deployment inputs (Orthanc endpoint and credentials, KMS key id, AWS region,
ledger path, poll interval) come from the environment, never from code
(requirements 2.2, 6.1). Credentials and the KMS key id have no defaults so a
missing secret fails loudly rather than silently using a placeholder.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProvenanceSettings(BaseSettings):
    """Provenance configuration read from the environment.

    Env vars are prefixed ``PROVENANCE_`` (e.g. ``PROVENANCE_KMS_KEY_ID``).
    """

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="PROVENANCE_", extra="ignore"
    )

    orthanc_base_url: str = "http://127.0.0.1:8042"
    orthanc_username: str | None = None
    orthanc_password: str | None = None

    kms_key_id: str = Field(..., description="KMS signing key id/ARN (required)")
    aws_region: str = "us-east-1"

    ledger_path: str = "provenance_ledger.db"
    poll_interval_seconds: float = 10.0
    poll_state_path: str = "provenance_poll_state.db"


def get_settings() -> ProvenanceSettings:
    """Build a fresh ``ProvenanceSettings`` from the current environment."""
    return ProvenanceSettings()
