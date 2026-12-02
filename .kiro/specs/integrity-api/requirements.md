# Requirements — integrity-api

## Overview

The integrity-api feature is the FastAPI service in `backend/` that the frontend
reads from. It implements every endpoint in `.kiro/steering/api.md`: a scan
list, a per-scan integrity report, and two NRRD volume downloads (the CT volume
and the suspicious-voxel mask). The contract in `.kiro/steering/api.md` is
authoritative; this service matches those paths, response shapes, and ordering
rules exactly.

The feature ships in two phases:

- **Phase 1 (now):** every endpoint returns realistic fixture data from
  `backend/fixtures/`, so the frontend can be built and demoed against a stable
  contract without Orthanc, the ledger, or the ML model being ready. Fixtures
  cover one scan of each status: `signed_ok`, `signed_tampered` (slices 41-44),
  and `unsigned` (with physics scores, an AI box, and a mask).
- **Phase 2 (later):** the fixture data source is replaced by real data from
  Orthanc (volume assembly), the provenance ledger (seal status), and
  `ml.analyze()` (physics + AI). The endpoint contract does not change between
  phases.

Owner: Anshika (`backend/`). Follows `.kiro/steering/`, including the
`medical-safety` rules: public datasets only, PHI stripped, the "Research demo.
Not for clinical use." notice present, and the AI `report` restricted to
findings present in the input.

## Glossary

- **Scan** — one CT study the frontend can open, identified by a string `id`.
- **Slice index k** — 0-based slice position, slices sorted by
  ImagePositionPatient z, bottom to top. The whole app uses this one order.
- **Voxel index (i, j, k)** — indices into the volume array; boxes and masks are
  expressed in these indices.
- **NRRD** — the on-the-wire volume format, built with SimpleITK.
- **Fixture** — seed data under `backend/fixtures/` that backs Phase 1 responses.

## Requirements

### 1. Scan list

**User story:** As a radiologist, I want a list of scans with their integrity
status so that I can pick one to open and see at a glance which are suspect.

**Acceptance criteria:**

1. WHEN the frontend calls `GET /scans` THEN the service SHALL return a JSON
   array whose items match the `GET /scans` shape in `.kiro/steering/api.md`
   exactly. The contract is defined there and is not restated here.
2. The list SHALL include at least one scan of each of the three statuses in
   Phase 1.
3. `slices` SHALL equal the number of slices (k positions) in that scan's volume.

### 2. Integrity report

**User story:** As a radiologist, I want a single integrity report per scan so
that I can see the seal result, physics signal, AI finding, and a readable
summary together.

**Acceptance criteria:**

1. WHEN the frontend calls `GET /scans/{id}/integrity` THEN the service SHALL
   return a JSON object matching the integrity shape in `.kiro/steering/api.md`
   exactly (field names, nesting, and enums). The contract is defined there and
   is not restated here.
2. `seal.tampered_slices`, `physics.suspicious_slices`, and the `ai.box` indices
   SHALL be expressed in the 0-based k / voxel-index order defined in `api.md`.
3. The top-level `status` SHALL be consistent with the sub-objects: a
   `signed_tampered` scan SHALL have a non-empty `seal.tampered_slices`; a
   `signed_ok` scan SHALL have an empty `seal.tampered_slices`.
4. `ai.box` SHALL be null WHEN `ai.status` is `off` or no region is localized,
   and otherwise an object with `i0,j0,k0,i1,j1,k1` (int) describing a voxel-index
   bounding box.
5. `mask_url` SHALL be null WHEN no mask exists for the scan, and otherwise a URL
   the frontend can GET to retrieve `mask.nrrd` for that scan.
6. WHEN `{id}` does not identify a known scan THEN the service SHALL return HTTP
   404.

### 3. Volume download

**User story:** As the frontend volume viewer, I want the CT volume as an NRRD
file so that I can render it with VTK.js in the same geometry the report refers
to.

**Acceptance criteria:**

1. WHEN the frontend calls `GET /scans/{id}/volume.nrrd` THEN the service SHALL
   return an NRRD file carrying the CT volume in Hounsfield units as int16.
2. The response SHALL use an NRRD content type and SHALL stream the file bytes.
3. The volume's slices SHALL be ordered by ImagePositionPatient z (bottom to
   top), so voxel index k matches the k used in the integrity report.
4. WHEN `{id}` does not identify a known scan THEN the service SHALL return HTTP
   404.

### 4. Mask download

**User story:** As the frontend overlay, I want the suspicious-voxel mask as an
NRRD file in the same geometry as the volume so that I can overlay it without
resampling.

**Acceptance criteria:**

1. WHEN the frontend calls `GET /scans/{id}/mask.nrrd` THEN the service SHALL
   return an NRRD file carrying a uint8 mask where 1 marks a suspicious voxel.
2. The mask SHALL have the same size, spacing, origin, and direction as that
   scan's volume.
3. WHEN the scan has no mask (e.g. `mask_url` is null for it) THEN the service
   SHALL return HTTP 404.
4. WHEN `{id}` does not identify a known scan THEN the service SHALL return HTTP
   404.

### 5. Contract and ordering guarantees

