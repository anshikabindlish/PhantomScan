"""SimpleITK helpers to build and read NRRD volumes and masks.

Both the fixture generator and (Phase 2) the Orthanc assembler use this one code
path, so the k ordering rule from api.md lives in exactly one place.

Arrays are indexed ``[k, j, i]`` (SimpleITK/NumPy z, y, x). Increasing ``k`` means
increasing ImagePositionPatient z (bottom to top), the order api.md fixes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import numpy as np
import SimpleITK as sitk

Vec3 = Sequence[float]


def write_volume(
    array_zyx: np.ndarray,
    spacing: Vec3,
    origin: Vec3,
    direction: Sequence[float],
    path: str | Path,
) -> Path:
    """Write ``array_zyx`` as an int16 NRRD volume.

    ``array_zyx`` is indexed ``[k, j, i]``. ``spacing``/``origin`` are (x, y, z);
    ``direction`` is the 9-element row-major direction cosine matrix.
    """
    image = sitk.GetImageFromArray(np.asarray(array_zyx).astype(np.int16))
    image.SetSpacing(tuple(float(s) for s in spacing))
    image.SetOrigin(tuple(float(o) for o in origin))
    image.SetDirection(tuple(float(d) for d in direction))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sitk.WriteImage(image, str(path), useCompression=True)
    return path


def write_mask(
    array_zyx: np.ndarray,
    reference_image: sitk.Image,
    path: str | Path,
) -> Path:
    """Write ``array_zyx`` as a uint8 NRRD mask sharing ``reference_image``'s
    geometry (spacing, origin, direction) so it overlays without resampling."""
    mask = sitk.GetImageFromArray(np.asarray(array_zyx).astype(np.uint8))
    mask.CopyInformation(reference_image)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sitk.WriteImage(mask, str(path), useCompression=True)
    return path


def read_image(path: str | Path) -> sitk.Image:
    """Load an NRRD image (for tests to assert dtype and geometry)."""
    return sitk.ReadImage(str(path))
