"""Unit + Hypothesis tests for digest computation (task 2, requirements 1.1-1.4).

Covers determinism, length-prefixed framing injectivity, a single-byte PixelData
change altering the digest, and MissingDicomField on absent fields.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pydicom
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.digest import compute_digest, digest_for, extract_fields  # noqa: E402
from provenance.models import MissingDicomField  # noqa: E402


def _make_slice(
    pixels: bytes = b"\x00\x01",
    *,
    study_uid: str = "1.2.826.0.1.100",
    series_uid: str = "1.2.826.0.1.200",
    sop_uid: str = "1.2.826.0.1.300",
    instance_number: int = 1,
) -> pydicom.Dataset:
    ds = pydicom.Dataset()
    ds.PixelData = pixels
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.SOPInstanceUID = sop_uid
    ds.InstanceNumber = instance_number
    return ds


# Requirement 1.2: determinism.
def test_digest_is_deterministic():
    args = (b"abc", "1.1", "2.2", "3.3", 4)
    assert compute_digest(*args) == compute_digest(*args)


def test_digest_length_is_32_bytes():
    assert len(compute_digest(b"abc", "1.1", "2.2", "3.3", 4)) == 32


# Requirement 1.3 / framing: distinct field splits must not collide.
# "12"+"3" vs "1"+"23" across adjacent UID fields must differ.
def test_framing_prevents_boundary_collision():
    a = compute_digest(b"", "12", "3", "3.3", 4)
    b = compute_digest(b"", "1", "23", "3.3", 4)
    assert a != b


def test_framing_pixeldata_vs_study_boundary():
    # Moving a byte across the PixelData/StudyInstanceUID boundary differs.
    a = compute_digest(b"ab", "c", "2", "3", 4)
    b = compute_digest(b"a", "bc", "2", "3", 4)
    assert a != b


# Requirement 1.1: a single-byte change to PixelData alters the digest.
@settings(max_examples=100)
@given(pixels=st.binary(min_size=1, max_size=256), idx=st.data())
def test_single_byte_pixeldata_change_alters_digest(pixels, idx):
    base = compute_digest(pixels, "1.1", "2.2", "3.3", 4)
    i = idx.draw(st.integers(min_value=0, max_value=len(pixels) - 1))
    mutated = bytearray(pixels)
    mutated[i] ^= 0x01
    assert compute_digest(bytes(mutated), "1.1", "2.2", "3.3", 4) != base


# Hypothesis: framing is injective on the field tuple (distinct tuples -> distinct digests
# in practice; collisions would require a SHA-256 collision).
@settings(max_examples=100)
@given(
    t1=st.tuples(
        st.binary(max_size=32), st.text(max_size=16), st.text(max_size=16),
        st.text(max_size=16), st.integers(min_value=0, max_value=10_000),
    ),
    t2=st.tuples(
        st.binary(max_size=32), st.text(max_size=16), st.text(max_size=16),
        st.text(max_size=16), st.integers(min_value=0, max_value=10_000),
    ),
)
def test_distinct_tuples_distinct_digests(t1, t2):
    if t1 == t2:
        assert compute_digest(*t1) == compute_digest(*t2)
    else:
        assert compute_digest(*t1) != compute_digest(*t2)


# Requirement 1.4: missing fields raise MissingDicomField.
@pytest.mark.parametrize(
    "field",
    ["PixelData", "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "InstanceNumber"],
)
def test_missing_field_raises(field):
    ds = _make_slice()
    delattr(ds, field)
    with pytest.raises(MissingDicomField) as exc:
        extract_fields(ds)
    assert field in str(exc.value)


def test_digest_for_matches_compute_digest():
    ds = _make_slice(b"\x00\x01\x02")
    assert digest_for(ds) == compute_digest(
        b"\x00\x01\x02", "1.2.826.0.1.100", "1.2.826.0.1.200", "1.2.826.0.1.300", 1
    )
