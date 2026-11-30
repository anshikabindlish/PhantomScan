"""Load a CT series folder into a SimpleITK image, following .kiro/steering/api.md.

- Slices are sorted by ImagePositionPatient z, bottom to top (k = 0 is the lowest slice).
- Voxel values are Hounsfield units, stored as int16.
- Patient-identifying tags are never copied into the returned image or any output.
"""
from __future__ import annotations

import hashlib
import os
from collections import defaultdict

import numpy as np
import pydicom
import SimpleITK as sitk


def _dicom_headers(scan_dir: str):
    """Yield (path, header) for every readable DICOM file in scan_dir (non-recursive)."""
    for name in sorted(os.listdir(scan_dir)):
        path = os.path.join(scan_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            ds = pydicom.dcmread(path, stop_before_pixels=True, force=True)
        except Exception:
            continue
        if getattr(ds, "ImagePositionPatient", None) is None:
            continue
        yield path, ds


def sorted_slice_files(scan_dir: str) -> list[str]:
    """Return the DICOM files of the largest series in scan_dir, sorted by IPP z ascending."""
    groups: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for path, ds in _dicom_headers(scan_dir):
        uid = str(getattr(ds, "SeriesInstanceUID", "single"))
        groups[uid].append((float(ds.ImagePositionPatient[2]), path))
    if not groups:
        raise FileNotFoundError(f"No DICOM slices with ImagePositionPatient in {scan_dir}")
    slices = max(groups.values(), key=len)
    slices.sort(key=lambda t: t[0])
    return [p for _, p in slices]


def load_series(scan_dir: str) -> sitk.Image:
    """Load a CT series as an int16 HU image whose k axis runs bottom to top."""
    files = sorted_slice_files(scan_dir)
    reader = sitk.ImageSeriesReader()
    reader.SetFileNames(files)
    reader.MetaDataDictionaryArrayUpdateOff()  # don't carry patient tags along
    reader.LoadPrivateTagsOff()
    image = reader.Execute()  # applies RescaleSlope/Intercept -> HU
    arr = sitk.GetArrayFromImage(image)  # (k, j, i)
    arr = np.clip(np.rint(arr), -32768, 32767).astype(np.int16)
    out = sitk.GetImageFromArray(arr)
    out.CopyInformation(image)
    return out


def patient_key(scan_dir: str) -> str:
    """Short one-way hash of the scan's PatientID, used only to split data by patient.

    Falls back to StudyInstanceUID, then the folder name. The raw ID is never stored.
    """
    for _, ds in _dicom_headers(scan_dir):
        raw = str(getattr(ds, "PatientID", "") or getattr(ds, "StudyInstanceUID", "") or "")
        if raw:
            return hashlib.sha256(raw.encode()).hexdigest()[:12]
        break
    return hashlib.sha256(os.path.basename(os.path.normpath(scan_dir)).encode()).hexdigest()[:12]


def save_nrrd(image: sitk.Image, path: str) -> str:
    """Write an image as compressed NRRD (geometry only, no DICOM tags)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    sitk.WriteImage(image, path, useCompression=True)
    return path
