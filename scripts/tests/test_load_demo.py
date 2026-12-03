"""Tests for scripts/load_demo.py with fake Orthanc sends and a fake API.

No Orthanc, network or real scans are involved.

Research demo. Not for clinical use.
"""
from __future__ import annotations

import os
import sys

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import load_demo  # noqa: E402

REPO_ROOT = os.path.dirname(SCRIPTS_DIR)


def write_slice(path, z=0.0):
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID
    ds.ImagePositionPatient = [0.0, 0.0, z]
    ds.Rows = ds.Columns = 2
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1
    ds.PixelData = np.zeros((2, 2), dtype=np.int16).tobytes()
    ds.save_as(str(path), enforce_file_format=True)


def test_parses_the_committed_demo_yaml():
    scans = load_demo.parse_demo_yaml(load_demo.DEMO_YAML)
    assert [s["id"] for s in scans] == ["tampered_removed", "tampered_injected", "clean"]
    assert all(s["path"].startswith("data/ctgan/scans/") for s in scans)


def test_dicom_files_accepts_any_extension_and_skips_junk(tmp_path):
    write_slice(tmp_path / "1.dcm")
    write_slice(tmp_path / "2")  # CT-GAN style: no extension
    (tmp_path / "notes.txt").write_text("not dicom")
    names = [p.name for p in load_demo.dicom_files(tmp_path)]
    assert names == ["1.dcm", "2"]


def _demo_yaml(tmp_path, entries):
    lines = ["scans:"]
    for scan_id, path in entries:
        lines += [f"  - id: {scan_id}", f"    path: {path}"]
    p = tmp_path / "demo.yaml"
    p.write_text("\n".join(lines) + "\n")
    return p


def test_main_sends_waits_for_seal_and_warms(tmp_path, monkeypatch, capsys):
    scan_dir = tmp_path / "scans" / "a"
    scan_dir.mkdir(parents=True)
    write_slice(scan_dir / "s1", 0.0)
    write_slice(scan_dir / "s2", 1.0)
    yaml_path = _demo_yaml(tmp_path, [("a", "scans/a"), ("missing", "scans/nope")])

    sent_batches = []
    monkeypatch.setattr(load_demo, "send_files",
                        lambda files, *a: sent_batches.append(files) or (len(files), 0))

    # The API reports the scan unsigned once (sealer still working), then sealed.
    listings = iter([
        [{"id": "S1", "name": "a", "slices": 2, "status": "unsigned"}],
        [{"id": "S1", "name": "a", "slices": 2, "status": "signed_ok"}],
    ])
    fetched = []

    def fake_get_json(url, timeout):
        fetched.append(url)
        if url.endswith("/scans"):
            return next(listings)
        return {"status": "signed_ok", "mask_url": None}

    monkeypatch.setattr(load_demo, "get_json", fake_get_json)
    monkeypatch.setattr(load_demo, "http_get", lambda url, timeout: fetched.append(url) or b"")
    monkeypatch.setattr(load_demo.time, "sleep", lambda s: None)

    rc = load_demo.main(["--demo-yaml", str(yaml_path), "--data-root", str(tmp_path),
                         "--api", "http://api:8000/"])

    assert rc == 0
    assert len(sent_batches) == 1 and len(sent_batches[0]) == 2
    assert "http://api:8000/scans/S1/integrity" in fetched
    assert "http://api:8000/scans/S1/volume.nrrd" in fetched
    assert not any(u.endswith("mask.nrrd") for u in fetched)  # no mask_url
    out = capsys.readouterr()
    assert "skip missing" in out.err
    assert "signed_ok" in out.out and "id=S1" in out.out


def test_main_fails_when_no_scan_folder_exists(tmp_path, monkeypatch):
    yaml_path = _demo_yaml(tmp_path, [("a", "nope")])
    monkeypatch.setattr(load_demo, "send_files", lambda *a: (_ for _ in ()).throw(AssertionError))
    assert load_demo.main(["--demo-yaml", str(yaml_path), "--data-root", str(tmp_path)]) == 1
