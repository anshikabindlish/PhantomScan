# Design Document: viewer-frontend

## Overview

The viewer-frontend is a Next.js 14 (App Router) + TypeScript single-page application that lets radiologists and hospital security teams browse CT scans, inspect cryptographic-seal results, and explore tamper-detection findings from both the physics and AI tracks. The application is built in three phases:

- **Phase A**: all pages and panels against a mock API module.
- **Phase B**: the VTK.js 3D volume viewer and three orthogonal slice views.
- **Phase C**: real API wiring, production loading/error states, and Vercel deployment.

All backend communication is routed through a single typed API client (`frontend/lib/api.ts`) that reads the base URL from `NEXT_PUBLIC_API_URL`.

---

## Architecture

```
frontend/
├── app/
│   ├── layout.tsx          ← root layout: SafetyBanner + children
│   ├── page.tsx            ← / scan list page
│   └── scans/
│       └── [id]/
│           └── page.tsx    ← /scans/[id] detail page
├── components/
│   ├── SafetyBanner.tsx
│   ├── StatusBadge.tsx
│   ├── SliceBar.tsx
│   ├── ScanRow.tsx
│   ├── LeftPanel.tsx
│   ├── CentrePanel.tsx
│   ├── RightPanel.tsx
│   ├── PhysicsChart.tsx
│   ├── VolumeViewer.tsx    ← Phase B (VTK.js)
│   └── SliceViewers.tsx    ← Phase B (VTK.js)
├── lib/
│   ├── api.ts              ← real typed API client
│   └── mockApi.ts          ← Phase A mock implementation
├── hooks/
│   ├── useScans.ts
│   └── useIntegrity.ts
├── types/
│   └── api.ts              ← shared TypeScript interfaces
├── .env.local.example
└── vercel.json
```

The root `app/layout.tsx` renders `<SafetyBanner />` above every page, satisfying Requirement 3 without any per-page wiring.

---

## Component Architecture

### SafetyBanner

Fixed-position element rendered in the root layout. Uses a high-contrast dark background (`#1a1a1a`) with white text (`#ffffff`) — contrast ratio ≈ 16:1, well above WCAG 2.1 AA's 4.5:1 threshold.

```tsx
// components/SafetyBanner.tsx
export function SafetyBanner() {
  return (
    <div
      className="fixed top-0 left-0 w-full z-50 bg-gray-900 text-white
                 text-center text-sm font-semibold py-1"
    >
      Research demo. Not for clinical use.
    </div>
  );
}
```

### StatusBadge

Pure mapping from `ScanStatus` to colour class and label:

| Status | Label | Tailwind class |
|---|---|---|
| `signed_ok` | Sealed | `bg-green-100 text-green-800` |
| `signed_tampered` | Tampered | `bg-red-100 text-red-800` |
| `unsigned` | Unsigned | `bg-amber-100 text-amber-800` |

