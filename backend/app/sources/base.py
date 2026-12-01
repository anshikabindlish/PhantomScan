"""The data-source interface the routes depend on.

Routes call only this interface. Phase 1 wires ``FixtureSource``; Phase 2 adds
``LiveSource`` with no route changes. A ``None`` return maps to HTTP 404.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.schemas import IntegrityData, ScanListItem


class ScanSource(ABC):
    """Abstract source of scan list, integrity, and NRRD file paths."""

    @abstractmethod
    def list_scans(self) -> list[ScanListItem]:
        """Return every known scan as a list item."""

    @abstractmethod
    def get_integrity(self, scan_id: str) -> IntegrityData | None:
        """Return the integrity payload, or ``None`` if the scan is unknown."""

    @abstractmethod
    def get_volume_path(self, scan_id: str) -> Path | None:
        """Return the volume NRRD path, or ``None`` if the scan is unknown."""

    @abstractmethod
    def get_mask_path(self, scan_id: str) -> Path | None:
        """Return the mask NRRD path, or ``None`` if the scan is unknown or has
        no mask."""
