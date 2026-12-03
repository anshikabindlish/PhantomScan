# Requirements Document

## Introduction

The viewer-frontend is a Next.js (App Router) + TypeScript web application for PhantomScan that allows radiologists and hospital security teams to browse CT scans, inspect cryptographic seal results, and visualise tamper-detection findings from both the physics and AI tracks. The app is built in three phases: (A) everything against a mock API, (B) the 3D VTK.js viewer, and (C) the real API with loading/error states and Vercel deployment. All communication with the backend uses a typed API client generated from the api.md contract, with the base URL read from the `NEXT_PUBLIC_API_URL` environment variable.

## Glossary

- **App**: The Next.js (App Router) + TypeScript frontend application living in `frontend/`.
- **API Client**: The typed TypeScript module at `frontend/lib/api.ts` that wraps every backend endpoint defined in api.md.
- **Scan**: A CT imaging study represented by `{ id, name, status, slices }` from `GET /scans`.
- **IntegrityReport**: The full integrity payload returned by `GET /scans/{id}/integrity`.
- **SealResult**: The `seal` block inside IntegrityReport containing `checked_slices` and `tampered_slices`.
- **PhysicsResult**: The `physics` block containing `slice_scores` and `suspicious_slices`.
- **AIResult**: The `ai` block containing `status`, `score`, and optional bounding `box`.
- **StatusBadge**: A colour-coded label: green for `signed_ok` ("Sealed"), red for `signed_tampered` ("Tampered"), amber for `unsigned` ("Unsigned").
- **SliceBar**: An interactive horizontal bar spanning all slice indices where tampered slices are coloured red and suspicious slices amber; clicking a tick navigates the slice viewers to that index.
- **VolumeViewer**: The VTK.js-based panel rendering the CT volume in 3D with the tamper mask overlaid in red.
- **SliceViewers**: Three 2-D slice planes — axial, coronal, and sagittal — rendered via VTK.js and synchronised to the selected slice index.
- **MockAPI**: A local TypeScript module that returns hard-coded responses conforming to the api.md contract, used during Phase A development.
- **SafetyBanner**: The fixed full-width banner reading "Research demo. Not for clinical use." displayed on every page.
- **NEXT_PUBLIC_API_URL**: The environment variable that provides the base URL for all API calls.

## Requirements

### Requirement 1: Project Bootstrap and API Client

**User Story:** As a developer, I want a Next.js App Router project with TypeScript fully configured in `frontend/`, so that the team can start building pages immediately.

#### Acceptance Criteria

1. THE App SHALL be initialised as a Next.js project using the App Router convention inside `frontend/`.
2. THE App SHALL use TypeScript with strict mode enabled (`strict: true` in `tsconfig.json`).
3. THE API Client SHALL export a typed function `listScans(): Promise<Scan[]>` that calls `GET /scans` using `NEXT_PUBLIC_API_URL` as the base URL.
4. THE API Client SHALL export a typed function `getIntegrity(id: string): Promise<IntegrityReport>` that calls `GET /scans/{id}/integrity`.
5. THE API Client SHALL export typed functions `volumeUrl(id: string): string` and `maskUrl(id: string): string` that return the absolute URLs for `GET /scans/{id}/volume.nrrd` and `GET /scans/{id}/mask.nrrd`.
6. THE API Client SHALL define and export TypeScript interfaces `Scan`, `IntegrityReport`, `SealResult`, `PhysicsResult`, `AIResult`, and `BoundingBox` that exactly match the shapes in api.md.
7. IF `NEXT_PUBLIC_API_URL` is not set at build time, THEN THE App SHALL throw a configuration error at startup and refuse to serve pages.

### Requirement 2: Mock API for Phase A Development

**User Story:** As a developer, I want a mock API module that returns canned responses, so that all pages can be built and tested without a running backend.

#### Acceptance Criteria

1. THE MockAPI SHALL implement the same function signatures as the API Client (`listScans`, `getIntegrity`, `volumeUrl`, `maskUrl`).
2. THE MockAPI SHALL return at least three scans: one with status `signed_ok`, one with `signed_tampered`, and one with `unsigned`.
3. THE MockAPI SHALL return a mock IntegrityReport for the `signed_tampered` scan that includes at least two entries in `seal.tampered_slices` and two entries in `physics.suspicious_slices`.
4. WHERE a Phase A build is active, THE App SHALL import functions from the MockAPI instead of the real API Client, controlled by an environment flag or build constant.

### Requirement 3: Safety Banner

**User Story:** As a radiologist using the app, I want a persistent disclaimer banner, so that I am never confused about the research status of this tool.

#### Acceptance Criteria

1. THE SafetyBanner SHALL display the exact text "Research demo. Not for clinical use." on every page of the App.
2. THE SafetyBanner SHALL be fixed to the top of the viewport and remain visible when the user scrolls.
3. THE SafetyBanner SHALL have sufficient colour contrast to be legible against any page background, meeting WCAG 2.1 AA contrast ratio of at least 4.5:1.

### Requirement 4: Scan List Page

**User Story:** As a radiologist, I want to see all CT scans with their status at a glance, so that I can quickly identify which scans need investigation.

#### Acceptance Criteria

1. WHEN a user navigates to `/`, THE App SHALL fetch the scan list from the API Client and render one row per scan.
2. THE App SHALL display the scan `name`, `slices` count, and a StatusBadge for each scan.
3. THE App SHALL render the StatusBadge as a green element labelled "Sealed" for `signed_ok`, a red element labelled "Tampered" for `signed_tampered`, and an amber element labelled "Unsigned" for `unsigned`.
4. WHEN a user clicks a scan row, THE App SHALL navigate to `/scans/[id]` for that scan.
5. WHILE the scan list is loading, THE App SHALL render a loading skeleton in place of the scan rows.
6. IF the `listScans` call fails, THEN THE App SHALL display an error message describing the failure without crashing the page.

