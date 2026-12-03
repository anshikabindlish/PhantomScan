"""The free local signer: same seal/verify behaviour as KMS, key kept on disk."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pydicom
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.config import ProvenanceSettings, build_signer  # noqa: E402
from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.local_signer import LocalSigner  # noqa: E402
from provenance.models import Result  # noqa: E402
from provenance.sealer import Sealer  # noqa: E402


def _slice(pixels: bytes = b"\x10\x20\x30\x40") -> pydicom.Dataset:
    ds = pydicom.Dataset()
    ds.StudyInstanceUID = "1.2.826.0.1.100"
    ds.SeriesInstanceUID = "1.2.826.0.1.200"
    ds.SOPInstanceUID = "1.2.826.0.1.300"
    ds.InstanceNumber = 1
    ds.PixelData = pixels
    return ds


def test_seal_then_verify_ok_and_tamper_detected(tmp_path):
    sealer = Sealer(InMemoryLedger(), LocalSigner(tmp_path / "k.pem"))
    record = sealer.seal(_slice())
    assert record.key_id.startswith("local:")
    assert sealer.verify(_slice()) is Result.OK
    assert sealer.verify(_slice(b"\x10\x20\x30\x41")) is Result.TAMPERED


def test_key_is_created_private_and_reused_across_restarts(tmp_path):
    path = tmp_path / "data" / "signing_key.pem"
    first = LocalSigner(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    ledger = InMemoryLedger()
    Sealer(ledger, first).seal(_slice())

    second = LocalSigner(path)  # e.g. the API process, or after a restart
    assert second.key_id == first.key_id
    assert Sealer(ledger, second).verify(_slice()) is Result.OK


def test_seal_from_a_different_key_fails_closed(tmp_path):
    ledger = InMemoryLedger()
    Sealer(ledger, LocalSigner(tmp_path / "a.pem")).seal(_slice())
    other = Sealer(ledger, LocalSigner(tmp_path / "b.pem"))
    assert other.verify(_slice()) is Result.TAMPERED


def test_rejects_non_digest_input(tmp_path):
    with pytest.raises(ValueError):
        LocalSigner(tmp_path / "k.pem").sign(b"short")


def test_build_signer_defaults_to_local_without_aws(tmp_path, monkeypatch):
    monkeypatch.delenv("PROVENANCE_SIGNER", raising=False)
    monkeypatch.delenv("PROVENANCE_KMS_KEY_ID", raising=False)
    monkeypatch.setenv("PROVENANCE_SIGNING_KEY_PATH", str(tmp_path / "k.pem"))
    signer = build_signer(ProvenanceSettings(_env_file=None))
    assert isinstance(signer, LocalSigner)
    assert (tmp_path / "k.pem").exists()
