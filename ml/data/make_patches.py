"""Cut labelled 3D cubes from the CT-GAN scans and split them by patient.

Label 1 (tampered): every FB (real cancer removed) and FM (fake cancer injected) location.
Label 0 (clean):    every TM (real cancer, untouched) location - hard negatives that stop the model
                    from just learning "nodule vs no nodule" - plus random points inside the lungs,
                    away from every labelled location (twice as many from fully clean TB scans,
                    whose labels carry no location).

Cubes are stored as 80^3 int16 HU (train.py takes random 64^3 crops = +/-8 voxel shifts).
Split: train/val/test BY PATIENT (no patient in two splits), seeded.

Resumable: per-scan cubes are cached in <out>/cache/<scan_id>.npz, so re-running continues.

    python -m ml.data.make_patches --inventory data/ctgan/inventory.csv --out data/patches
"""
from __future__ import annotations

import argparse
import collections
import csv
import os
import time
import zlib

import numpy as np
import SimpleITK as sitk
from scipy import ndimage

from ml.data.load import load_series

CUBE = 80
PAD_HU = -1024
TAMPERED = {"FB", "FM"}


def cut_cube(vol: np.ndarray, i: int, j: int, k: int, size: int = CUBE) -> np.ndarray:
    """vol is (k, j, i). Returns a (size, size, size) cube centred on (i, j, k), padded with air."""
    h = size // 2
    out = np.full((size, size, size), PAD_HU, dtype=np.int16)
    lo = np.array([k - h, j - h, i - h])
    hi = lo + size
    src_lo = np.maximum(lo, 0)
    src_hi = np.minimum(hi, vol.shape)
    if np.any(src_hi <= src_lo):
        return out
    dst_lo = src_lo - lo
    dst_hi = dst_lo + (src_hi - src_lo)
    out[dst_lo[0]:dst_hi[0], dst_lo[1]:dst_hi[1], dst_lo[2]:dst_hi[2]] = \
        vol[src_lo[0]:src_hi[0], src_lo[1]:src_hi[1], src_lo[2]:src_hi[2]]
    return out


def lung_mask(vol: np.ndarray, step: int = 4) -> np.ndarray:
    """Rough lung mask on a downsampled grid: air inside the body, minus air touching the border."""
    small = vol[:, ::step, ::step]
    air = small < -500
    labels, n = ndimage.label(air)
    if n == 0:
        return np.zeros_like(small, dtype=bool)
    border = np.unique(np.concatenate([labels[:, 0, :].ravel(), labels[:, -1, :].ravel(),
                                       labels[:, :, 0].ravel(), labels[:, :, -1].ravel()]))
    inside = air & ~np.isin(labels, border)
    lab2, n2 = ndimage.label(inside)
    if n2 == 0:
        return inside
    sizes = ndimage.sum(inside, lab2, range(1, n2 + 1))
    keep = np.argsort(sizes)[::-1][:2] + 1  # two lungs (or one merged blob)
    lungs = np.isin(lab2, keep)
    return ndimage.binary_erosion(lungs, iterations=2)


def random_lung_points(vol, avoid, n, rng, step=4, min_dist=48):
    """n random (i, j, k) points inside the lungs at least min_dist voxels from every point in avoid."""
    m = lung_mask(vol, step)
    kk, jj, ii = np.nonzero(m)
    if len(kk) == 0:
        return []
    pts, tries = [], 0
    avoid = np.array(avoid, dtype=float).reshape(-1, 3) if avoid else np.zeros((0, 3))
    margin = CUBE // 4
    while len(pts) < n and tries < 2000:
        tries += 1
        t = rng.integers(len(kk))
        p = np.array([ii[t] * step, jj[t] * step, kk[t]], dtype=float)
        if p[2] < margin or p[2] >= vol.shape[0] - margin:
            continue
        others = np.vstack([avoid, np.array(pts, dtype=float).reshape(-1, 3)])
        if len(others) and np.min(np.linalg.norm(others - p, axis=1)) < min_dist:
            continue
        pts.append(p)
    return [tuple(int(v) for v in p) for p in pts]


