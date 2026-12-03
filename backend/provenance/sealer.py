"""Orchestrates sealing and verification of CT slices.

seal: digest -> idempotency check -> sign -> persist (no persist on sign failure).
verify: recompute digest -> compare to stored digest -> check signature,
returning exactly one of UNSIGNED / TAMPERED / OK (requirement 4.4).
"""

from __future__ import annotations

from datetime import datetime, timezone

from .digest import compute_digest, digest_for, extract_fields
from .ledger import Ledger
from .models import Result, SealRecord
from .signer import Signer
from .verify import verify_signature


class Sealer:
    def __init__(self, ledger: Ledger, signer: Signer) -> None:
        self._ledger = ledger
        self._signer = signer

    @property
    def ledger(self) -> Ledger:
        """The backing ledger, so callers can test idempotency before sealing."""
        return self._ledger

    def seal(self, instance) -> SealRecord:
        pixel_data, study_uid, series_uid, sop_uid, instance_number = extract_fields(instance)
        digest = compute_digest(pixel_data, study_uid, series_uid, sop_uid, instance_number)

        existing = self._ledger.get(sop_uid)
        if existing is not None:
            return existing

        # Sign first; only persist on success so a sign failure leaves no entry.
        signature, key_id = self._signer.sign(digest)
        record = SealRecord(
            sop_uid=sop_uid,
            series_uid=series_uid,
            study_uid=study_uid,
            instance_number=instance_number,
            digest=digest,
            signature=signature,
            key_id=key_id,
            signed_at=datetime.now(timezone.utc).isoformat(),
        )
        self._ledger.put(record)
        return record

    def verify(self, instance) -> Result:
        pixel_data, study_uid, series_uid, sop_uid, instance_number = extract_fields(instance)
        record = self._ledger.get(sop_uid)
        if record is None:
            return Result.UNSIGNED

        digest = digest_for(instance)
        if digest != record.digest:
            return Result.TAMPERED

        try:
            public_key = self._signer.get_public_key(record.key_id)
        except KeyError:
            # Sealed with a key we don't hold: the seal can't be confirmed, so
            # fail closed rather than report the slice as untouched.
            return Result.TAMPERED
        if not verify_signature(public_key, record.signature, digest):
            return Result.TAMPERED
        return Result.OK
