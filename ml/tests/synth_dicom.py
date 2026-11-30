"""Write small synthetic CT series as DICOM files, for tests only (no real patient data)."""
from __future__ import annotations

import os

import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid


def write_series(hu: np.ndarray, out_dir: str, spacing=(0.7, 0.7, 1.25), z0=-300.0,
                 shuffle_names: bool = True, patient_id: str = "SYNTH-001") -> str:
    """hu is (k, j, i) int16 Hounsfield units, k = 0 lowest slice. Returns out_dir."""
    os.makedirs(out_dir, exist_ok=True)
    k_n = hu.shape[0]
    series_uid, study_uid = generate_uid(), generate_uid()
    order = np.random.default_rng(0).permutation(k_n) if shuffle_names else np.arange(k_n)
    for k in range(k_n):
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CTImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
        ds.Modality = "CT"
        ds.PatientID = patient_id
        ds.PatientName = "Synthetic^Phantom"
        ds.StudyInstanceUID, ds.SeriesInstanceUID = study_uid, series_uid
        ds.Rows, ds.Columns = hu.shape[1], hu.shape[2]
        ds.PixelSpacing = [spacing[1], spacing[0]]  # row spacing (j), column spacing (i)
        ds.SliceThickness = spacing[2]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [0.0, 0.0, z0 + k * spacing[2]]
        ds.InstanceNumber = int(k_n - k)  # deliberately reversed vs. z
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
        ds.RescaleIntercept, ds.RescaleSlope = -1024, 1
        ds.PixelData = np.clip(hu[k].astype(np.int32) + 1024, 0, 65535).astype(np.uint16).tobytes()
        ds.is_little_endian, ds.is_implicit_VR = True, False
        ds.save_as(os.path.join(out_dir, f"img_{order[k]:04d}.dcm"), write_like_original=False)
    return out_dir


def phantom(shape=(40, 96, 96), seed=0, noise_sd=12.0) -> np.ndarray:
    """Body ellipse (~40 HU) with two lungs (~-850 HU) plus Gaussian noise; (k, j, i) int16."""
    rng = np.random.default_rng(seed)
    k, j, i = np.indices(shape, dtype=np.float32)
    cj, ci = shape[1] / 2, shape[2] / 2
    vol = np.full(shape, -1000.0, np.float32)
    body = ((j - cj) / (0.45 * shape[1])) ** 2 + ((i - ci) / (0.47 * shape[2])) ** 2 <= 1
    vol[body] = 40
    for side in (-1, 1):
        lung = ((j - cj) / (0.3 * shape[1])) ** 2 + ((i - ci - side * 0.2 * shape[2]) / (0.15 * shape[2])) ** 2 <= 1
        vol[lung & body] = -850
    vol += rng.normal(0, noise_sd, shape)
    return np.clip(np.rint(vol), -1024, 3000).astype(np.int16)