```tsx
// components/StatusBadge.tsx
type Props = { status: ScanStatus };
export function StatusBadge({ status }: Props) {
  const map: Record<ScanStatus, { label: string; cls: string }> = {
    signed_ok:        { label: 'Sealed',   cls: 'bg-green-100 text-green-800' },
    signed_tampered:  { label: 'Tampered', cls: 'bg-red-100   text-red-800'   },
    unsigned:         { label: 'Unsigned', cls: 'bg-amber-100 text-amber-800' },
  };
  const { label, cls } = map[status];
  return <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${cls}`}>{label}</span>;
}
```

### SliceBar

A horizontally scrollable row of thin ticks, one per slice. Each tick is 2 px wide; colour priority: red (tampered) > amber (suspicious) > neutral grey. Click handler calls `onSelect(index)`.

```tsx
// components/SliceBar.tsx
type Props = {
  sliceCount: number;
  tamperedSlices: number[];
  suspiciousSlices: number[];
  activeIndex: number;
  onSelect: (index: number) => void;
};
```

Rendering: a `<div>` using CSS `display: flex; overflow-x: auto`. Each tick is a `<button>` for keyboard accessibility.

### PhysicsChart

Renders `physics.slice_scores` as a line chart using **Recharts** (`LineChart`). Points at indices in `physics.suspicious_slices` are rendered with a distinct amber dot (`<ReferenceDot>`). The x-axis is slice index; y-axis is score (0–1 float).

### VolumeViewer (Phase B)

Fetches the NRRD volume from `volumeUrl(id)` and loads it via `@kitware/vtk.js`. Pipeline:

1. `vtkHttpDataSetReader` → `vtkImageData`
2. `vtkVolumeMapper` + `vtkVolume` for 3D rendering
3. If `mask_url` is non-null: a second `vtkImageData` for the mask, using a `vtkVolumeMapper` with an opacity transfer function that maps value 1 to opacity 0.4, colour red.
4. Window/level preset: W 400, L 40 (soft tissue) applied to the piecewise function on initial mount.
5. Voxel indexing: k is the axial (z) direction, 0-based, sorted bottom-to-top per api.md contract.

### SliceViewers (Phase B)

Three `vtkImageSlice` actors using `vtkImageMapper` with `setSlicingMode`:

- Axial: `SlicingMode.K` — slice index from `activeSliceIndex`
- Coronal: `SlicingMode.J` — fixed to mid-slice on mount
- Sagittal: `SlicingMode.I` — fixed to mid-slice on mount

When `activeSliceIndex` changes, only the axial mapper's `setKSlice` is updated.

---

## Data Flow

```
app/page.tsx
  └── useScans()           → GET /scans
        ├── loading → <ScanListSkeleton />
        ├── error   → <ErrorMessage />
        └── data    → <ScanRow /> × n

app/scans/[id]/page.tsx
  └── useIntegrity(id)     → GET /scans/{id}/integrity
        ├── loading → <TriPanelSkeleton />
        ├── error   → <ErrorBanner />
        └── data    →
              ├── <LeftPanel />
              │     ├── <StatusBadge />
              │     ├── checked_slices count
              │     ├── tampered slice list (if signed_tampered)
              │     └── <SliceBar />
              ├── <CentrePanel />
              │     ├── <VolumeViewer />  (Phase B)
              │     └── <SliceViewers /> (Phase B)
              └── <RightPanel />
                    ├── <PhysicsChart />
                    ├── AI status/score/box
                    └── report text
```

---

## Data Models

All types live in `frontend/types/api.ts` and are re-exported from `frontend/lib/api.ts`.

```typescript
// types/api.ts

export type ScanStatus = 'signed_ok' | 'signed_tampered' | 'unsigned';

export interface Scan {
  id: string;
  name: string;
  status: ScanStatus;
  slices: number;
}

export interface BoundingBox {
  i0: number; j0: number; k0: number;
  i1: number; j1: number; k1: number;
}

export interface AIResult {
  status: 'ok' | 'experimental' | 'off';
  score: number;
  box: BoundingBox | null;
}

export interface PhysicsResult {
  slice_scores: number[];
  suspicious_slices: number[];
}

export interface SealResult {
  checked_slices: number;
  tampered_slices: number[];
}

export interface IntegrityReport {
  scan_id: string;
  status: ScanStatus;
  seal: SealResult;
  physics: PhysicsResult;
  ai: AIResult;
  mask_url: string | null;
  report: string;
}
```

---

## Components and Interfaces

### API Client (`frontend/lib/api.ts`)

```typescript
const BASE_URL = (() => {
  const url = process.env.NEXT_PUBLIC_API_URL;
  if (!url) throw new Error('NEXT_PUBLIC_API_URL is not set');
  return url.replace(/\/$/, '');
})();

