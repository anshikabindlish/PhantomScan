# Design — provenance-seal

## Scope

Track 1 sealing and verification for CT slices, living in `backend/`. Orthanc is
the DICOM store; KMS signs digests; a local ledger records seals; a poller feeds
new slices into the sealer.

## Module layout

Under `backend/provenance/`:

- `digest.py` — digest computation over slice content.
- `kms.py` — KMS signing and public-key fetch/caching.
- `verify.py` — local signature verification with the cryptography library.
- `ledger.py` — ledger interface and SQLite implementation.
- `sealer.py` — orchestrates seal (digest -> sign -> persist) and verify.
- `orthanc.py` — Orthanc REST client (fetch instance, read /changes).
- `poller.py` — polls /changes and drives the sealer.
- `models.py` — the `SealRecord` dataclass and result types.

## Data model

`SealRecord`:

| field | type | notes |
|-------|------|-------|
| sop_uid | str | SOPInstanceUID, primary key (uniqueness) |
| series_uid | str | SeriesInstanceUID |
| study_uid | str | StudyInstanceUID |
| instance_number | int | InstanceNumber |
| digest | bytes | 32-byte SHA-256 |
| signature | bytes | DER ECDSA signature from KMS |
| key_id | str | KMS key id/ARN used to sign |
| signed_at | str | ISO 8601 UTC timestamp |

Verification result is an enum: `OK`, `TAMPERED`, `UNSIGNED`.

## Digest procedure (shared by seal and verify)

Input is built by concatenating, in order:

1. raw PixelData bytes (as stored in the DICOM element, before any decoding)
2. StudyInstanceUID encoded UTF-8
3. SeriesInstanceUID encoded UTF-8
4. SOPInstanceUID encoded UTF-8
5. InstanceNumber rendered as its base-10 ASCII string, encoded UTF-8

To remove ambiguity at field boundaries, each field is length-prefixed: a
fixed 8-byte big-endian unsigned length precedes each of the five fields. This
prevents different field splits from producing the same byte stream (e.g.
`"12" + "3"` vs `"1" + "23"`). The exact framing is documented here and
implemented once in `digest.py`, used by both seal and verify.

`compute_digest(pixel_data, study_uid, series_uid, sop_uid, instance_number) -> bytes`
returns the 32-byte SHA-256 of the framed input.

Missing fields raise `MissingDicomField` before any KMS or ledger work.

## Signing (kms.py)

- `sign(digest: bytes) -> (signature: bytes, key_id: str)` calls
  `kms.sign(KeyId, Message=digest, MessageType='DIGEST',
  SigningAlgorithm='ECDSA_SHA_256')`.
- Key id comes from configuration.
- `get_public_key(key_id) -> EllipticCurvePublicKey` calls `kms.get_public_key`
  once per key id and caches the parsed key (DER SubjectPublicKeyInfo loaded via
  cryptography). Cache is process-local; a cold start refetches.

## Verification (verify.py)

- `verify_signature(public_key, signature, digest) -> bool` uses
  `public_key.verify(signature, digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))`
  because the digest is already computed. Returns False on `InvalidSignature`
  rather than raising.
- No KMS call on the verify path; only the cached public key is used.

## Ledger (ledger.py)

- `Ledger` abstract base:
  - `put(record: SealRecord) -> None` — idempotent insert by sop_uid.
  - `get(sop_uid: str) -> SealRecord | None`
- `SqliteLedger(Ledger)`:
  - Table `seals` with `sop_uid TEXT PRIMARY KEY` enforcing uniqueness.
  - `put` uses `INSERT ... ON CONFLICT(sop_uid) DO NOTHING` so re-sealing the
    same slice is a no-op (requirement 3.4).
  - Stores digest and signature as BLOBs.
- Callers depend only on `Ledger`; no SQLite types leak out (requirement 3.3).
  Moving to S3/DynamoDB later means a new `Ledger` subclass.

## Sealer (sealer.py)

- `seal(instance) -> SealRecord`:
  1. extract fields with pydicom
  2. `compute_digest(...)`
  3. if `ledger.get(sop_uid)` already exists, return it without re-signing
     (avoids a redundant KMS call and keeps idempotency)
  4. else `sign(digest)` -> persist `SealRecord` -> return it
  5. on KMS failure, do not persist; propagate the error (requirement 2.3)
- `verify(instance) -> Result`:
  1. `record = ledger.get(sop_uid)`; if None -> `UNSIGNED`
  2. recompute digest; if it differs from `record.digest` -> `TAMPERED`
  3. fetch cached public key for `record.key_id`; verify signature over the
     recomputed digest; mismatch -> `TAMPERED`, else `OK`

## Orthanc client and poller

- `orthanc.py`: `get_instance_dicom(id)`, `get_instance_tags(id)`,
  `get_changes(since, limit)` over the REST API with a configurable base URL.
- `poller.py`: loops `GET /changes?since=<seq>&limit=<n>`. For each change of
  type `NewInstance` (or `StableSeriesInstance` as applicable), fetch the DICOM
  and call `sealer.seal`. Persist the last processed `Seq` so restarts resume
  (requirement 5.3). Orthanc's `/changes` returns `Done` and `Last` to drive
  paging. Idempotent sealing means a replayed change is harmless.

## Configuration

Environment-driven: Orthanc base URL and credentials, KMS key id, AWS region,
ledger path/connection, poll interval. Secrets come from env/vault, never code.

## Testing strategy

- **Unit (pytest):**
  - digest determinism and field-boundary framing
  - missing-field errors
  - ledger idempotency (double put -> one row)
  - verify returns ok / tampered / unsigned for the three cases
  - KMS failure leaves no ledger entry
- **Property (Hypothesis):**
  - framing is injective: distinct field tuples never collide on digest input
    (differing tuples yield differing digest input byte streams)
  - any single-byte change to PixelData changes the digest
  - round-trip: seal then verify with an unchanged slice is always `ok`
- KMS and Orthanc are faked/stubbed in tests; signing is verified against a
  locally generated EC P-256 key so verify paths run without AWS. The poller is
  tested against a fake /changes sequence including replays and restarts.
