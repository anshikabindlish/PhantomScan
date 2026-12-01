# Design — integrity-api

## Scope

The FastAPI service in `backend/` that serves the contract in
`.kiro/steering/api.md`: `GET /scans`, `GET /scans/{id}/integrity`,
`GET /scans/{id}/volume.nrrd`, `GET /scans/{id}/mask.nrrd`. Phase 1 backs every
response with fixtures under `backend/fixtures/`. Phase 2 swaps the data source
to Orthanc (volume), the provenance ledger (seal), and `ml.analyze()` (physics +
AI) behind the same shapes.

The key design move is a **data-source interface**. Routes depend only on that
interface and on Pydantic response models derived from `api.md`. Phase 1 wires a
`FixtureSource`; Phase 2 adds a `LiveSource` with no route changes.

## Module layout

Under `backend/app/`:

- `main.py` — FastAPI app factory: CORS, router registration, source wiring.
- `config.py` — env-driven settings (allowed origins, fixtures dir, source mode).
- `schemas.py` — Pydantic models that mirror `api.md` exactly.
- `routes.py` — the four endpoints; they call the source, never the backing store.
- `sources/base.py` — `ScanSource` abstract base (the data-source interface).
- `sources/fixture.py` — `FixtureSource`: reads `backend/fixtures/`.
- `sources/live.py` — `LiveSource` (Phase 2): Orthanc + ledger + `ml.analyze`.
- `nrrd.py` — SimpleITK helpers to build/serve NRRD volumes and masks.

Fixtures under `backend/fixtures/`:

- `scans.json` — the `GET /scans` list and per-scan integrity payloads.
- `<scan_id>/volume.nrrd`, `<scan_id>/mask.nrrd` — binary volumes, generated.
- `generate.py` — a script (run once, committed output) that synthesizes the
  three scans' NRRD files with SimpleITK so geometry is self-consistent.

Tests under `backend/tests/`.

## Response models (schemas.py)

Pydantic v2 models matching `api.md` field-for-field. Literal types enforce the
enums. Extra fields are forbidden so responses can't drift from the contract.

- `ScanListItem`: `id: str`, `name: str`, `status: Status`, `slices: int`.
- `Seal`: `checked_slices: int`, `tampered_slices: list[int]`.
- `Physics`: `slice_scores: list[float]`, `suspicious_slices: list[int]`.
- `Box`: `i0,j0,k0,i1,j1,k1: int`.
- `Ai`: `status: Literal["ok","experimental","off"]`, `score: float`,
  `box: Box | None`.
- `Integrity`: `scan_id: str`, `status: Status`, `seal: Seal`,
  `physics: Physics`, `ai: Ai`, `mask_url: str | None`, `report: str`.
- `Status = Literal["signed_ok","signed_tampered","unsigned"]`.

`mask_url` is built by the route with `request.url_for` against the mask
endpoint, so it is a real, callable URL rather than a stored string. The source
returns a boolean `has_mask`; the route turns it into the URL or `None`.

## Data-source interface (sources/base.py)

```
class ScanSource(ABC):
    def list_scans(self) -> list[ScanListItem]: ...
    def get_integrity(self, scan_id: str) -> IntegrityData | None: ...
    def get_volume_path(self, scan_id: str) -> Path | None: ...
    def get_mask_path(self, scan_id: str) -> Path | None: ...
```

- `IntegrityData` is the integrity payload minus `mask_url` (a `has_mask: bool`
  stands in). The route composes `mask_url` so URL construction stays in the web
  layer, identical across sources.
- `None` returns map to HTTP 404 in the route (unknown scan, or no mask).
- Routes never see Orthanc, SQLite, NRRD readers, or `ml` imports. The only
  concrete class a request path knows is the one injected at startup.

## Routes (routes.py)

The app holds one `ScanSource` instance (dependency-injected via
`app.state.source` / a FastAPI dependency). Each route:

- `GET /scans` -> `source.list_scans()`.
- `GET /scans/{id}/integrity` -> `source.get_integrity(id)`; 404 if `None`;
  else build `mask_url` and return the `Integrity` model.
- `GET /scans/{id}/volume.nrrd` -> `source.get_volume_path(id)`; 404 if `None`;
  else `FileResponse` with media type `application/x-nrrd` and a
  `volume.nrrd` filename.
- `GET /scans/{id}/mask.nrrd` -> `source.get_mask_path(id)`; 404 if `None`;
  else `FileResponse` as above with `mask.nrrd`.

Media type for NRRD is `application/x-nrrd`. Files are streamed via
`FileResponse`, not loaded into memory.

## NRRD helpers (nrrd.py)

Thin wrappers over SimpleITK so both the fixture generator and Phase 2 use one
code path:

- `write_volume(array_zyx, spacing, origin, direction, path)` — casts to int16,
  writes `.nrrd`. Array is indexed `[k, j, i]` (SimpleITK/NumPy z,y,x), which is
  the k-first order the contract fixes.
- `write_mask(array_zyx, reference_image, path)` — casts to uint8, copies
  spacing/origin/direction from the volume image so the mask matches exactly
  (requirement 4.2), writes `.nrrd`.
