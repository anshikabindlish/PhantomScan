"""Unit tests for the ledger (task 3, requirements 3.1, 3.4).

Covers record round-trip and double-put idempotency (one row) for both the
SQLite implementation and the in-memory default, exercised through the Ledger
interface without leaking SQLite types.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.ledger import InMemoryLedger, Ledger, SqliteLedger  # noqa: E402
from provenance.models import SealRecord  # noqa: E402


def _record(sop_uid: str = "1.2.300", digest: bytes = b"\x00" * 32) -> SealRecord:
    return SealRecord(
        sop_uid=sop_uid,
        series_uid="1.2.200",
        study_uid="1.2.100",
        instance_number=7,
        digest=digest,
        signature=b"\xde\xad\xbe\xef",
        key_id="key-abc",
        signed_at="2026-01-01T00:00:00+00:00",
    )


def _ledgers(tmp_path):
    return [InMemoryLedger(), SqliteLedger(":memory:"), SqliteLedger(str(tmp_path / "l.db"))]


def test_round_trip_all_fields(tmp_path):
    for ledger in _ledgers(tmp_path):
        rec = _record()
        ledger.put(rec)
        got = ledger.get(rec.sop_uid)
        assert got == rec
        assert isinstance(got.digest, bytes)
        assert isinstance(got.signature, bytes)
        assert isinstance(got.instance_number, int)


def test_get_absent_returns_none(tmp_path):
    for ledger in _ledgers(tmp_path):
        assert ledger.get("does-not-exist") is None


# Requirement 3.4: double-put is idempotent (first write wins, one row).
def test_double_put_is_idempotent(tmp_path):
    for ledger in _ledgers(tmp_path):
        first = _record(digest=b"\x01" * 32)
        second = _record(digest=b"\x02" * 32)  # same sop_uid, different content
        ledger.put(first)
        ledger.put(second)
        assert ledger.get("1.2.300") == first


def test_sqlite_double_put_leaves_one_row(tmp_path):
    path = str(tmp_path / "rows.db")
    ledger = SqliteLedger(path)
    ledger.put(_record())
    ledger.put(_record(digest=b"\x09" * 32))
    conn = sqlite3.connect(path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM seals WHERE sop_uid = ?", ("1.2.300",)).fetchone()[0]
    finally:
        conn.close()
    assert count == 1


def test_sqlite_persists_across_connections(tmp_path):
    path = str(tmp_path / "persist.db")
    SqliteLedger(path).put(_record())
    # A fresh ledger on the same file sees the record.
    assert SqliteLedger(path).get("1.2.300") == _record()


def test_implements_interface():
    assert issubclass(SqliteLedger, Ledger)
    assert issubclass(InMemoryLedger, Ledger)


def test_sqlite_ledger_usable_from_worker_threads(tmp_path):
    """FastAPI runs sync routes on worker threads; the ledger opened on the
    main thread must still serve reads and writes from them."""
    from concurrent.futures import ThreadPoolExecutor

    ledger = SqliteLedger(str(tmp_path / "ledger.db"))
    ledger.put(_record("1.2.1"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(lambda _: ledger.get("1.2.1"), range(64)))
        list(pool.map(lambda i: ledger.put(_record(f"1.3.{i}")), range(16)))
    assert all(r is not None and r.sop_uid == "1.2.1" for r in got)
    assert all(ledger.get(f"1.3.{i}") is not None for i in range(16))
