# Implementation Plan: DICOM MCP Server

## Overview

This plan builds the read-only DICOM MCP server incrementally, foundation first. The pure, property-testable modules (`config.py`, `deid.py`) and the GET-only I/O layer (`clients.py`) come before the `server.py` tool wiring, so every tool is assembled from already-tested pieces. Tests accompany each unit: property-based tests (Hypothesis) cover the nine correctness properties from the design, and example/unit tests cover specific wiring and the three mandatory tests.

The server code lives in the `dicom_mcp` package inside `mcp/`, and the repository `mcp/` directory deliberately has no `mcp/__init__.py`, so `import mcp` resolves to the installed MCP SDK. The implementation language is Python (per the design: MCP Python SDK / FastMCP, pydicom, httpx, numpy, Hypothesis).

## Tasks

- [x] 1. Establish the `dicom_mcp` package layout and dependency manifest
  - Create the `mcp/dicom_mcp/` directory with an empty `mcp/dicom_mcp/__init__.py` so `dicom_mcp` is importable.
  - Do NOT create `mcp/__init__.py`; the repository `mcp/` directory must remain a non-package so the installed SDK imported as `mcp` is not shadowed.
  - Create `mcp/requirements.txt` listing the MCP Python SDK plus every third-party runtime dependency the server imports: the MCP SDK, `httpx`, `numpy`, `pydicom`, and (for tests) `hypothesis` / `pytest`.
  - Create the `mcp/tests/` directory with a package marker suitable for pytest, ensuring it does NOT introduce an `mcp` module that shadows the installed SDK.
  - _Requirements: 1.4, 1.5, 10.1, 10.2, 10.3, 12.1, 12.2_

- [x] 2. Implement environment-driven configuration
  - [x] 2.1 Implement `config.py` (Config, MissingConfigError, load_config)
    - Create `mcp/dicom_mcp/config.py` with a frozen `Config` dataclass (`backend_url`, `orthanc_base_url`, `orthanc_username`, `orthanc_password`), a `MissingConfigError` exception whose message names the missing variable, and `load_config(env: Mapping[str, str] = os.environ) -> Config`.
    - `PHANTOMSCAN_BACKEND_URL` falls back to `http://127.0.0.1:8000` when absent; `PROVENANCE_ORTHANC_BASE_URL` is required; credentials resolve from `PROVENANCE_ORTHANC_USERNAME`/`PROVENANCE_ORTHANC_PASSWORD` with fallback to `ORTHANC_USERNAME`/`ORTHANC_PASSWORD` (PROVENANCE_* wins when both present).
    - When any required variable other than `PHANTOMSCAN_BACKEND_URL` is absent, raise `MissingConfigError` naming that variable. No credential values appear in source.
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.7, 9.8_

  - [x]* 2.2 Write property test for configuration resolution
    - **Property 9: Configuration resolution honors defaults, name precedence, and missing-var naming**
    - **Validates: Requirements 9.2, 9.4, 9.5, 9.8**
    - Tag: `# Feature: dicom-mcp-server, Property 9`; generate env mappings with/without each variable and with both credential names present; min 100 iterations.

- [x] 3. Implement patient de-identification
  - [x] 3.1 Implement `deid.py` (is_patient_field, deidentify)
    - Create `mcp/dicom_mcp/deid.py` with `is_patient_field(keyword) -> bool` (true when the DICOM keyword begins with `Patient`) and `deidentify(tags: Mapping) -> dict` returning a copy with every `Patient*` key removed and all non-patient keys preserved unchanged. Pure function, no I/O.
    - _Requirements: 7.1, 7.2, 3.3_

  - [x]* 3.2 Write property test for the de-identification invariant
    - **Property 1: De-identification removes every patient field**
    - **Validates: Requirements 3.3, 7.1, 7.2**
    - Tag: `# Feature: dicom-mcp-server, Property 1`; generate tag mappings mixing arbitrary non-patient keywords with a random subset of `Patient*` keywords; assert no `Patient*` key remains and non-patient keys are unchanged; min 100 iterations.

