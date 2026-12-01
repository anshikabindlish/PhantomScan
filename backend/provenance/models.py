"""Data model and result types for provenance sealing."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Result(str, Enum):
    """Per-slice verification outcome (requirement 4.4)."""

    OK = "ok"
    TAMPERED = "tampered"
    UNSIGNED = "unsigned"


class MissingDicomField(Exception):
    """Raised when a required DICOM field is absent before any KMS/ledger work."""


@dataclass(frozen=True)
class SealRecord:
    """A ledger record binding a slice's content to a signature.

    Fields mirror the provenance-seal design data model.
    """

    sop_uid: str
    series_uid: str
    study_uid: str
    instance_number: int
    digest: bytes
    signature: bytes
    key_id: str
    signed_at: str
