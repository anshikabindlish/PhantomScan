# Implementation Plan: viewer-frontend

## Overview

Build the PhantomScan viewer as a Next.js 14 (App Router) + TypeScript application inside `frontend/`. The plan follows the three-phase design: Phase A (all pages against mock API), Phase B (VTK.js viewer), Phase C (real API wiring, error states, Vercel deployment). Each task builds directly on the previous ones and ends with everything wired together.

## Tasks

- [x] 1. Initialise Next.js project and shared TypeScript types
  - Run `npx create-next-app@latest` with App Router, TypeScript, and Tailwind CSS inside `frontend/`.
  - Enable `strict: true` in `tsconfig.json`.
  - Create `frontend/types/api.ts` with all six interfaces and the `ScanStatus` union: `Scan`, `IntegrityReport`, `SealResult`, `PhysicsResult`, `AIResult`, `BoundingBox`.
  - Create `frontend/.env.local.example` with `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_USE_MOCK` entries.
  - _Requirements: 1.1, 1.2, 1.6, 10.1_

- [ ] 2. Implement the typed API client and mock API
  - [ ] 2.1 Create `frontend/lib/api.ts` with `listScans`, `getIntegrity`, `volumeUrl`, `maskUrl`, and `ApiError`; throw a configuration error at module load if `NEXT_PUBLIC_API_URL` is unset.
    - Re-export all types from `frontend/types/api.ts`.
    - _Requirements: 1.3, 1.4, 1.5, 1.7_

  - [ ] 2.2 Create `frontend/lib/mockApi.ts` with the same four function signatures returning hard-coded data: `scan-ok` (`signed_ok`, 150 slices), `scan-tampered` (`signed_tampered`, 200 slices, `tampered_slices: [42, 87]`, `suspicious_slices: [41, 43, 86, 88]`, `ai.box` populated), `scan-unsigned` (`unsigned`, 120 slices).
    - _Requirements: 2.1, 2.2, 2.3_

  - [ ] 2.3 Create `frontend/lib/client.ts` that re-exports `listScans`, `getIntegrity`, `volumeUrl`, `maskUrl` from `mockApi.ts` when `NEXT_PUBLIC_USE_MOCK === 'true'`, and from `api.ts` otherwise.
    - _Requirements: 2.4_

  - [ ]* 2.4 Write property tests for API client URL construction (Property 1) and decoder round-trips (Properties 2 and 3)
    - **Property 1: API client URL construction** — for any non-empty scan ID, `volumeUrl` and `maskUrl` return strings prefixed with `NEXT_PUBLIC_API_URL` and containing the scan ID.
    - **Property 2: Scan list decoder round-trip** — serialise/deserialise a generated `Scan[]` and assert deep-equality.
    - **Property 3: IntegrityReport decoder round-trip** — serialise/deserialise a generated `IntegrityReport` and assert deep-equality.
    - **Validates: Requirements 1.3, 1.4, 1.5**

- [ ] 3. Build shared UI components: SafetyBanner, StatusBadge, ErrorMessage
  - [ ] 3.1 Create `frontend/components/SafetyBanner.tsx` as a fixed-top banner with text "Research demo. Not for clinical use." using `bg-gray-900 text-white` (contrast ≈ 16:1).
    - _Requirements: 3.1, 3.2, 3.3_

  - [ ] 3.2 Create `frontend/components/StatusBadge.tsx` mapping `ScanStatus` to label and Tailwind colour classes (green/red/amber).
    - _Requirements: 4.3, 6.1_

  - [ ] 3.3 Create `frontend/components/ErrorMessage.tsx` that accepts an `Error` and an `onRetry` callback; display "Error [status]: [text]" for `ApiError` instances and "Unable to reach the server. Check your connection." for network errors; render a Retry button that calls `onRetry`.
    - _Requirements: 9.2, 9.3, 9.4_

  - [ ]* 3.4 Write property test for StatusBadge mapping exhaustiveness (Property 4)
    - **Property 4: StatusBadge mapping exhaustiveness** — for every `ScanStatus` value, the badge renders a non-empty label and colour class matching the defined mapping.
    - **Validates: Requirements 4.3, 6.1**

  - [ ]* 3.5 Write example test for SafetyBanner: assert fixed CSS position and exact text
    - **Validates: Requirements 3.1, 3.2, 3.3**

  - [ ]* 3.6 Write property test for HTTP error display (Property 15)
    - **Property 15: HTTP error display** — for any HTTP status code outside 200–299, the `ErrorMessage` component renders a string containing that numeric code.
    - **Validates: Requirements 9.2**

