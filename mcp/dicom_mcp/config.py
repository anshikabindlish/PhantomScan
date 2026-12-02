"""Environment-driven configuration for the DICOM MCP server.

No credential values appear in this source file. Every value is read from the
process environment (or an explicit mapping supplied for testing).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_BACKEND_URL = "http://127.0.0.1:8000"


@dataclass(frozen=True)
class Config:
    """Resolved configuration for the MCP server."""

    backend_url: str
    orthanc_base_url: str
    orthanc_username: str
    orthanc_password: str


class MissingConfigError(Exception):
    """Raised when a required environment variable (other than
    PHANTOMSCAN_BACKEND_URL) is absent. The message names the missing variable.
    """

    def __init__(self, variable: str) -> None:
        self.variable = variable
        super().__init__(f"Missing required environment variable: {variable}")


def _require(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if value is None or value == "":
        raise MissingConfigError(name)
    return value


def _resolve_credential(
    env: Mapping[str, str], primary: str, fallback: str
) -> str:
    """Return the first present of the PROVENANCE_* name, then the ORTHANC_*
    name. Raises MissingConfigError naming the primary variable when neither is
    set.
    """
    value = env.get(primary)
    if value is not None and value != "":
        return value
    value = env.get(fallback)
    if value is not None and value != "":
        return value
    raise MissingConfigError(primary)


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    """Build a Config from an environment mapping.

    PHANTOMSCAN_BACKEND_URL falls back to the default when absent. Every other
    required variable, when absent, raises MissingConfigError naming it. The
    Orthanc credentials accept either the PROVENANCE_ORTHANC_* name or the
    ORTHANC_* name, with the PROVENANCE_* value winning when both are present.
    """
    backend_url = env.get("PHANTOMSCAN_BACKEND_URL") or DEFAULT_BACKEND_URL
    orthanc_base_url = _require(env, "PROVENANCE_ORTHANC_BASE_URL")
    orthanc_username = _resolve_credential(
        env, "PROVENANCE_ORTHANC_USERNAME", "ORTHANC_USERNAME"
    )
    orthanc_password = _resolve_credential(
        env, "PROVENANCE_ORTHANC_PASSWORD", "ORTHANC_PASSWORD"
    )
    return Config(
        backend_url=backend_url,
        orthanc_base_url=orthanc_base_url,
        orthanc_username=orthanc_username,
        orthanc_password=orthanc_password,
    )
