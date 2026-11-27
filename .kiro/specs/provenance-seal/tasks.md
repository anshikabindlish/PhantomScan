# Tasks — provenance-seal

- [ ] 1. Set up `backend/provenance/` package and test scaffold
  - create the package, add pydicom, boto3, cryptography, pytest, Hypothesis to
    `backend/requirements.txt`
  - add `models.py` with `SealRecord` dataclass and the `Result` enum
    (OK / TAMPERED / UNSIGNED)
  - _Requirements: 3.1, 4.4, 6.1, 6.2_

- [ ] 2. Implement digest computation (`digest.py`)
  - [ ] 2.1 Implement length-prefixed framing and `compute_digest(...)`
    - fixed order: PixelData, study_uid, series_uid, sop_uid, instance_number
    - 8-byte big-endian length prefix per field; UTF-8 for text/number fields
    - _Requirements: 1.1, 1.2, 1.3_
  - [ ] 2.2 Add field extraction with `MissingDicomField` on absent fields
    - _Requirements: 1.4_
  - [ ] 2.3 Unit + Hypothesis tests: determinism, framing injectivity, single-byte
    PixelData change alters digest, missing-field errors
    - _Requirements: 1.1, 1.2, 1.3, 1.4_

- [ ] 3. Implement the ledger (`ledger.py`)
  - [ ] 3.1 Define the `Ledger` abstract base (`put`, `get`) with no SQLite leakage
    - _Requirements: 3.2, 3.3_
  - [ ] 3.2 Implement `SqliteLedger` with `sop_uid` primary key and
    `ON CONFLICT DO NOTHING`; digest/signature as BLOBs
    - _Requirements: 3.1, 3.4_
  - [ ] 3.3 Unit tests: record round-trip, double-put idempotency (one row)
    - _Requirements: 3.1, 3.4_

- [ ] 4. Implement KMS signing and public-key cache (`kms.py`)
  - [ ] 4.1 `sign(digest)` via boto3 KMS (ECC_NIST_P256, ECDSA_SHA_256, DIGEST),
    returning signature + key_id
    - _Requirements: 2.1, 2.2_
  - [ ] 4.2 `get_public_key(key_id)` fetching once per key id and caching the
    parsed cryptography public key
    - _Requirements: 4.3_
  - [ ] 4.3 Unit tests with a stubbed KMS client; sign-failure path raises
    - _Requirements: 2.1, 2.3_

- [ ] 5. Implement local verification (`verify.py`)
  - `verify_signature(public_key, signature, digest)` using Prehashed SHA-256,
    returning False on InvalidSignature, never calling KMS
  - unit tests against a locally generated EC P-256 key (valid + corrupted sig)
  - _Requirements: 4.2, 4.3_

- [ ] 6. Implement the sealer (`sealer.py`)
  - [ ] 6.1 `seal(instance)`: digest -> idempotency check -> sign -> persist;
    no persist on KMS failure
    - _Requirements: 2.3, 3.1, 3.4_
  - [ ] 6.2 `verify(instance)`: return UNSIGNED / TAMPERED / OK per the rules
    - _Requirements: 4.1, 4.4_
  - [ ] 6.3 Tests: seal-then-verify is OK; tampered pixel data -> TAMPERED;
    no ledger entry -> UNSIGNED; KMS failure leaves no entry; double-seal -> one
    entry (Hypothesis round-trip for the OK case)
    - _Requirements: 2.3, 3.4, 4.1, 4.4_

- [ ] 7. Implement the Orthanc client (`orthanc.py`)
  - `get_instance_dicom`, `get_instance_tags`, `get_changes(since, limit)` over
    the REST API with configurable base URL/credentials
  - unit tests against a fake HTTP layer
  - _Requirements: 5.1_

- [ ] 8. Implement the change poller (`poller.py`)
  - poll `/changes`, seal each NewInstance, persist last processed `Seq`,
    resume across restarts
  - tests: ordered processing, replayed change is a no-op, restart resumes from
    stored sequence
  - _Requirements: 5.1, 5.2, 5.3, 5.4_

- [ ] 9. Wire configuration
  - env-driven Orthanc URL/creds, KMS key id, AWS region, ledger path, poll
    interval; secrets from env, not code
  - _Requirements: 2.2, 6.1_
