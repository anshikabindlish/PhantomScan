"""Property-based tests for provenance-seal (Hypothesis).

A fake signer holds a local EC P-256 key and signs the prehashed digest, so no
AWS call happens. The properties cover requirements 1, 2, 4:

1. sign-then-verify is always OK (round trip).
2. any single changed pixel -> TAMPERED.
3. a scan of N slices with S changed -> exactly S report TAMPERED, rest OK.
4. changing a UID (not pixels) -> TAMPERED.
5. a slice with no ledger entry -> UNSIGNED.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pydicom
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.models import Result  # noqa: E402
from provenance.sealer import Sealer  # noqa: E402
from provenance.signer import Signer  # noqa: E402


class FakeSigner(Signer):
    """Local EC P-256 signer; no AWS. Signs the prehashed digest."""

    def __init__(self, key_id: str = "local-test-key") -> None:
        self._key_id = key_id
        self._private = ec.generate_private_key(ec.SECP256R1())
        self._public = self._private.public_key()

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        signature = self._private.sign(
            digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()))
        )
        return signature, self._key_id

    def get_public_key(self, key_id: str):
        assert key_id == self._key_id
        return self._public


def make_slice(
    pixels: bytes,
    *,
    study_uid: str = "1.2.826.0.1.100",
    series_uid: str = "1.2.826.0.1.200",
    sop_uid: str = "1.2.826.0.1.300",
    instance_number: int = 1,
) -> pydicom.Dataset:
    """Build a minimal in-memory DICOM slice with the five required fields."""
    ds = pydicom.Dataset()
    ds.PixelData = pixels
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.SOPInstanceUID = sop_uid
    ds.InstanceNumber = instance_number
    return ds


def new_sealer() -> Sealer:
    return Sealer(InMemoryLedger(), FakeSigner())


# Pixel payloads: non-empty bytes so there is always a pixel to flip.
pixel_bytes = st.binary(min_size=1, max_size=512)


# Property 1: sign then verify is always OK.
@settings(max_examples=100)
@given(pixels=pixel_bytes)
def test_sign_then_verify_is_ok(pixels):
    sealer = new_sealer()
    slice_ds = make_slice(pixels)
    sealer.seal(slice_ds)
    assert sealer.verify(slice_ds) is Result.OK


# Property 2: any single changed pixel -> TAMPERED.
@settings(max_examples=100)
@given(pixels=pixel_bytes, data=st.data())
def test_single_pixel_change_is_tampered(pixels, data):
    sealer = new_sealer()
    sealer.seal(make_slice(pixels))

    index = data.draw(st.integers(min_value=0, max_value=len(pixels) - 1))
    new_byte = data.draw(st.integers(min_value=0, max_value=255))
    # Ensure the byte actually changes.
    mutated = bytearray(pixels)
    mutated[index] = mutated[index] ^ (new_byte | 1)  # flip at least one bit
    tampered_slice = make_slice(bytes(mutated))

    assert sealer.verify(tampered_slice) is Result.TAMPERED


# Property 3: in a scan of N slices with S changed, exactly S report TAMPERED.
@settings(max_examples=50)
@given(data=st.data())
def test_scan_reports_exactly_changed_slices_as_tampered(data):
    n = data.draw(st.integers(min_value=1, max_value=12), label="num_slices")
    study_uid = "1.2.826.0.1.101"
    series_uid = "1.2.826.0.1.201"

    sealer = new_sealer()
    originals: dict[int, bytes] = {}
    for k in range(n):
        pixels = data.draw(st.binary(min_size=1, max_size=64), label=f"pixels_{k}")
        originals[k] = pixels
        sealer.seal(
            make_slice(
                pixels,
                study_uid=study_uid,
                series_uid=series_uid,
                sop_uid=f"1.2.826.0.1.300.{k}",
                instance_number=k,
            )
        )

    changed = set(
        data.draw(
            st.sets(st.integers(min_value=0, max_value=n - 1), max_size=n),
            label="changed",
        )
    )

    tampered_reported = set()
    for k in range(n):
        pixels = originals[k]
        if k in changed:
            mutated = bytearray(pixels)
            mutated[0] = mutated[0] ^ 0x01  # flip one bit
            pixels = bytes(mutated)
        current = make_slice(
            pixels,
            study_uid=study_uid,
            series_uid=series_uid,
            sop_uid=f"1.2.826.0.1.300.{k}",
            instance_number=k,
        )
        result = sealer.verify(current)
        if result is Result.TAMPERED:
            tampered_reported.add(k)
        else:
            assert result is Result.OK

    assert tampered_reported == changed


# Property 4: changing a UID (not pixels) -> TAMPERED.
@settings(max_examples=100)
@given(pixels=pixel_bytes, which=st.sampled_from(["study", "series", "instance"]))
def test_uid_change_is_tampered(pixels, which):
    sealer = new_sealer()
    sealer.seal(make_slice(pixels))

    kwargs = {}
    if which == "study":
        kwargs["study_uid"] = "1.2.826.0.1.999"
    elif which == "series":
        kwargs["series_uid"] = "1.2.826.0.1.998"
    else:
        kwargs["instance_number"] = 999

    # Same sop_uid so the ledger entry is found; identity field differs.
    changed = make_slice(pixels, sop_uid="1.2.826.0.1.300", **kwargs)
    assert sealer.verify(changed) is Result.TAMPERED


# Property 5: a slice with no ledger entry -> UNSIGNED.
@settings(max_examples=100)
@given(pixels=pixel_bytes)
def test_no_ledger_entry_is_unsigned(pixels):
    sealer = new_sealer()  # nothing sealed
    assert sealer.verify(make_slice(pixels)) is Result.UNSIGNED
