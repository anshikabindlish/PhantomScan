"""Connection failures and Orthanc HTTP errors become readable error results,
never raw tracebacks."""

from __future__ import annotations

import httpx
import pytest

from dicom_mcp import server
from dicom_mcp.clients import BackendClient, GetClient, OrthancClient
from fakes import RecordingTransport, json_response, status_response


class RefusingTransport(httpx.BaseTransport):
    """Every request fails as if nothing is listening on the port."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)


def _install(backend_transport, orthanc_transport):
    backend = BackendClient(GetClient(
        "http://backend",
        client=httpx.Client(base_url="http://backend", transport=backend_transport),
    ))
    orthanc = OrthancClient(GetClient(
        "http://orthanc:8042",
        client=httpx.Client(base_url="http://orthanc:8042", transport=orthanc_transport),
    ))
    server.set_clients(backend, orthanc)


@pytest.mark.parametrize("call", [server.list_scans, lambda: server.verify_scan("S1")])
def test_backend_down_is_reported_not_raised(call):
    _install(RefusingTransport(), RecordingTransport({}))
    result = call()
    assert result["error"] == "backend_unreachable"
    assert "http://backend" in result["message"]
    assert "PHANTOMSCAN_BACKEND_URL" in result["message"]


@pytest.mark.parametrize("tool", [server.read_tags, server.slice_stats])
def test_orthanc_down_is_reported_not_raised(tool):
    _install(RecordingTransport({}), RefusingTransport())
    result = tool("S1", 0)
    assert result["error"] == "orthanc_unreachable"
    assert "http://orthanc:8042" in result["message"]
    assert "ConnectError" in result["message"]


@pytest.mark.parametrize("tool", [server.read_tags, server.slice_stats])
def test_orthanc_auth_failure_is_not_scan_not_found(tool):
    _install(RecordingTransport({}), RecordingTransport({("GET", "/series/S1"): status_response(401)}))
    result = tool("S1", 0)
    assert result["error"] == "orthanc_request_failed"
    assert "401" in result["message"]
    assert "ORTHANC_PASSWORD" in result["message"]


def test_missing_series_is_still_scan_not_found():
    _install(RecordingTransport({}), RecordingTransport({("GET", "/scans"): json_response([])}))
    result = server.read_tags("NOPE", 0)
    assert result["error"] == "scan_not_found"
