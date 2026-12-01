"""Deterministic, length-prefixed digest over slice content and identity.

The digest input concatenates, in this fixed order, each field preceded by an
8-byte big-endian unsigned length so field boundaries are unambiguous:

1. raw PixelData bytes
2. StudyInstanceUID (UTF-8)
3. SeriesInstanceUID (UTF-8)
4. SOPInstanceUID (UTF-8)
5. InstanceNumber as its base-10 ASCII string (UTF-8)

The framing and encoding are fixed here and used by both seal and verify
(requirements 1.1, 1.2, 1.3).
"""

from __future__ import annotations

import hashlib

from .models import MissingDicomField

_LENGTH_PREFIX_BYTES = 8


def _frame(field: bytes) -> bytes:
    return len(field).to_bytes(_LENGTH_PREFIX_BYTES, "big") + field


def compute_digest(
    pixel_data: bytes,
    study_uid: str,
    series_uid: str,
    sop_uid: str,
    instance_number: int,
) -> bytes:
    """Return the 32-byte SHA-256 of the framed input."""
    parts = (
        pixel_data,
        study_uid.encode("utf-8"),
        series_uid.encode("utf-8"),
        sop_uid.encode("utf-8"),
        str(instance_number).encode("utf-8"),
    )
    h = hashlib.sha256()
    for part in parts:
        h.update(_frame(part))
    return h.digest()


_REQUIRED_FIELDS = (
    "PixelData",
    "StudyInstanceUID",
    "SeriesInstanceUID",
    "SOPInstanceUID",
    "InstanceNumber",
)


def extract_fields(instance) -> tuple[bytes, str, str, str, int]:
    """Pull the five required fields from a pydicom Dataset.

    Raises MissingDicomField if any is absent (requirement 1.4), before any
    KMS or ledger work.
    """
    for name in _REQUIRED_FIELDS:
        value = getattr(instance, name, None)
        if value is None:
            raise MissingDicomField(f"missing required DICOM field: {name}")

    return (
        bytes(instance.PixelData),
        str(instance.StudyInstanceUID),
        str(instance.SeriesInstanceUID),
        str(instance.SOPInstanceUID),
        int(instance.InstanceNumber),
    )


def digest_for(instance) -> bytes:
    """Convenience: extract fields from an instance and compute its digest."""
    pixel_data, study_uid, series_uid, sop_uid, instance_number = extract_fields(instance)
    return compute_digest(pixel_data, study_uid, series_uid, sop_uid, instance_number)
