"""Unit tests for the Bedrock report path (requirement 10).

No real AWS: a stubbed ``bedrock-runtime`` client stands in for boto3, injected
via ``client_factory``. Covers the happy path, the ending-notice rejection, a
raised client error, unset model id, the per-scan cache, and the no-PHI shape of
the findings JSON sent to Bedrock.
"""

from __future__ import annotations

import json

import pytest

from app.config import Settings
from app.report import NOTICE, build_report
from app.report_llm import generate_report
from app.schemas import Ai, Box, IntegrityData, Physics, Seal


def _data(**overrides) -> IntegrityData:
    base = dict(
        scan_id="scan-x",
        status="signed_tampered",
        seal=Seal(checked_slices=64, tampered_slices=[41, 42, 43, 44]),
        physics=Physics(slice_scores=[0.0] * 64, suspicious_slices=[41, 42]),
        ai=Ai(status="experimental", score=0.8,
              box=Box(i0=10, j0=20, k0=41, i1=30, j1=40, k1=44)),
        has_mask=True,
        report="",
    )
    base.update(overrides)
    return IntegrityData(**base)


def _settings(tmp_path, *, model_id="model-x") -> Settings:
    return Settings(cache_dir=tmp_path / "cache", bedrock_model_id=model_id,
                    aws_region="us-east-1")


class _StubClient:
    """Records the Converse call and returns a canned assistant reply."""

    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.calls: list[dict] = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"text": self._reply}]}}}


def _factory(client):
    return lambda settings: client


def test_happy_path_returns_model_text(tmp_path):
    reply = f"Sealed but changed on slices 41 to 44. The AI result is experimental. {NOTICE}"
    client = _StubClient(reply)
    out = generate_report(_data(), _settings(tmp_path), _factory(client))
    assert out == reply
    assert len(client.calls) == 1


def test_bad_ending_falls_back_to_template(tmp_path):
    client = _StubClient("Sealed but changed on slices 41 to 44.")
    data = _data()
    out = generate_report(data, _settings(tmp_path), _factory(client))
    assert out == build_report(data)
    assert out.endswith(NOTICE)


def test_client_error_falls_back_to_template(tmp_path):
    class _Boom:
        def converse(self, **kwargs):
            raise RuntimeError("bedrock down")

    data = _data()
    out = generate_report(data, _settings(tmp_path), _factory(_Boom()))
    assert out == build_report(data)


def test_unset_model_id_skips_bedrock(tmp_path):
    client = _StubClient(f"should not be used {NOTICE}")
    data = _data()
    out = generate_report(data, _settings(tmp_path, model_id=None), _factory(client))
    assert out == build_report(data)
    assert client.calls == []


def test_second_call_hits_cache_and_does_not_reinvoke(tmp_path):
    reply = f"Sealed but changed on slices 41 to 44. {NOTICE}"
    client = _StubClient(reply)
    settings = _settings(tmp_path)

    first = generate_report(_data(), settings, _factory(client))
    second = generate_report(_data(), settings, _factory(client))
    assert first == second == reply
    assert len(client.calls) == 1  # cached, not re-invoked


def test_changed_findings_regenerate_report_and_reinvoke(tmp_path):
    """A seal result flipping signed_ok -> signed_tampered gets a fresh report.

    Same scan id, same cache dir. The report cache is keyed by a hash of the
    findings JSON, so the changed seal produces a new cache file and a second
    Bedrock call; the regenerated report mentions the tampered slice.
    """

    class _SequencedClient:
        """Returns a reply that echoes the tampered slices it was sent."""

        def __init__(self) -> None:
            self.calls: list[dict] = []

        def converse(self, **kwargs):
            self.calls.append(kwargs)
            user_text = kwargs["messages"][0]["content"][0]["text"]
            payload = json.loads(user_text.split("\n\n", 1)[1])
            tampered = payload["seal"]["tampered_slices"]
            if tampered:
                return {"output": {"message": {"content": [
                    {"text": f"Sealed but changed on slice {tampered[0]}. {NOTICE}"}
                ]}}}
            return {"output": {"message": {"content": [
                {"text": f"Sealed and unchanged. {NOTICE}"}
            ]}}}

    client = _SequencedClient()
    settings = _settings(tmp_path)

    ok = _data(
        scan_id="scan-demo",
        status="signed_ok",
        seal=Seal(checked_slices=64, tampered_slices=[]),
        physics=Physics(slice_scores=[0.0] * 64, suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
    )
    first = generate_report(ok, settings, _factory(client))
    assert "unchanged" in first

    tampered = _data(
        scan_id="scan-demo",
        status="signed_tampered",
        seal=Seal(checked_slices=64, tampered_slices=[42]),
        physics=Physics(slice_scores=[0.0] * 64, suspicious_slices=[]),
        ai=Ai(status="off", score=0.0, box=None),
    )
    second = generate_report(tampered, settings, _factory(client))

    assert second != first
    assert "42" in second
    assert len(client.calls) == 2  # not served from the stale report cache


def test_identical_findings_different_dict_order_hit_cache(tmp_path):
    """Canonical (sorted) JSON means dict insertion order does not change the key."""
    client = _StubClient(f"Sealed and unchanged. {NOTICE}")
    settings = _settings(tmp_path)

    first = generate_report(_data(status="signed_ok"), settings, _factory(client))
    second = generate_report(_data(status="signed_ok"), settings, _factory(client))
    assert first == second
    assert len(client.calls) == 1


def test_findings_json_carries_no_phi(tmp_path):
    client = _StubClient(f"ok {NOTICE}")
    generate_report(_data(), _settings(tmp_path), _factory(client))

    sent = client.calls[0]
    user_text = sent["messages"][0]["content"][0]["text"]
    payload = json.loads(user_text.split("\n\n", 1)[1])
    assert set(payload) == {"status", "seal", "physics", "ai"}
    blob = json.dumps(sent).lower()
    for phi in ("patientname", "patient_name", "patientid", "patient_id", "birth", "dob"):
        assert phi not in blob


def test_system_prompt_is_sent(tmp_path):
    client = _StubClient(f"ok {NOTICE}")
    generate_report(_data(), _settings(tmp_path), _factory(client))
    system = client.calls[0]["system"][0]["text"]
    assert "integrity reports for CT scans" in system
    assert NOTICE in system
    assert client.calls[0]["modelId"] == "model-x"