**User story:** As a frontend developer, I want the Phase 1 responses to be
byte-compatible with the Phase 2 responses so that the UI I build now keeps
working when real data lands.

**Acceptance criteria:**

1. The response shapes SHALL match `.kiro/steering/api.md` exactly in both
   phases; Phase 2 SHALL change the data source, not the contract.
2. The 0-based, ImagePositionPatient-z slice order SHALL be the single order
   used by the scan list, the integrity report, the volume, and the mask.
3. Box and mask indices SHALL be voxel indices (i, j, k) into the volume array.

### 6. CORS

**User story:** As a frontend developer, I want the browser app to call this API
from its dev server and its deployed URL so that it works in both environments.

**Acceptance criteria:**

1. The service SHALL allow cross-origin requests from the frontend dev URL and
   from a Vercel URL supplied via an environment variable.
2. The allowed origins SHALL come from configuration (env), not hard-coded
   deployment URLs in source.

### 7. ML integration boundary (Phase 2)

**User story:** As the ML owner, I want a single, stable entry point the backend
calls so that physics and AI results flow into the same report shape.

**Acceptance criteria:**

1. The service SHALL obtain physics and AI findings in Phase 2 by calling
   `analyze(scan_dir: str) -> (findings: dict, mask_path: str)` in `ml/`.
2. `findings` SHALL carry the `physics` and `ai` keys exactly as defined in
   `api.md`, and the service SHALL map them into the integrity response
   unchanged in meaning.
3. The mask returned at `mask_path` SHALL be served by the mask endpoint.

### 8. Medical safety

**User story:** As a user of a research demo, I want every response to be honest
about what it is and to state only what the data shows, so that nothing here is
mistaken for a clinical diagnosis.

**Acceptance criteria:**

1. The integrity `report` string SHALL be derived only from the fields present
   in that scan's integrity payload (`seal`, `physics`, `ai`, `status`). It
   SHALL NOT contain a diagnosis, a treatment recommendation, or any finding
   absent from those fields.
2. The integrity `report` SHALL carry the exact notice "Research demo. Not for
   clinical use." so that any screen rendering the report shows it.
3. The service SHALL NOT include patient name, patient ID, or date of birth in
   any response. In Phase 2, these fields SHALL be stripped or ignored when
   reading DICOM from Orthanc; fixtures SHALL contain no such fields.
4. The service SHALL NOT claim clinical accuracy. Any model metric surfaced
   SHALL be reported with the test set it came from.

### 9. Tooling and constraints

**Acceptance criteria:**

1. The implementation SHALL use Python 3.11 with FastAPI and SimpleITK; NRRD
   volumes SHALL be built with SimpleITK.
2. Tests SHALL use pytest with FastAPI's test client.
3. No application code outside `backend/` is required by Phase 1. The Phase 2 ML
   call targets `ml.analyze` owned by `ml/`.

### 10. Plain-English report via Amazon Bedrock

**User story:** As a radiologist, I want the integrity `report` written in clear,
natural English so that I can read the seal, physics, and AI findings as a short
summary instead of a terse template.

**Acceptance criteria:**

1. The service SHALL offer a Bedrock-backed report path that sends the scan's
   findings JSON (`seal`, `physics`, `ai`, and the top-level `status`) to Amazon
   Bedrock through the `boto3` `bedrock-runtime` Converse API and returns the
   model's reply as the `report`.
2. The model SHALL be addressed by the model id in the `BEDROCK_MODEL_ID`
   environment variable, in the AWS region from `AWS_REGION`; neither SHALL be
   hard-coded in source.
3. The Converse call SHALL use the system prompt in
   `backend/prompts/report_system.txt` and SHALL ask for 3 to 5 short
   plain-English sentences for a radiologist.
4. The Bedrock reply SHALL be used only when it ends with the exact notice
   "Research demo. Not for clinical use."; a reply that does not end with that
   notice SHALL be rejected.
5. WHEN Bedrock is not configured (no `BEDROCK_MODEL_ID`), the call fails, or the
   reply is rejected per criterion 4, THEN the service SHALL fall back to the
   template `report` built by `build_report` from the same JSON. The service
   SHALL never fail a request because of the Bedrock path.
6. The Bedrock report SHALL obey the `medical-safety` rules exactly as the
   template does: derived only from the fields present in the payload, no
   diagnosis or treatment advice, no finding absent from those fields, no
   clinical-accuracy claim, and always ending with the safety notice. The system
   prompt SHALL encode these constraints.
7. The service SHALL cache the final `report` per scan under `backend/cache/`
   keyed by a SHA-256 of the canonical findings JSON sent to Bedrock (`status`,
   `seal`, `physics`, `ai`), e.g. `backend/cache/<scan_id>/report-<hash12>.txt`,
   so identical requests are served from cache while a changed seal result
   produces a new report. The seal status itself SHALL be recomputed on every
   `/integrity` request and SHALL NOT be served from a stale cache.
8. Fixture mode SHALL keep the fixture reports and SHALL NOT call Bedrock.
9. Tests SHALL exercise the Bedrock path with a stubbed `bedrock-runtime` client
   only and SHALL NOT call real AWS.
