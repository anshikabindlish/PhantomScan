"""Unit tests for ``LiveSource`` (Phase 2, tasks 11 and 12).

No real AWS, Orthanc, or ML model runs here:

- a **fake Orthanc client** serves in-memory DICOM bytes and series listings,
- a **local EC signer** (``FakeSigner``) backs a real ``Sealer`` + in-memory
  ledger, so seal / tamper / unsigned paths are exercised end to end,
- ``ml.analyze.analyze`` is replaced by a **stub** that writes a geometry-matched
  mask and returns canned findings.

The DICOM instances are built with ``ml.tests.synth_dicom`` (synthetic phantom,
never real patient data).
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pydicom
import pytest
import SimpleITK as sitk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import nrrd  # noqa: E402
from app.sources.live import LiveSource  # noqa: E402
from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.sealer import Sealer  # noqa: E402

from tests.test_sealer import FakeSigner  # noqa: E402
from ml.tests.synth_dicom import phantom, write_series  # noqa: E402


# --- fake Orthanc client -----------------------------------------------------


class FakeOrthanc:
    """In-memory stand-in for ``provenance.orthanc.OrthancClient``.

    Holds raw DICOM bytes per instance id, grouped into series. Matches the
    method surface ``LiveSource`` depends on.
    """

    def __init__(self) -> None:
        self._series: dict[str, list[str]] = {}
        self._dicom: dict[str, bytes] = {}
        self._desc: dict[str, str] = {}

    def add_series(self, series_id: str, dicom_blobs: list[bytes], *, description: str = "") -> None:
        instance_ids = []
        for n, blob in enumerate(dicom_blobs):
            iid = f"{series_id}-inst-{n}"
            self._dicom[iid] = blob
            instance_ids.append(iid)
        self._series[series_id] = instance_ids
        if description:
            self._desc[series_id] = description

    def list_series(self) -> list[str]:
        return list(self._series)

    def get_series(self, series_id: str) -> dict:
        if series_id not in self._series:
            raise KeyError(series_id)
        return {
            "Instances": self._series[series_id],
            "MainDicomTags": {"SeriesDescription": self._desc.get(series_id, "")},
        }

    def get_series_instances(self, series_id: str) -> list[str]:
        if series_id not in self._series:
            raise KeyError(series_id)
        return list(self._series[series_id])

    def get_instance_dicom(self, instance_id: str) -> bytes:
        return self._dicom[instance_id]


# --- helpers -----------------------------------------------------------------


def _dicom_blobs(scan_dir: Path) -> list[bytes]:
    """Read every .dcm file in a synth series directory into raw bytes."""
    blobs = []
    for name in sorted(scan_dir.iterdir()):
        if name.suffix == ".dcm":
            blobs.append(name.read_bytes())
    return blobs


def _seal_all(sealer: Sealer, blobs: list[bytes]) -> None:
    for blob in blobs:
        sealer.seal(pydicom.dcmread(io.BytesIO(blob)))


def _make_series(tmp_path: Path, name: str, shape=(8, 24, 24)) -> list[bytes]:
    hu = phantom(shape=shape, seed=1)
    out = tmp_path / name
    write_series(hu, str(out))
    return _dicom_blobs(out)


def _tamper(blob: bytes) -> bytes:
    """Flip a pixel byte so the digest no longer matches the sealed record."""
    ds = pydicom.dcmread(io.BytesIO(blob))
    data = bytearray(ds.PixelData)
    data[0] ^= 0xFF
    ds.PixelData = bytes(data)
    buf = io.BytesIO()
    ds.save_as(buf, write_like_original=False)
    return buf.getvalue()


# --- seal status (task 11.1) -------------------------------------------------


def test_signed_ok_when_all_slices_verify(tmp_path):
    blobs = _make_series(tmp_path, "ok")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-ok", blobs)
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    data = source.get_integrity("series-ok")
    assert data.status == "signed_ok"
    assert data.seal.checked_slices == len(blobs)
    assert data.seal.tampered_slices == []
    assert data.has_mask is False
    assert data.ai.status == "off"


def test_signed_tampered_lists_k_indices(tmp_path):
    blobs = _make_series(tmp_path, "tam")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    # Tamper two instances; their k positions depend on z order, so assert via
    # the volume the source assembles rather than file order.
    tampered_blobs = list(blobs)
    tampered_blobs[2] = _tamper(blobs[2])
    tampered_blobs[5] = _tamper(blobs[5])

    orthanc = FakeOrthanc()
    orthanc.add_series("series-tam", tampered_blobs)
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    data = source.get_integrity("series-tam")
    assert data.status == "signed_tampered"
    assert len(data.seal.tampered_slices) == 2
    n = len(blobs)
    assert all(0 <= k < n for k in data.seal.tampered_slices)
    assert data.seal.tampered_slices == sorted(data.seal.tampered_slices)


def test_unsigned_when_no_ledger_coverage(tmp_path):
    blobs = _make_series(tmp_path, "uns")
    # Ledger is empty -> every slice verifies UNSIGNED.
    sealer = Sealer(InMemoryLedger(), FakeSigner())

    orthanc = FakeOrthanc()
    orthanc.add_series("series-uns", blobs)

    stub = _stub_analyze(
        suspicious=[1, 2],
        box={"i0": 1, "j0": 2, "k0": 1, "i1": 4, "j1": 5, "k1": 2},
    )
    source = LiveSource(orthanc, sealer, tmp_path / "cache", analyze_fn=stub)

    data = source.get_integrity("series-uns")
    assert data.status == "unsigned"
    assert data.seal.checked_slices == 0
    assert data.seal.tampered_slices == []


# --- volume assembly (task 11.2) ---------------------------------------------


def test_volume_is_int16_and_sorted_by_z(tmp_path):
    blobs = _make_series(tmp_path, "vol", shape=(8, 20, 20))
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-vol", blobs)
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    path = source.get_volume_path("series-vol")
    assert path is not None and path.is_file()
    image = nrrd.read_image(path)
    assert image.GetPixelID() == sitk.sitkInt16
    assert image.GetSize()[2] == len(blobs)  # k count


def test_volume_cached_once(tmp_path):
    blobs = _make_series(tmp_path, "cache1")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-cache1", blobs)
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    first = source.get_volume_path("series-cache1")
    mtime = first.stat().st_mtime_ns
    second = source.get_volume_path("series-cache1")
    assert second == first
    assert second.stat().st_mtime_ns == mtime  # not rewritten


# --- physics + AI via stubbed analyze (task 11.3) ----------------------------


def _stub_analyze(*, suspicious, box, status="ok", score=0.9, write_mask=True):
    """Build a stand-in for ``ml.analyze.analyze``.

    Reads the series the source wrote to ``scan_dir``, writes a geometry-matched
    uint8 mask, and returns canned findings. No real model / torch / monai is
    imported, so tests never touch the ML runtime.
    """

    def fake_analyze(scan_dir, *, ai="experimental", out_dir="ml/out"):
        from ml.data.load import load_series

        image = load_series(scan_dir)
        n = image.GetSize()[2]
        findings = {
            "physics": {
                "slice_scores": [0.1 * (k + 1) for k in range(n)],
                "suspicious_slices": list(suspicious),
            },
            "ai": {"status": status, "score": score, "box": box},
        }
        scan_id = Path(scan_dir).parent.name
        dest = Path(out_dir) / scan_id
        dest.mkdir(parents=True, exist_ok=True)
        mask_path = dest / "mask.nrrd"
        if write_mask:
            arr = sitk.GetArrayFromImage(image)
            mask = (arr > 0).astype(np.uint8)
            mask_img = sitk.GetImageFromArray(mask)
            mask_img.CopyInformation(image)
            sitk.WriteImage(mask_img, str(mask_path), useCompression=True)
        return findings, str(mask_path)

    return fake_analyze


def test_unsigned_maps_findings_and_serves_mask(tmp_path):
    blobs = _make_series(tmp_path, "an")
    sealer = Sealer(InMemoryLedger(), FakeSigner())  # unsigned (empty ledger)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-an", blobs)
    box = {"i0": 2, "j0": 3, "k0": 1, "i1": 6, "j1": 7, "k1": 3}
    stub = _stub_analyze(suspicious=[1, 3], box=box)
    source = LiveSource(orthanc, sealer, tmp_path / "cache", analyze_fn=stub)

    data = source.get_integrity("series-an")
    assert data.status == "unsigned"
    assert data.physics.suspicious_slices == [1, 3]
    assert len(data.physics.slice_scores) == len(blobs)
    assert data.ai.status == "ok"
    assert data.ai.box.i0 == 2 and data.ai.box.k1 == 3
    assert data.has_mask is True

    mask_path = source.get_mask_path("series-an")
    assert mask_path is not None and mask_path.is_file()

    # Mask shares the served volume's geometry exactly.
    volume = nrrd.read_image(source.get_volume_path("series-an"))
    mask = nrrd.read_image(mask_path)
    assert mask.GetPixelID() == sitk.sitkUInt8
    assert mask.GetSize() == volume.GetSize()
    assert mask.GetSpacing() == volume.GetSpacing()
    assert mask.GetOrigin() == volume.GetOrigin()
    assert mask.GetDirection() == volume.GetDirection()


def test_analyze_failure_falls_back_to_off_keeping_seal(tmp_path):
    blobs = _make_series(tmp_path, "fail")
    sealer = Sealer(InMemoryLedger(), FakeSigner())  # unsigned

    orthanc = FakeOrthanc()
    orthanc.add_series("series-fail", blobs)

    def boom(*args, **kwargs):
        raise RuntimeError("model unavailable")

    source = LiveSource(orthanc, sealer, tmp_path / "cache", analyze_fn=boom)

    data = source.get_integrity("series-fail")
    assert data.status == "unsigned"  # seal result kept
    assert data.ai.status == "off"
    assert data.ai.box is None
    assert data.physics.suspicious_slices == []
    assert data.has_mask is False
    assert source.get_mask_path("series-fail") is None


def test_analyze_runs_once_and_caches(tmp_path):
    blobs = _make_series(tmp_path, "once")
    sealer = Sealer(InMemoryLedger(), FakeSigner())  # unsigned

    orthanc = FakeOrthanc()
    orthanc.add_series("series-once", blobs)

    calls = {"n": 0}
    box = {"i0": 1, "j0": 1, "k0": 1, "i1": 3, "j1": 3, "k1": 2}

    def counting_analyze(scan_dir, *, ai="experimental", out_dir="ml/out"):
        from ml.data.load import load_series

        calls["n"] += 1
        image = load_series(scan_dir)
        n = image.GetSize()[2]
        dest = Path(out_dir) / Path(scan_dir).parent.name
        dest.mkdir(parents=True, exist_ok=True)
        arr = (sitk.GetArrayFromImage(image) > 0).astype(np.uint8)
        mi = sitk.GetImageFromArray(arr)
        mi.CopyInformation(image)
        mask_path = dest / "mask.nrrd"
        sitk.WriteImage(mi, str(mask_path), useCompression=True)
        findings = {
            "physics": {"slice_scores": [0.0] * n, "suspicious_slices": [1]},
            "ai": {"status": "ok", "score": 0.5, "box": box},
        }
        return findings, str(mask_path)

    # Fresh source instance per call drops the in-memory memo, so a second
    # instance pointed at the same cache must still not re-run analyze.
    s1 = LiveSource(orthanc, sealer, tmp_path / "cache", analyze_fn=counting_analyze)
    s1.get_integrity("series-once")
    s2 = LiveSource(orthanc, sealer, tmp_path / "cache", analyze_fn=counting_analyze)
    s2.get_integrity("series-once")
    assert calls["n"] == 1


# --- not found ---------------------------------------------------------------


def test_unknown_scan_returns_none(tmp_path):
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    orthanc = FakeOrthanc()
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    assert source.get_integrity("nope") is None
    assert source.get_volume_path("nope") is None
    assert source.get_mask_path("nope") is None


# --- scan list (task 12 contract) --------------------------------------------


def test_list_scans_reports_status_and_slice_count(tmp_path):
    ok = _make_series(tmp_path, "list-ok")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, ok)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-list-ok", ok, description="chest")
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    items = source.list_scans()
    assert len(items) == 1
    item = items[0]
    assert item.id == "series-list-ok"
    assert item.status == "signed_ok"
    assert item.slices == len(ok)
    assert item.name == "chest"
    # report built from payload, ends with the medical-safety notice
    data = source.get_integrity("series-list-ok")
    assert data.report.endswith("Research demo. Not for clinical use.")


# --- report via Bedrock wiring (task 15) -------------------------------------


def test_report_uses_bedrock_when_configured(tmp_path, monkeypatch):
    """With a model id in settings, LiveSource's report is the stubbed reply.

    A stub ``bedrock-runtime`` client is injected by patching the default client
    factory; no real AWS call happens.
    """
    from app.config import Settings
    import app.report_llm as report_llm

    blobs = _make_series(tmp_path, "bedrock-ok")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-bedrock", blobs)

    reply = "Sealed and unchanged. Research demo. Not for clinical use."

    class _StubClient:
        def converse(self, **kwargs):
            return {"output": {"message": {"content": [{"text": reply}]}}}

    monkeypatch.setattr(report_llm, "_default_client", lambda settings: _StubClient())

    settings = Settings(bedrock_model_id="model-x", cache_dir=tmp_path / "cache")
    source = LiveSource(
        orthanc, sealer, tmp_path / "cache", settings=settings
    )

    data = source.get_integrity("series-bedrock")
    assert data.report == reply


def test_report_falls_back_to_template_without_model_id(tmp_path):
    """Default settings disable Bedrock, so the template report is served."""
    blobs = _make_series(tmp_path, "tmpl")
    sealer = Sealer(InMemoryLedger(), FakeSigner())
    _seal_all(sealer, blobs)

    orthanc = FakeOrthanc()
    orthanc.add_series("series-tmpl", blobs)
    source = LiveSource(orthanc, sealer, tmp_path / "cache")

    data = source.get_integrity("series-tmpl")
    assert "Seal verified" in data.report
    assert data.report.endswith("Research demo. Not for clinical use.")
