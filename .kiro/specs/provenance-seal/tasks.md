# Tasks — provenance-seal

- [x] 1. Set up `backend/provenance/` package and test scaffold
  - create the package, add pydicom, boto3, cryptography, pytest, Hypothesis to
    `backend/requirements.txt`
  - add `models.py` with `SealRecord` dataclass and the `Result` enum
    (OK / TAMPERED / UNSIGNED)
  - _Requirements: 3.1, 4.4, 6.1, 6.2_

- [x] 2. Implement digest computation (`digest.py`)
  - [x] 2.1 Implement length-prefixed framing and `compute_digest(...)`
    - fixed order: PixelData, study_uid, series_uid, sop_uid, instance_number
    - 8-byte big-endian length prefix per field; UTF-8 for text/number fields
    - _Requirements: 1.1, 1.2, 1.3_
  - [x] 2.2 Add field extraction with `MissingDicomField` on absent fields
    - _Requirements: 1.4_
  - [x] 2.3 Unit + Hypothesis tests: determinism, framing injectivity, single-byte
    PixelData change alters digest, missing-field errors
    - _Requirements: 1.1, 1.2, 1.3, 1.4_

- [x] 3. Implement the ledger (`ledger.py`)
  - [x] 3.1 Define the `Ledger` abstract base (`put`, `get`) with no SQLite leakage
    - _Requirements: 3.2, 3.3_
  - [x] 3.2 Implement `SqliteLedger` with `sop_uid` primary key and
    `ON CONFLICT DO NOTHING`; digest/signature as BLOBs
    - _Requirements: 3.1, 3.4_
  - [x] 3.3 Unit tests: record round-trip, double-put idempotency (one row)
    - _Requirements: 3.1, 3.4_

- [x] 4. Implement KMS signing and public-key cache (`kms.py`)
  - [x] 4.1 `sign(digest)` via boto3 KMS (ECC_NIST_P256, ECDSA_SHA_256, DIGEST),
    returning signature + key_id
    - _Requirements: 2.1, 2.2_
  - [x] 4.2 `get_public_key(key_id)` fetching once per key id and caching the
    parsed cryptography public key
    - _Requirements: 4.3_
  - [x] 4.3 Unit tests with a stubbed KMS client; sign-failure path raises
    - _Requirements: 2.1, 2.3_

- [x] 5. Implement local verification (`verify.py`)
  - `verify_signature(public_key, signature, digest)` using Prehashed SHA-256,
    returning False on InvalidSignature, never calling KMS
  - unit tests against a locally generated EC P-256 key (valid + corrupted sig)
  - _Requirements: 4.2, 4.3_

- [x] 6. Implement the sealer (`sealer.py`)
  - [x] 6.1 `seal(instance)`: digest -> idempotency check -> sign -> persist;
    no persist on KMS failure
    - _Requirements: 2.3, 3.1, 3.4_
  - [x] 6.2 `verify(instance)`: return UNSIGNED / TAMPERED / OK per the rules
    - _Requirements: 4.1, 4.4_
  - [x] 6.3 Tests: seal-then-verify is OK; tampered pixel data -> TAMPERED;
    no ledger entry -> UNSIGNED; KMS failure leaves no entry; double-seal -> one
    entry (Hypothesis round-trip for the OK case)
    - _Requirements: 2.3, 3.4, 4.1, 4.4_

- [x] 7. Implement the Orthanc client (`orthanc.py`)
  - `get_instance_dicom`, `get_instance_tags`, `get_changes(since, limit)` over
    the REST API with configurable base URL/credentials
  - unit tests against a fake HTTP layer
  - _Requirements: 5.1_

- [x] 8. Implement the change poller (`poller.py`)
  - poll `/changes`, seal each NewInstance, persist last processed `Seq`,
    resume across restarts
  - tests: ordered processing, replayed change is a no-op, restart resumes from
    stored sequence
  - _Requirements: 5.1, 5.2, 5.3, 5.4_

- [x] 9. Wire configuration
  - env-driven Orthanc URL/creds, KMS key id, AWS region, ledger path, poll
    interval; secrets from env, not code
  - _Requirements: 2.2, 6.1_

- [x] 10. Run the poller and share one ledger with the API
  - add `backend/provenance/__main__.py` so `python -m provenance` (from
    `backend/`) builds OrthancClient + SqliteLedger + KmsSigner + Poller from
    `provenance/config.py` and loops `poll_once()` every
    `PROVENANCE_POLL_INTERVAL_SECONDS` until Ctrl-C, logging one line per sealed
    slice and swallowing transient Orthanc errors (log and retry next tick);
    add a `--once` flag
  - add a `sealer` service to `docker-compose.yml` (same env, named volume for
    the ledger and poll-state DBs); document it in `scripts/README.md`
  - make the API (`app/config.py`) read the same `PROVENANCE_*` env as the
    sealer and resolve the ledger path to an absolute path, so both open one
    ledger instead of two relative `provenance_ledger.db` files
  - tests: `--once` seals NewInstance changes via a fake Orthanc + fake signer,
    survives a raised connection error, and does not re-sign a re-uploaded
    instance with the same SOPInstanceUID; API and sealer resolve the same
    ledger path from the same env
  - _Requirements: 2.2, 5.1, 5.2, 5.3, 5.4, 6.1_