export async function listScans(): Promise<Scan[]> {
  const res = await fetch(`${BASE_URL}/scans`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json() as Promise<Scan[]>;
}

export async function getIntegrity(id: string): Promise<IntegrityReport> {
  const res = await fetch(`${BASE_URL}/scans/${encodeURIComponent(id)}/integrity`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json() as Promise<IntegrityReport>;
}

export function volumeUrl(id: string): string {
  return `${BASE_URL}/scans/${encodeURIComponent(id)}/volume.nrrd`;
}

export function maskUrl(id: string): string {
  return `${BASE_URL}/scans/${encodeURIComponent(id)}/mask.nrrd`;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(`HTTP ${status}: ${message}`);
  }
}
```

---

## Mock API (`frontend/lib/mockApi.ts`)

Implements the same four function signatures. Activated when the build constant `USE_MOCK_API` is `true` (set via `.env.local` with `NEXT_PUBLIC_USE_MOCK=true`). The module re-exports as `listScans`, `getIntegrity`, `volumeUrl`, `maskUrl` so callers import from `@/lib/client` which re-directs based on the flag.

Mock dataset includes:
- `scan-ok` — `signed_ok`, 150 slices, `tampered_slices: []`, `suspicious_slices: []`
- `scan-tampered` — `signed_tampered`, 200 slices, `tampered_slices: [42, 87]`, `suspicious_slices: [41, 43, 86, 88]`, `ai.box` populated
- `scan-unsigned` — `unsigned`, 120 slices

---

## Custom Hooks

### `useScans()`

```typescript
function useScans(): { scans: Scan[] | null; loading: boolean; error: Error | null; retry: () => void }
```

Calls `listScans()` on mount. Exposes `retry` to re-invoke without a full page reload (satisfies Requirement 9.4).

### `useIntegrity(id: string)`

```typescript
function useIntegrity(id: string): { report: IntegrityReport | null; loading: boolean; error: Error | null; retry: () => void }
```

Calls `getIntegrity(id)` on mount and whenever `id` changes.

Both hooks follow the pattern:

```typescript
const [state, setState] = useState<{ data, loading, error }>(...);
const load = useCallback(async () => {
  setState(s => ({ ...s, loading: true, error: null }));
  try {
    const data = await apiFn();
    setState({ data, loading: false, error: null });
  } catch (e) {
    setState({ data: null, loading: false, error: e as Error });
  }
}, []);
useEffect(() => { load(); }, [load]);
return { ...state, retry: load };
```

---

## Error Handling

All API errors are instances of `ApiError` or native `Error`. The UI distinguishes two cases:

1. **HTTP errors** (`ApiError`): display "Error [status]: [statusText]" (Requirement 9.2).
2. **Network errors** (fetch throws): display "Unable to reach the server. Check your connection." (Requirement 9.3).

A shared `<ErrorMessage error={e} onRetry={retry} />` component handles both cases.

---

## Environment Configuration

`.env.local.example`:

```
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCK=false
```

`vercel.json`:

```json
{
  "buildCommand": "npm run build",
  "outputDirectory": ".next",
  "env": {
    "NEXT_PUBLIC_API_URL": "@phantomscan-api-url"
  }
}
```

TypeScript compilation is enforced (`tsc --noEmit`) in the CI/build step before deployment, satisfying Requirement 10.3.

---

## Testing Strategy

**Unit and property tests** (Vitest + fast-check) cover all pure logic:

- **Property tests**: API client URL construction, JSON decoder round-trips, `StatusBadge` mapping, scan list row count, `SliceBar` tick count, `SliceBar` colouring invariant, `SliceBar` click callback, left panel completeness, `PhysicsChart` data fidelity, AI score formatting, bounding box display, report text round-trip, and HTTP error display. Each property test runs at least 100 iterations.
- **Example tests**: mock API data shape, `SafetyBanner` CSS position, WCAG contrast ratio assertion, scan row click navigation, loading/error component snapshots, network-error message, and retry behaviour.

**Integration tests** (Playwright): VTK.js volume loading and mask overlay using the fixture files `ml/fixtures/test_volume.nrrd` and `ml/fixtures/test_mask.nrrd`. These are run against a local dev server with `NEXT_PUBLIC_USE_MOCK=false` and a stub HTTP server serving the fixture files.

**Smoke checks** (CI pre-build): `tsc --noEmit` zero-error gate, App Router directory structure presence, `tsconfig.json` strict mode, Vercel/Dockerfile env-var documentation.

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: API client URL construction

*For any* non-empty scan ID string, `volumeUrl(id)` and `maskUrl(id)` each return a string that contains the value of `NEXT_PUBLIC_API_URL` as a prefix and contains the scan ID as a substring.

**Validates: Requirements 1.5**

### Property 2: Scan list decoder round-trip

*For any* array of `Scan` objects that conform to the api.md contract, serialising the array to JSON and passing it through the `listScans` response decoder returns an array of objects that are deep-equal to the originals.

**Validates: Requirements 1.3**

### Property 3: IntegrityReport decoder round-trip

*For any* `IntegrityReport` object that conforms to the api.md contract, serialising it to JSON and passing it through the `getIntegrity` response decoder returns an object that is deep-equal to the original.

**Validates: Requirements 1.4**

### Property 4: StatusBadge mapping exhaustiveness

*For any* value of `ScanStatus` (`'signed_ok'`, `'signed_tampered'`, `'unsigned'`), `StatusBadge` renders a non-empty label string and a non-empty colour class, and the label matches the defined mapping (Sealed, Tampered, Unsigned respectively).

**Validates: Requirements 4.3, 6.1**

### Property 5: Scan list renders one row per scan

*For any* non-empty array of `Scan` objects returned by the API, the scan list page renders exactly one `<ScanRow />` element per scan in the array.

**Validates: Requirements 4.1, 4.2**

### Property 6: SliceBar tick count equals slice count

*For any* integer `N > 0`, a `<SliceBar>` rendered with `sliceCount={N}` produces exactly `N` tick elements.

**Validates: Requirements 6.4**

### Property 7: SliceBar colouring priority

*For any* `SliceBar` rendered with arbitrary `tamperedSlices` and `suspiciousSlices` arrays, every tick at an index present in `tamperedSlices` has the red class, every tick at an index present in `suspiciousSlices` but not in `tamperedSlices` has the amber class, and no tick carries both classes simultaneously.

**Validates: Requirements 6.5, 6.6**

### Property 8: SliceBar click sets active index

*For any* valid tick index `k` in `[0, sliceCount - 1]`, clicking the tick at index `k` invokes `onSelect` with the argument `k`.

**Validates: Requirements 6.7**

### Property 9: Left panel tampered slice list completeness

*For any* `IntegrityReport` with `status === 'signed_tampered'`, the rendered left panel contains a text representation of every index in `seal.tampered_slices`, with no entries omitted.

**Validates: Requirements 6.3**

### Property 10: Physics chart data fidelity

*For any* `PhysicsResult` with a `slice_scores` array of length `N`, the chart data passed to `PhysicsChart` has exactly `N` entries, and each entry's y-value equals the corresponding element of `slice_scores`.

**Validates: Requirements 8.1**

### Property 11: Physics chart suspicious highlight fidelity

*For any* `PhysicsResult`, every index in `suspicious_slices` corresponds to a highlighted data point in the rendered chart, and no index outside `suspicious_slices` is highlighted.

**Validates: Requirements 8.2**

### Property 12: AI score formatting

*For any* finite float `s`, `AIResult.score` is displayed in the right panel as a string equal to `s.toFixed(2)`.

**Validates: Requirements 8.4**

### Property 13: Bounding box display completeness

*For any* non-null `BoundingBox` `{ i0, j0, k0, i1, j1, k1 }`, the rendered right panel contains the string representation of all six coordinate values.

**Validates: Requirements 8.5**

### Property 14: Report text round-trip

*For any* `IntegrityReport.report` string, the rendered right panel contains that exact string as text content, with no truncation or transformation.

**Validates: Requirements 8.6**

### Property 15: HTTP error display

*For any* HTTP status code outside 200–299 returned by an API call, the affected component renders a string that includes the numeric status code.

**Validates: Requirements 9.2**
