"""Unit tests for the change poller (task 8, requirements 5.1-5.4).

A fake Orthanc client serves a scripted /changes sequence and instance DICOM
bytes with no network. Covers ordered processing of NewInstance changes, a
replayed change being a no-op (idempotent sealing), and a restart resuming from
the stored sequence.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pydicom
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from pydicom.dataset import FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.ledger import InMemoryLedger  # noqa: E402
from provenance.orthanc import Change, ChangesPage  # noqa: E402
from provenance.poller import (  # noqa: E402
    InMemorySequenceStore,
    Poller,
    SqliteSequenceStore,
)
from provenance.sealer import Sealer  # noqa: E402
from provenance.signer import Signer  # noqa: E402


class FakeSigner(Signer):
    """Local EC P-256 signer; counts sign calls so idempotency is observable."""

    def __init__(self, key_id: str = "local-test-key") -> None:
        self._key_id = key_id
        self._private = ec.generate_private_key(ec.SECP256R1())
        self._public = self._private.public_key()
        self.sign_calls = 0

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        self.sign_calls += 1
        sig = self._private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return sig, self._key_id

    def get_public_key(self, key_id: str):
        assert key_id == self._key_id
        return self._public


def _dicom_bytes(sop_uid: str, instance_number: int, pixels: bytes = b"\x01\x02") -> bytes:
    ds = pydicom.Dataset()
    ds.StudyInstanceUID = "1.2.826.0.1.100"
    ds.SeriesInstanceUID = "1.2.826.0.1.200"
    ds.SOPInstanceUID = sop_uid
    ds.InstanceNumber = instance_number
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    # Image attributes so the PixelData (7FE0,0010) VR resolves on write.
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows = 1
    ds.Columns = len(pixels)
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelData = pixels

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = ds.SOPClassUID
    meta.MediaStorageSOPInstanceUID = sop_uid
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.file_meta = meta

    buffer = io.BytesIO()
    ds.save_as(buffer, implicit_vr=False, little_endian=True, enforce_file_format=True)
    return buffer.getvalue()


class FakeOrthanc:
    """Serves scripted change pages and canned instance DICOM bytes."""

    def __init__(self, pages: list[ChangesPage], instances: dict[str, bytes]) -> None:
        self._pages = pages
        self._instances = instances
        self.changes_calls: list[tuple[int, int]] = []
        self.fetched: list[str] = []

    def get_changes(self, since: int, limit: int) -> ChangesPage:
        self.changes_calls.append((since, limit))
        # Return the first page whose changes all have Seq > since; else empty/done.
        for page in self._pages:
            if page.changes and page.changes[0].seq > since:
                return page
        last = max((c.seq for p in self._pages for c in p.changes), default=since)
        return ChangesPage(changes=[], done=True, last=max(since, last))

    def get_instance_dicom(self, instance_id: str) -> bytes:
        self.fetched.append(instance_id)
        return self._instances[instance_id]


def _new_sealer(ledger: InMemoryLedger) -> Sealer:
    return Sealer(ledger, FakeSigner())


def test_ordered_processing_seals_new_instances_in_order():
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
    store = InMemorySequenceStore()
    poller = Poller(orthanc, _new_sealer(ledger), store)

    sealed = poller.poll_once()

    assert sealed == 2
    assert orthanc.fetched == ["inst-1", "inst-2"]  # order preserved, series skipped
    assert ledger.get("1.2.300.1") is not None
    assert ledger.get("1.2.300.2") is not None
    assert store.load() == 3  # last Seq persisted


def test_replayed_change_is_noop():
    instances = {"inst-1": _dicom_bytes("1.2.300.1", 1)}
    page = ChangesPage(
        changes=[Change(1, "NewInstance", "Instance", "inst-1")], done=True, last=1
    )
    orthanc = FakeOrthanc([page], instances)
    ledger = InMemoryLedger()
    signer = FakeSigner()
    sealer = Sealer(ledger, signer)
    store = InMemorySequenceStore()
    poller = Poller(orthanc, sealer, store)

    poller.poll_once()
    first_record = ledger.get("1.2.300.1")
    sign_calls_after_first = signer.sign_calls

    # Replay the same page from the start (store reset): seal is a no-op.
    store.save(0)
    poller.poll_once()

    assert ledger.get("1.2.300.1") == first_record
    assert signer.sign_calls == sign_calls_after_first  # no re-sign


def test_restart_resumes_from_stored_sequence(tmp_path):
    instances = {
        "inst-1": _dicom_bytes("1.2.300.1", 1),
        "inst-2": _dicom_bytes("1.2.300.2", 2),
    }
    page1 = ChangesPage(
        changes=[Change(1, "NewInstance", "Instance", "inst-1")], done=True, last=1
    )
    page2 = ChangesPage(
        changes=[Change(2, "NewInstance", "Instance", "inst-2")], done=True, last=2
    )
    db = str(tmp_path / "poll.db")
    ledger = InMemoryLedger()
    sealer = _new_sealer(ledger)

    # First run: only page1 is available.
    orthanc1 = FakeOrthanc([page1], instances)
    Poller(orthanc1, sealer, SqliteSequenceStore(db)).poll_once()
    assert SqliteSequenceStore(db).load() == 1

    # Restart: a fresh store loads seq 1 and only inst-2 is processed.
    orthanc2 = FakeOrthanc([page1, page2], instances)
    poller2 = Poller(orthanc2, sealer, SqliteSequenceStore(db))
    sealed = poller2.poll_once()

    assert sealed == 1
    assert orthanc2.fetched == ["inst-2"]  # inst-1 not refetched
    assert orthanc2.changes_calls[0][0] == 1  # resumed at stored seq
    assert SqliteSequenceStore(db).load() == 2


def test_poll_once_empty_log_seals_nothing():
    orthanc = FakeOrthanc([ChangesPage(changes=[], done=True, last=0)], {})
    store = InMemorySequenceStore()
    poller = Poller(orthanc, _new_sealer(InMemoryLedger()), store)
    assert poller.poll_once() == 0
    assert store.load() == 0
