"""Unit tests for the Orthanc REST client (task 7, requirement 5.1).

Uses httpx.MockTransport as a fake HTTP layer: no network, requests are matched
by path and the handler returns canned responses. Asserts the client hits the
right endpoints, forwards credentials, and parses /changes correctly.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.orthanc import Change, OrthancClient  # noqa: E402

BASE_URL = "http://orthanc.local:8042"


def _client(handler, **kwargs) -> OrthancClient:
    transport = httpx.MockTransport(handler)
    inner = httpx.Client(
        base_url=BASE_URL,
        transport=transport,
        auth=kwargs.pop("auth", None),
    )
    return OrthancClient(BASE_URL, client=inner)


def test_get_instance_dicom_returns_raw_bytes():
    dicom_bytes = b"\x00\x01DICM-bytes"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/instances/abc123/file"
        return httpx.Response(200, content=dicom_bytes)

    assert _client(handler).get_instance_dicom("abc123") == dicom_bytes


def test_get_instance_tags_parses_json():
    tags = {"0020,000d": {"Value": "1.2.3"}}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/instances/abc123/tags"
        return httpx.Response(200, json=tags)

    assert _client(handler).get_instance_tags("abc123") == tags


def test_get_changes_parses_page():
    payload = {
        "Changes": [
            {"Seq": 5, "ChangeType": "NewInstance", "ResourceType": "Instance", "ID": "inst-5"},
            {"Seq": 6, "ChangeType": "NewSeries", "ResourceType": "Series", "ID": "ser-6"},
        ],
        "Done": False,
        "Last": 6,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/changes"
        assert request.url.params["since"] == "4"
        assert request.url.params["limit"] == "10"
        return httpx.Response(200, json=payload)

    page = _client(handler).get_changes(since=4, limit=10)
    assert page.done is False
    assert page.last == 6
    assert page.changes == [
        Change(seq=5, change_type="NewInstance", resource_type="Instance", resource_id="inst-5"),
        Change(seq=6, change_type="NewSeries", resource_type="Series", resource_id="ser-6"),
    ]


def test_get_changes_empty_page():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Changes": [], "Done": True, "Last": 4})

    page = _client(handler).get_changes(since=4, limit=10)
    assert page.changes == []
    assert page.done is True
    assert page.last == 4


def test_http_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with pytest.raises(httpx.HTTPStatusError):
        _client(handler).get_instance_dicom("missing")


def test_basic_auth_header_sent():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, content=b"x")

    client = _client(handler, auth=("phantomscan", "secret"))
    client.get_instance_dicom("abc")

    expected = "Basic " + base64.b64encode(b"phantomscan:secret").decode()
    assert captured["auth"] == expected