- [ ] 4. Checkpoint — Ensure all tests pass, ask the user if questions arise.
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 5. Build custom data-fetching hooks
  - [ ] 5.1 Create `frontend/hooks/useScans.ts` calling `listScans()` on mount, exposing `{ scans, loading, error, retry }`.
    - _Requirements: 4.1, 4.5, 4.6, 9.1, 9.4_

  - [ ] 5.2 Create `frontend/hooks/useIntegrity.ts` calling `getIntegrity(id)` on mount and on `id` change, exposing `{ report, loading, error, retry }`.
    - _Requirements: 5.2, 5.3, 5.4, 9.1, 9.4_

  - [ ]* 5.3 Write example tests for retry behaviour: calling `retry()` after a failed fetch invokes the API function again.
    - **Validates: Requirements 9.4**

- [ ] 6. Build the root layout and scan list page (Phase A)
  - [ ] 6.1 Update `frontend/app/layout.tsx` to render `<SafetyBanner />` above `{children}`, adding top padding so content is not hidden beneath the banner.
    - _Requirements: 3.1, 3.2_

  - [ ] 6.2 Create `frontend/components/ScanRow.tsx` displaying scan `name`, `slices` count, and `<StatusBadge status={scan.status} />`; wrap in a clickable element that navigates to `/scans/[id]`.
    - _Requirements: 4.2, 4.4_

  - [ ] 6.3 Create `frontend/app/page.tsx` that uses `useScans()` to render a loading skeleton while fetching, an `<ErrorMessage>` on failure, or one `<ScanRow>` per scan on success.
    - _Requirements: 4.1, 4.2, 4.5, 4.6_

  - [ ]* 6.4 Write property test for scan list row count (Property 5)
    - **Property 5: Scan list renders one row per scan** — for any non-empty `Scan[]`, the list page renders exactly one `<ScanRow>` per scan.
    - **Validates: Requirements 4.1, 4.2**

  - [ ]* 6.5 Write example test for scan row click navigation: clicking a row calls `router.push('/scans/[id]')`.
    - **Validates: Requirements 4.4**

- [ ] 7. Build the SliceBar component
  - [ ] 7.1 Create `frontend/components/SliceBar.tsx` with props `{ sliceCount, tamperedSlices, suspiciousSlices, activeIndex, onSelect }`; render `sliceCount` tick `<button>` elements in a horizontally scrollable flex container; apply red to tampered indices, amber to suspicious-only indices, neutral grey otherwise; mark the active tick with a distinct style.
    - _Requirements: 6.4, 6.5, 6.6, 6.7_

  - [ ]* 7.2 Write property test for SliceBar tick count (Property 6)
    - **Property 6: SliceBar tick count equals slice count** — for any integer N > 0, `<SliceBar sliceCount={N}>` renders exactly N ticks.
    - **Validates: Requirements 6.4**

  - [ ]* 7.3 Write property test for SliceBar colouring priority (Property 7)
    - **Property 7: SliceBar colouring priority** — for any combination of `tamperedSlices` and `suspiciousSlices`, each tick carries red (tampered), amber (suspicious-only), or neutral, with no tick holding both colour classes.
    - **Validates: Requirements 6.5, 6.6**

  - [ ]* 7.4 Write property test for SliceBar click callback (Property 8)
    - **Property 8: SliceBar click sets active index** — clicking the tick at index k calls `onSelect(k)` for any valid k.
    - **Validates: Requirements 6.7**

