from __future__ import annotations

import asyncio

import httpx
import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from dicom_mcp import server
from dicom_mcp.clients import BackendClient, GetClient, OrthancClient
from fakes import (
    RecordingTransport,
    dicom_response,
    json_response,
    make_slice_bytes,
    status_response,
)

_STATUSES = ["signed_ok", "signed_tampered", "unsigned"]


def _wire(routes):
    """Build a RecordingTransport-backed Backend + Orthanc and install them."""
    transport = RecordingTransport(routes)
    backend_http = httpx.Client(base_url="http://backend", transport=transport)
    orthanc_http = httpx.Client(base_url="http://orthanc", transport=transport)
    backend = BackendClient(GetClient("http://backend", client=backend_http))
    orthanc = OrthancClient(GetClient("http://orthanc", client=orthanc_http))
    server.set_clients(backend, orthanc)
    return transport


def _series_routes(scan_id, zs, *, rescale_slope=None, rescale_intercept=None, pixel_values=None):
    """Routes for an Orthanc series with one instance per z."""
    routes = {}
    instance_ids = [f"{scan_id}-inst-{i}" for i in range(len(zs))]
    for instance_id, z in zip(instance_ids, zs):
        routes[("GET", f"/instances/{instance_id}/file")] = dicom_response(
            make_slice_bytes(
                z=z,
                rescale_slope=rescale_slope,
                rescale_intercept=rescale_intercept,
                pixel_values=pixel_values,
            )
        )
    routes[("GET", f"/series/{scan_id}")] = json_response({"Instances": instance_ids})
    return routes, instance_ids


# ---- Tool registration ------------------------------------------------------

def test_registers_exactly_four_tools():
    names = {t.name for t in asyncio.run(server.mcp_app.list_tools())}
    assert names == {"list_scans", "read_tags", "slice_stats", "verify_scan"}


# ---- Property 8: list_scans source-derived fields ---------------------------

# Feature: dicom-mcp-server, Property 8: list_scans output carries exactly the
# source-derived fields.
@settings(max_examples=120, deadline=None)
@given(
    scans=st.lists(
        st.fixed_dictionaries(
            {
                "id": st.text(min_size=1, max_size=8),
                "name": st.text(min_size=0, max_size=12),
                "status": st.sampled_from(_STATUSES),
                "slices": st.integers(min_value=0, max_value=500),
            }
        ),
        max_size=6,
    )
)
def test_list_scans_source_derived_fields(scans):
    _wire({("GET", "/scans"): json_response(scans)})
    result = server.list_scans()
    assert "error" not in result
    items = result["scans"]
    assert len(items) == len(scans)
    for item, source in zip(items, scans):
        assert set(item) == {"id", "name", "slices", "status"}
        assert item["id"] == source["id"]
        assert item["name"] == source["name"]
        assert item["slices"] == source["slices"]
        assert item["status"] == source["status"]


def test_list_scans_backend_failure():
    _wire({("GET", "/scans"): status_response(500)})
    result = server.list_scans()
    assert result["error"] == "backend_request_failed"
    assert "/scans" in result["message"]


# ---- Property 7: verify_scan error mapping ----------------------------------

# Feature: dicom-mcp-server, Property 7: verify_scan maps Backend status to the
# correct error kind.
@settings(max_examples=120, deadline=None)
@given(
    status=st.sampled_from(_STATUSES),
    checked=st.integers(min_value=0, max_value=500),
    tampered=st.lists(st.integers(min_value=0, max_value=499), max_size=10, unique=True),
    http_status=st.sampled_from(["success", 404, 400, 500, 502, 403]),
)
def test_verify_scan_status_mapping(status, checked, tampered, http_status):
    scan_id = "SCAN1"
    if http_status == "success":
        payload = {
            "status": status,
            "seal": {"checked_slices": checked, "tampered_slices": tampered},
        }
        _wire({("GET", f"/scans/{scan_id}/integrity"): json_response(payload)})
        result = server.verify_scan(scan_id)
        assert result == {
            "status": status,
            "checked_slices": checked,
            "tampered_slices": tampered,
        }
    else:
        _wire({("GET", f"/scans/{scan_id}/integrity"): status_response(http_status)})
        result = server.verify_scan(scan_id)
        if http_status == 404:
            assert result["error"] == "scan_not_found"
        else:
            assert result["error"] == "backend_request_failed"
            assert f"/scans/{scan_id}/integrity" in result["message"]


# ---- Property 5: out-of-range slice index -----------------------------------

# Feature: dicom-mcp-server, Property 5: Out-of-range slice index produces a
# slice-index error.
@settings(max_examples=120, deadline=None)
@given(data=st.data())
def test_out_of_range_slice_index(data):
    n = data.draw(st.integers(min_value=1, max_value=6))
    k = data.draw(
        st.integers(min_value=-50, max_value=50).filter(lambda x: x < 0 or x >= n)
    )
    zs = list(range(n))
    scan_id = "S"
    routes, instance_ids = _series_routes(scan_id, zs)
    transport = _wire(routes)

    for tool in (server.read_tags, server.slice_stats):
        transport.requests.clear()
        result = tool(scan_id, k)
        assert result["error"] == "slice_index_out_of_range"
        # No instance file was fetched (no slice read).
        fetched_files = [
            url for method, url in transport.requests if "/file" in url
        ]
        assert fetched_files == []


# ---- Property 6: absent series -> scan-not-found ----------------------------

# Feature: dicom-mcp-server, Property 6: An absent series produces a
# scan-not-found error.
@settings(max_examples=120, deadline=None)
@given(
    scan_id=st.text(
        alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._",
        min_size=1,
        max_size=10,
    ),
    k=st.integers(min_value=0, max_value=5),
)
def test_absent_series_scan_not_found(scan_id, k):
    # No routes -> every /series/{id} 404s.
    _wire({})
    assert server.read_tags(scan_id, k)["error"] == "scan_not_found"
    assert server.slice_stats(scan_id, k)["error"] == "scan_not_found"


# ---- read_tags / slice_stats happy path -------------------------------------

def test_read_tags_happy_path_deidentified():
    scan_id = "S"
    zs = [10.0, 0.0, 5.0]  # unsorted; bottom is z=0 (index 1)
    routes, instance_ids = _series_routes(scan_id, zs)
    _wire(routes)
    result = server.read_tags(scan_id, 0)
    tags = result["tags"]
    assert all(not key.startswith("Patient") for key in tags)
    assert "Modality" in tags
    # Slice 0 is the bottom slice (z=0).
    assert tags["ImagePositionPatient"][2] == 0.0


def test_slice_stats_happy_path():
    scan_id = "S"
    pixels = np.array([[0, 100], [200, 300]], dtype=np.int16)
    routes, _ = _series_routes(
        scan_id, [0.0], rescale_slope=2.0, rescale_intercept=-1000.0, pixel_values=pixels
    )
    _wire(routes)
    result = server.slice_stats(scan_id, 0)
    hu = pixels.astype(float) * 2.0 - 1000.0
    assert result["mean_hu"] == float(hu.mean())
    assert result["min_hu"] == float(hu.min())
    assert result["max_hu"] == float(hu.max())
