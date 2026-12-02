"""Reusable test fakes: a recording fake HTTP transport and synthetic pydicom
slice builders. No live services are used.
"""

from __future__ import annotations

import io
import json

import httpx
import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid


def make_slice_bytes(
    *,
    z: float = 0.0,
    rows: int = 4,
    cols: int = 4,
    pixel_values: np.ndarray | None = None,
    rescale_slope: float | None = None,
    rescale_intercept: float | None = None,
    patient_name: str | None = "DOE^JANE",
    patient_id: str | None = "PID-123",
    patient_birth_date: str | None = "19700101",
    extra_tags: dict | None = None,
) -> bytes:
    """Build an in-memory DICOM slice and return its encoded bytes.

    Includes Patient* tags, ImagePositionPatient, and optionally RescaleSlope /
    RescaleIntercept so de-identification and HU conversion can be exercised.
    """
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"  # CT Image
    ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.file_meta.ImplementationClassUID = generate_uid()

    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID
    ds.Modality = "CT"
    ds.ImagePositionPatient = [0.0, 0.0, float(z)]

    if patient_name is not None:
        ds.PatientName = patient_name
    if patient_id is not None:
        ds.PatientID = patient_id
    if patient_birth_date is not None:
        ds.PatientBirthDate = patient_birth_date

    if rescale_slope is not None:
        ds.RescaleSlope = rescale_slope
    if rescale_intercept is not None:
        ds.RescaleIntercept = rescale_intercept

    if pixel_values is None:
        pixel_values = np.arange(rows * cols, dtype=np.int16).reshape(rows, cols)
    pixel_values = np.asarray(pixel_values)
    rows, cols = pixel_values.shape

    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows = rows
    ds.Columns = cols
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1  # signed
    ds.PixelData = pixel_values.astype(np.int16).tobytes()

    if extra_tags:
        for key, value in extra_tags.items():
            setattr(ds, key, value)

    buffer = io.BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


class RecordingTransport(httpx.BaseTransport):
    """An httpx transport that serves scripted responses and records the
    method and URL of every request.
    """

    def __init__(self, routes: dict[tuple[str, str], httpx.Response]) -> None:
        # routes keyed by (method, path) -> response factory/response
        self._routes = routes
        self.requests: list[tuple[str, str]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        key = (request.method, request.url.path)
        response = self._routes.get(key)
        if response is None:
            return httpx.Response(404, json={"error": "not found"})
        # Copy so the same response object can be reused.
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            content=response.content,
        )

    @property
    def methods(self) -> set[str]:
        return {method for method, _ in self.requests}


def json_response(payload) -> httpx.Response:
    return httpx.Response(
        200,
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )


def dicom_response(content: bytes) -> httpx.Response:
    return httpx.Response(
        200,
        content=content,
        headers={"content-type": "application/dicom"},
    )


def status_response(status_code: int) -> httpx.Response:
    return httpx.Response(status_code, json={"error": "fail"})
