"""FastMCP application exposing four read-only DICOM inspection tools.

Research demo. Not for clinical use.

The module-level import ``from mcp.server.fastmcp import FastMCP`` is load
bearing: because the repository ``mcp/`` directory is not a Python package, the
name ``mcp`` resolves to the installed MCP SDK rather than the repository
folder.
"""

from __future__ import annotations

import os
import sys

# When launched as a script (``python mcp/dicom_mcp/server.py``) Python places
# this file's own directory on sys.path, not the parent ``mcp/`` directory, so
# ``import dicom_mcp`` would fail. Put the parent ``mcp/`` directory on the path
# so the package resolves. The installed ``mcp`` SDK is a regular package in
# site-packages and takes priority over the repository ``mcp/`` folder (which
# has no ``__init__.py``), so this does not shadow the SDK.
_MCP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)

from mcp.server.fastmcp import FastMCP

from dicom_mcp.clients import (
    BackendClient,
    GetClient,
    HttpError,
    OrthancClient,
    UnreachableError,
    hu_statistics,
)
from dicom_mcp.config import Config, MissingConfigError, load_config
from dicom_mcp.deid import deidentify

mcp_app = FastMCP("phantomscan-dicom")

# Clients are created lazily from the environment so the module imports cleanly
# (e.g. for tests and tool registration) even when configuration is absent.
_backend: BackendClient | None = None
_orthanc: OrthancClient | None = None


def configure(config: Config) -> None:
    """Build the Backend and Orthanc clients from a resolved Config."""
    global _backend, _orthanc
    _backend = BackendClient(GetClient(config.backend_url))
    _orthanc = OrthancClient(
        GetClient(
            config.orthanc_base_url,
            auth=(config.orthanc_username, config.orthanc_password),
        )
    )


def set_clients(backend: BackendClient, orthanc: OrthancClient) -> None:
    """Inject clients directly (used by tests with fake transports)."""
    global _backend, _orthanc
    _backend = backend
    _orthanc = orthanc


def _error(kind: str, message: str) -> dict:
    return {"error": kind, "message": message}


def _slice_index_out_of_range(k: int, count: int) -> dict:
    return _error(
        "slice_index_out_of_range",
        f"slice index {k} is out of range for a scan with {count} slices",
    )


def _scan_not_found(scan_id: str) -> dict:
    return _error("scan_not_found", f"scan {scan_id!r} was not found")


def _backend_request_failed(error: HttpError) -> dict:
    return _error(
        "backend_request_failed",
        f"Backend request to {error.url} failed with HTTP {error.status_code}",
    )


def _unreachable(service: str, env_var: str, error: UnreachableError) -> dict:
    return _error(
        f"{service.lower()}_unreachable",
        f"Cannot reach {service} at {error.url} ({error.reason}). Check that it "
        f"is running and that {env_var} points at it.",
    )


def _backend_unreachable(error: UnreachableError) -> dict:
    return _unreachable("Backend", "PHANTOMSCAN_BACKEND_URL", error)


def _orthanc_unreachable(error: UnreachableError) -> dict:
    return _unreachable("Orthanc", "PROVENANCE_ORTHANC_BASE_URL", error)


def _orthanc_request_failed(error: HttpError) -> dict:
    hint = " (check ORTHANC_USERNAME / ORTHANC_PASSWORD)" if error.status_code in (401, 403) else ""
    return _error(
        "orthanc_request_failed",
        f"Orthanc request to {error.url} failed with HTTP {error.status_code}{hint}",
    )


@mcp_app.tool()
def list_scans() -> dict:
    """List available scans with id, name, slice count, and seal status."""
    try:
        scans = _backend.list_scans()
    except UnreachableError as error:
        return _backend_unreachable(error)
    except HttpError as error:
        return _backend_request_failed(error)
    return {
        "scans": [
            {
                "id": scan.get("id"),
                "name": scan.get("name"),
                "slices": scan.get("slices"),
                "status": scan.get("status"),
            }
            for scan in scans
        ]
    }


@mcp_app.tool()
def verify_scan(scan_id: str) -> dict:
    """Report the seal verification result for a scan."""
    try:
        integrity = _backend.get_integrity(scan_id)
    except UnreachableError as error:
        return _backend_unreachable(error)
    except HttpError as error:
        if error.status_code == 404:
            return _scan_not_found(scan_id)
        return _backend_request_failed(error)
    seal = integrity.get("seal", {})
    return {
        "status": integrity.get("status"),
        "checked_slices": seal.get("checked_slices"),
        "tampered_slices": seal.get("tampered_slices"),
    }


def _select_slice(scan_id: str, k: int) -> tuple[str | None, dict | None]:
    """Resolve the instance id for slice ``k`` of a series.

    Returns ``(instance_id, None)`` on success, or ``(None, error_result)``
    when the series is absent (scan-not-found) or ``k`` is out of range. The
    slice count is established from the series instance list (a single
    ``GET /series/{id}``) and the out-of-range check runs before any slice
    (instance) read, so an invalid index triggers no slice fetch.
    """
    try:
        instance_ids = _orthanc.series_instance_ids(scan_id)
    except UnreachableError as error:
        return None, _orthanc_unreachable(error)
    except HttpError as error:
        if error.status_code == 404:
            return None, _scan_not_found(scan_id)
        return None, _orthanc_request_failed(error)
    count = len(instance_ids)
    if count == 0:
        return None, _scan_not_found(scan_id)
    if k < 0 or k >= count:
        return None, _slice_index_out_of_range(k, count)
    try:
        ordered = _orthanc.ordered_instance_ids(scan_id)
    except UnreachableError as error:
        return None, _orthanc_unreachable(error)
    except HttpError as error:
        return None, _orthanc_request_failed(error)
    return ordered[k], None


@mcp_app.tool()
def read_tags(scan_id: str, k: int) -> dict:
    """Return the de-identified DICOM tags of slice k for a scan."""
    instance_id, error = _select_slice(scan_id, k)
    if error is not None:
        return error
    try:
        tags = _orthanc.instance_tags(instance_id)
    except UnreachableError as error:
        return _orthanc_unreachable(error)
    except HttpError as error:
        return _orthanc_request_failed(error)
    return {"tags": deidentify(tags)}


@mcp_app.tool()
def slice_stats(scan_id: str, k: int) -> dict:
    """Return Hounsfield-unit statistics for slice k of a scan."""
    instance_id, error = _select_slice(scan_id, k)
    if error is not None:
        return error
    try:
        stored, slope, intercept = _orthanc.instance_rescale(instance_id)
    except UnreachableError as error:
        return _orthanc_unreachable(error)
    except HttpError as error:
        return _orthanc_request_failed(error)
    stats = hu_statistics(stored, slope, intercept)
    return {
        "mean_hu": stats.mean_hu,
        "std_hu": stats.std_hu,
        "min_hu": stats.min_hu,
        "max_hu": stats.max_hu,
    }


def main() -> None:
    """Resolve configuration and run the server over stdio.

    A missing required environment variable becomes a ``config_missing`` error
    result naming the variable, surfaced to the operator rather than an
    unhandled traceback.
    """
    try:
        config = load_config(os.environ)
    except MissingConfigError as error:
        result = _error(
            "config_missing",
            f"required environment variable {error.variable} is not set",
        )
        print(result)
        return
    configure(config)
    mcp_app.run()


if __name__ == "__main__":
    main()