- [ ] 8. Build the left panel
  - [ ] 8.1 Create `frontend/components/LeftPanel.tsx` that accepts an `IntegrityReport` and renders: `<StatusBadge>`, labelled `seal.checked_slices` count, the tampered slice index list (only when `status === 'signed_tampered'`), and `<SliceBar>` wired to the active slice state via props `activeIndex` and `onSelect`.
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_

  - [ ]* 8.2 Write property test for left panel tampered slice list completeness (Property 9)
    - **Property 9: Left panel tampered slice list completeness** — for any `IntegrityReport` with `status === 'signed_tampered'`, every index in `seal.tampered_slices` appears in the rendered panel text.
    - **Validates: Requirements 6.3**

- [ ] 9. Build the physics chart and right panel
  - [ ] 9.1 Install Recharts (`npm install recharts`) and create `frontend/components/PhysicsChart.tsx` rendering `physics.slice_scores` as a `<LineChart>` with slice index on x and score on y; use `<ReferenceDot>` to highlight indices in `physics.suspicious_slices` with an amber dot.
    - _Requirements: 8.1, 8.2_

  - [ ] 9.2 Create `frontend/components/RightPanel.tsx` that renders `<PhysicsChart>`, `ai.status` as a labelled field, `ai.score.toFixed(2)` as a numeric value, the bounding box coordinates when `ai.box` is non-null, and `report` as plain text.
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7_

  - [ ]* 9.3 Write property test for physics chart data fidelity (Property 10)
    - **Property 10: Physics chart data fidelity** — for any `PhysicsResult`, the chart data has exactly `slice_scores.length` entries with matching y-values.
    - **Validates: Requirements 8.1**

  - [ ]* 9.4 Write property test for physics chart suspicious highlight fidelity (Property 11)
    - **Property 11: Physics chart suspicious highlight fidelity** — for any `PhysicsResult`, every index in `suspicious_slices` is highlighted and no other index is.
    - **Validates: Requirements 8.2**

  - [ ]* 9.5 Write property test for AI score formatting (Property 12)
    - **Property 12: AI score formatting** — for any finite float s, the right panel displays `s.toFixed(2)`.
    - **Validates: Requirements 8.4**

  - [ ]* 9.6 Write property test for bounding box display completeness (Property 13)
    - **Property 13: Bounding box display completeness** — for any non-null `BoundingBox`, all six coordinate values appear in the rendered panel.
    - **Validates: Requirements 8.5**

  - [ ]* 9.7 Write property test for report text round-trip (Property 14)
    - **Property 14: Report text round-trip** — for any `report` string, the right panel renders that exact string with no truncation or transformation.
    - **Validates: Requirements 8.6**

- [ ] 10. Checkpoint — Ensure all tests pass, ask the user if questions arise.
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 11. Wire the scan detail page (Phase A complete)
  - [ ] 11.1 Create `frontend/components/CentrePanel.tsx` as a Phase A placeholder that displays a "3D Viewer — Phase B" message and accepts `activeSliceIndex` and `onSliceChange` props for future wiring.
    - _Requirements: 5.1, 5.3_

  - [ ] 11.2 Create `frontend/app/scans/[id]/page.tsx` that reads `params.id`, calls `useIntegrity(id)`, and renders the three-column layout: `<LeftPanel>` with `activeSliceIndex` state, `<CentrePanel>`, and `<RightPanel>`. Show per-panel skeletons while loading and `<ErrorMessage>` on failure. Display the scan name as the page heading.
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_

