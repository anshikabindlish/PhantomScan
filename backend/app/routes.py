"""The four read-only endpoints from api.md.

Each route calls the injected ``ScanSource`` and never the backing store. A
``None`` from the source becomes HTTP 404. ``mask_url`` is built here with
``request.url_for`` so URL construction stays in the web layer.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.schemas import Integrity, ScanListItem
from app.sources.base import ScanSource

NRRD_MEDIA_TYPE = "application/x-nrrd"

router = APIRouter()


def _source(request: Request) -> ScanSource:
    return request.app.state.source


@router.get("/scans", response_model=list[ScanListItem])
def list_scans(request: Request) -> list[ScanListItem]:
    return _source(request).list_scans()


@router.get("/scans/{scan_id}/integrity", response_model=Integrity)
def get_integrity(scan_id: str, request: Request) -> Integrity:
    data = _source(request).get_integrity(scan_id)
    if data is None:
        raise HTTPException(status_code=404, detail="scan not found")

    mask_url = None
    if data.has_mask:
        mask_url = str(request.url_for("get_mask", scan_id=scan_id))

    return Integrity(
        scan_id=data.scan_id,
        status=data.status,
        seal=data.seal,
        physics=data.physics,
        ai=data.ai,
        mask_url=mask_url,
        report=data.report,
    )


@router.get("/scans/{scan_id}/volume.nrrd", name="get_volume")
def get_volume(scan_id: str, request: Request) -> FileResponse:
    path = _source(request).get_volume_path(scan_id)
    if path is None:
        raise HTTPException(status_code=404, detail="volume not found")
    return FileResponse(path, media_type=NRRD_MEDIA_TYPE, filename="volume.nrrd")


@router.get("/scans/{scan_id}/mask.nrrd", name="get_mask")
def get_mask(scan_id: str, request: Request) -> FileResponse:
    path = _source(request).get_mask_path(scan_id)
    if path is None:
        raise HTTPException(status_code=404, detail="mask not found")
    return FileResponse(path, media_type=NRRD_MEDIA_TYPE, filename="mask.nrrd")
