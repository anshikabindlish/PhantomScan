# Requirements — provenance-seal

## Overview

The provenance-seal feature implements Track 1 of PhantomScan: sealing CT slices
at storage time and verifying them when opened. When a DICOM instance (one CT
slice) is stored in Orthanc, the backend seals it by computing a digest, signing
that digest with AWS KMS, and recording the result in a ledger. Verification
recomputes the digest and checks the signature locally against a cached KMS
public key, so it never breaks the pixel data trust chain and does not call KMS
on every read.

Owner: Anshika (`backend/`). Follows `.kiro/steering/`.

## Glossary

- **Slice / instance** — one DICOM SOP Instance, identified by SOPInstanceUID.
- **Seal** — the ledger record that binds a slice's content to a KMS signature.
- **Ledger** — the store of seal records (SQLite now, behind an interface).

## Requirements

### 1. Digest computation

**User story:** As a hospital security team, I want each slice bound to a
reproducible digest so that any change to its pixel data or identity is
detectable.

**Acceptance criteria:**

1. WHEN the backend seals a slice THEN it SHALL compute a SHA-256 digest over the
   concatenation of, in this fixed order: the raw PixelData bytes, the
   StudyInstanceUID, the SeriesInstanceUID, the SOPInstanceUID, and the
   InstanceNumber.
2. The digest computation SHALL be deterministic: the same inputs always produce
   the same digest.
3. The byte encoding used to join the UID and InstanceNumber fields into the
   digest input SHALL be fixed and documented, so sealing and verification agree.
4. IF a required DICOM field (PixelData, StudyInstanceUID, SeriesInstanceUID,
   SOPInstanceUID, InstanceNumber) is absent THEN the backend SHALL raise a
   clear error and SHALL NOT write a partial ledger entry.

### 2. Signing with AWS KMS

**User story:** As a hospital security team, I want each digest signed by a key
we control so that tampering cannot be re-sealed without the signing key.

**Acceptance criteria:**

1. WHEN a digest is computed THEN the backend SHALL sign it with AWS KMS using an
   asymmetric ECC_NIST_P256 key, SigningAlgorithm ECDSA_SHA_256, and MessageType
   DIGEST.
2. The KMS key id used to sign SHALL be recorded with the seal.
3. IF the KMS sign call fails THEN the backend SHALL NOT write a ledger entry for
   that slice and SHALL surface the error for retry.

### 3. Ledger persistence

**User story:** As a developer, I want seals stored behind an interface so that
the store can move from SQLite to S3 or DynamoDB later without touching sealing
logic.

**Acceptance criteria:**

1. WHEN a slice is signed THEN the backend SHALL persist a record containing:
   sop_uid, series_uid, study_uid, instance_number, digest, signature, key_id,
   signed_at.
2. The ledger SHALL be accessed through an interface (abstract base) with a
   SQLite implementation as the current default.
3. The ledger interface SHALL NOT expose SQLite-specific types or calls to its
   callers.
4. WHEN the same slice (same SOPInstanceUID) is sealed more than once THEN the
   ledger SHALL NOT contain duplicate entries for it (idempotent by SOPInstanceUID).

### 4. Verification

**User story:** As a radiologist, I want a slice verified when I open it so that
I know whether to trust the image.

**Acceptance criteria:**

1. WHEN a slice is verified THEN the backend SHALL recompute the digest from the
   slice's current content using the same procedure as sealing.
2. WHEN verifying THEN the backend SHALL check the signature using the KMS public
   key cached locally via the cryptography library, WITHOUT calling KMS.
3. The public key SHALL be fetched from KMS once per key id and cached for reuse.
4. Verification SHALL return one of exactly three per-slice results:
   - `ok` — a ledger entry exists and both digest and signature match.
   - `tampered` — a ledger entry exists but the recomputed digest does not match
     the stored digest, OR the signature does not verify against the public key.
   - `unsigned` — no ledger entry exists for the slice.

### 5. Watching Orthanc for new slices

**User story:** As an operator, I want new slices sealed automatically so that
coverage does not depend on manual action.

**Acceptance criteria:**

1. The backend SHALL discover newly stored instances by polling the Orthanc REST
   `/changes` endpoint.
2. WHEN a new-instance change is seen THEN the backend SHALL seal that instance.
3. Polling SHALL track the last processed change sequence so that it does not
   reprocess or miss changes across restarts.
4. Sealing triggered by polling SHALL be idempotent (see 3.4), so a replayed
   change does not create duplicates.

### 6. Tooling and constraints

**Acceptance criteria:**

1. The implementation SHALL use Python with pydicom, boto3, and cryptography.
2. Tests SHALL use pytest and Hypothesis.
3. No application code outside `backend/` is required by this feature.
