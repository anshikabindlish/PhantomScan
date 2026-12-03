"""Change poller: seals new Orthanc instances as they arrive (requirement 5).

Polls the Orthanc `/changes` log in sequence order, seals every `NewInstance`
change, and persists the last processed `Seq` so a restart resumes from where it
left off (requirement 5.3). Sealing is idempotent, so a replayed change seals
nothing new (requirement 5.4).
"""

from __future__ import annotations

import io
import os
import sqlite3
from abc import ABC, abstractmethod
from typing import Callable

import pydicom

from .digest import extract_fields
from .models import SealRecord
from .orthanc import OrthancClient
from .sealer import Sealer

_NEW_INSTANCE = "NewInstance"

# Called once per instance that is newly sealed this tick (not for replays).
OnSealed = Callable[[SealRecord], None]


class SequenceStore(ABC):
    """Stores the last processed change sequence so polling resumes on restart."""

    @abstractmethod
    def load(self) -> int:
        """Return the last processed Seq, or 0 if nothing processed yet."""

    @abstractmethod
    def save(self, seq: int) -> None:
        """Persist the last processed Seq."""


class InMemorySequenceStore(SequenceStore):
    def __init__(self, initial: int = 0) -> None:
        self._seq = initial

    def load(self) -> int:
        return self._seq

    def save(self, seq: int) -> None:
        self._seq = seq


class SqliteSequenceStore(SequenceStore):
    """Single-row SQLite store for the last processed sequence."""

    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            # e.g. data/provenance_ledger.db: create data/ on first run.
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS poll_state (id INTEGER PRIMARY KEY CHECK (id = 0), last_seq INTEGER NOT NULL)"
        )
        self._conn.commit()

    def load(self) -> int:
        row = self._conn.execute("SELECT last_seq FROM poll_state WHERE id = 0").fetchone()
        return int(row[0]) if row is not None else 0

    def save(self, seq: int) -> None:
        self._conn.execute(
            "INSERT INTO poll_state (id, last_seq) VALUES (0, ?) "
            "ON CONFLICT(id) DO UPDATE SET last_seq = excluded.last_seq",
            (seq,),
        )
        self._conn.commit()


class Poller:
    """Drives sealing from the Orthanc change log."""

    def __init__(
        self,
        orthanc: OrthancClient,
        sealer: Sealer,
        store: SequenceStore,
        *,
        page_limit: int = 100,
    ) -> None:
        self._orthanc = orthanc
        self._sealer = sealer
        self._store = store
        self._page_limit = page_limit

    def poll_once(self, on_sealed: OnSealed | None = None) -> int:
        """Process all currently available changes; return how many were sealed.

        Pages through `/changes` from the stored sequence until Orthanc reports
        the log is exhausted, sealing each NewInstance and persisting progress
        after each change so an interrupted run resumes without reprocessing.

        ``on_sealed`` fires once per *newly* sealed instance with its
        ``SealRecord``. A replayed change or a re-uploaded instance with a
        SOPInstanceUID already in the ledger is a no-op and does not fire it,
        so the caller logs exactly one line per slice actually sealed. The
        returned count likewise counts only newly sealed instances.
        """
        sealed = 0
        since = self._store.load()
        while True:
            page = self._orthanc.get_changes(since=since, limit=self._page_limit)
            for change in page.changes:
                if change.change_type == _NEW_INSTANCE:
                    record = self._seal_instance(change.resource_id)
                    if record is not None:
                        sealed += 1
                        if on_sealed is not None:
                            on_sealed(record)
                since = change.seq
                self._store.save(since)
            if page.done or not page.changes:
                break
        return sealed

    def _seal_instance(self, instance_id: str) -> SealRecord | None:
        """Seal one instance; return its record only when newly sealed.

        Returns ``None`` when the SOPInstanceUID is already in the ledger (a
        replay or a re-uploaded instance with the same UID), so sealing is a
        genuine no-op and the caller does not double-count or re-log it.
        """
        dicom_bytes = self._orthanc.get_instance_dicom(instance_id)
        dataset = pydicom.dcmread(io.BytesIO(dicom_bytes))
        sop_uid = extract_fields(dataset)[3]
        already_sealed = self._sealer.ledger.get(sop_uid) is not None
        record = self._sealer.seal(dataset)
        return None if already_sealed else record
