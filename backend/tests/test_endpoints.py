"""Endpoint tests (pytest + FastAPI TestClient) covering the api.md contract."""

from __future__ import annotations

import re

import pytest
import SimpleITK as sitk
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

PHI_FIELDS = {
    "patient_name", "patientname", "patient_id", "patientid",
    "date_of_birth", "dateofbirth", "dob", "birth_date", "birthdate",
}


def _client(**overrides) -> TestClient:
    settings = Settings(**overrides)
    return TestClient(create_app(settings))


@pytest.fixture
def client() -> TestClient:
    return _client()


def _read_sitk(content: bytes) -> sitk.Image:
    # SimpleITK reads from a path, so write the bytes to a temp .nrrd file.
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".nrrd", delete=False) as tmp:
        tmp.write(content)
        tmp.flush()
        return sitk.ReadImage(tmp.name)


# --- scan list ---------------------------------------------------------------

def test_scans_returns_three_statuses(client):
    resp = client.get("/scans")
    assert resp.status_code == 200
    items = resp.json()
    assert {i["status"] for i in items} == {"signed_ok", "signed_tampered", "unsigned"}
    assert all(set(i) == {"id", "name", "status", "slices"} for i in items)


def test_scans_slices_match_volume_k_count(client):
    for item in client.get("/scans").json():
        vol = _read_sitk(client.get(f"/scans/{item['id']}/volume.nrrd").content)
        assert vol.GetSize()[2] == item["slices"]  # (i, j, k) -> k


# --- integrity shape and consistency -----------------------------------------

@pytest.mark.parametrize("scan_id", ["scan-signed-ok", "scan-signed-tampered", "scan-unsigned"])
def test_integrity_shape(client, scan_id):
    body = client.get(f"/scans/{scan_id}/integrity").json()
    assert set(body) == {"scan_id", "status", "seal", "physics", "ai", "mask_url", "report"}
    assert set(body["seal"]) == {"checked_slices", "tampered_slices"}
    assert set(body["physics"]) == {"slice_scores", "suspicious_slices"}
    assert set(body["ai"]) == {"status", "score", "box"}
    if body["ai"]["box"] is not None:
        assert set(body["ai"]["box"]) == {"i0", "j0", "k0", "i1", "j1", "k1"}


def test_integrity_status_consistency(client):
    ok = client.get("/scans/scan-signed-ok/integrity").json()
    assert ok["seal"]["tampered_slices"] == []
    assert ok["ai"]["status"] == "off"
    assert ok["ai"]["box"] is None

    tampered = client.get("/scans/scan-signed-tampered/integrity").json()
    assert tampered["seal"]["tampered_slices"] == [41, 42, 43, 44]

    unsigned = client.get("/scans/scan-unsigned/integrity").json()
    assert unsigned["seal"]["checked_slices"] == 0


def test_slice_scores_length_and_index_ranges(client):
    items = {i["id"]: i["slices"] for i in client.get("/scans").json()}
    for scan_id, n in items.items():
        body = client.get(f"/scans/{scan_id}/integrity").json()
        assert len(body["physics"]["slice_scores"]) == n
        for k in body["seal"]["tampered_slices"] + body["physics"]["suspicious_slices"]:
            assert 0 <= k < n
        box = body["ai"]["box"]
        if box is not None:
            assert 0 <= box["k0"] < n and 0 <= box["k1"] < n


# --- mask_url and files -------------------------------------------------------

def test_mask_url_null_for_maskless_scan(client):
    body = client.get("/scans/scan-signed-ok/integrity").json()
    assert body["mask_url"] is None


@pytest.mark.parametrize("scan_id", ["scan-signed-tampered", "scan-unsigned"])
def test_mask_url_present_and_matches_volume_geometry(client, scan_id):
    body = client.get(f"/scans/{scan_id}/integrity").json()
    assert body["mask_url"] is not None
    assert body["mask_url"].endswith(f"/scans/{scan_id}/mask.nrrd")

    mask_resp = client.get(body["mask_url"])
    assert mask_resp.status_code == 200

    volume = _read_sitk(client.get(f"/scans/{scan_id}/volume.nrrd").content)
    mask = _read_sitk(mask_resp.content)
    assert mask.GetSize() == volume.GetSize()
    assert mask.GetSpacing() == volume.GetSpacing()
    assert mask.GetOrigin() == volume.GetOrigin()
    assert mask.GetDirection() == volume.GetDirection()


def test_volume_dtype_int16_mask_dtype_uint8(client):
    vol = _read_sitk(client.get("/scans/scan-unsigned/volume.nrrd").content)
    mask = _read_sitk(client.get("/scans/scan-unsigned/mask.nrrd").content)
    assert vol.GetPixelID() == sitk.sitkInt16
    assert mask.GetPixelID() == sitk.sitkUInt8


def test_nrrd_media_type(client):
    resp = client.get("/scans/scan-unsigned/volume.nrrd")
    assert resp.headers["content-type"] == "application/x-nrrd"


# --- 404s ---------------------------------------------------------------------

def test_404_unknown_scan(client):
    assert client.get("/scans/nope/integrity").status_code == 404
    assert client.get("/scans/nope/volume.nrrd").status_code == 404
    assert client.get("/scans/nope/mask.nrrd").status_code == 404


def test_404_mask_on_maskless_scan(client):
    assert client.get("/scans/scan-signed-ok/mask.nrrd").status_code == 404


# --- CORS ---------------------------------------------------------------------

def test_cors_dev_origin_allowed(client):
    resp = client.get("/scans", headers={"Origin": "http://localhost:3000"})
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_cors_vercel_origin_allowed_when_configured():
    vercel = "https://phantomscan.vercel.app"
    client = _client(frontend_prod_url=vercel)
    resp = client.get("/scans", headers={"Origin": vercel})
    assert resp.headers.get("access-control-allow-origin") == vercel


def test_cors_unknown_origin_not_allowed(client):
    resp = client.get("/scans", headers={"Origin": "https://evil.example"})
    assert resp.headers.get("access-control-allow-origin") != "https://evil.example"


# --- medical safety -----------------------------------------------------------

@pytest.mark.parametrize("scan_id", ["scan-signed-ok", "scan-signed-tampered", "scan-unsigned"])
def test_report_ends_with_notice_and_names_only_payload_indices(client, scan_id):
    body = client.get(f"/scans/{scan_id}/integrity").json()
    report = body["report"]
    assert report.endswith("Research demo. Not for clinical use.")

    allowed = set(body["seal"]["tampered_slices"]) | set(body["physics"]["suspicious_slices"])
    box = body["ai"]["box"]
    if box is not None:
        allowed |= set(box.values())
    allowed.add(body["seal"]["checked_slices"])

    # Extract slice runs like "41-44" or "22-24" mentioned as suspicious/tampered.
    for run in re.findall(r"slices (\d+)-(\d+)", report):
        for k in range(int(run[0]), int(run[1]) + 1):
            assert k in allowed


def test_no_phi_field_in_any_response(client):
    bodies = [client.get("/scans").json()]
    for item in bodies[0]:
        bodies.append(client.get(f"/scans/{item['id']}/integrity").json())

    def keys(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                assert key.lower() not in PHI_FIELDS
                keys(value)
        elif isinstance(obj, list):
            for value in obj:
                keys(value)

    for body in bodies:
        keys(body)
