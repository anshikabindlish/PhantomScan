"""Ledger interface and implementations for seal records.

Callers depend only on `Ledger`; no storage-specific types leak out
(requirement 3.3). `put` is idempotent by sop_uid (requirement 3.4).
"""

from __future__ import annotations

import os
import sqlite3
import threading
from abc import ABC, abstractmethod

from .models import SealRecord


class Ledger(ABC):
    @abstractmethod
    def put(self, record: SealRecord) -> None:
        """Insert a record, idempotent by sop_uid (no-op if already present)."""

    @abstractmethod
    def get(self, sop_uid: str) -> SealRecord | None:
        """Return the record for sop_uid, or None if absent."""


class InMemoryLedger(Ledger):
    """Process-local ledger, first write per sop_uid wins (idempotent)."""

    def __init__(self) -> None:
        self._rows: dict[str, SealRecord] = {}

    def put(self, record: SealRecord) -> None:
        self._rows.setdefault(record.sop_uid, record)

    def get(self, sop_uid: str) -> SealRecord | None:
        return self._rows.get(sop_uid)


class SqliteLedger(Ledger):
    """SQLite ledger with sop_uid primary key and ON CONFLICT DO NOTHING."""

    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            # e.g. data/provenance_ledger.db: create data/ on first run.
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        # The API serves requests on worker threads, so the connection is
        # shared across threads and every use goes through one lock. The
        # sealer (another process) writes the same file; timeout waits out
        # its short write locks instead of failing.
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seals (
                sop_uid TEXT PRIMARY KEY,
                series_uid TEXT NOT NULL,
                study_uid TEXT NOT NULL,
                instance_number INTEGER NOT NULL,
                digest BLOB NOT NULL,
                signature BLOB NOT NULL,
                key_id TEXT NOT NULL,
                signed_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def put(self, record: SealRecord) -> None:
        with self._lock:
            self._put(record)

    def _put(self, record: SealRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO seals
                (sop_uid, series_uid, study_uid, instance_number,
                 digest, signature, key_id, signed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sop_uid) DO NOTHING
            """,
            (
                record.sop_uid,
                record.series_uid,
                record.study_uid,
                record.instance_number,
                record.digest,
                record.signature,
                record.key_id,
                record.signed_at,
            ),
        )
        self._conn.commit()

    def get(self, sop_uid: str) -> SealRecord | None:
        with self._lock:
            row = self._select(sop_uid)
        if row is None:
            return None
        return SealRecord(
            sop_uid=row[0],
            series_uid=row[1],
            study_uid=row[2],
            instance_number=row[3],
            digest=bytes(row[4]),
            signature=bytes(row[5]),
            key_id=row[6],
            signed_at=row[7],
        )

    def _select(self, sop_uid: str):
        return self._conn.execute(
            """
            SELECT sop_uid, series_uid, study_uid, instance_number,
                   digest, signature, key_id, signed_at
            FROM seals WHERE sop_uid = ?
            """,
            (sop_uid,),
        ).fetchone()
