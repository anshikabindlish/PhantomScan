"""Make a small, git-friendly test volume + hand-made mask for the frontend (Neel) and backend.

Takes one CT-GAN scan with an injected (FM) fake nodule, keeps 84 slices around it and halves the
in-plane resolution (512 -> 256), so the nodule sits on slice k = 42 of the fixture. Then marks a
sphere of radius 8 voxels around the nodule as suspicious.

Outputs (geometry identical, follows .kiro/steering/api.md):
    ml/fixtures/test_volume.nrrd   int16 HU
    ml/fixtures/test_mask.nrrd     uint8, 1 = suspicious voxel
    ml/fixtures/test_fixture.json  where the sphere is, in voxel indices (i, j, k)

    python -m ml.fixtures.make_test_mask --scan-id exp1_4142
"""
from __future__ import annotations

import argparse
import csv
import json
import os

import numpy as np
import SimpleITK as sitk

from ml.data.load import load_series, save_nrrd

HERE = os.path.dirname(os.path.abspath(__file__))
K_TARGET, HALF_DEPTH, RADIUS = 42, 42, 8


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", default="data/ctgan/inventory.csv")
    ap.add_argument("--scan-id", default="exp1_4142")
    ap.add_argument("--out", default=HERE)
    args = ap.parse_args()

    with open(args.inventory, newline="") as f:
        row = next(r for r in csv.DictReader(f) if r["scan_id"] == args.scan_id and r["type"] == "FM")
    i, j, k = int(row["i"]), int(row["j"]), int(row["k"])

    full = load_series(row["path"])
    k0 = max(0, k - HALF_DEPTH)
    k1 = min(full.GetSize()[2], k0 + 2 * HALF_DEPTH)
    crop = full[:, :, k0:k1]
    # halve in-plane resolution: 512x512 -> 256x256 (keeps origin/direction consistent)
    shrunk = sitk.BinShrink(sitk.Cast(crop, sitk.sitkFloat32), [2, 2, 1])
    volume = sitk.Cast(sitk.Round(shrunk), sitk.sitkInt16)

    ci, cj, ck = i // 2, j // 2, k - k0
    kk, jj, ii = np.indices(sitk.GetArrayFromImage(volume).shape)
    sphere = ((ii - ci) ** 2 + (jj - cj) ** 2 + (kk - ck) ** 2) <= RADIUS ** 2
    mask = sitk.GetImageFromArray(sphere.astype(np.uint8))
    mask.CopyInformation(volume)

    vol_path = save_nrrd(volume, os.path.join(args.out, "test_volume.nrrd"))
    mask_path = save_nrrd(mask, os.path.join(args.out, "test_mask.nrrd"))
    info = {"source": f"CT-GAN {args.scan_id} (public research data), slices {k0}-{k1 - 1}, 2x in-plane downsample",
            "size_ijk": list(volume.GetSize()), "spacing": list(volume.GetSpacing()),
            "sphere_center_ijk": [ci, cj, ck], "sphere_radius_voxels": RADIUS,
            "note": "Research demo. Not for clinical use."}
    with open(os.path.join(args.out, "test_fixture.json"), "w") as f:
        json.dump(info, f, indent=2)
    print(vol_path, mask_path, json.dumps(info))


if __name__ == "__main__":
    main()