def assign_splits(patients, tampered_patients, seed=0, frac=(0.7, 0.15, 0.15)):
    """Patient -> split. Shuffles tampered and clean-only patients separately so each split gets both."""
    rng = np.random.default_rng(seed)
    out = {}
    for group in (sorted(p for p in patients if p in tampered_patients),
                  sorted(p for p in patients if p not in tampered_patients)):
        group = list(group)
        rng.shuffle(group)
        n = len(group)
        n_tr, n_va = int(round(frac[0] * n)), int(round(frac[1] * n))
        for idx, p in enumerate(group):
            out[p] = "train" if idx < n_tr else ("val" if idx < n_tr + n_va else "test")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", default="data/ctgan/inventory.csv")
    ap.add_argument("--out", default="data/patches")
    ap.add_argument("--random-per-scan", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--time-budget", type=float, default=0, help="stop after N seconds (resumable)")
    ap.add_argument("--finalize-only", action="store_true")
    args = ap.parse_args()

    with open(args.inventory, newline="") as f:
        rows = list(csv.DictReader(f))
    by_scan = collections.defaultdict(list)
    for r in rows:
        by_scan[r["scan_id"]].append(r)
    cache = os.path.join(args.out, "cache")
    os.makedirs(cache, exist_ok=True)
    t0 = time.time()

    if not args.finalize_only:
        for n_done, (scan_id, locs) in enumerate(sorted(by_scan.items())):
            path = os.path.join(cache, f"{scan_id}.npz")
            if os.path.exists(path):
                continue
            if args.time_budget and time.time() - t0 > args.time_budget:
                print("time budget reached; re-run to continue", flush=True)
                return
            vol = sitk.GetArrayFromImage(load_series(locs[0]["path"]))
            cubes, labels, kinds, centres = [], [], [], []
            for r in locs:
                if r["i"] == "":  # TB placeholder: whole scan clean, no location
                    continue
                i, j, k = int(r["i"]), int(r["j"]), int(r["k"])
                cubes.append(cut_cube(vol, i, j, k))
                labels.append(1 if r["type"] in TAMPERED else 0)
                kinds.append(r["type"])
                centres.append((i, j, k))
            rng = np.random.default_rng(zlib.crc32(f"{args.seed}:{scan_id}".encode()))
            n_rand = args.random_per_scan * (2 if not centres else 1)  # more from fully clean scans
            for (i, j, k) in random_lung_points(vol, centres, n_rand, rng):
                cubes.append(cut_cube(vol, i, j, k))
                labels.append(0)
                kinds.append("RAND")
                centres.append((i, j, k))
            np.savez(path + ".tmp.npz", cubes=np.stack(cubes), labels=np.array(labels),
                     kinds=np.array(kinds), centres=np.array(centres))
            os.replace(path + ".tmp.npz", path)
            print(f"{n_done + 1}/{len(by_scan)} {scan_id}: {len(cubes)} cubes ({time.time() - t0:.0f}s)", flush=True)

    missing = [s for s in by_scan if not os.path.exists(os.path.join(cache, f"{s}.npz"))]
    if missing:
        print(f"{len(missing)} scans still to process; re-run", flush=True)
        return

    patient = {s: locs[0]["patient_id"] for s, locs in by_scan.items()}
    tampered_patients = {r["patient_id"] for r in rows if r["type"] in TAMPERED}
    split_of = assign_splits(set(patient.values()), tampered_patients, seed=args.seed)

    allc, alll, allk, alls, allp, allid, allcen = [], [], [], [], [], [], []
    for scan_id in sorted(by_scan):
        d = np.load(os.path.join(cache, f"{scan_id}.npz"))
        n = len(d["labels"])
        allc.append(d["cubes"]), alll.append(d["labels"]), allk.append(d["kinds"]), allcen.append(d["centres"])
        alls += [split_of[patient[scan_id]]] * n
        allp += [patient[scan_id]] * n
        allid += [scan_id] * n
    out = os.path.join(args.out, "patches.npz")
    np.savez(out, cubes=np.concatenate(allc), labels=np.concatenate(alll), kinds=np.concatenate(allk),
             centres=np.concatenate(allcen), split=np.array(alls), patient=np.array(allp), scan_id=np.array(allid))
    with open(os.path.join(args.out, "split.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["patient_id", "split"])
        w.writerows(sorted(split_of.items()))
    labels, split, kinds = np.concatenate(alll), np.array(alls), np.concatenate(allk)
    for s in ("train", "val", "test"):
        m = split == s
        print(s, "patients", sum(v == s for v in split_of.values()), "cubes", int(m.sum()),
              "tampered", int(labels[m].sum()), dict(collections.Counter(kinds[m])))
    print("wrote", out)


if __name__ == "__main__":
    main()
