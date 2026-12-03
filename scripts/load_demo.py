#!/usr/bin/env python3
"""Load the demo scans into Orthanc and warm the API so the demo is instant.

Run once after ``docker compose up`` (the deploy compose file runs it as the
one-shot ``demo-loader`` service). For each scan in ``data/demo/demo.yaml``:

1. C-STORE its DICOM folder to Orthanc. Re-running is safe: Orthanc keeps one
   copy per SOPInstanceUID, and the sealer never re-signs a known UID.
2. Wait until the sealer has sealed the new slices, i.e. the API stops
   reporting the scan as ``unsigned``.
3. Request each scan's integrity, volume and mask once, so the slow first-time
   work (NRRD assembly, physics check, report) is cached before anyone opens
   the viewer.

It ends by printing every scan's API id, slice count and status. Use those ids
for ``scripts/tamper_slice.py`` and in the frontend.

    python scripts/load_demo.py
    python scripts/load_demo.py --api http://api:8000 --orthanc-host orthanc

Connection settings come from the environment (see .env.example):
    PHANTOMSCAN_BACKEND_URL, ORTHANC_HOST, ORTHANC_DICOM_PORT, ORTHANC_AET,
    SENDER_AET, DEMO_DATA_ROOT (folder the demo.yaml paths are relative to;
    default: the repo root)

Research demo. Not for clinical use. Public CT-GAN scans only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from pydicom import dcmread
from pydicom.errors import InvalidDicomError

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from send_scan import send_files  # noqa: E402

DEMO_YAML = REPO_ROOT / "data" / "demo" / "demo.yaml"


def parse_demo_yaml(path: Path) -> list[dict]:
    """Return ``[{"id", "path"}, ...]`` from the small fixed-shape demo.yaml.

    Only the ``id`` and ``path`` keys are needed here, so this reads them
    directly instead of adding a YAML dependency.
    """
    scans: list[dict] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if stripped.startswith("- id:"):
            scans.append({"id": stripped.split(":", 1)[1].strip()})
        elif stripped.startswith("path:") and scans:
            scans[-1]["path"] = stripped.split(":", 1)[1].strip()
    return [s for s in scans if "path" in s]


def dicom_files(folder: Path) -> list[Path]:
    """Every readable DICOM file directly in ``folder`` (any extension),
    matching how ``ml.data.load.load_series`` discovers slices."""
    files = []
    for path in sorted(p for p in folder.iterdir() if p.is_file()):
        try:
            dcmread(path, stop_before_pixels=True)
        except (InvalidDicomError, OSError):
            continue
        files.append(path)
    return files


def http_get(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def get_json(url: str, timeout: float):
    return json.loads(http_get(url, timeout).decode("utf-8"))


def wait_for_api(api: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            http_get(f"{api}/scans", timeout=600)
            return
        except urllib.error.HTTPError as exc:
            # The API is up but failing: retrying will not help.
            raise SystemExit(f"error: API at {api} answered HTTP {exc.code}; check its log")
        except (urllib.error.URLError, OSError) as exc:
            if time.monotonic() > deadline:
                raise SystemExit(f"error: API at {api} not reachable: {exc}")
            print(f"waiting for API at {api} ...")
            time.sleep(5)


def wait_until_sealed(api: str, expected: int, timeout: float) -> list[dict]:
    """Poll /scans until ``expected`` scans are listed and none is unsigned.

    Returns the last listing. On timeout it returns what it has and warns:
    the scans still work, they are just reported as unsigned.
    """
    deadline = time.monotonic() + timeout
    while True:
        scans = get_json(f"{api}/scans", timeout=600)
        unsigned = [s["id"] for s in scans if s["status"] == "unsigned"]
        if len(scans) >= expected and not unsigned:
            return scans
        if time.monotonic() > deadline:
            print(
                f"warning: after {timeout:.0f}s, {len(scans)} scan(s) listed and "
                f"{len(unsigned)} still unsigned. Is the sealer running "
                "(docker compose logs sealer)?",
                file=sys.stderr,
            )
            return scans
        print(f"waiting for the sealer: {len(scans)} listed, {len(unsigned)} unsigned ...")
        time.sleep(10)


def warm(api: str, scan_id: str) -> dict:
    """Fetch integrity, volume and mask once so they are cached server-side."""
    integrity = get_json(f"{api}/scans/{scan_id}/integrity", timeout=900)
    http_get(f"{api}/scans/{scan_id}/volume.nrrd", timeout=900)
    if integrity.get("mask_url"):
        http_get(f"{api}/scans/{scan_id}/mask.nrrd", timeout=900)
    return integrity


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Load and warm the PhantomScan demo scans.")
    p.add_argument("--demo-yaml", type=Path, default=DEMO_YAML)
    p.add_argument("--data-root", type=Path,
                   default=Path(os.environ.get("DEMO_DATA_ROOT", str(REPO_ROOT))),
                   help="Folder the demo.yaml paths are relative to.")
    p.add_argument("--api", default=os.environ.get("PHANTOMSCAN_BACKEND_URL",
                                                   "http://127.0.0.1:8000"))
    p.add_argument("--orthanc-host", default=os.environ.get("ORTHANC_HOST", "127.0.0.1"))
    p.add_argument("--orthanc-port", type=int,
                   default=int(os.environ.get("ORTHANC_DICOM_PORT", "4242")))
    p.add_argument("--called-aet", default=os.environ.get("ORTHANC_AET", "PHANTOMSCAN"))
    p.add_argument("--calling-aet", default=os.environ.get("SENDER_AET", "SEND_SCAN"))
    p.add_argument("--seal-timeout", type=float, default=300.0,
                   help="Seconds to wait for the sealer (default 300).")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    api = args.api.rstrip("/")
    print("Research demo. Not for clinical use. Public CT-GAN scans only.")

    demo = parse_demo_yaml(args.demo_yaml)
    if not demo:
        print(f"error: no scans listed in {args.demo_yaml}", file=sys.stderr)
        return 1

    loaded = 0
    for scan in demo:
        folder = (args.data_root / scan["path"]).resolve()
        if not folder.is_dir():
            print(f"skip {scan['id']}: {folder} not found (copy the CT-GAN scans there)",
                  file=sys.stderr)
            continue
        files = dicom_files(folder)
        if not files:
            print(f"skip {scan['id']}: no DICOM files in {folder}", file=sys.stderr)
            continue
        print(f"== {scan['id']}: sending {len(files)} slices from {folder}")
        sent, failed = send_files(files, args.orthanc_host, args.orthanc_port,
                                  args.called_aet, args.calling_aet)
        if sent < 0:
            return 1
        print(f"   {sent} stored, {failed} failed")
        if sent:
            loaded += 1

    if loaded == 0:
        print("error: no demo scan was loaded", file=sys.stderr)
        return 1

    wait_for_api(api, timeout=300)
    scans = wait_until_sealed(api, expected=loaded, timeout=args.seal_timeout)

    print("\nWarming the API cache (first run analyses each scan; this can take minutes) ...")
    rows = []
    for item in scans:
        start = time.monotonic()
        integrity = warm(api, item["id"])
        rows.append((item["id"], item["name"], item["slices"], integrity["status"],
                     time.monotonic() - start))

    print("\nDemo scans ready:")
    for scan_id, name, slices, status, secs in rows:
        print(f"  {status:<16} {slices:>4} slices  {name}  id={scan_id}  ({secs:.0f}s)")
    print("\nTamper demo: python scripts/tamper_slice.py <id> 42")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
