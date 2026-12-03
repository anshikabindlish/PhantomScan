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
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian
from pynetdicom import AE
from pynetdicom.status import code_to_category


def find_dicom_files(folder: Path) -> list[Path]:
    """Return .dcm files under folder, sorted by name for stable ordering."""
    return sorted(p for p in folder.rglob("*.dcm") if p.is_file())


def requested_contexts(files: list[Path], limit: int = 128) -> dict[str, list[str]]:
    """Map each SOP Class UID in ``files`` to the transfer syntaxes to propose:
    the file's own syntax plus the two uncompressed little-endian ones."""
    contexts: dict[str, list[str]] = {}
    for path in files:
        try:
            ds = dcmread(path, stop_before_pixels=True)
        except (InvalidDicomError, OSError):
            continue
        sop_class = str(getattr(ds, "SOPClassUID", "") or "")
        if not sop_class:
            continue
        syntaxes = contexts.setdefault(
            sop_class, [ExplicitVRLittleEndian, ImplicitVRLittleEndian]
        )
        ts = getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", None)
        if ts and str(ts) not in syntaxes:
            syntaxes.insert(0, str(ts))
        if len(contexts) >= limit:
            break
    return contexts


def send_files(
    files: list[Path], host: str, port: int, called_aet: str, calling_aet: str
) -> tuple[int, int]:
    """C-STORE ``files`` over one association; return ``(sent, failed)``.

    Returns ``(-1, len(files))`` when the association cannot be established.
    """
    ae = AE(ae_title=calling_aet)
    # Propose only the storage SOP classes these files use (a CT scan has one).
    # Proposing every standard class exceeds the 128-context limit in current
    # pynetdicom releases.
    for sop_class, syntaxes in requested_contexts(files).items():
        ae.add_requested_context(sop_class, syntaxes)
    print(f"Connecting to {called_aet}@{host}:{port} as {calling_aet} ...")
    assoc = ae.associate(host, port, ae_title=called_aet)
    if not assoc.is_established:
        print("error: association rejected or aborted; is Orthanc running?", file=sys.stderr)
        return -1, len(files)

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

    return sent, failed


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

    sent, failed = send_files(
        files, args.host, args.port, args.called_aet, args.calling_aet
    )
    if sent < 0:
        return 1
    print(f"Done: {sent} stored, {failed} failed, {len(files)} total.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
