"""Orthanc REST client (requirement 5.1).

Wraps the subset of the Orthanc REST API the poller needs: fetch an instance's
raw DICOM, read its tags, and read the change log. Base URL and basic-auth
credentials are configurable. The httpx client is injectable so tests can pass a
fake HTTP layer (httpx.MockTransport) with no network access.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Change:
    """One entry from the Orthanc /changes log."""

    seq: int
    change_type: str
    resource_type: str
    resource_id: str


@dataclass(frozen=True)
class ChangesPage:
    """A page of the Orthanc /changes log."""

    changes: list[Change]
    done: bool
    last: int


class OrthancClient:
    """Minimal Orthanc REST client over httpx."""

    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        auth = (username, password) if username is not None else None
        # An injected client is used as-is (tests pass a MockTransport client).
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), auth=auth, timeout=timeout
        )

    def get_instance_dicom(self, instance_id: str) -> bytes:
        """Return the raw DICOM file bytes for an instance."""
        response = self._client.get(f"/instances/{instance_id}/file")
        response.raise_for_status()
        return response.content

    def get_instance_tags(self, instance_id: str) -> dict:
        """Return the instance's DICOM tags as parsed JSON."""
        response = self._client.get(f"/instances/{instance_id}/tags")
        response.raise_for_status()
        return response.json()

    def get_changes(self, since: int, limit: int) -> ChangesPage:
        """Return a page of the change log starting after sequence `since`."""
        response = self._client.get(
            "/changes", params={"since": since, "limit": limit}
        )
        response.raise_for_status()
        payload = response.json()
        changes = [
            Change(
                seq=item["Seq"],
                change_type=item["ChangeType"],
                resource_type=item["ResourceType"],
                resource_id=item["ID"],
            )
            for item in payload.get("Changes", [])
        ]
        return ChangesPage(
            changes=changes,
            done=bool(payload.get("Done", True)),
            last=int(payload.get("Last", since)),
        )

    def close(self) -> None:
        self._client.close()
