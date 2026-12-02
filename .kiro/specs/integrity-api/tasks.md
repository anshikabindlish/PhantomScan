# Tasks — integrity-api

## Phase 1 — fixtures

- [x] 1. Set up the `backend/app/` package, config, and test scaffold
  - create `backend/app/` with `__init__.py`; add `backend/tests/`
  - add FastAPI, uvicorn, SimpleITK, pydantic, pydantic-settings, pytest, httpx
    to `backend/requirements.txt`
  - add `config.py` (`Settings`: `frontend_dev_url`, `frontend_prod_url`,
    `fixtures_dir`, `source_mode`)
  - _Requirements: 6.2, 9.1_

- [x] 2. Define response schemas from `api.md` (`schemas.py`)
  - `Status` literal; `ScanListItem`, `Seal`, `Physics`, `Box`, `Ai`,
    `Integrity`, and the internal `IntegrityData` (with `has_mask`)
  - Pydantic v2, `extra="forbid"`, enums as `Literal`
  - _Requirements: 1.1, 2.1, 2.4, 5.1_

- [x] 3. Define the data-source interface (`sources/base.py`)
  - `ScanSource` ABC: `list_scans`, `get_integrity`, `get_volume_path`,
    `get_mask_path`; `None` means "not found"
  - _Requirements: 5.1, 7.1_

- [x] 4. SimpleITK NRRD helpers (`nrrd.py`)
  - `write_volume` (int16, z-first = k order bottom-to-top),
    `write_mask` (uint8, copies volume geometry), `read_image`
  - unit tests: dtypes (int16 / uint8), mask geometry equals volume geometry
  - _Requirements: 3.1, 3.3, 4.1, 4.2, 5.2, 5.3, 9.1_

- [x] 5. Generate the three fixtures (`backend/fixtures/`)
  - [x] 5.1 Write `generate.py` to synthesize NRRD volumes + masks with the
    helpers; commit the generated `.nrrd` files
    - `scan-signed-ok` (64 slices, no mask), `scan-signed-tampered` (64, mask
      over slices 41-44), `scan-unsigned` (48, mask over the AI box)
    - _Requirements: 1.2, 3.1, 4.1, 4.2_
  - [x] 5.2 Write `scans.json`: list items + full integrity payloads with
    `has_mask`, internally consistent per status
    - `signed_ok`: empty `tampered_slices`, ai `off`/box null, no mask
    - `signed_tampered`: `tampered_slices == [41,42,43,44]`, physics + ai box
      over that region, mask present
    - `unsigned`: `checked_slices == 0`, physics scores, ai `ok` with box, mask
    - `physics.slice_scores` length equals the scan's slice count; all indices
      0-based and in range
    - no patient name / patient ID / date-of-birth fields in any record
    - `report` produced by `build_report`, ending with the safety notice
    - _Requirements: 1.2, 1.3, 2.2, 2.3, 2.4, 2.5, 8.1, 8.2, 8.3_

- [x] 6. Implement the report builder (`report.py`)
  - `build_report(data)` composes the `report` string from `status`, `seal`,
    `physics`, `ai` only; no diagnosis/treatment/finding not in the payload;
    always ends with "Research demo. Not for clinical use."
  - unit tests: notice present; indices named in the text come from
    `tampered_slices`/`suspicious_slices`; `off`/clean scan says so
  - _Requirements: 8.1, 8.2_

- [x] 7. Implement `FixtureSource` (`sources/fixture.py`)
  - load `scans.json`; map records to `ScanListItem` / `IntegrityData`; resolve
    `volume.nrrd` / `mask.nrrd` paths; return `None` for unknown scan or absent
    mask
  - unit tests against the committed fixtures
  - _Requirements: 1.1, 1.3, 2.1, 2.6, 3.4, 4.3, 4.4_

- [x] 8. Implement the routes (`routes.py`)
  - four endpoints calling the injected `ScanSource`; `mask_url` built with
    `request.url_for`; `FileResponse` with `application/x-nrrd`; `None` -> 404
  - _Requirements: 1.1, 2.1, 2.5, 2.6, 3.1, 3.2, 3.4, 4.1, 4.3, 4.4_

- [x] 9. App factory + CORS wiring (`main.py`)
  - build the app, register routes, inject the source selected by `source_mode`
    (fixture now), add `CORSMiddleware` with dev URL + Vercel URL from env (only
    when set), GET-only
  - _Requirements: 6.1, 6.2_

