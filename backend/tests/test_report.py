"""Unit tests for the report builder (medical-safety rules)."""

from __future__ import annotations

import re

from app.report import NOTICE, build_report
from app.schemas import Ai, Box, IntegrityData, Physics, Seal


def _data(**overrides) -> IntegrityData:
    base = dict(
        scan_id="s",
        status="unsigned",
        seal=Seal(checked_slices=0, tampered_slices=[]),
        physics=Physics(slice_scores=[0.0], suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
        has_mask=False,
        report="",
    )
    base.update(overrides)
    return IntegrityData(**base)


def _indices_in_text(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d+", text)}


def test_notice_always_present():
    assert build_report(_data()).endswith(NOTICE)


def test_tampered_indices_come_from_payload():
    data = _data(
        status="signed_tampered",
        seal=Seal(checked_slices=64, tampered_slices=[41, 42, 43, 44]),
        physics=Physics(slice_scores=[0.0] * 64, suspicious_slices=[41, 42, 43, 44]),
        ai=Ai(status="experimental", score=0.8,
              box=Box(i0=10, j0=20, k0=41, i1=30, j1=40, k1=44)),
    )
    report = build_report(data)
    assert "41-44" in report
    # Every slice index named in the seal/physics clauses is in the payload.
    allowed = set(data.seal.tampered_slices) | set(data.physics.suspicious_slices) | {
        data.ai.box.i0, data.ai.box.j0, data.ai.box.k0,
        data.ai.box.i1, data.ai.box.j1, data.ai.box.k1,
        data.seal.checked_slices,
    }
    # Score 0.80 contributes digits; drop pure score tokens by checking slice runs.
    assert set(_indices_in_text(report)) - allowed <= {0, 8, 80}


def test_signed_ok_says_verified_and_no_suspicious():
    data = _data(
        status="signed_ok",
        seal=Seal(checked_slices=64, tampered_slices=[]),
        physics=Physics(slice_scores=[0.0] * 64, suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
    )
    report = build_report(data)
    assert "Seal verified" in report
    # Live mode skips physics on sealed scans (all-zero scores): say so.
    assert "Physics check was not run" in report
    assert "off" in report


def test_physics_ran_and_found_nothing_says_no_suspicious():
    data = _data(
        status="signed_ok",
        seal=Seal(checked_slices=3, tampered_slices=[]),
        physics=Physics(slice_scores=[0.1, 0.2, 0.1], suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
    )
    assert "Physics check found no suspicious slices" in build_report(data)


def test_single_tampered_slice_is_singular():
    data = _data(
        status="signed_tampered",
        seal=Seal(checked_slices=133, tampered_slices=[42]),
        physics=Physics(slice_scores=[0.0] * 133, suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
    )
    report = build_report(data)
    assert "Seal broken on slice 42: its pixel data" in report


def test_no_diagnosis_or_treatment_language():
    report = build_report(_data()).lower()
    for banned in ("cancer", "tumour", "tumor", "diagnos", "treat", "benign", "malignant"):
        assert banned not in report
