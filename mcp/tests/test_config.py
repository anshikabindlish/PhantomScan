# Feature: dicom-mcp-server, Property 9: Configuration resolution honors
# defaults, name precedence, and missing-var naming.
from __future__ import annotations

import string

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dicom_mcp.config import DEFAULT_BACKEND_URL, Config, MissingConfigError, load_config

# Non-empty text values for env vars (avoid empty strings, which count as absent).
_values = st.text(alphabet=string.ascii_letters + string.digits + ":/._-", min_size=1, max_size=20)

_ALL_VARS = [
    "PHANTOMSCAN_BACKEND_URL",
    "PROVENANCE_ORTHANC_BASE_URL",
    "PROVENANCE_ORTHANC_USERNAME",
    "ORTHANC_USERNAME",
    "PROVENANCE_ORTHANC_PASSWORD",
    "ORTHANC_PASSWORD",
]


@st.composite
def _env(draw):
    env: dict[str, str] = {}
    for var in _ALL_VARS:
        if draw(st.booleans()):
            env[var] = draw(_values)
    return env


@settings(max_examples=200)
@given(env=_env())
def test_config_resolution(env):
    base_present = bool(env.get("PROVENANCE_ORTHANC_BASE_URL"))
    user_present = bool(env.get("PROVENANCE_ORTHANC_USERNAME")) or bool(env.get("ORTHANC_USERNAME"))
    pass_present = bool(env.get("PROVENANCE_ORTHANC_PASSWORD")) or bool(env.get("ORTHANC_PASSWORD"))

    if not base_present:
        with pytest.raises(MissingConfigError) as exc:
            load_config(env)
        assert "PROVENANCE_ORTHANC_BASE_URL" in str(exc.value)
        return
    if not user_present:
        with pytest.raises(MissingConfigError) as exc:
            load_config(env)
        assert "PROVENANCE_ORTHANC_USERNAME" in str(exc.value)
        return
    if not pass_present:
        with pytest.raises(MissingConfigError) as exc:
            load_config(env)
        assert "PROVENANCE_ORTHANC_PASSWORD" in str(exc.value)
        return

    cfg = load_config(env)
    assert isinstance(cfg, Config)

    # Backend URL default when absent, otherwise the supplied value.
    if "PHANTOMSCAN_BACKEND_URL" in env:
        assert cfg.backend_url == env["PHANTOMSCAN_BACKEND_URL"]
    else:
        assert cfg.backend_url == DEFAULT_BACKEND_URL

    # PROVENANCE_* wins over ORTHANC_* when both present.
    if env.get("PROVENANCE_ORTHANC_USERNAME"):
        assert cfg.orthanc_username == env["PROVENANCE_ORTHANC_USERNAME"]
    else:
        assert cfg.orthanc_username == env["ORTHANC_USERNAME"]

    if env.get("PROVENANCE_ORTHANC_PASSWORD"):
        assert cfg.orthanc_password == env["PROVENANCE_ORTHANC_PASSWORD"]
    else:
        assert cfg.orthanc_password == env["ORTHANC_PASSWORD"]


def test_precedence_both_credentials_present():
    env = {
        "PROVENANCE_ORTHANC_BASE_URL": "http://orthanc:8042",
        "PROVENANCE_ORTHANC_USERNAME": "prov_user",
        "ORTHANC_USERNAME": "legacy_user",
        "PROVENANCE_ORTHANC_PASSWORD": "prov_pass",
        "ORTHANC_PASSWORD": "legacy_pass",
    }
    cfg = load_config(env)
    assert cfg.orthanc_username == "prov_user"
    assert cfg.orthanc_password == "prov_pass"
    assert cfg.backend_url == DEFAULT_BACKEND_URL