- [x] 10. Endpoint tests (pytest + TestClient)
  - `/scans` returns the three statuses; each `slices` matches the NRRD k count
  - integrity shape validates against `api.md`; status/sub-object consistency;
    `slice_scores` length and index ranges
  - `mask_url` null-vs-present; present mask GETs 200 and matches volume geometry
  - volume dtype int16, mask dtype uint8
  - 404s: unknown scan on integrity/volume/mask, mask on a maskless scan
  - CORS: dev origin allowed; with `FRONTEND_PROD_URL` set, Vercel origin allowed
  - medical safety: every `report` ends with "Research demo. Not for clinical
    use." and names only in-payload indices; no PHI field in any response body
  - _Requirements: 1.1, 1.2, 1.3, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 3.1, 3.3, 3.4,
    4.1, 4.2, 4.3, 4.4, 5.2, 5.3, 6.1, 8.1, 8.2, 8.3_

## Phase 2 — real data (later)

- [x] 11. Implement `LiveSource` (`sources/live.py`) behind the same interface
  - [x] 11.1 Seal status from the provenance ledger (reuse provenance-seal
    verify): `signed_ok` / `signed_tampered` / `unsigned`, with
    `tampered_slices` in k order
    - _Requirements: 2.2, 2.3, 5.1_
  - [x] 11.2 Assemble the volume from Orthanc, sort instances by
    ImagePositionPatient z, write NRRD via `nrrd.write_volume` (cache per scan);
    read only geometry/identifier tags, ignore PHI tags
    - _Requirements: 3.1, 3.3, 5.2, 8.3_
  - [x] 11.3 Call `ml.analyze(scan_dir)`; map `findings["physics"]` and
    `findings["ai"]` onto the schema unchanged; build `report` via
    `build_report`; serve `mask_path` via `nrrd.write_mask` in the volume
    geometry
    - _Requirements: 4.1, 4.2, 7.1, 7.2, 7.3, 8.1_

- [x] 12. Switch `source_mode` to `live` via config; add Orthanc/ledger/ML
  settings; confirm the endpoint contract and frontend are unchanged
  - _Requirements: 5.1, 7.1_

## Phase 3 — plain-English report via Bedrock

- [x] 13. Add Bedrock settings, the system prompt, and `.env.example`
  - add `bedrock_model_id: str | None` (env `BEDROCK_MODEL_ID`) and
    `aws_region: str` (env `AWS_REGION`) to `config.Settings`
  - create `backend/prompts/report_system.txt` with the exact system-prompt text
  - add `BEDROCK_MODEL_ID` (placeholder) to `.env.example`
  - _Requirements: 10.2, 10.3_

- [x] 14. Implement the Bedrock report path (`report_llm.py`)
  - `generate_report(data, settings, client_factory=_default_client)`: build the
    findings JSON (`status`, `seal`, `physics`, `ai` only), read the system
    prompt, call the `bedrock-runtime` Converse API with the model id and region
    from settings, return 3–5 plain-English sentences
  - accept the reply only when it ends with "Research demo. Not for clinical
    use."; on missing config, any exception, or a rejected reply, return
    `build_report(data)`; never raise to the caller
  - cache the final `report` per scan under `backend/cache/<scan_id>/report.txt`
    so Bedrock is called at most once per scan
  - unit tests with a stubbed `bedrock-runtime` client only (no real AWS): happy
    path returns the model text; bad ending falls back to the template; raised
    client error falls back; unset model id skips Bedrock; second call hits the
    cache and does not re-invoke the client; the findings JSON carries no PHI
  - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.9_

- [x] 15. Wire `LiveSource` to `generate_report`; keep FixtureSource on fixtures
  - `LiveSource` builds its `report` via `generate_report(data, settings)`
    instead of `build_report` directly; pass the `Settings` into `LiveSource`
  - confirm `FixtureSource` still serves the fixture `report` and never calls
    Bedrock (fixture-mode tests stay green with no AWS)
  - _Requirements: 10.5, 10.6, 10.8_

- [x] 16. Key the report cache by findings hash; recompute the seal every request
  - key the report cache by a SHA-256 of the canonical findings JSON (`status`,
    `seal`, `physics`, `ai`) under `backend/cache/<scan_id>/report-<hash12>.txt`,
    so a changed seal result regenerates the report while identical requests
    still hit the cache
  - recompute the seal status in `LiveSource.get_integrity` on every call;
    never serve it from a stale per-process cache
  - unit test: same scan, findings change from `signed_ok` to `signed_tampered`
    with slices `[42]`; the second report is regenerated, mentions slice 42, and
    the stub Bedrock client is called twice
  - _Requirements: 10.7_
