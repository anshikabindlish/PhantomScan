# Feature: dicom-mcp-server, Property 1: De-identification removes every
# patient field.
from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from dicom_mcp.deid import deidentify, is_patient_field

# A pool of realistic Patient* keywords plus generated ones.
_PATIENT_KEYWORDS = [
    "PatientName",
    "PatientID",
    "PatientBirthDate",
    "PatientAge",
    "PatientSex",
    "PatientWeight",
]

# Non-patient keywords (none begin with "Patient").
_NON_PATIENT_KEYWORDS = [
    "Modality",
    "SliceThickness",
    "ImagePositionPatient",  # contains "Patient" but does NOT begin with it
    "RescaleSlope",
    "RescaleIntercept",
    "StudyDate",
    "SeriesDescription",
    "Manufacturer",
]

_values = st.one_of(st.integers(), st.text(max_size=10), st.floats(allow_nan=False))


@st.composite
def _tag_mapping(draw):
    patient = draw(st.lists(st.sampled_from(_PATIENT_KEYWORDS), unique=True))
    # Also throw in arbitrary generated Patient* keywords.
    extra_patient = draw(
        st.lists(
            st.text(alphabet="abcdefghijklmnopqrstuvwxyz", max_size=6).map(lambda s: "Patient" + s.capitalize()),
            unique=True,
        )
    )
    non_patient = draw(st.lists(st.sampled_from(_NON_PATIENT_KEYWORDS), unique=True))
    mapping: dict[str, object] = {}
    for kw in patient + extra_patient + non_patient:
        mapping[kw] = draw(_values)
    return mapping


@settings(max_examples=200)
@given(tags=_tag_mapping())
def test_deidentify_removes_all_patient_fields(tags):
    result = deidentify(tags)
    # No surviving key begins with "Patient".
    assert all(not key.startswith("Patient") for key in result)
    # Every non-patient key is preserved unchanged.
    for key, value in tags.items():
        if not key.startswith("Patient"):
            assert result[key] == value
    # No extra keys introduced.
    assert set(result) <= set(tags)


def test_image_position_patient_preserved():
    # ImagePositionPatient contains "Patient" but does not begin with it.
    tags = {"ImagePositionPatient": [0.0, 0.0, 5.0], "PatientName": "X"}
    result = deidentify(tags)
    assert "ImagePositionPatient" in result
    assert "PatientName" not in result


def test_is_patient_field():
    assert is_patient_field("PatientName")
    assert not is_patient_field("ImagePositionPatient")
    assert not is_patient_field("Modality")
