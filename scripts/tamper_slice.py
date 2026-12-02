#!/usr/bin/env python3
"""Tamper with one stored CT slice in Orthanc (attacker simulation).

Downloads a single slice of an Orthanc series over the REST API, adds +150 HU
to a 20x20 pixel patch, and uploads the edited instance back, replacing the
original (same SOPInstanceUID: the old instance is deleted, then the edited
bytes are POSTed to /instances). The edit is applied in Hounsfield units using
the slice's RescaleSlope/RescaleIntercept and clipped to the stored pixel
dtype's range.

This simulates an attacker editing a scan after it has left the scanner. It is
deliberately a forgery tool: it does NOT re-sign the slice and does not touch
the provenance code, so a sealed (Track 1) scan will fail signature
verification afterwards.

Slice index k is 0-based, slices sorted by ImagePositionPatient z (bottom to
top), matching .kiro/steering/api.md. k=0 is the lowest slice.

Usage:
    python scripts/tamper_slice.py <series-id> <k>
    python scripts/tamper_slice.py <series-id> <k> --i0 100 --j0 120
    python scripts/tamper_slice.py <series-id> <k> --delta-hu 150 --patch 20

Connection settings come from the environment (see .env.example):
    PROVENANCE_ORTHANC_BASE_URL (or ORTHANC_BASE_URL), ORTHANC_USERNAME,
    ORTHANC_PASSWORD

Research demo. Not for clinical use. Use public datasets only.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request

import numpy as np
from pydicom import dcmread
from pydicom.dataset import Dataset

DEFAULT_PATCH = 20
DEFAULT_DELTA_HU = 150.0


class OrthancClient:
    """Minimal Orthanc REST client over urllib (no extra dependencies)."""

    def __init__(self, base_url: str, username: str | None, password: str | None):
        self.base_url = base_url.rstrip("/")
        self._auth_header = None
        if username is not None and password is not None:
            raw = f"{username}:{password}".encode()
            self._auth_header = "Basic " + base64.b64encode(raw).decode("ascii")

    def _request(self, method: str, path: str, body: bytes | None = None,
                 content_type: str | None = None) -> bytes:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, data=body, method=method)
        if self._auth_header:
            req.add_header("Authorization", self._auth_header)
        if content_type:
            req.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(
                f"Orthanc {method} {path} failed: HTTP {exc.code} {exc.reason}\n{detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Orthanc {method} {path} failed: {exc.reason}. Is Orthanc running "
                f"at {self.base_url}?"
            ) from exc

    def get_json(self, path: str):
        return json.loads(self._request("GET", path).decode("utf-8"))

    def get_bytes(self, path: str) -> bytes:
        return self._request("GET", path)

    def delete(self, path: str) -> None:
        self._request("DELETE", path)

    def post_dicom(self, body: bytes):
        return json.loads(
            self._request("POST", "/instances", body=body,
                          content_type="application/dicom").decode("utf-8")
        )


def _slice_z(ds: Dataset) -> float:
    """Return the slice's z (ImagePositionPatient[2]), used for ordering.

    Falls back to SliceLocation then InstanceNumber so the ordering never
    crashes on a slice that is missing ImagePositionPatient.
    """
    ipp = getattr(ds, "ImagePositionPatient", None)
    if ipp is not None and len(ipp) == 3:
        return float(ipp[2])
    loc = getattr(ds, "SliceLocation", None)
    if loc is not None:
        return float(loc)
    return float(getattr(ds, "InstanceNumber", 0))


def order_instances_by_z(client: OrthancClient, series_id: str) -> list[tuple[str, float]]:
    """Return (orthanc_instance_id, z) for every instance in the series,
    sorted by ImagePositionPatient z ascending (bottom to top), per api.md.
    """
    instance_ids = client.get_json(f"/series/{series_id}/instances")
    ordered = []
    for inst in instance_ids:
        oid = inst["ID"]
        ds = dcmread(io.BytesIO(client.get_bytes(f"/instances/{oid}/file")),
                     force=True)
        ordered.append((oid, _slice_z(ds)))
    ordered.sort(key=lambda pair: pair[1])
    return ordered


def apply_patch(ds: Dataset, i0: int, j0: int, patch: int, delta_hu: float) -> dict:
    """Add ``delta_hu`` Hounsfield units to a ``patch`` x ``patch`` region of the
    slice's pixel data, in place, converting HU to stored pixel values with the
    slice's RescaleSlope/RescaleIntercept and clipping to the dtype range.

    Returns a summary dict with the patch location and mean HU before/after.
    Pixel arrays are indexed [row (j), column (i)]; i0/j0 are the top-left
    corner in voxel-index terms (i = column, j = row), matching api.md's
    (i, j, k) convention.
    """
    pixels = ds.pixel_array
    rows, cols = pixels.shape[0], pixels.shape[1]

    slope = float(getattr(ds, "RescaleSlope", 1) or 1)
    intercept = float(getattr(ds, "RescaleIntercept", 0) or 0)

    # Clamp the patch window so it stays inside the slice.
    i1 = min(i0 + patch, cols)
    j1 = min(j0 + patch, rows)
    if i0 >= cols or j0 >= rows or i0 < 0 or j0 < 0:
        raise ValueError(
            f"patch origin (i0={i0}, j0={j0}) is outside the {cols}x{rows} slice"
        )

    stored_dtype = pixels.dtype
    info = np.iinfo(stored_dtype)

    region = pixels[j0:j1, i0:i1]
    hu_before = region.astype(np.float64) * slope + intercept
    mean_hu_before = float(hu_before.mean())

    # Edit in HU, then convert the delta back to stored units: delta_stored =
    # delta_hu / slope. Apply in float, clip to dtype range, write back.
    hu_after = hu_before + float(delta_hu)
    stored_after = np.rint((hu_after - intercept) / slope)
    stored_after = np.clip(stored_after, info.min, info.max).astype(stored_dtype)
    pixels[j0:j1, i0:i1] = stored_after

    # PixelData must be rewritten from the (possibly byte-swapped) array.
    ds.PixelData = pixels.tobytes()

    mean_hu_after = float(
        (stored_after.astype(np.float64) * slope + intercept).mean()
    )
    return {
        "i0": i0, "j0": j0, "i1": i1, "j1": j1,
        "rows": rows, "cols": cols,
        "slope": slope, "intercept": intercept,
        "mean_hu_before": mean_hu_before,
        "mean_hu_after": mean_hu_after,
    }


def _base_url() -> str:
    return (
        os.environ.get("PROVENANCE_ORTHANC_BASE_URL")
        or os.environ.get("ORTHANC_BASE_URL")
        or "http://127.0.0.1:8042"
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Tamper with one stored CT slice in Orthanc (attacker simulation)."
    )
    parser.add_argument("series_id", help="Orthanc series ID.")
    parser.add_argument("k", type=int,
                        help="0-based slice index, sorted by ImagePositionPatient z.")
    parser.add_argument("--i0", type=int, default=None,
                        help="Patch top-left column i (default: centred).")
    parser.add_argument("--j0", type=int, default=None,
                        help="Patch top-left row j (default: centred).")
    parser.add_argument("--patch", type=int, default=DEFAULT_PATCH,
                        help=f"Patch size in pixels (default: {DEFAULT_PATCH}).")
    parser.add_argument("--delta-hu", type=float, default=DEFAULT_DELTA_HU,
                        help=f"Hounsfield units to add (default: +{DEFAULT_DELTA_HU:g}).")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    print("Research demo. Not for clinical use. Use public datasets only.")

    client = OrthancClient(
        _base_url(),
        os.environ.get("ORTHANC_USERNAME"),
        os.environ.get("ORTHANC_PASSWORD"),
    )

    ordered = order_instances_by_z(client, args.series_id)
    if not ordered:
        print(f"error: series {args.series_id} has no instances", file=sys.stderr)
        return 1
    if args.k < 0 or args.k >= len(ordered):
        print(f"error: k={args.k} out of range; series has {len(ordered)} slices "
              f"(valid 0..{len(ordered) - 1})", file=sys.stderr)
        return 1

    instance_id, z = ordered[args.k]
    ds = dcmread(io.BytesIO(client.get_bytes(f"/instances/{instance_id}/file")),
                 force=True)
    sop_uid = str(ds.SOPInstanceUID)

    rows = int(ds.Rows)
    cols = int(ds.Columns)
    i0 = args.i0 if args.i0 is not None else max(0, (cols - args.patch) // 2)
    j0 = args.j0 if args.j0 is not None else max(0, (rows - args.patch) // 2)

    summary = apply_patch(ds, i0, j0, args.patch, args.delta_hu)

    # Upload the edited instance, then delete the original. Orthanc keys
    # instances by SOPInstanceUID: since the UID is unchanged, re-POSTing
    # replaces the stored pixel data for that instance.
    buf = io.BytesIO()
    ds.save_as(buf)
    client.delete(f"/instances/{instance_id}")
    result = client.post_dicom(buf.getvalue())
    new_instance_id = result.get("ID", "(unknown)")

    print(f"series:          {args.series_id}")
    print(f"k:               {args.k} (z={z:g})")
    print(f"SOPInstanceUID:  {sop_uid}")
    print(f"patch:           i={summary['i0']}..{summary['i1']}, "
          f"j={summary['j0']}..{summary['j1']} "
          f"({args.patch}x{args.patch} px in a {summary['cols']}x{summary['rows']} slice)")
    print(f"delta:           +{args.delta_hu:g} HU "
          f"(slope={summary['slope']:g}, intercept={summary['intercept']:g})")
    print(f"mean HU before:  {summary['mean_hu_before']:.2f}")
    print(f"mean HU after:   {summary['mean_hu_after']:.2f}")
    print(f"re-stored as:    Orthanc instance {new_instance_id}")
    print("NOTE: the slice was NOT re-signed; a sealed scan will now fail "
          "signature verification.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
