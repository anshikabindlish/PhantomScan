"""The API and the sealer must resolve the SAME ledger file from the same env.

Both read ``PROVENANCE_LEDGER_PATH`` and both resolve a relative value against
``backend/`` (never the process cwd), so they can never silently open two
different ledgers. These tests pin that: same env in -> same absolute path from
``app.config.Settings`` and ``provenance.config.ProvenanceSettings``, for both a
relative default and an absolute override, and the resolved path is absolute.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from provenance.config import ProvenanceSettings, resolve_ledger_path  # noqa: E402

_ENV_VARS = [
    "PROVENANCE_LEDGER_PATH",
    "LEDGER_PATH",
    "PROVENANCE_ORTHANC_BASE_URL",
    "ORTHANC_BASE_URL",
    "PROVENANCE_KMS_KEY_ID",
]


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    # ProvenanceSettings requires a KMS key id; supply a non-secret test value.
    monkeypatch.setenv("PROVENANCE_KMS_KEY_ID", "test-key")


def test_default_ledger_path_matches_and_is_absolute():
    api = Settings(_env_file=None)
    sealer = ProvenanceSettings(_env_file=None)

    api_path = api.resolved_ledger_path
    sealer_path = sealer.resolved_ledger_path

    assert api_path == sealer_path
    assert api_path.is_absolute()
    # Both anchor the relative default at backend/, not the cwd.
    assert api_path == resolve_ledger_path("data/provenance_ledger.db")


def test_absolute_override_matches(monkeypatch):
    monkeypatch.setenv("PROVENANCE_LEDGER_PATH", "/srv/ledgers/seal.db")

    api = Settings(_env_file=None)
    sealer = ProvenanceSettings(_env_file=None)

    assert api.resolved_ledger_path == sealer.resolved_ledger_path
    assert api.resolved_ledger_path == Path("/srv/ledgers/seal.db")


def test_api_reads_provenance_prefixed_env(monkeypatch):
    monkeypatch.setenv("PROVENANCE_LEDGER_PATH", "/data/ledger.db")
    monkeypatch.setenv("PROVENANCE_ORTHANC_BASE_URL", "http://orthanc:8042")

    api = Settings(_env_file=None)

    assert api.resolved_ledger_path == Path("/data/ledger.db")
    assert api.orthanc_base_url == "http://orthanc:8042"


def test_relative_override_matches_and_anchors_at_backend(monkeypatch):
    monkeypatch.setenv("PROVENANCE_LEDGER_PATH", "custom_ledger.db")

    api = Settings(_env_file=None)
    sealer = ProvenanceSettings(_env_file=None)

    assert api.resolved_ledger_path == sealer.resolved_ledger_path
    assert api.resolved_ledger_path.is_absolute()
    assert api.resolved_ledger_path.name == "custom_ledger.db"
