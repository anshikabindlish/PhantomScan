"""Tests for scripts/tamper_slice.py pixel-edit logic.

These exercise ``apply_patch`` on a synthetic pydicom dataset built in memory.
No Orthanc server and no network are involved.

Research demo. Not for clinical use.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

# Make scripts/ importable when run from the repo root or elsewhere.
SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from tamper_slice import apply_patch  # noqa: E402


def make_slice(rows=64, cols=64, fill=0, slope=1.0, intercept=-1024.0,
               dtype=np.int16) -> Dataset:
    """Build a minimal DICOM slice with a flat stored-value image."""
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.Rows = rows
    ds.Columns = cols
    ds.RescaleSlope = slope
    ds.RescaleIntercept = intercept
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1 if np.issubdtype(dtype, np.signedinteger) else 0
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    arr = np.full((rows, cols), fill, dtype=dtype)
    ds.PixelData = arr.tobytes()
    return ds


def test_patch_adds_delta_hu_with_slope1():
    # slope=1, intercept=-1024: stored value = HU + 1024.
    ds = make_slice(fill=0, slope=1.0, intercept=-1024.0)  # 0 stored -> -1024 HU
    summary = apply_patch(ds, i0=10, j0=20, patch=20, delta_hu=150.0)

    assert summary["mean_hu_before"] == pytest.approx(-1024.0)
    assert summary["mean_hu_after"] == pytest.approx(-874.0)  # -1024 + 150

    px = ds.pixel_array
    # Edited region: stored value should be 150 (was 0).
    assert np.all(px[20:40, 10:30] == 150)
    # Everything outside the patch is untouched.
    mask = np.ones_like(px, dtype=bool)
    mask[20:40, 10:30] = False
    assert np.all(px[mask] == 0)


def test_patch_is_exactly_patch_by_patch():
    ds = make_slice(rows=128, cols=128, fill=0)
    apply_patch(ds, i0=50, j0=60, patch=20, delta_hu=150.0)
    px = ds.pixel_array
    edited = px != 0
    assert edited.sum() == 20 * 20
    ys, xs = np.where(edited)
    assert (ys.min(), ys.max()) == (60, 79)
    assert (xs.min(), xs.max()) == (50, 69)


def test_slope_other_than_one_converts_hu_to_stored_units():
    # slope=2 => a +150 HU edit is +75 stored units.
    ds = make_slice(fill=100, slope=2.0, intercept=0.0)  # 100 stored -> 200 HU
    summary = apply_patch(ds, i0=0, j0=0, patch=20, delta_hu=150.0)
    assert summary["mean_hu_before"] == pytest.approx(200.0)
    assert summary["mean_hu_after"] == pytest.approx(350.0)
    px = ds.pixel_array
    assert np.all(px[0:20, 0:20] == 100 + 75)


def test_clip_to_dtype_max_for_int16():
    info = np.iinfo(np.int16)
    # Fill near the int16 max; +150 HU (slope 1) would overflow without clipping.
    ds = make_slice(fill=info.max - 10, slope=1.0, intercept=0.0)
    apply_patch(ds, i0=0, j0=0, patch=20, delta_hu=150.0)
    px = ds.pixel_array
    assert px.dtype == np.int16
    assert np.all(px[0:20, 0:20] == info.max)


def test_clip_respects_uint16_range():
    ds = make_slice(fill=10, slope=1.0, intercept=0.0, dtype=np.uint16)
    apply_patch(ds, i0=0, j0=0, patch=20, delta_hu=150.0)
    px = ds.pixel_array
    assert px.dtype == np.uint16
    assert np.all(px[0:20, 0:20] == 160)


def test_patch_clamped_to_slice_bounds():
    ds = make_slice(rows=32, cols=32, fill=0)
    summary = apply_patch(ds, i0=25, j0=25, patch=20, delta_hu=150.0)
    # Window clamped to the 32x32 slice.
    assert summary["i1"] == 32
    assert summary["j1"] == 32
    px = ds.pixel_array
    assert np.all(px[25:32, 25:32] == 150)


def test_origin_outside_slice_raises():
    ds = make_slice(rows=32, cols=32)
    with pytest.raises(ValueError):
        apply_patch(ds, i0=40, j0=0, patch=20, delta_hu=150.0)
