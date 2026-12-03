"""Tests for the seal runner's --once loop (backend/provenance/__main__.py).

No real Orthanc, KMS, or network: a fake Orthanc serves a scripted /changes
sequence and canned instance DICOM bytes, a local EC signer (FakeSigner) backs a
real Sealer over an in-memory ledger. Covers:

- a single --once tick seals each NewInstance and logs one line per slice,
- a raised Orthanc connection error is survived (logged, process does not
  crash, loop can tick again),
- a re-uploaded instance with the same SOPInstanceUID is not re-signed and logs
  no new sealed line.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pydicom
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance import __main__ as runner  # noqa: E402
from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.orthanc import Change, ChangesPage  # noqa: E402
from provenance.poller import InMemorySequenceStore, Poller  # noqa: E402
from provenance.sealer import Sealer  # noqa: E402

from tests.test_poller import FakeSigner, _dicom_bytes  # noqa: E402


class FakeOrthanc:
    """Serves scripted change pages and canned DICOM, with no network.

    ``fail_times`` makes the first N ``get_changes`` calls raise a connection
    error so the runner's transient-error handling is exercised.
    """

    def __init__(
        self,
        pages: list[ChangesPage],
        instances: dict[str, bytes],
        *,
        fail_times: int = 0,
    ) -> None:
        self._pages = pages
        self._instances = instances
        self._fail_times = fail_times
        self.fetched: list[str] = []
        self.closed = False

    def get_changes(self, since: int, limit: int) -> ChangesPage:
        if self._fail_times > 0:
            self._fail_times -= 1
            raise ConnectionError("orthanc unreachable")
        for page in self._pages:
            if page.changes and page.changes[0].seq > since:
                return page
        last = max((c.seq for p in self._pages for c in p.changes), default=since)
        return ChangesPage(changes=[], done=True, last=max(since, last))

    def get_instance_dicom(self, instance_id: str) -> bytes:
        self.fetched.append(instance_id)
        return self._instances[instance_id]

    def close(self) -> None:
        self.closed = True


def _poller(orthanc: FakeOrthanc, ledger: InMemoryLedger, signer: FakeSigner) -> Poller:
    return Poller(orthanc, Sealer(ledger, signer), InMemorySequenceStore())


def test_once_tick_seals_new_instances_and_logs_one_line_each(caplog):
    instances = {
        "inst-1": _dicom_bytes("1.2.300.1", 1),
        "inst-2": _dicom_bytes("1.2.300.2", 2),
    }
    page = ChangesPage(
        changes=[
            Change(1, "NewInstance", "Instance", "inst-1"),
            Change(2, "NewSeries", "Series", "ser-1"),
            Change(3, "NewInstance", "Instance", "inst-2"),
        ],
        done=True,
        last=3,
    )
    orthanc = FakeOrthanc([page], instances)
    ledger = InMemoryLedger()
    poller = _poller(orthanc, ledger, FakeSigner())

    with caplog.at_level("INFO", logger="provenance.seal"):
        sealed = runner._tick(poller)

    assert sealed == 2
    assert ledger.get("1.2.300.1") is not None
    assert ledger.get("1.2.300.2") is not None
    sealed_lines = [r for r in caplog.records if "sealed slice" in r.getMessage()]
    assert len(sealed_lines) == 2
    assert "1.2.300.1" in sealed_lines[0].getMessage()


def test_transient_orthanc_error_is_survived(caplog):
    instances = {"inst-1": _dicom_bytes("1.2.300.1", 1)}
    page = ChangesPage(
        changes=[Change(1, "NewInstance", "Instance", "inst-1")], done=True, last=1
    )
    # First get_changes raises; the runner logs and does not crash.
    orthanc = FakeOrthanc([page], instances, fail_times=1)
    ledger = InMemoryLedger()
    poller = _poller(orthanc, ledger, FakeSigner())

    with caplog.at_level("ERROR", logger="provenance.seal"):
        sealed_first = runner._tick(poller)  # transient error: swallowed

    assert sealed_first == 0
    assert ledger.get("1.2.300.1") is None  # nothing sealed on the failed tick
    assert any("retry" in r.getMessage() for r in caplog.records)

    # The next tick succeeds, proving the loop recovers.
    sealed_second = runner._tick(poller)
    assert sealed_second == 1
    assert ledger.get("1.2.300.1") is not None


def test_reuploaded_same_sop_uid_is_not_resigned(caplog):
    instances = {
        "inst-1": _dicom_bytes("1.2.300.1", 1),
        # Re-upload: a new Orthanc instance id, but the SAME SOPInstanceUID.
        "inst-1b": _dicom_bytes("1.2.300.1", 1),
    }
    page = ChangesPage(
        changes=[
            Change(1, "NewInstance", "Instance", "inst-1"),
            Change(2, "NewInstance", "Instance", "inst-1b"),
        ],
        done=True,
        last=2,
    )
    orthanc = FakeOrthanc([page], instances)
    ledger = InMemoryLedger()
    signer = FakeSigner()
    poller = _poller(orthanc, ledger, signer)

    with caplog.at_level("INFO", logger="provenance.seal"):
        sealed = runner._tick(poller)

    assert sealed == 1  # the re-upload sealed nothing new
    assert signer.sign_calls == 1  # signed exactly once
    sealed_lines = [r for r in caplog.records if "sealed slice" in r.getMessage()]
    assert len(sealed_lines) == 1  # only one slice logged


def test_run_once_closes_orthanc(monkeypatch):
    """run(once=True) ticks once and always closes the Orthanc client."""
    instances = {"inst-1": _dicom_bytes("1.2.300.1", 1)}
    page = ChangesPage(
        changes=[Change(1, "NewInstance", "Instance", "inst-1")], done=True, last=1
    )
    orthanc = FakeOrthanc([page], instances)
    ledger = InMemoryLedger()
    poller = _poller(orthanc, ledger, FakeSigner())

    monkeypatch.setattr(runner, "build_poller", lambda settings: (poller, orthanc))

    class _Settings:
        orthanc_base_url = "http://orthanc:8042"
        resolved_ledger_path = Path("/data/provenance_ledger.db")
        poll_interval_seconds = 10.0

    rc = runner.run(_Settings(), once=True)

    assert rc == 0
    assert orthanc.closed is True
    assert ledger.get("1.2.300.1") is not None