- `read_image(path)` — load helper for tests to assert geometry.

Ordering: SimpleITK's first axis after `GetArrayFromImage` is z. We define the
written volume so that increasing k means increasing ImagePositionPatient z
(bottom to top). In Phase 2 the Orthanc assembler sorts instances by
ImagePositionPatient z before stacking, producing the same k order. This is the
one ordering rule from `api.md`, implemented once here.

## Fixtures (Phase 1)

`backend/fixtures/scans.json` holds a list of scan records. Each record carries
the list-item fields plus the full integrity payload (with `has_mask`). The
three seeded scans:

| id | name | status | slices | notes |
|----|------|--------|--------|-------|
| `scan-signed-ok` | signed, clean | `signed_ok` | 64 | seal checked all 64, no tampered; physics quiet; ai `off`, box null; `has_mask` false |
| `scan-signed-tampered` | signed, tampered | `signed_tampered` | 64 | `seal.tampered_slices` = [41,42,43,44]; physics suspicious around 41-44; ai `experimental` with a box over that region; `has_mask` true |
| `scan-unsigned` | unsigned | `unsigned` | 48 | seal `checked_slices` 0, empty tampered; physics `slice_scores` populated with a few suspicious; ai `ok` with score + box; `has_mask` true |

`physics.slice_scores` has one float per slice (length == `slices`).
`suspicious_slices` and `tampered_slices` and all box k-values are 0-based and
within range. Scores and the box are plausible but synthetic; `report` is a
short human-readable sentence consistent with the status.

`generate.py` builds matching NRRD files: for each scan a volume sized to its
slice count, int16 Hounsfield-like values, and (for the two with `has_mask`) a
uint8 mask with 1s inside the reported box / suspicious region and 0 elsewhere,
sharing the volume's geometry. The committed `.nrrd` files are what the
endpoints serve; the script documents how they were made and lets us regenerate.

The fixture status fields are internally consistent by construction:
`signed_ok` has empty `tampered_slices`; `signed_tampered` has non-empty
`tampered_slices` (41-44); `unsigned` has `checked_slices` 0.

## Configuration (config.py)

Pydantic `BaseSettings`:

- `frontend_dev_url: str` — default `http://localhost:3000`.
- `frontend_prod_url: str | None` — the Vercel URL, from env
  (e.g. `FRONTEND_PROD_URL`); added to CORS only when set.
- `fixtures_dir: Path` — defaults to `backend/fixtures`.
- `source_mode: Literal["fixture","live"]` — defaults to `fixture`; selects
  which `ScanSource` `main.py` instantiates.
- Phase 2 adds Orthanc URL/creds, ledger path, ML scan-dir root (unused in
  Phase 1).

## CORS (main.py)

`CORSMiddleware` with `allow_origins` = `[frontend_dev_url]` plus
`frontend_prod_url` when present. Methods limited to `GET` (the contract is
read-only); headers permissive enough for the browser preflight. No wildcard
origin, so credentials/origin rules stay explicit and the Vercel URL stays in
env (requirement 6.2).

## Phase 2 (LiveSource)

`LiveSource` implements the same `ScanSource` interface:

- `list_scans` / `get_integrity`: seal status from the provenance ledger
  (`signed_ok` / `signed_tampered` by whether any slice verifies as tampered;
  `unsigned` when no ledger coverage). Physics + AI from `ml.analyze(scan_dir)`,
  whose `findings["physics"]` and `findings["ai"]` map straight onto the schema.
- `get_volume_path`: assemble the volume from Orthanc instances, sort by
  ImagePositionPatient z, write NRRD via `nrrd.write_volume` (cached per scan).
- `get_mask_path`: the `mask_path` returned by `ml.analyze`, re-expressed in the
  volume geometry via `nrrd.write_mask`.

Switching phases is a config change (`source_mode=live`) plus implementing
`LiveSource`; routes, schemas, and the frontend are untouched.

## Testing strategy (pytest + FastAPI TestClient)

- **Contract:** each endpoint's JSON validates against the Pydantic model and
  against `api.md` field names/enums; `extra=forbid` catches drift.
- **Fixtures present:** `GET /scans` returns exactly the three seeded statuses;
  each `slices` equals the NRRD volume's k count.
- **Status consistency:** `signed_ok` -> empty `tampered_slices`;
  `signed_tampered` -> `tampered_slices == [41,42,43,44]`; `unsigned` ->
  `checked_slices == 0`.
- **Lengths/ranges:** `physics.slice_scores` length == `slices`; every index in
  `tampered_slices`, `suspicious_slices`, and box k-values is in `[0, slices)`.
- **mask_url:** null exactly when the scan has no mask; otherwise it GETs 200 and
  the returned NRRD mask matches the volume's size/spacing/origin/direction.
- **NRRD:** volume dtype is int16, mask dtype is uint8; geometry equality is
  asserted with the SimpleITK read helper.
- **404s:** unknown scan id on integrity/volume/mask; mask on a scan without one.
- **CORS:** a request with the dev `Origin` gets the allow-origin header;
  with `FRONTEND_PROD_URL` set, the Vercel origin is allowed too.
