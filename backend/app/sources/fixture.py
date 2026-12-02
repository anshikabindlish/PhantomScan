"""``FixtureSource``: serves Phase 1 responses from ``backend/fixtures/``.

Reads ``scans.json`` once and resolves ``volume.nrrd`` / ``mask.nrrd`` paths
under ``<fixtures_dir>/<scan_id>/``.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.schemas import IntegrityData, ScanListItem
from app.sources.base import ScanSource


class FixtureSource(ScanSource):
    def __init__(self, fixtures_dir: Path) -> None:
        self._dir = Path(fixtures_dir)
        self._items: list[ScanListItem] = []
        self._integrity: dict[str, IntegrityData] = {}
        self._load()

    def _load(self) -> None:
        with (self._dir / "scans.json").open() as f:
            records = json.load(f)
        for rec in records:
            item = ScanListItem.model_validate(rec["item"])
            data = IntegrityData.model_validate(rec["integrity"])
            self._items.append(item)
            self._integrity[item.id] = data

    def list_scans(self) -> list[ScanListItem]:
        return list(self._items)

    def get_integrity(self, scan_id: str) -> IntegrityData | None:
        return self._integrity.get(scan_id)

    def get_volume_path(self, scan_id: str) -> Path | None:
        if scan_id not in self._integrity:
            return None
        path = self._dir / scan_id / "volume.nrrd"
        return path if path.is_file() else None

    def get_mask_path(self, scan_id: str) -> Path | None:
        data = self._integrity.get(scan_id)
        if data is None or not data.has_mask:
            return None
        path = self._dir / scan_id / "mask.nrrd"
        return path if path.is_file() else None