### Requirement 5: Scan Detail Page Layout

**User Story:** As a radiologist, I want a three-panel layout on the scan detail page, so that I can read integrity findings alongside the visual volume at the same time.

#### Acceptance Criteria

1. THE App SHALL render `/scans/[id]` as a three-column layout: a left panel (seal and slice bar), a centre panel (3D and slice viewers), and a right panel (physics chart, AI results, report).
2. THE App SHALL load the IntegrityReport by calling `getIntegrity(id)` when the page mounts.
3. WHILE the IntegrityReport is loading, THE App SHALL render a loading skeleton in each of the three panels.
4. IF the `getIntegrity` call fails, THEN THE App SHALL display an error message in the layout without hiding the page structure.
5. THE App SHALL display the scan name as the page heading.

### Requirement 6: Left Panel Seal Result and Slice Bar

**User Story:** As a hospital security team member, I want the seal result and an interactive slice bar, so that I can pinpoint exactly which slices were tampered with.

#### Acceptance Criteria

1. THE App SHALL display the overall integrity status as a StatusBadge in the left panel.
2. THE App SHALL display `seal.checked_slices` as a labelled count in the left panel.
3. WHEN the IntegrityReport has `status` equal to `signed_tampered`, THE App SHALL list each index from `seal.tampered_slices` in the left panel.
4. THE App SHALL render a SliceBar spanning all slice indices from 0 to `slices - 1`.
5. THE App SHALL colour each tick in the SliceBar red if its index is in `seal.tampered_slices`.
6. THE App SHALL colour each tick in the SliceBar amber if its index is in `physics.suspicious_slices` and not already red.
7. WHEN a user clicks a tick in the SliceBar, THE App SHALL update the active slice index and synchronise the SliceViewers to that index.

### Requirement 7: Centre Panel 3D Viewer and Slice Views

**User Story:** As a radiologist, I want to see the CT volume rendered in 3D with the tamper mask and three orthogonal slice views, so that I can spatially locate suspicious regions.

#### Acceptance Criteria

1. THE VolumeViewer SHALL load the CT volume by fetching the URL returned by `volumeUrl(id)` and rendering it using VTK.js volume rendering.
2. WHEN `IntegrityReport.mask_url` is not null, THE VolumeViewer SHALL load the mask and overlay voxels where mask value equals 1 in red with partial opacity.
3. THE SliceViewers SHALL render three 2-D planes — axial, coronal, and sagittal — using VTK.js image slice actors.
4. WHEN the active slice index changes via the SliceBar, THE SliceViewers SHALL update the displayed axial slice to that index.
5. THE App SHALL apply window/level defaults of W:400 L:40 (soft tissue) to the CT volume on initial render.
6. WHILE the NRRD volume file is loading, THE App SHALL show a loading indicator in the centre panel.
7. IF the NRRD volume fetch fails, THEN THE App SHALL display an error message in the centre panel instead of a blank canvas.
8. THE VolumeViewer SHALL use voxel indices (i, j, k) where k is the axial (z) slice index, 0-based, sorted by ImagePositionPatient z bottom to top, consistent with the api.md slice ordering rule.

### Requirement 8: Right Panel Physics Chart AI Results and Report

**User Story:** As a radiologist, I want to see the per-slice physics scores, AI findings, and the textual report in one panel, so that I can correlate numerical findings with the visual scan.

#### Acceptance Criteria

1. THE App SHALL render a line chart of `physics.slice_scores` with slice index on the x-axis and score on the y-axis in the right panel.
2. THE App SHALL highlight bars or points in the physics chart for indices in `physics.suspicious_slices`.
3. THE App SHALL display `ai.status` as a labelled field in the right panel.
4. THE App SHALL display `ai.score` as a numeric value rounded to two decimal places in the right panel.
5. WHEN `ai.box` is not null, THE App SHALL display the bounding box coordinates `(i0, j0, k0) → (i1, j1, k1)` in the right panel.
6. THE App SHALL render `IntegrityReport.report` as plain text in the right panel.
7. THE App SHALL not render any diagnosis, treatment advice, or clinical interpretation beyond the exact text of `IntegrityReport.report`.

### Requirement 9: Loading and Error States

**User Story:** As a user on a slow connection, I want clear loading and error feedback on every data-dependent element, so that I always know the application state.

#### Acceptance Criteria

1. WHILE any API call is in-flight, THE App SHALL render a visible loading indicator for the affected component.
2. IF any API call returns an HTTP status code outside the range 200–299, THEN THE App SHALL display the status code and a human-readable description to the user.
3. IF any API call throws a network error, THEN THE App SHALL display the message "Unable to reach the server. Check your connection." in the affected component.
4. THE App SHALL allow the user to retry any failed API call without reloading the full page.

### Requirement 10: Environment Configuration and Deployment

**User Story:** As a developer deploying to Vercel, I want the app to read the API base URL from an environment variable and handle misconfiguration gracefully, so that the deployment pipeline is straightforward.

#### Acceptance Criteria

1. THE App SHALL read the backend base URL exclusively from `NEXT_PUBLIC_API_URL` and not from any other hard-coded or implicit source.
2. THE App SHALL be deployable to Vercel using the default Next.js build output with no custom server.
3. THE App SHALL pass all TypeScript compilation checks with zero errors before a production build is accepted.
4. THE App SHALL define a `Dockerfile` or Vercel project configuration that documents the required environment variables.
