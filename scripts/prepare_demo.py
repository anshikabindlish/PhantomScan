"""Build the PhantomScan demo artifacts and summarise each demo scan.

Reads ``data/demo/demo.yaml`` (a short list of demo scans with their DICOM
paths and known ground-truth edit locations), runs the full forensics pipeline
on each with ``ml.analyze.analyze(..., ai="experimental")``, and writes, per
scan, into ``data/demo/out/<id>/``:

- ``volume.nrrd``  -- the int16 HU volume from ``ml.data.load.load_series``
- ``mask.nrrd``    -- the suspicious-voxel mask (physics OR AI heat)
- ``findings.json``-- the api.md findings dict

For each scan it prints one summary line: the suspicious slices, the AI score,
and (when the scan has a known edit) whether that edit voxel falls inside the
mask.

This is a research demo. It uses only the public CT-GAN scans in the workspace;
no real patient data is involved.

    .venv/bin/python scripts/prepare_demo.py
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import SimpleITK as sitk

# Make the repo root importable when run as a bare script.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from ml.analyze import analyze  # noqa: E402
from ml.data.load import load_series, save_nrrd  # noqa: E402

DEMO_YAML = os.path.join(REPO_ROOT, "data", "demo", "demo.yaml")
OUT_DIR = os.path.join(REPO_ROOT, "data", "demo", "out")


def _parse_demo_yaml(path: str) -> list[dict]:
    """Parse the small, fixed-shape ``demo.yaml`` into a list of scan dicts.

    The file is a single ``scans:`` list of flat mappings with the keys ``id``,
    ``path``, ``note`` and ``edit`` (``edit`` is either ``null`` or an inline
    ``{i: .., j: .., k: ..}`` mapping). A tiny hand-rolled parser keeps the
    script dependency-free (PyYAML is not a project dependency); it understands
    exactly this structure and nothing more.
    """
    scans: list[dict] = []
    cur: dict | None = None
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            stripped = line.strip()
            if stripped == "scans:":
                continue
            if stripped.startswith("- "):
                if cur is not None:
                    scans.append(cur)
                cur = {}
                stripped = stripped[2:].strip()  # first key sits on the dash line
            if cur is None or ":" not in stripped:
                continue
            key, _, val = stripped.partition(":")
            key, val = key.strip(), val.strip()
            if key == "edit":
                cur[key] = _parse_edit(val)
            else:
                cur[key] = val
    if cur is not None:
        scans.append(cur)
    return scans


def _parse_edit(val: str):
    """Parse an ``edit`` value: ``null`` -> None, ``{i: .., j: .., k: ..}`` -> dict."""
    if val in ("", "null", "~", "None"):
        return None
    val = val.strip().lstrip("{").rstrip("}")
    out: dict[str, int] = {}
    for part in val.split(","):
        k, _, v = part.partition(":")
        out[k.strip()] = int(v.strip())
    return out


def _prepare_one(scan: dict) -> str:
    """Run the pipeline for one demo scan, write its artifacts, return a summary line."""
    scan_id = scan["id"]
    path = os.path.join(REPO_ROOT, scan["path"])
    dest = os.path.join(OUT_DIR, scan_id)
    os.makedirs(dest, exist_ok=True)

    # Run the full forensics pipeline (physics + experimental AI). analyze also
    # writes mask.nrrd + findings.json under <out>/<series-basename>, but we
    # re-emit everything under the demo <id> dir so artifacts key by demo id.
    findings, mask_path = analyze(path, ai="experimental", out_dir=OUT_DIR)

    # volume.nrrd: int16 HU straight from the production loader (geometry truth).
    volume = load_series(path)
    save_nrrd(volume, os.path.join(dest, "volume.nrrd"))

    # mask.nrrd: copy the mask analyze produced into the demo-id dir.
    mask_img = sitk.ReadImage(mask_path)
    save_nrrd(mask_img, os.path.join(dest, "mask.nrrd"))

    # findings.json beside the images.
    with open(os.path.join(dest, "findings.json"), "w", encoding="utf-8") as fh:
        json.dump(findings, fh, indent=2)

    sus = findings["physics"]["suspicious_slices"]
    ai_score = findings["ai"]["score"]

    # Known-edit check: does the ground-truth edit voxel (i, j, k) land in the
    # mask? Arrays are (K, J, I), so index mask[k, j, i].
    edit = scan.get("edit")
    if edit is None:
        edit_note = "no known edit (clean)"
    else:
        mask_arr = sitk.GetArrayFromImage(mask_img)
        i, j, k = edit["i"], edit["j"], edit["k"]
        K, J, I = mask_arr.shape
        if 0 <= k < K and 0 <= j < J and 0 <= i < I and mask_arr[k, j, i] == 1:
            inside = "inside the mask"
        else:
            inside = "NOT in the mask"
        edit_note = f"edit (i={i}, j={j}, k={k}) {inside}"

    sus_str = ", ".join(str(s) for s in sus) if sus else "none"
    return f"{scan_id}: suspicious slices [{sus_str}]; AI score {ai_score:.3f}; {edit_note}"


def main() -> None:
    print("Research demo. Not for clinical use.")
    print()
    scans = _parse_demo_yaml(DEMO_YAML)
    for scan in scans:
        line = _prepare_one(scan)
        print(line)


if __name__ == "__main__":
    main()
