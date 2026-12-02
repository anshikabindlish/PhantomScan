from __future__ import annotations

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dicom_mcp.clients import GetClient, HttpError, OrthancClient
from fakes import RecordingTransport, dicom_response, json_response, make_slice_bytes


def _orthanc_from_routes(routes) -> tuple[OrthancClient, RecordingTransport]:
    transport = RecordingTransport(routes)
    client = httpx.Client(base_url="http://orthanc", transport=transport)
    return OrthancClient(GetClient("http://orthanc", client=client)), transport


# Feature: dicom-mcp-server, Property 3: Slice ordering is z-ascending and
# 0-based.
@settings(max_examples=120, deadline=None)
@given(
    zs=st.lists(
        st.floats(min_value=-500, max_value=500, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=8,
        unique=True,
    ),
    seed=st.randoms(use_true_random=False),
)
def test_slice_ordering_z_ascending(zs, seed):
    # Build one instance per z, shuffle the presentation order.
    shuffled = list(zs)
    seed.shuffle(shuffled)
    instance_ids = [f"inst-{i}" for i in range(len(shuffled))]

    routes: dict = {}
    series_instances = []
    z_by_instance = {}
    for instance_id, z in zip(instance_ids, shuffled):
        routes[("GET", f"/instances/{instance_id}/file")] = dicom_response(
            make_slice_bytes(z=z)
        )
        series_instances.append(instance_id)
        z_by_instance[instance_id] = z
    routes[("GET", "/series/S")] = json_response({"Instances": series_instances})

    orthanc, _ = _orthanc_from_routes(routes)
    ordered = orthanc.ordered_instance_ids("S")

    ordered_zs = [z_by_instance[i] for i in ordered]
    assert ordered_zs == sorted(shuffled)
    # Index 0 is the bottom (smallest z) slice.
    assert z_by_instance[ordered[0]] == min(shuffled)


# Feature: dicom-mcp-server, structural read-only check.
def test_get_client_exposes_no_write_verbs():
    client = GetClient("http://example")
    for verb in ("post", "put", "delete", "patch"):
        assert not hasattr(client, verb)
    assert hasattr(client, "get")


def test_get_client_raises_httperror_on_non_2xx():
    transport = RecordingTransport({})  # everything 404s
    client = httpx.Client(base_url="http://x", transport=transport)
    gc = GetClient("http://x", client=client)
    with pytest.raises(HttpError) as exc:
        gc.get("/missing")
    assert exc.value.status_code == 404
    assert "/missing" in exc.value.url


def test_series_instance_ids_404():
    orthanc, _ = _orthanc_from_routes({})
    with pytest.raises(HttpError) as exc:
        orthanc.series_instance_ids("nope")
    assert exc.value.status_code == 404
