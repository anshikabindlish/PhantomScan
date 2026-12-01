# Tasks — integrity-api

## Phase 1 — fixtures

- [ ] 1. Set up the `backend/app/` package, config, and test scaffold
  - create `backend/app/` with `__init__.py`; add `backend/tests/`
  - add FastAPI, uvicorn, SimpleITK, pydantic, pydantic-settings, pytest, httpx
    to `backend/requirements.txt`
  - add `config.py` (`Settings`: `frontend_dev_url`, `frontend_prod_url`,
    `fixtures_dir`, `source_mode`)
  - _Requirements: 6.2, 8.1, 8.2_

- [ ] 2. Define response schemas from `api.md` (`schemas.py`)
  - `Status` literal; `ScanListItem`, `Seal`, `Physics`, `Box`, `Ai`,
    `Integrity`, and the internal `IntegrityData` (with `has_mask`)
  - Pydantic v2, `extra="forbid"`, enums as `Literal`
  - _Requirements: 1.1, 2.1, 2.4, 5.1_

- [ ] 3. Define the data-source interface (`sources/base.py`)
  - `ScanSource` ABC: `list_scans`, `get_integrity`, `get_volume_path`,
    `get_mask_path`; `None` means "not found"
  - _Requirements: 5.1, 7.1_

- [ ] 4. SimpleITK NRRD helpers (`nrrd.py`)
  - `write_volume` (int16, z-first = k order bottom-to-top),
    `write_mask` (uint8, copies volume geometry), `read_image`
  - unit tests: dtypes (int16 / uint8), mask geometry equals volume geometry
  - _Requirements: 3.1, 3.3, 4.1, 4.2, 5.2, 5.3, 8.1_

- [ ] 5. Generate the three fixtures (`backend/fixtures/`)
  - [ ] 5.1 Write `generate.py` to synthesize NRRD volumes + masks with the
    helpers; commit the generated `.nrrd` files
    - `scan-signed-ok` (64 slices, no mask), `scan-signed-tampered` (64, mask
      over slices 41-44), `scan-unsigned` (48, mask over the AI box)
    - _Requirements: 1.2, 3.1, 4.1, 4.2_
  - [ ] 5.2 Write `scans.json`: list items + full integrity payloads with
    `has_mask`, internally consistent per status
    - `signed_ok`: empty `tampered_slices`, ai `off`/box null, no mask
    - `signed_tampered`: `tampered_slices == [41,42,43,44]`, physics + ai box
      over that region, mask present
    - `unsigned`: `checked_slices == 0`, physics scores, ai `ok` with box, mask
    - `physics.slice_scores` length equals the scan's slice count; all indices
      0-based and in range
    - _Requirements: 1.2, 1.3, 2.2, 2.3, 2.4, 2.5_

- [ ] 6. Implement `FixtureSource` (`sources/fixture.py`)
  - load `scans.json`; map records to `ScanListItem` / `IntegrityData`; resolve
    `volume.nrrd` / `mask.nrrd` paths; return `None` for unknown scan or absent
    mask
  - unit tests against the committed fixtures
  - _Requirements: 1.1, 1.3, 2.1, 2.6, 3.4, 4.3, 4.4_

- [ ] 7. Implement the routes (`routes.py`)
  - four endpoints calling the injected `ScanSource`; `mask_url` built with
    `request.url_for`; `FileResponse` with `application/x-nrrd`; `None` -> 404
  - _Requirements: 1.1, 2.1, 2.5, 2.6, 3.1, 3.2, 3.4, 4.1, 4.3, 4.4_

- [ ] 8. App factory + CORS wiring (`main.py`)
  - build the app, register routes, inject the source selected by `source_mode`
    (fixture now), add `CORSMiddleware` with dev URL + Vercel URL from env (only
    when set), GET-only
  - _Requirements: 6.1, 6.2_

- [ ] 9. Endpoint tests (pytest + TestClient)
  - `/scans` returns the three statuses; each `slices` matches the NRRD k count
  - integrity shape validates against `api.md`; status/sub-object consistency;
    `slice_scores` length and index ranges
  - `mask_url` null-vs-present; present mask GETs 200 and matches volume geometry
  - volume dtype int16, mask dtype uint8
  - 404s: unknown scan on integrity/volume/mask, mask on a maskless scan
  - CORS: dev origin allowed; with `FRONTEND_PROD_URL` set, Vercel origin allowed
  - _Requirements: 1.1, 1.2, 1.3, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 3.1, 3.3, 3.4,
    4.1, 4.2, 4.3, 4.4, 5.2, 5.3, 6.1_

## Phase 2 — real data (later)

- [ ] 10. Implement `LiveSource` (`sources/live.py`) behind the same interface
  - [ ] 10.1 Seal status from the provenance ledger (reuse provenance-seal
    verify): `signed_ok` / `signed_tampered` / `unsigned`, with
    `tampered_slices` in k order
    - _Requirements: 2.2, 2.3, 5.1_
  - [ ] 10.2 Assemble the volume from Orthanc, sort instances by
    ImagePositionPatient z, write NRRD via `nrrd.write_volume` (cache per scan)
    - _Requirements: 3.1, 3.3, 5.2_
  - [ ] 10.3 Call `ml.analyze(scan_dir)`; map `findings["physics"]` and
    `findings["ai"]` onto the schema unchanged; serve `mask_path` via
    `nrrd.write_mask` in the volume geometry
    - _Requirements: 4.1, 4.2, 7.1, 7.2, 7.3_

- [ ] 11. Switch `source_mode` to `live` via config; add Orthanc/ledger/ML
  settings; confirm the endpoint contract and frontend are unchanged
  - _Requirements: 5.1, 7.1_
