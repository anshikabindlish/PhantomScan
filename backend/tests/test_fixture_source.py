"""Unit tests for FixtureSource against the committed fixtures."""

from __future__ import annotations

from app.config import get_settings
from app.sources.fixture import FixtureSource


def _source() -> FixtureSource:
    return FixtureSource(get_settings().fixtures_dir)


def test_list_scans_has_three_statuses():
    statuses = {s.status for s in _source().list_scans()}
    assert statuses == {"signed_ok", "signed_tampered", "unsigned"}


def test_get_integrity_known_and_unknown():
    src = _source()
    assert src.get_integrity("scan-signed-ok") is not None
    assert src.get_integrity("nope") is None


def test_volume_paths_exist_for_known_scans():
    src = _source()
    for item in src.list_scans():
        assert src.get_volume_path(item.id).is_file()
    assert src.get_volume_path("nope") is None


def test_mask_path_only_when_has_mask():
    src = _source()
    assert src.get_mask_path("scan-signed-ok") is None  # no mask
    assert src.get_mask_path("scan-signed-tampered").is_file()
    assert src.get_mask_path("scan-unsigned").is_file()
    assert src.get_mask_path("nope") is None
