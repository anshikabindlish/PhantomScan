"""Synthesize the three Phase 1 fixtures: NRRD volumes + masks and scans.json.

Run once; the generated files are committed and are what the endpoints serve.

    python -m fixtures.generate        # from backend/, or:
    python backend/fixtures/generate.py

The three scans (see design.md):
  scan-signed-ok        64 slices, signed_ok,   no mask, ai off
  scan-signed-tampered  64 slices, signed_tampered, tampered slices 41-44, mask
  scan-unsigned         48 slices, unsigned,    physics scores, ai experimental, mask

All indices are 0-based k / voxel indices. Values are plausible but synthetic;
there is no patient name, patient ID, or date of birth anywhere.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

# Allow running as a script (python backend/fixtures/generate.py).
_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app import nrrd  # noqa: E402
from app.report import build_report  # noqa: E402
from app.schemas import Ai, Box, IntegrityData, Physics, Seal  # noqa: E402

HERE = Path(__file__).resolve().parent

# In-plane size (i, j). Small enough to commit, big enough to hold a box.
NI, NJ = 48, 48
SPACING = (1.40625, 1.40625, 1.25)  # (x, y, z)
ORIGIN = (0.0, 0.0, 0.0)
DIRECTION = (1, 0, 0, 0, 1, 0, 0, 0, 1)

RNG = np.random.default_rng(20261031)  # deterministic fixtures


def _base_volume(n_slices: int) -> np.ndarray:
    """A soft-tissue-ish HU volume, indexed [k, j, i]."""
    vol = RNG.normal(loc=40.0, scale=15.0, size=(n_slices, NJ, NI))
    # a denser central blob so the volume is not pure noise
    kk, jj, ii = np.indices((n_slices, NJ, NI))
    r2 = ((ii - NI / 2) ** 2 + (jj - NJ / 2) ** 2) / (NI / 3) ** 2
    vol += 120.0 * np.exp(-r2)
    return vol


def _box_mask(n_slices: int, box: Box) -> np.ndarray:
    """uint8 mask (indexed [k, j, i]) with 1 inside the voxel box."""
    mask = np.zeros((n_slices, NJ, NI), dtype=np.uint8)
    mask[box.k0 : box.k1 + 1, box.j0 : box.j1 + 1, box.i0 : box.i1 + 1] = 1
    return mask


def _write_volume(scan_id: str, array: np.ndarray):
    out = HERE / scan_id / "volume.nrrd"
    nrrd.write_volume(array, SPACING, ORIGIN, DIRECTION, out)
    return nrrd.read_image(out)


def _write_mask(scan_id: str, array: np.ndarray, volume_image):
    nrrd.write_mask(array, volume_image, HERE / scan_id / "mask.nrrd")


def _finalize(data: IntegrityData) -> dict:
    """Attach the generated report and return the JSON record for scans.json."""
    report = build_report(data)
    record = data.model_dump()
    record["report"] = report
    return record


def build_signed_ok() -> dict:
    scan_id, n = "scan-signed-ok", 64
    vol = _base_volume(n)
    _write_volume(scan_id, vol)
    data = IntegrityData(
        scan_id=scan_id,
        status="signed_ok",
        seal=Seal(checked_slices=n, tampered_slices=[]),
        physics=Physics(
            slice_scores=[round(float(x), 4) for x in RNG.uniform(0.0, 0.2, n)],
            suspicious_slices=[],
        ),
        ai=Ai(status="off", score=0.0, box=None),
        has_mask=False,
        report="",
    )
    return {
        "item": {"id": scan_id, "name": "signed, clean", "status": "signed_ok", "slices": n},
        "integrity": _finalize(data),
    }


def build_signed_tampered() -> dict:
    scan_id, n = "scan-signed-tampered", 64
    tampered = [41, 42, 43, 44]
    box = Box(i0=18, j0=18, k0=41, i1=30, j1=30, k1=44)

    vol = _base_volume(n)
    # inject a bright "ghost" into the tampered region
    vol[box.k0 : box.k1 + 1, box.j0 : box.j1 + 1, box.i0 : box.i1 + 1] += 300.0
    volume_image = _write_volume(scan_id, vol)
    _write_mask(scan_id, _box_mask(n, box), volume_image)

    scores = RNG.uniform(0.0, 0.2, n)
    for k in tampered:
        scores[k] = RNG.uniform(0.75, 0.95)
    data = IntegrityData(
        scan_id=scan_id,
        status="signed_tampered",
        seal=Seal(checked_slices=n, tampered_slices=tampered),
        physics=Physics(
            slice_scores=[round(float(x), 4) for x in scores],
            suspicious_slices=tampered,
        ),
        ai=Ai(status="experimental", score=0.82,
              box=box),
        has_mask=True,
        report="",
    )
    return {
        "item": {"id": scan_id, "name": "signed, tampered", "status": "signed_tampered", "slices": n},
        "integrity": _finalize(data),
    }


def build_unsigned() -> dict:
    scan_id, n = "scan-unsigned", 48
    box = Box(i0=12, j0=14, k0=20, i1=26, j1=28, k1=27)
    suspicious = [22, 23, 24]

    vol = _base_volume(n)
    vol[box.k0 : box.k1 + 1, box.j0 : box.j1 + 1, box.i0 : box.i1 + 1] += 260.0
    volume_image = _write_volume(scan_id, vol)
    _write_mask(scan_id, _box_mask(n, box), volume_image)

    scores = RNG.uniform(0.0, 0.25, n)
    for k in suspicious:
        scores[k] = RNG.uniform(0.6, 0.9)
    data = IntegrityData(
        scan_id=scan_id,
        status="unsigned",
        seal=Seal(checked_slices=0, tampered_slices=[]),
        physics=Physics(
            slice_scores=[round(float(x), 4) for x in scores],
            suspicious_slices=suspicious,
        ),
        ai=Ai(status="experimental", score=0.71, box=box),
        has_mask=True,
        report="",
    )
    return {
        "item": {"id": scan_id, "name": "unsigned", "status": "unsigned", "slices": n},
        "integrity": _finalize(data),
    }


def main() -> None:
    scans = [build_signed_ok(), build_signed_tampered(), build_unsigned()]
    out = HERE / "scans.json"
    with out.open("w") as f:
        json.dump(scans, f, indent=2)
    print(f"wrote {out} and {len(scans)} volume/mask sets")


if __name__ == "__main__":
    main()
