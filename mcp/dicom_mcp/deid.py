"""Patient de-identification. Pure functions, no I/O.

Removes every DICOM tag whose keyword begins with ``Patient`` (for example
``PatientName``, ``PatientID``, ``PatientBirthDate``, ``PatientAge``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def is_patient_field(keyword: str) -> bool:
    """True when the DICOM keyword begins with ``Patient``."""
    return keyword.startswith("Patient")


def deidentify(tags: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of ``tags`` with every ``Patient*`` key removed.

    Non-patient tags are preserved unchanged.
    """
    return {key: value for key, value in tags.items() if not is_patient_field(key)}
