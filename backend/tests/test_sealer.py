"""Unit tests for the sealer (task 6, requirements 2.3, 3.4, 4.1, 4.4).

Covers seal-then-verify OK, tampered pixel data -> TAMPERED, no ledger entry ->
UNSIGNED, a KMS/sign failure leaving no ledger entry, and double-seal producing
one entry (re-sealing is a no-op that reuses the stored record).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pydicom
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.models import Result  # noqa: E402
from provenance.sealer import Sealer  # noqa: E402
from provenance.signer import Signer  # noqa: E402


class FakeSigner(Signer):
    """Local EC P-256 signer; counts sign calls so idempotency is observable."""

    def __init__(self, key_id: str = "local-test-key") -> None:
        self._key_id = key_id
        self._private = ec.generate_private_key(ec.SECP256R1())
        self._public = self._private.public_key()
        self.sign_calls = 0

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        self.sign_calls += 1
        sig = self._private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return sig, self._key_id

    def get_public_key(self, key_id: str):
        assert key_id == self._key_id
        return self._public


class FailingSigner(Signer):
    """Signer whose sign call always fails (simulates a KMS failure)."""

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        raise RuntimeError("KMS sign failed")

    def get_public_key(self, key_id: str):
        raise AssertionError("verify path should not be reached")


def _slice(
    pixels: bytes = b"\x10\x20\x30",
    *,
    sop_uid: str = "1.2.826.0.1.300",
    instance_number: int = 1,
) -> pydicom.Dataset:
    ds = pydicom.Dataset()
    ds.PixelData = pixels
    ds.StudyInstanceUID = "1.2.826.0.1.100"
    ds.SeriesInstanceUID = "1.2.826.0.1.200"
    ds.SOPInstanceUID = sop_uid
    ds.InstanceNumber = instance_number
    return ds


def test_seal_then_verify_is_ok():
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    ds = _slice()
    sealer.seal(ds)
    assert sealer.verify(ds) is Result.OK


def test_tampered_pixel_data_is_tampered():
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    sealer.seal(_slice(b"\x10\x20\x30"))
    assert sealer.verify(_slice(b"\x10\x20\x31")) is Result.TAMPERED


def test_no_ledger_entry_is_unsigned():
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    assert sealer.verify(_slice()) is Result.UNSIGNED


# Requirement 2.3: a sign failure must not persist a ledger entry and must propagate.
def test_sign_failure_leaves_no_entry():
    ledger = InMemoryLedger()
    sealer = Sealer(ledger, FailingSigner())
    ds = _slice()
    with pytest.raises(RuntimeError):
        sealer.seal(ds)
    assert ledger.get(ds.SOPInstanceUID) is None
    assert sealer.verify(ds) is Result.UNSIGNED


# Requirement 3.4: double-seal yields one entry and does not re-sign.
def test_double_seal_is_single_entry_and_no_resign():
    signer = FakeSigner()
    ledger = InMemoryLedger()
    sealer = Sealer(ledger, signer)
    ds = _slice()
    first = sealer.seal(ds)
    second = sealer.seal(ds)
    assert first == second
    assert signer.sign_calls == 1
    assert ledger.get(ds.SOPInstanceUID) == first
