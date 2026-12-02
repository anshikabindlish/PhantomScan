"""Pydantic v2 response models mirroring .kiro/steering/api.md field-for-field.

``api.md`` is the single source of truth for field names, nesting, and enum
values. ``extra="forbid"`` keeps responses from drifting from that contract.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

Status = Literal["signed_ok", "signed_tampered", "unsigned"]
AiStatus = Literal["ok", "experimental", "off"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScanListItem(_Strict):
    """One item in the ``GET /scans`` array."""

    id: str
    name: str
    status: Status
    slices: int


class Seal(_Strict):
    """``integrity.seal``: Track 1 signature-verification result."""

    checked_slices: int
    tampered_slices: list[int]


class Physics(_Strict):
    """``integrity.physics``: Track 2 physics check."""

    slice_scores: list[float]
    suspicious_slices: list[int]


class Box(_Strict):
    """A voxel-index bounding box (i, j, k) into the volume array."""

    i0: int
    j0: int
    k0: int
    i1: int
    j1: int
    k1: int


class Ai(_Strict):
    """``integrity.ai``: Track 2 CNN result; ``box`` null when none localized."""

    status: AiStatus
    score: float
    box: Box | None


class Integrity(_Strict):
    """``GET /scans/{id}/integrity`` response."""

    scan_id: str
    status: Status
    seal: Seal
    physics: Physics
    ai: Ai
    mask_url: str | None
    report: str


class IntegrityData(_Strict):
    """Internal integrity payload: ``Integrity`` with ``has_mask`` in place of
    ``mask_url``. The route composes ``mask_url`` from ``has_mask``."""

    scan_id: str
    status: Status
    seal: Seal
    physics: Physics
    ai: Ai
    has_mask: bool
    report: str
