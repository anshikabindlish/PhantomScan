"""Read-only HTTP clients for the Backend and Orthanc, and slice ordering.

The read-only guarantee is structural: ``GetClient`` exposes a single ``get``
method and no ``post``/``put``/``delete``/``patch`` verb exists on it.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import httpx
import numpy as np
import pydicom


class HttpError(Exception):
    """Carries the HTTP status code and requested URL so callers can
    distinguish 404 from other non-success statuses and name the failed
    request.
    """

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        self.url = url
        super().__init__(f"HTTP {status_code} for {url}")


class UnreachableError(Exception):
    """The service could not be reached at all (connection refused, DNS
    failure, timeout), as opposed to answering with an HTTP error status.
    """

    def __init__(self, url: str, reason: str) -> None:
        self.url = url
        self.reason = reason
        super().__init__(f"cannot reach {url}: {reason}")


class GetClient:
    """A GET-only HTTP client.

    The only request method is :meth:`get`. It holds a base URL and optional
    basic-auth credentials. There is deliberately no method that performs any
    non-GET verb.
    """

    def __init__(
        self,
        base_url: str,
        *,
        auth: tuple[str, str] | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), auth=auth, timeout=timeout
        )

    def get(self, path: str, *, params: dict | None = None) -> httpx.Response:
        """Issue an HTTP GET. Raises HttpError(status_code, url) on any
        non-2xx response, and UnreachableError(url, reason) when the service
        cannot be reached at all.
        """
        try:
            response = self._client.get(path, params=params)
        except httpx.TransportError as exc:
            raise UnreachableError(
                str(self._client.base_url).rstrip("/"), type(exc).__name__
            ) from exc
        if not (200 <= response.status_code < 300):
            raise HttpError(response.status_code, str(response.request.url))
        return response


@dataclass(frozen=True)
class SliceStats:
    mean_hu: float
    std_hu: float
    min_hu: float
    max_hu: float


def hu_statistics(
    stored: np.ndarray, slope: float | None, intercept: float | None
) -> SliceStats:
    """Convert stored pixel values to HU and return the four statistics.

    Applies the DICOM defaults RescaleSlope=1 and RescaleIntercept=0 when
    either value is absent.
    """
    slope_value = 1.0 if slope is None else float(slope)
    intercept_value = 0.0 if intercept is None else float(intercept)
    hu = stored.astype(np.float64) * slope_value + intercept_value
    return SliceStats(
        mean_hu=float(np.mean(hu)),
        std_hu=float(np.std(hu)),
        min_hu=float(np.min(hu)),
        max_hu=float(np.max(hu)),
    )


class BackendClient:
    """Wraps a GetClient for the PhantomScan Backend."""

    def __init__(self, get_client: GetClient) -> None:
        self._get = get_client

    def list_scans(self) -> list[dict]:
        return list(self._get.get("/scans").json())

    def get_integrity(self, scan_id: str) -> dict:
        return self._get.get(f"/scans/{scan_id}/integrity").json()


def _z_of(dataset: "pydicom.dataset.Dataset") -> float:
    """Return the z component of ImagePositionPatient for a dataset."""
    ipp = getattr(dataset, "ImagePositionPatient", None)
    if ipp is None or len(ipp) < 3:
        raise ValueError("instance has no ImagePositionPatient z component")
    return float(ipp[2])


class OrthancClient:
    """Wraps a GetClient (with Orthanc basic auth) for the Orthanc REST API."""

    def __init__(self, get_client: GetClient) -> None:
        self._get = get_client

    def series_instance_ids(self, series_id: str) -> list[str]:
        """Return the instance ids of a series.

        Raises HttpError(404) when the series is absent; an empty series is
        surfaced as an empty list, which the tool layer treats as not-found.
        """
        payload = self._get.get(f"/series/{series_id}").json()
        return list(payload.get("Instances", []))

    def _read_dataset(self, instance_id: str) -> "pydicom.dataset.Dataset":
        content = self._get.get(f"/instances/{instance_id}/file").content
        return pydicom.dcmread(io.BytesIO(content), force=True)

    def instance_tags(self, instance_id: str) -> dict:
        """Return the instance's DICOM tags as a keyword -> value mapping."""
        dataset = self._read_dataset(instance_id)
        tags: dict[str, object] = {}
        for element in dataset:
            if element.keyword == "PixelData" or not element.keyword:
                continue
            tags[element.keyword] = _to_jsonable(element.value)
        return tags

    def instance_pixel_values(self, instance_id: str) -> np.ndarray:
        """Return the stored pixel values of an instance as a NumPy array."""
        dataset = self._read_dataset(instance_id)
        return dataset.pixel_array

    def instance_rescale(self, instance_id: str) -> tuple[np.ndarray, float | None, float | None]:
        """Return (stored pixels, RescaleSlope, RescaleIntercept) for an
        instance. Slope/intercept are None when the tag is absent.
        """
        dataset = self._read_dataset(instance_id)
        slope = getattr(dataset, "RescaleSlope", None)
        intercept = getattr(dataset, "RescaleIntercept", None)
        slope_value = None if slope is None else float(slope)
        intercept_value = None if intercept is None else float(intercept)
        return dataset.pixel_array, slope_value, intercept_value

    def ordered_instance_ids(self, series_id: str) -> list[str]:
        """Return instance ids sorted by ImagePositionPatient z ascending
        (bottom to top), yielding the 0-based ordering api.md mandates.

        Raises HttpError(404) when the series is absent.
        """
        instance_ids = self.series_instance_ids(series_id)
        indexed: list[tuple[float, str]] = []
        for instance_id in instance_ids:
            dataset = self._read_dataset(instance_id)
            indexed.append((_z_of(dataset), instance_id))
        indexed.sort(key=lambda pair: pair[0])
        return [instance_id for _, instance_id in indexed]


def _to_jsonable(value: object) -> object:
    """Coerce pydicom element values into JSON-serialisable Python types."""
    import pydicom.multival
    import pydicom.valuerep

    if isinstance(value, pydicom.multival.MultiValue):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, (pydicom.valuerep.DSfloat, pydicom.valuerep.DSdecimal)):
        return float(value)
    if isinstance(value, pydicom.valuerep.IS):
        return int(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, pydicom.valuerep.PersonName):
        return str(value)
    return value