- [x] 4. Implement read-only HTTP clients and slice ordering
  - [x] 4.1 Implement `clients.py` GET-only client and error type
    - Create `mcp/dicom_mcp/clients.py` with `HttpError(status_code, url)` and a `GetClient` exposing only a `get(path, *, params=None)` method (holding base URL and optional basic auth); it must expose no `post`/`put`/`delete`/`patch` attribute. `get` raises `HttpError(status_code, url)` on any non-2xx response.
    - _Requirements: 6.1, 6.2, 6.3, 9.6_

  - [x] 4.2 Implement `BackendClient` and `OrthancClient` with slice ordering
    - Add `BackendClient` (`list_scans()` → `GET /scans`; `get_integrity(scan_id)` → `GET /scans/{id}/integrity`) and `OrthancClient` (`series_instance_ids`, `instance_tags`, `instance_pixel_values`, `ordered_instance_ids`) wrapping `GetClient`. Orthanc requests authenticate with the configured basic-auth credentials.
    - `ordered_instance_ids` reads each instance's `ImagePositionPatient`, sorts by the z component ascending (bottom to top), yielding 0-based ordering; `series_instance_ids` surfaces a 404/empty series as a not-found condition.
    - _Requirements: 2.1, 5.1, 6.1, 6.2, 8.1, 8.2, 9.6_

  - [x]* 4.3 Write property test for slice ordering determinism
    - **Property 3: Slice ordering is z-ascending and 0-based**
    - **Validates: Requirements 8.1, 8.2, 3.2, 4.4**
    - Tag: `# Feature: dicom-mcp-server, Property 3`; generate synthetic instances with distinct random z values shuffled before ordering; assert z-ascending order and that index 0 is the bottom slice; min 100 iterations.

  - [x]* 4.4 Write structural read-only unit test for GetClient
    - Assert `GetClient` exposes no `post`/`put`/`delete`/`patch` attribute.
    - _Requirements: 6.3_

- [x] 5. Checkpoint - foundation modules
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 6. Implement HU conversion for slice statistics
  - [ ] 6.1 Implement HU conversion and statistics helper
    - In `clients.py` (or a small helper used by `server.py`), convert stored pixel values to HU with `HU = stored * RescaleSlope + RescaleIntercept`, applying DICOM defaults `RescaleSlope = 1` and `RescaleIntercept = 0` when either tag is absent, and compute `mean_hu`, `std_hu`, `min_hu`, `max_hu`.
    - _Requirements: 4.2, 4.3, 4.6_

  - [ ]* 6.2 Write property test for HU conversion with rescale defaults
    - **Property 4: HU conversion applies rescale with DICOM defaults**
    - **Validates: Requirements 4.2, 4.3, 4.6**
    - Tag: `# Feature: dicom-mcp-server, Property 4`; generate random int16 pixel arrays with random or absent slope/intercept, compare HU array and the four statistics to a NumPy reference; min 100 iterations.

- [ ] 7. Implement the FastMCP server and the four tools
  - [ ] 7.1 Build the FastMCP app and wire configuration/startup
    - Create `mcp/dicom_mcp/server.py` importing `from mcp.server.fastmcp import FastMCP` (the load-bearing line that resolves to the installed SDK), constructing the `FastMCP` app, building clients from `load_config(os.environ)`, and defining `main()` that converts `MissingConfigError` into a `config_missing` error result naming the variable and runs over stdio. Make the module runnable as a script (`if __name__ == "__main__": main()`).
    - _Requirements: 1.1, 1.2, 1.3, 1.7, 9.8_

  - [ ] 7.2 Implement `list_scans` and `verify_scan` tools
    - `list_scans()` returns for each scan the id, name, slice count, and seal status; a non-success Backend status returns a `backend_request_failed` error naming the request. `verify_scan(scan_id)` returns `status`, `checked_slices`, `tampered_slices`; Backend 404 → `scan_not_found`, other non-success → `backend_request_failed`.
    - _Requirements: 2.1, 2.2, 2.3, 5.1, 5.2, 5.3, 5.4, 13.2, 13.3_

  - [ ] 7.3 Implement `read_tags` and `slice_stats` tools
    - `read_tags(scan_id, k)` uses `scan_id` as the Orthanc series id, selects slice `k` via `ordered_instance_ids`, reads tags, applies `deidentify`, and returns the de-identified tags. `slice_stats(scan_id, k)` selects slice `k` by the same ordering, fetches pixel values, and returns the HU statistics from task 6.1. Out-of-range `k` → `slice_index_out_of_range` (checked before any slice read); absent series (including fixture-mode id) → `scan_not_found`.
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 4.1, 4.4, 4.5, 4.7, 7.1, 7.2, 13.2, 13.3_

  - [ ]* 7.4 Write property test for out-of-range slice index
    - **Property 5: Out-of-range slice index produces a slice-index error**
    - **Validates: Requirements 3.4, 4.5**
    - Tag: `# Feature: dicom-mcp-server, Property 5`; generate random slice counts `n` and random `k` outside `[0, n)`; assert both `read_tags` and `slice_stats` return `slice_index_out_of_range` and perform no slice read; min 100 iterations.

  - [ ]* 7.5 Write property test for absent-series scan-not-found
    - **Property 6: An absent series produces a scan-not-found error**
    - **Validates: Requirements 3.5, 3.6, 4.7**
    - Tag: `# Feature: dicom-mcp-server, Property 6`; generate `scan_id`s that the Orthanc fake does not expose; assert `read_tags` and `slice_stats` return `scan_not_found`; min 100 iterations.

  - [ ]* 7.6 Write property test for verify_scan error mapping
    - **Property 7: verify_scan maps Backend status to the correct error kind**
    - **Validates: Requirements 5.2, 5.3, 5.4**
    - Tag: `# Feature: dicom-mcp-server, Property 7`; draw statuses from `{404}` and other non-success codes, plus success responses; assert `scan_not_found` for 404, `backend_request_failed` otherwise, and the seal fields for success; min 100 iterations.

  - [ ]* 7.7 Write property test for list_scans source-derived fields
    - **Property 8: list_scans output carries exactly the source-derived fields**
    - **Validates: Requirements 2.2**
    - Tag: `# Feature: dicom-mcp-server, Property 8`; generate `GET /scans` payloads; assert each returned item contains exactly id, name, slice count, and Seal_Status equal to the source; min 100 iterations.

  - [ ]* 7.8 Write unit tests for tool wiring and tool registration
    - Assert the server registers exactly the four tool names `list_scans`, `read_tags`, `slice_stats`, `verify_scan`; cover `list_scans`/`verify_scan` happy-path and failure branches and Orthanc wiring for `read_tags`/`slice_stats` using synthetic pydicom instances and fake HTTP responses.
    - _Requirements: 1.1, 1.3, 2.1, 2.3, 3.1, 4.1, 5.1_

