"""Unit tests for the SimpleITK NRRD helpers."""

from __future__ import annotations

import numpy as np
import SimpleITK as sitk

from app import nrrd


def test_write_volume_is_int16(tmp_path):
    arr = np.zeros((4, 5, 6), dtype=np.float64)  # k, j, i
    path = nrrd.write_volume(
        arr, spacing=(1.0, 1.0, 2.0), origin=(0.0, 0.0, 0.0),
        direction=(1, 0, 0, 0, 1, 0, 0, 0, 1), path=tmp_path / "v.nrrd",
    )
    image = nrrd.read_image(path)
    assert image.GetPixelID() == sitk.sitkInt16
    # SimpleITK size is (i, j, k) = reversed numpy shape
    assert image.GetSize() == (6, 5, 4)


def test_write_mask_is_uint8_and_copies_geometry(tmp_path):
    vol_arr = np.zeros((4, 5, 6), dtype=np.int16)
    vol_path = nrrd.write_volume(
        vol_arr, spacing=(1.25, 1.25, 2.5), origin=(10.0, 20.0, 30.0),
        direction=(1, 0, 0, 0, 1, 0, 0, 0, 1), path=tmp_path / "v.nrrd",
    )
    volume = nrrd.read_image(vol_path)

    mask_arr = np.ones((4, 5, 6), dtype=np.uint8)
    mask_path = nrrd.write_mask(mask_arr, volume, tmp_path / "m.nrrd")
    mask = nrrd.read_image(mask_path)

    assert mask.GetPixelID() == sitk.sitkUInt8
    assert mask.GetSize() == volume.GetSize()
    assert mask.GetSpacing() == volume.GetSpacing()
    assert mask.GetOrigin() == volume.GetOrigin()
    assert mask.GetDirection() == volume.GetDirection()


def test_round_trip_values_preserved(tmp_path):
    arr = np.arange(2 * 3 * 4, dtype=np.int16).reshape(2, 3, 4)
    path = nrrd.write_volume(
        arr, spacing=(1, 1, 1), origin=(0, 0, 0),
        direction=(1, 0, 0, 0, 1, 0, 0, 0, 1), path=tmp_path / "v.nrrd",
    )
    back = sitk.GetArrayFromImage(nrrd.read_image(path))
    assert np.array_equal(back, arr)
