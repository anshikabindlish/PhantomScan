"""``LiveSource``: serves real data behind the same ``ScanSource`` interface.

Three backing stores, one per concern, all behind the Phase 1 contract:

- **Seal** — the provenance ledger. Each slice is verified with
  ``provenance.sealer.Sealer.verify``; the per-slice results, taken in k order
  (ImagePositionPatient z, bottom to top), give ``status`` and
  ``tampered_slices``.
- **Volume** — assembled from the Orthanc series, slices sorted by
  ImagePositionPatient z, written as an int16 NRRD via ``nrrd.write_volume``.
- **Physics + AI** — ``ml.analyze.analyze(scan_dir)`` for scans whose seal
  status is ``unsigned``. Its ``findings["physics"]`` and ``findings["ai"]`` map
  onto the schema unchanged; ``report`` is produced by ``report_llm``
  (``generate_report``: Bedrock when configured, else the ``build_report``
  template); the mask it writes is re-expressed in the volume geometry via
  ``nrrd.write_mask``.

A scan id is an Orthanc *series* resource id. Results are cached per scan under
``cache_dir`` (gitignored) so each scan is assembled and analysed once. Only
geometry/identifier DICOM tags are read; PHI tags (patient name, id, DOB) are
never copied into any field, matching the ``medical-safety`` steering rules.

Routes never import this module's dependencies; ``main.py`` injects one
``LiveSource`` when ``source_mode == "live"``.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pydicom
import SimpleITK as sitk

from app import nrrd
from app.config import Settings
from app.report_llm import generate_report
from app.schemas import Ai, Box, IntegrityData, Physics, ScanListItem, Seal
from app.sources.base import ScanSource
from provenance.models import Result
from provenance.orthanc import OrthancClient
from provenance.sealer import Sealer

# The ML entry point: analyze(scan_dir, ai=..., out_dir=...) -> (findings, mask_path).
AnalyzeFn = Callable[..., "tuple[dict, str]"]


def _default_analyze(scan_dir: str, *, ai: str, out_dir: str) -> tuple[dict, str]:
    """Import and call ``ml.analyze.analyze`` lazily.

    The import is deferred so creating a ``LiveSource`` (and importing the app)
    never pulls in the ML stack. Tests inject a stub instead of this default, so
    no real model, torch, or monai is imported under test.
    """
    import sys

    # The backend runs from backend/, so the repo root (which holds the ``ml``
    # package) is not on sys.path by default. Without this, the import fails and
    # the except in _physics_ai silently turns physics and AI "off".
    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from ml.analyze import analyze

    return analyze(scan_dir, ai=ai, out_dir=out_dir)


@dataclass(frozen=True)
class _Slice:
    """One in-memory DICOM instance paired with its ImagePositionPatient z."""

    dataset: pydicom.Dataset
    z: float


class LiveSource(ScanSource):
    def __init__(
        self,
        orthanc: OrthancClient,
        sealer: Sealer,
        cache_dir: Path,
        *,
        ai_mode: str = "experimental",
        analyze_fn: AnalyzeFn | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._orthanc = orthanc
        self._sealer = sealer
        self._cache = Path(cache_dir)
        self._ai_mode = ai_mode
        self._analyze = analyze_fn or _default_analyze
        # The report is produced via ``generate_report`` (Bedrock when
        # configured, else the template). Default to settings pointed at this
        # cache with Bedrock disabled, so the template is used unless caller
        # supplies settings with a model id.
        self._settings = settings or Settings(
            bedrock_model_id=None, cache_dir=self._cache
        )
        self._cache.mkdir(parents=True, exist_ok=True)

    # -- interface ---------------------------------------------------------

    def list_scans(self) -> list[ScanListItem]:
        items: list[ScanListItem] = []
        for series_id in self._orthanc.list_series():
            data = self.get_integrity(series_id)
            if data is None:
                continue
            items.append(
                ScanListItem(
                    id=data.scan_id,
                    name=self._scan_name(series_id),
                    status=data.status,
                    slices=len(data.physics.slice_scores),
                )
            )
        return items

    def get_integrity(self, scan_id: str) -> IntegrityData | None:
        # The seal status is recomputed from the current slices on every call
        # and never served from a stale per-process cache: tampering that
        # happens after a scan was first opened (e.g. an edit to slice 42) must
        # flip the status immediately. The expensive parts (volume, ML
        # findings, mask, and the report) are still cached on disk, and the
        # report cache is keyed by the findings hash so a changed seal result
        # produces a fresh report.
        slices = self._load_series(scan_id)
        if slices is None:
            return None
        return self._build_integrity(scan_id, slices)

    def get_volume_path(self, scan_id: str) -> Path | None:
        slices = self._load_series(scan_id)
        if slices is None:
            return None
        return self._ensure_volume(scan_id, slices)

    def get_mask_path(self, scan_id: str) -> Path | None:
        data = self.get_integrity(scan_id)
        if data is None or not data.has_mask:
            return None
        path = self._mask_path(scan_id)
        return path if path.is_file() else None

    # -- series loading ----------------------------------------------------

    def _load_series(self, scan_id: str) -> list[_Slice] | None:
        """Download a series' instances and sort them by ImagePositionPatient z.

        Returns ``None`` when the series is unknown to Orthanc, so the route
        maps it to 404. Reads only the pixel data and geometry/identifier tags
        it needs; PHI tags are ignored.
        """
        try:
            instance_ids = self._orthanc.get_series_instances(scan_id)
        except Exception:
            return None
        if not instance_ids:
            return None

        slices: list[_Slice] = []
        for instance_id in instance_ids:
            dicom_bytes = self._orthanc.get_instance_dicom(instance_id)
            dataset = pydicom.dcmread(io.BytesIO(dicom_bytes))
            ipp = getattr(dataset, "ImagePositionPatient", None)
            if ipp is None:
                continue
            slices.append(_Slice(dataset=dataset, z=float(ipp[2])))
        if not slices:
            return None
        slices.sort(key=lambda s: s.z)  # bottom-to-top = k order from api.md
        return slices

    def _scan_name(self, series_id: str) -> str:
        """A non-PHI display name for the scan.

        Falls back to "CT series" plus the start of the series resource id;
        SeriesDescription is used only
        when present and never a patient-identifying tag.
        """
        try:
            info = self._orthanc.get_series(series_id)
        except Exception:
            return f"CT series {series_id[:8]}"
        desc = (info.get("MainDicomTags") or {}).get("SeriesDescription")
        return desc or f"CT series {series_id[:8]}"

    # -- seal (task 11.1) --------------------------------------------------

    def _seal(self, slices: list[_Slice]) -> tuple[str, Seal]:
        """Verify every slice against the ledger, in k order.

        ``unsigned`` when no slice has a ledger record; ``signed_tampered`` when
        any slice fails verification; otherwise ``signed_ok``. ``checked_slices``
        counts slices that had a ledger record; ``tampered_slices`` holds the k
        indices (0-based) that verified as tampered.
        """
        checked = 0
        tampered: list[int] = []
        for k, sl in enumerate(slices):
            result = self._sealer.verify(sl.dataset)
            if result is Result.UNSIGNED:
                continue
            checked += 1
            if result is Result.TAMPERED:
                tampered.append(k)

        if checked == 0:
            status = "unsigned"
        elif tampered:
            status = "signed_tampered"
        else:
            status = "signed_ok"
        return status, Seal(checked_slices=checked, tampered_slices=tampered)

    # -- volume (task 11.2) ------------------------------------------------

    def _ensure_volume(self, scan_id: str, slices: list[_Slice]) -> Path:
        """Assemble and cache the int16 NRRD volume for a scan."""
        path = self._volume_path(scan_id)
        if path.is_file():
            return path
        array_zyx, spacing, origin, direction = self._stack(slices)
        return nrrd.write_volume(array_zyx, spacing, origin, direction, path)

    def _stack(
        self, slices: list[_Slice]
    ) -> tuple[np.ndarray, tuple[float, float, float], tuple[float, float, float], list[float]]:
        """Stack z-sorted slices into a ``[k, j, i]`` HU array plus geometry.

        Pixel values are rescaled to Hounsfield units via RescaleSlope /
        RescaleIntercept and clipped to int16 range. Spacing, origin, and the
        direction cosines are read from the DICOM geometry tags only.
        """
        first = slices[0].dataset
        rows = int(first.Rows)
        cols = int(first.Columns)
        array = np.empty((len(slices), rows, cols), dtype=np.int16)
        for k, sl in enumerate(slices):
            ds = sl.dataset
            pixels = ds.pixel_array.astype(np.float32)
            slope = float(getattr(ds, "RescaleSlope", 1) or 1)
            intercept = float(getattr(ds, "RescaleIntercept", 0) or 0)
            hu = pixels * slope + intercept
            array[k] = np.clip(np.rint(hu), -32768, 32767).astype(np.int16)

        # PixelSpacing is [row (j), column (i)]; spacing passed as (x=i, y=j, z).
        pixel_spacing = getattr(first, "PixelSpacing", [1.0, 1.0])
        row_spacing = float(pixel_spacing[0])
        col_spacing = float(pixel_spacing[1])
        z_spacing = self._z_spacing(slices)
        spacing = (col_spacing, row_spacing, z_spacing)

        ipp = first.ImagePositionPatient
        origin = (float(ipp[0]), float(ipp[1]), float(ipp[2]))
        direction = self._direction(first)
        return array, spacing, origin, direction

    @staticmethod
    def _z_spacing(slices: list[_Slice]) -> float:
        """Slice spacing from the z gap between the first two slices.

        Falls back to SliceThickness, then 1.0, for a single-slice series.
        """
        if len(slices) >= 2:
            gap = abs(slices[1].z - slices[0].z)
            if gap > 0:
                return gap
        thickness = getattr(slices[0].dataset, "SliceThickness", None)
        return float(thickness) if thickness else 1.0

    @staticmethod
    def _direction(dataset: pydicom.Dataset) -> list[float]:
        """Row-major 3x3 direction cosines from ImageOrientationPatient.

        The third column (slice axis) is the cross product of the row and column
        cosines. Defaults to identity when the tag is absent.
        """
        iop = getattr(dataset, "ImageOrientationPatient", None)
        if iop is None or len(iop) != 6:
            return [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        row = np.array([float(iop[0]), float(iop[1]), float(iop[2])])
        col = np.array([float(iop[3]), float(iop[4]), float(iop[5])])
        slice_axis = np.cross(row, col)
        # Columns are (row, col, slice) axes; SimpleITk stores row-major.
        matrix = np.column_stack([row, col, slice_axis])
        return [float(v) for v in matrix.flatten()]

    # -- physics + AI (task 11.3) ------------------------------------------

    def _build_integrity(self, scan_id: str, slices: list[_Slice]) -> IntegrityData:
        status, seal = self._seal(slices)
        n = len(slices)

        if status == "unsigned":
            physics, ai, has_mask = self._physics_ai(scan_id, slices)
        else:
            # Signed scans: the seal already settles tampering; physics/AI are
            # idle. Match the api.md shape with a quiet physics track and ai off.
            physics = Physics(slice_scores=[0.0] * n, suspicious_slices=[])
            ai = Ai(status="off", score=0.0, box=None)
            has_mask = False

        data = IntegrityData(
            scan_id=scan_id,
            status=status,
            seal=seal,
            physics=physics,
            ai=ai,
            has_mask=has_mask,
            report="",
        )
        report = generate_report(data, self._settings)
        return data.model_copy(update={"report": report})

    def _physics_ai(
        self, scan_id: str, slices: list[_Slice]
    ) -> tuple[Physics, Ai, bool]:
        """Run ``ml.analyze`` for an unsigned scan and map its findings.

        On any failure the physics and AI tracks fall back to ``off`` (a quiet
        physics track and ai ``off``) so the seal result is still served. The
        findings and mask are cached per scan so analyze runs once.
        """
        n = len(slices)
        try:
            findings = self._ensure_findings(scan_id, slices)
        except Exception:
            return (
                Physics(slice_scores=[0.0] * n, suspicious_slices=[]),
                Ai(status="off", score=0.0, box=None),
                False,
            )

        phys = findings["physics"]
        physics = Physics(
            slice_scores=[float(s) for s in phys["slice_scores"]],
            suspicious_slices=[int(k) for k in phys["suspicious_slices"]],
        )
        ai_raw = findings["ai"]
        box = None
        if ai_raw.get("box") is not None:
            box = Box(**{k: int(v) for k, v in ai_raw["box"].items()})
        ai = Ai(status=ai_raw["status"], score=float(ai_raw["score"]), box=box)

        has_mask = self._mask_path(scan_id).is_file()
        return physics, ai, has_mask

    def _ensure_findings(self, scan_id: str, slices: list[_Slice]) -> dict:
        """Return cached findings or run ``ml.analyze`` once and cache them.

        analyze() reads a DICOM series directory, so the downloaded instances
        are written out as DICOM under the scan cache first. The mask analyze
        writes is re-expressed in the assembled volume's geometry via
        ``nrrd.write_mask`` and served from the scan cache.
        """
        findings_path = self._findings_path(scan_id)
        if findings_path.is_file():
            with findings_path.open() as f:
                return json.load(f)

        scan_dir = self._cache / scan_id / "dicom"
        scan_dir.mkdir(parents=True, exist_ok=True)
        for k, sl in enumerate(slices):
            sl.dataset.save_as(str(scan_dir / f"slice_{k:04d}.dcm"))

        out_dir = self._cache / scan_id / "ml_out"
        findings, mask_path = self._analyze(
            str(scan_dir), ai=self._ai_mode, out_dir=str(out_dir)
        )

        # Re-express the mask in the assembled volume geometry so it overlays
        # the served volume.nrrd exactly (same size/spacing/origin/direction).
        volume_path = self._ensure_volume(scan_id, slices)
        volume_image = nrrd.read_image(volume_path)
        mask_image = nrrd.read_image(mask_path)
        mask_arr = sitk.GetArrayFromImage(mask_image)
        nrrd.write_mask(mask_arr, volume_image, self._mask_path(scan_id))

        findings_path.parent.mkdir(parents=True, exist_ok=True)
        with findings_path.open("w") as f:
            json.dump(findings, f)
        return findings

    # -- cache paths -------------------------------------------------------

    def _volume_path(self, scan_id: str) -> Path:
        return self._cache / scan_id / "volume.nrrd"

    def _mask_path(self, scan_id: str) -> Path:
        return self._cache / scan_id / "mask.nrrd"

    def _findings_path(self, scan_id: str) -> Path:
        return self._cache / scan_id / "findings.json"