- [ ] 8. Build test fakes and the three mandatory tests
  - [ ] 8.1 Implement fake HTTP transport and synthetic pydicom fixtures
    - Create reusable test fakes under `mcp/tests/`: a recording fake HTTP transport that captures request method and URL for both Orthanc and the Backend, and helpers that build synthetic in-memory pydicom slices (including `Patient*` tags, `ImagePositionPatient`, `RescaleSlope`, `RescaleIntercept`). No live services.
    - _Requirements: 12.1, 12.3, 12.4_

  - [ ]* 8.2 Write the three mandatory tests
    - (a) No `Patient*` field in any tool output: drive every tool against fakes whose DICOM data includes `Patient*` tags and assert no output key begins with `Patient`. (b) Only GET requests: assert the recorded method set across all four tools is exactly `{"GET"}`. (c) `mcp` resolves to the installed SDK: import the server module and assert `mcp.__file__` lives under `.venv`/site-packages, not the repository `mcp/` directory.
    - _Requirements: 12.5, 12.6, 12.7_

- [ ] 9. Configuration files and registration
  - [ ] 9.1 Add PHANTOMSCAN_BACKEND_URL to .env.example
    - Add the line `PHANTOMSCAN_BACKEND_URL=http://127.0.0.1:8000` to `.env.example`; ensure no credential values are introduced.
    - _Requirements: 9.9, 9.7_

  - [ ] 9.2 Create .kiro/settings/mcp.json
    - Create `.kiro/settings/mcp.json` with a server entry whose `command` references the repository `.venv` Python interpreter and whose `args` reference `mcp/dicom_mcp/server.py`. Any env values defined for the entry are placeholders; the file contains no credential values.
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5_

- [ ] 10. Final checkpoint - full suite
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional (tests) and can be skipped for a faster MVP; the nine property tests map one-to-one to the design's correctness properties and are each tagged and run for a minimum of 100 iterations.
- Each task references specific requirements (granular sub-requirement clauses) for traceability.
- Checkpoints ensure incremental validation after the foundation modules and at the end.
- The package layout (no `mcp/__init__.py`, code in `dicom_mcp`) is the central constraint; task 1 establishes it and mandatory test (c) guards it.
- All data is public research data; tool output states only source-derived values and makes no clinical-accuracy claim (Requirements 13.1–13.3).

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2.1", "3.1"] },
    { "id": 2, "tasks": ["2.2", "3.2", "4.1"] },
    { "id": 3, "tasks": ["4.2", "4.4"] },
    { "id": 4, "tasks": ["4.3"] },
    { "id": 5, "tasks": ["5"] },
    { "id": 6, "tasks": ["6.1"] },
    { "id": 7, "tasks": ["6.2", "7.1"] },
    { "id": 8, "tasks": ["7.2", "7.3"] },
    { "id": 9, "tasks": ["7.4", "7.5", "7.6", "7.7", "7.8"] },
    { "id": 10, "tasks": ["8.1"] },
    { "id": 11, "tasks": ["8.2"] },
    { "id": 12, "tasks": ["9.1", "9.2"] },
    { "id": 13, "tasks": ["10"] }
  ]
}
```
