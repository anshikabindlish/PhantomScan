"""Unit tests for provenance configuration (task 9, requirements 2.2, 6.1).

Config is env-driven: every value is read from PROVENANCE_* env vars, the KMS
key id is required (no default), and no secret is baked into code. Tests build
settings with _env_file=None so a developer's local .env does not leak in.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.config import ProvenanceSettings  # noqa: E402

_PROVENANCE_VARS = [
    "PROVENANCE_ORTHANC_BASE_URL",
    "PROVENANCE_ORTHANC_USERNAME",
    "PROVENANCE_ORTHANC_PASSWORD",
    "PROVENANCE_KMS_KEY_ID",
    "PROVENANCE_AWS_REGION",
    "PROVENANCE_LEDGER_PATH",
    "PROVENANCE_POLL_STATE_PATH",
    "PROVENANCE_POLL_INTERVAL_SECONDS",
    "PROVENANCE_SIGNER",
    "PROVENANCE_SIGNING_KEY_PATH",
]


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for name in _PROVENANCE_VARS:
        monkeypatch.delenv(name, raising=False)


def test_values_come_from_env(monkeypatch):
    monkeypatch.setenv("PROVENANCE_ORTHANC_BASE_URL", "http://orthanc:8042")
    monkeypatch.setenv("PROVENANCE_ORTHANC_USERNAME", "user")
    monkeypatch.setenv("PROVENANCE_ORTHANC_PASSWORD", "secret")
    monkeypatch.setenv("PROVENANCE_KMS_KEY_ID", "arn:aws:kms:eu-west-1:1:key/xyz")
    monkeypatch.setenv("PROVENANCE_AWS_REGION", "eu-west-1")
    monkeypatch.setenv("PROVENANCE_LEDGER_PATH", "/data/ledger.db")
    monkeypatch.setenv("PROVENANCE_POLL_STATE_PATH", "/data/state.db")
    monkeypatch.setenv("PROVENANCE_POLL_INTERVAL_SECONDS", "30")

    settings = ProvenanceSettings(_env_file=None)

    assert settings.orthanc_base_url == "http://orthanc:8042"
    assert settings.orthanc_username == "user"
    assert settings.orthanc_password == "secret"
    assert settings.kms_key_id == "arn:aws:kms:eu-west-1:1:key/xyz"
    assert settings.aws_region == "eu-west-1"
    assert settings.ledger_path == "/data/ledger.db"
    assert settings.poll_state_path == "/data/state.db"
    assert settings.poll_interval_seconds == 30.0


def test_kms_key_id_is_required_for_kms_signer(monkeypatch):
    monkeypatch.setenv("PROVENANCE_SIGNER", "kms")
    with pytest.raises(ValidationError):
        ProvenanceSettings(_env_file=None)


def test_local_signer_is_the_free_default(monkeypatch):
    settings = ProvenanceSettings(_env_file=None)
    assert settings.signer == "local"
    assert settings.kms_key_id is None
    assert settings.resolved_signing_key_path.name == "signing_key.pem"


def test_defaults_contain_no_secret(monkeypatch):
    monkeypatch.setenv("PROVENANCE_KMS_KEY_ID", "test-key")
    settings = ProvenanceSettings(_env_file=None)
    # Credentials have no code default; they must be supplied via env.
    assert settings.orthanc_username is None
    assert settings.orthanc_password is None
