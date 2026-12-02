"""Plain-English integrity report via Amazon Bedrock (requirement 10).

``generate_report`` asks Bedrock to rewrite a scan's findings as 3-5 short
sentences for a radiologist, then falls back to the deterministic template
(``report.build_report``) whenever anything is off. The template stays the
single source of medical-safety-correct text; the Bedrock reply is only used
when it ends with the exact safety notice.

Safety by construction:

- Only the four payload fields (``status``, ``seal``, ``physics``, ``ai``) are
  sent to Bedrock. No PHI, nothing else leaves this process.
- The system prompt in ``backend/prompts/report_system.txt`` forbids guessing,
  diagnosis, and treatment advice and requires the safety notice.
- A reply is accepted only when it ends with ``Research demo. Not for clinical
  use.``; otherwise the template is used.
- Any missing config, exception, or rejected reply falls back to the template.
  This function never raises to the caller, so the report path can never fail a
  request.

The final report (whichever producer won) is cached per scan under
``cache_dir/<scan_id>/report-<hash12>.txt``, where ``<hash12>`` is the first 12
hex chars of a SHA-256 over the canonical findings JSON actually sent to Bedrock
(``status``, ``seal``, ``physics``, ``ai``). Keying by the findings means a
changed seal result (e.g. a scan that becomes ``signed_tampered``) produces a
new report while repeated identical requests still hit the cache.

``client_factory`` is injected so tests pass a stubbed ``bedrock-runtime``
client; no real AWS call happens under test. The default factory imports boto3
lazily so callers that never reach the Bedrock path do not import it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from app.config import Settings
from app.report import NOTICE, build_report
from app.schemas import IntegrityData

# backend/app/report_llm.py -> backend/prompts/report_system.txt
_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "report_system.txt"

# The user-turn instruction paired with the findings JSON.
_USER_INSTRUCTION = (
    "Here are the PhantomScan findings as JSON. Write the integrity report "
    "following the rules."
)

ClientFactory = Callable[[Settings], Any]


def _default_client(settings: Settings) -> Any:
    """Build a ``bedrock-runtime`` client for the configured region.

    Imported lazily so the Bedrock path only pulls in boto3 when actually used.
    """
    import boto3

    return boto3.client("bedrock-runtime", region_name=settings.aws_region)


def _findings_json(data: IntegrityData) -> str:
    """Serialize only the payload fields the template uses: no PHI, nothing else.

    ``sort_keys`` makes the output canonical so the same findings always produce
    the same bytes, which the cache key (``_findings_hash``) relies on.
    """
    payload = {
        "status": data.status,
        "seal": data.seal.model_dump(),
        "physics": data.physics.model_dump(),
        "ai": data.ai.model_dump(),
    }
    return json.dumps(payload, sort_keys=True)


def _findings_hash(data: IntegrityData) -> str:
    """First 12 hex chars of a SHA-256 over the canonical findings JSON.

    This is the report cache key suffix: a changed ``status``/``seal``/
    ``physics``/``ai`` yields a different hash and thus a fresh report, while
    identical findings reuse the cached report.
    """
    digest = hashlib.sha256(_findings_json(data).encode("utf-8")).hexdigest()
    return digest[:12]


def _extract_text(response: dict) -> str:
    """Pull the assistant text out of a Converse response.

    Concatenates every ``text`` block in the first output message's content.
    """
    message = response["output"]["message"]
    parts = [block["text"] for block in message["content"] if "text" in block]
    return "".join(parts)


def _bedrock_report(data: IntegrityData, settings: Settings, client_factory: ClientFactory) -> str | None:
    """Call Bedrock and return an accepted reply, or ``None`` to fall back.

    Returns ``None`` on any exception or when the reply does not end with the
    exact safety notice. Never raises.
    """
    try:
        system_prompt = _PROMPT_PATH.read_text()
        user_text = f"{_USER_INSTRUCTION}\n\n{_findings_json(data)}"
        client = client_factory(settings)
        response = client.converse(
            modelId=settings.bedrock_model_id,
            system=[{"text": system_prompt}],
            messages=[{"role": "user", "content": [{"text": user_text}]}],
        )
        reply = _extract_text(response).strip()
    except Exception:
        return None
    if not reply.endswith(NOTICE):
        return None
    return reply


def generate_report(
    data: IntegrityData,
    settings: Settings,
    client_factory: ClientFactory | None = None,
) -> str:
    """Return the integrity report, Bedrock-written when possible else template.

    Caches the final report per scan under
    ``cache_dir/<scan_id>/report-<hash12>.txt``, where ``<hash12>`` is a
    SHA-256 of the canonical findings JSON. Identical findings reuse the cached
    report; changed findings (e.g. a seal that flips to ``signed_tampered``)
    produce a new file and a fresh report. ``client_factory`` defaults to the
    module-level ``_default_client``, resolved at call time so tests can patch it.
    """
    factory = client_factory or _default_client
    cache_path = (
        Path(settings.cache_dir)
        / data.scan_id
        / f"report-{_findings_hash(data)}.txt"
    )
    if cache_path.is_file():
        return cache_path.read_text()

    report: str | None = None
    if settings.bedrock_model_id:
        report = _bedrock_report(data, settings, factory)
    if report is None:
        report = build_report(data)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(report)
    return report