- [ ] 12. Implement the VTK.js volume viewer and slice views (Phase B)
  - [ ] 12.1 Install `@kitware/vtk.js` and create `frontend/components/VolumeViewer.tsx` that fetches the NRRD volume from `volumeUrl(id)` via `vtkHttpDataSetReader`, builds a `vtkVolumeMapper` + `vtkVolume` pipeline, applies W:400 L:40 window/level defaults, and shows a loading indicator while fetching or an error message on failure.
    - _Requirements: 7.1, 7.5, 7.6, 7.7_

  - [ ] 12.2 Add mask overlay to `VolumeViewer`: when `IntegrityReport.mask_url` is non-null, load a second `vtkImageData` for the mask and render voxels with value 1 as red at opacity 0.4. Use voxel indexing with k as the axial (z) direction, 0-based, sorted bottom-to-top.
    - _Requirements: 7.2, 7.8_

  - [ ] 12.3 Create `frontend/components/SliceViewers.tsx` with three `vtkImageSlice` actors using `vtkImageMapper`: axial (`SlicingMode.K`, driven by `activeSliceIndex`), coronal (`SlicingMode.J`, fixed to mid-slice), sagittal (`SlicingMode.I`, fixed to mid-slice). Update the axial mapper's `setKSlice` whenever `activeSliceIndex` changes.
    - _Requirements: 7.3, 7.4_

  - [ ] 12.4 Wire `VolumeViewer` and `SliceViewers` into `CentrePanel.tsx`, removing the Phase A placeholder.
    - _Requirements: 5.1, 7.1, 7.3_

- [ ] 13. Checkpoint — Ensure all tests pass, ask the user if questions arise.
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 14. Add Vercel deployment configuration and CI smoke checks (Phase C)
  - [ ] 14.1 Create `frontend/vercel.json` documenting the `NEXT_PUBLIC_API_URL` environment variable reference (`@phantomscan-api-url`) and setting `buildCommand` and `outputDirectory`.
    - _Requirements: 10.2, 10.4_

  - [ ] 14.2 Add a `tsc --noEmit` check to the project scripts (`package.json`) and verify zero TypeScript errors across all source files.
    - _Requirements: 10.3_

- [ ] 15. Write Playwright integration tests for VTK.js viewer (Phase C)
  - [ ]* 15.1 Write a Playwright test that starts the dev server with `NEXT_PUBLIC_USE_MOCK=false` and a stub HTTP server serving `ml/fixtures/test_volume.nrrd` and `ml/fixtures/test_mask.nrrd`; assert the volume viewer canvas appears, the loading indicator clears, and no error message is shown.
    - **Validates: Requirements 7.1, 7.2, 7.6, 7.7**

- [ ] 16. Final checkpoint — Ensure all tests pass, ask the user if questions arise.
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP.
- Each task references specific requirements for traceability.
- Checkpoints ensure incremental validation at the end of each major phase.
- Property tests validate universal correctness properties using fast-check (at least 100 iterations each).
- Unit tests validate specific examples and edge cases.
- Phase A uses `NEXT_PUBLIC_USE_MOCK=true`; Phase C switches to the real API.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2.1", "2.2"] },
    { "id": 2, "tasks": ["2.3"] },
    { "id": 3, "tasks": ["2.4"] },
    { "id": 4, "tasks": ["3.1", "3.2", "3.3"] },
    { "id": 5, "tasks": ["3.4", "3.5", "3.6"] },
    { "id": 6, "tasks": ["4"] },
    { "id": 7, "tasks": ["5.1", "5.2"] },
    { "id": 8, "tasks": ["5.3"] },
    { "id": 9, "tasks": ["6.1", "6.2"] },
    { "id": 10, "tasks": ["6.3"] },
    { "id": 11, "tasks": ["6.4", "6.5"] },
    { "id": 12, "tasks": ["7.1"] },
    { "id": 13, "tasks": ["7.2", "7.3", "7.4"] },
    { "id": 14, "tasks": ["8.1"] },
    { "id": 15, "tasks": ["8.2"] },
    { "id": 16, "tasks": ["9.1"] },
    { "id": 17, "tasks": ["9.2"] },
    { "id": 18, "tasks": ["9.3", "9.4", "9.5", "9.6", "9.7"] },
    { "id": 19, "tasks": ["10"] },
    { "id": 20, "tasks": ["11.1"] },
    { "id": 21, "tasks": ["11.2"] },
    { "id": 22, "tasks": ["12.1"] },
    { "id": 23, "tasks": ["12.2", "12.3"] },
    { "id": 24, "tasks": ["12.4"] },
    { "id": 25, "tasks": ["13"] },
    { "id": 26, "tasks": ["14.1", "14.2"] },
    { "id": 27, "tasks": ["15.1"] },
    { "id": 28, "tasks": ["16"] }
  ]
}
```
