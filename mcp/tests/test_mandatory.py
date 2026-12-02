"""The three mandatory tests (Requirements 12.5-12.7)."""

from __future__ import annotations

import os

import httpx

import mcp as installed_mcp
from dicom_mcp import server
from dicom_mcp.clients import BackendClient, GetClient, OrthancClient
from fakes import RecordingTransport, dicom_response, json_response, make_slice_bytes


def _wire_all_tools():
    """Routes covering every tool against fakes whose DICOM data carries
    Patient* tags. Returns the recording transport.
    """
    scan_id = "SERIES1"
    instance_ids = [f"{scan_id}-inst-{i}" for i in range(3)]
    routes = {
        ("GET", "/scans"): json_response(
            [{"id": scan_id, "name": "demo", "slices": 3, "status": "signed_ok"}]
        ),
        ("GET", f"/scans/{scan_id}/integrity"): json_response(
            {
                "status": "signed_ok",
                "seal": {"checked_slices": 3, "tampered_slices": []},
            }
        ),
        ("GET", f"/series/{scan_id}"): json_response({"Instances": instance_ids}),
    }
    for i, instance_id in enumerate(instance_ids):
        routes[("GET", f"/instances/{instance_id}/file")] = dicom_response(
            make_slice_bytes(
                z=float(i),
                patient_name="DOE^JOHN",
                patient_id="PID-999",
                patient_birth_date="19800101",
                rescale_slope=1.0,
                rescale_intercept=-1024.0,
            )
        )

    transport = RecordingTransport(routes)
    backend_http = httpx.Client(base_url="http://backend", transport=transport)
    orthanc_http = httpx.Client(base_url="http://orthanc", transport=transport)
    server.set_clients(
        BackendClient(GetClient("http://backend", client=backend_http)),
        OrthancClient(GetClient("http://orthanc", client=orthanc_http)),
    )
    return scan_id, transport


def _collect_keys(value):
    """Recursively collect every dict key found in a nested structure."""
    keys = []
    if isinstance(value, dict):
        for key, inner in value.items():
            keys.append(key)
            keys.extend(_collect_keys(inner))
    elif isinstance(value, (list, tuple)):
        for item in value:
            keys.extend(_collect_keys(item))
    return keys


def test_no_patient_field_in_any_tool_output():
    scan_id, _ = _wire_all_tools()
    outputs = [
        server.list_scans(),
        server.verify_scan(scan_id),
        server.read_tags(scan_id, 0),
        server.slice_stats(scan_id, 0),
    ]
    for output in outputs:
        assert "error" not in output, output
        for key in _collect_keys(output):
            assert not key.startswith("Patient"), f"patient field leaked: {key}"


def test_only_get_requests_issued():
    scan_id, transport = _wire_all_tools()
    transport.requests.clear()
    server.list_scans()
    server.verify_scan(scan_id)
    server.read_tags(scan_id, 1)
    server.slice_stats(scan_id, 2)
    assert transport.requests, "expected at least one recorded request"
    assert transport.methods == {"GET"}


def test_mcp_resolves_to_installed_sdk():
    # The name `mcp` imported by the server module resolves to the installed
    # SDK under .venv / site-packages, not the repository mcp/ directory.
    mcp_file = installed_mcp.__file__
    assert mcp_file is not None
    normalized = os.path.normcase(os.path.abspath(mcp_file))
    assert "site-packages" in normalized
    repo_mcp_dir = os.path.normcase(
        os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    )
    assert not normalized.startswith(repo_mcp_dir + os.sep)
    # The server module imports the same `mcp`.
    assert server.FastMCP.__module__.startswith("mcp.")
