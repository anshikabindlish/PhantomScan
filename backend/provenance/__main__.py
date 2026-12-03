"""Runnable entry point for the provenance seal poller.

``python -m provenance`` (run from ``backend/``) builds the real wiring from
``provenance/config.py`` — an Orthanc REST client, a SQLite ledger, a KMS
signer, and the change poller — and seals new instances as they arrive.

Operation:

- Each tick calls ``Poller.poll_once`` and logs one line per *newly* sealed
  slice (a replay or a re-uploaded instance with a SOPInstanceUID already in
  the ledger seals nothing and logs nothing).
- A transient Orthanc error (network blip, 5xx, timeout) is logged and the loop
  retries on the next tick; the poller never crashes the process on it.
- ``--once`` runs a single ``poll_once`` and exits (used by tests and one-shot
  seals); without it the loop sleeps ``PROVENANCE_POLL_INTERVAL_SECONDS``
  between ticks until interrupted with Ctrl-C.

Credentials and the KMS key id come only from the environment (``PROVENANCE_*``);
nothing is baked into code.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

import boto3

from .config import ProvenanceSettings, get_settings, resolve_ledger_path
from .kms import KmsSigner
from .ledger import SqliteLedger
from .models import SealRecord
from .orthanc import OrthancClient
from .poller import Poller, SqliteSequenceStore

logger = logging.getLogger("provenance.seal")


def build_poller(
    settings: ProvenanceSettings,
) -> tuple[Poller, OrthancClient]:
    """Build a ``Poller`` and its ``OrthancClient`` from env-driven settings.

    The ledger path is resolved to an absolute path (``resolved_ledger_path``)
    so the sealer writes to the same file the API reads, regardless of the
    working directory each process is launched from.
    """
    orthanc = OrthancClient(
        settings.orthanc_base_url,
        username=settings.orthanc_username,
        password=settings.orthanc_password,
    )
    ledger = SqliteLedger(str(settings.resolved_ledger_path))
    kms_client = boto3.client("kms", region_name=settings.aws_region)
    signer = KmsSigner(key_id=settings.kms_key_id, kms_client=kms_client)
    from .sealer import Sealer

    sealer = Sealer(ledger, signer)
    store = SqliteSequenceStore(str(resolve_ledger_path(settings.poll_state_path)))
    return Poller(orthanc, sealer, store), orthanc


def _log_sealed(record: SealRecord) -> None:
    """One structured line per newly sealed slice (no PHI, only identifiers)."""
    logger.info(
        "sealed slice: sop_uid=%s series_uid=%s instance_number=%s key_id=%s",
        record.sop_uid,
        record.series_uid,
        record.instance_number,
        record.key_id,
    )


def _tick(poller: Poller) -> int:
    """Run one ``poll_once``, logging each sealed slice.

    A transient Orthanc/network error is logged and swallowed so the caller can
    retry on the next tick; the process never crashes on it. Returns the number
    of slices sealed this tick (0 on a transient error).
    """
    try:
        return poller.poll_once(on_sealed=_log_sealed)
    except Exception:  # transient Orthanc/network error: log and retry next tick
        logger.exception("poll tick failed; will retry on the next tick")
        return 0


def run(settings: ProvenanceSettings, *, once: bool) -> int:
    """Run the poller: a single tick when ``once``, else loop until Ctrl-C."""
    poller, orthanc = build_poller(settings)
    logger.info(
        "provenance seal poller started: orthanc=%s ledger=%s interval=%ss once=%s",
        settings.orthanc_base_url,
        settings.resolved_ledger_path,
        settings.poll_interval_seconds,
        once,
    )
    try:
        if once:
            _tick(poller)
            return 0
        while True:
            _tick(poller)
            time.sleep(settings.poll_interval_seconds)
    except KeyboardInterrupt:  # Ctrl-C: clean shutdown, not an error
        logger.info("interrupted; shutting down")
        return 0
    finally:
        orthanc.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m provenance",
        description="Seal new Orthanc instances into the provenance ledger.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run a single poll and exit instead of looping",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    return run(get_settings(), once=args.once)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
