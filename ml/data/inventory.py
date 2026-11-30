"""Build data/ctgan/inventory.csv and data/ctgan/scans.csv from the CT-GAN tampered-scan dataset.

Dataset: Mirsky et al. 2019, "CT-GAN", UCI ML Repository #520 (CC BY 4.0).
Expected layout (made by unzipping data.zip):
    data/ctgan/labels_exp1.csv, labels_exp2.csv   columns: type,uuid,slice,x,y
    data/ctgan/scans/exp1/<uuid>/*.dcm            80 scans (blind trial)
    data/ctgan/scans/exp2/<uuid>/*.dcm            20 scans (open trial)

Label types: FB = real cancer removed, FM = fake cancer injected (both TAMPERED);
TM = real cancer (untouched); TB = untouched scan with no cancer. TB rows carry x = y = slice = 0
as a placeholder, so their i, j, k are left empty here.
Verified: the label "slice" equals our k (slices sorted by ImagePositionPatient z, bottom to top);
x is the column index i and y the row index j, so (i, j, k) = (x, y, slice).

inventory.csv: one row per labelled location.
scans.csv:     one row per scan (tampered = yes if it has any FB/FM location).

    python -m ml.data.inventory --root data/ctgan
"""
from __future__ import annotations

import argparse
import collections
import csv
import os

from ml.data.load import patient_key, sorted_slice_files

TAMPERED = {"FB", "FM"}
TYPE_NAME = {"FB": "removed", "FM": "injected", "TM": "real_cancer", "TB": "healthy"}


def read_labels(root: str):
    for exp in ("exp1", "exp2"):
        path = os.path.join(root, f"labels_{exp}.csv")
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                yield exp, r


def build(root: str):
    locations, scans = [], {}
    for exp, r in read_labels(root):
        scan_id = f"{exp}_{r['uuid']}"
        path = os.path.join(root, "scans", exp, r["uuid"])
        if scan_id not in scans:
            n = len(sorted_slice_files(path))
            scans[scan_id] = {"scan_id": scan_id, "patient_id": patient_key(path), "path": path,
                              "experiment": exp, "slices": n, "tampered": "no", "types": set()}
        s = scans[scan_id]
        k = int(r["slice"])
        if not 0 <= k < s["slices"]:
            raise ValueError(f"{scan_id}: slice {k} outside 0..{s['slices'] - 1}")
        t = r["type"].strip()
        s["types"].add(t)
        if t in TAMPERED:
            s["tampered"] = "yes"
        # TB rows with x = y = slice = 0 are "this scan is clean" placeholders, not a location.
        placeholder = int(r["x"]) == 0 and int(r["y"]) == 0 and k == 0
        locations.append({"scan_id": scan_id, "patient_id": s["patient_id"], "path": path,
                          "tampered": "yes" if t in TAMPERED else "no", "type": t,
                          "edit": TYPE_NAME.get(t, t),
                          "i": "" if placeholder else int(r["x"]),
                          "j": "" if placeholder else int(r["y"]),
                          "k": "" if placeholder else k})
    return locations, list(scans.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="data/ctgan")
    args = ap.parse_args()
    locations, scans = build(args.root)

    loc_path = os.path.join(args.root, "inventory.csv")
    with open(loc_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(locations[0].keys()))
        w.writeheader()
        w.writerows(locations)
    scan_path = os.path.join(args.root, "scans.csv")
    with open(scan_path, "w", newline="") as f:
        fields = ["scan_id", "patient_id", "path", "experiment", "slices", "tampered", "types"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for s in scans:
            w.writerow({**s, "types": "+".join(sorted(s["types"]))})

    print(f"wrote {loc_path} ({len(locations)} locations) and {scan_path} ({len(scans)} scans)")
    print("locations by type:", dict(collections.Counter(l["type"] for l in locations)))
    print("locations tampered:", dict(collections.Counter(l["tampered"] for l in locations)))
    print("scans tampered:", dict(collections.Counter(s["tampered"] for s in scans)))
    print("distinct patients:", len({s["patient_id"] for s in scans}))


if __name__ == "__main__":
    main()
