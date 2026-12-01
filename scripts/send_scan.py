#!/usr/bin/env python3
"""Send a folder of DICOM slices to Orthanc over DICOM C-STORE.

Walks a directory for .dcm files, opens a single association to the Orthanc
DICOM port, and stores each slice. Prints one line per slice with its result.

Usage:
    python scripts/send_scan.py path/to/scan_folder
    python scripts/send_scan.py path/to/scan_folder --host 127.0.0.1 --port 4242 \
        --called-aet PHANTOMSCAN --calling-aet SEND_SCAN

Connection defaults come from the environment (see .env.example):
    ORTHANC_HOST, ORTHANC_DICOM_PORT, ORTHANC_AET, SENDER_AET

Research demo. Not for clinical use. Use public datasets only.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from pydicom import dcmread
from pydicom.errors import InvalidDicomError
from pynetdicom import AE
from pynetdicom.presentation import AllStoragePresentationContexts
from pynetdicom.status import code_to_category


def find_dicom_files(folder: Path) -> list[Path]:
    """Return .dcm files under folder, sorted by name for stable ordering."""
    return sorted(p for p in folder.rglob("*.dcm") if p.is_file())


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="C-STORE a folder of DICOM slices to Orthanc.")
    parser.add_argument("folder", type=Path, help="Folder containing .dcm files.")
    parser.add_argument(
        "--host",
        default=os.environ.get("ORTHANC_HOST", "127.0.0.1"),
        help="Orthanc DICOM host (default: $ORTHANC_HOST or 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("ORTHANC_DICOM_PORT", "4242")),
        help="Orthanc DICOM port (default: $ORTHANC_DICOM_PORT or 4242).",
    )
    parser.add_argument(
        "--called-aet",
        default=os.environ.get("ORTHANC_AET", "PHANTOMSCAN"),
        help="Orthanc AE title (default: $ORTHANC_AET or PHANTOMSCAN).",
    )
    parser.add_argument(
        "--calling-aet",
        default=os.environ.get("SENDER_AET", "SEND_SCAN"),
        help="This sender's AE title (default: $SENDER_AET or SEND_SCAN).",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    if not args.folder.is_dir():
        print(f"error: not a directory: {args.folder}", file=sys.stderr)
        return 2

    files = find_dicom_files(args.folder)
    if not files:
        print(f"error: no .dcm files found under {args.folder}", file=sys.stderr)
        return 1

    ae = AE(ae_title=args.calling_aet)
    # Propose every standard storage SOP class so any CT slice is accepted.
    ae.requested_contexts = AllStoragePresentationContexts

    print(f"Connecting to {args.called_aet}@{args.host}:{args.port} as {args.calling_aet} ...")
    assoc = ae.associate(args.host, args.port, ae_title=args.called_aet)
    if not assoc.is_established:
        print("error: association rejected or aborted; is Orthanc running?", file=sys.stderr)
        return 1

    sent = 0
    failed = 0
    try:
        for i, path in enumerate(files, start=1):
            try:
                ds = dcmread(path)
            except (InvalidDicomError, OSError) as exc:
                failed += 1
                print(f"[{i}/{len(files)}] {path.name}: skipped (not readable DICOM: {exc})")
                continue

            status = assoc.send_c_store(ds)
            if status and status.Status == 0x0000:
                sent += 1
                print(f"[{i}/{len(files)}] {path.name}: stored")
            else:
                failed += 1
                if status:
                    category = code_to_category(status.Status)
                    print(f"[{i}/{len(files)}] {path.name}: failed (0x{status.Status:04x} {category})")
                else:
                    print(f"[{i}/{len(files)}] {path.name}: failed (no response / connection lost)")
    finally:
        assoc.release()

    print(f"Done: {sent} stored, {failed} failed, {len(files)} total.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
