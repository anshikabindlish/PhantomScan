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
- `report.py` — `build_report(data)`: the `report` string, from payload fields
  only, ending with the medical-safety notice.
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

Pydantic v2 models that mirror the shapes in `.kiro/steering/api.md`
field-for-field. `api.md` is the single source of truth for field names,
nesting, and enum values; the models encode that contract in code (Literal types
for the enums, `extra="forbid"` so responses can't drift). This design does not
restate the field list — read it from `api.md`. The models are:
`Status`, `ScanListItem`, `Seal`, `Physics`, `Box`, `Ai`, `Integrity`, plus the
internal `IntegrityData` (the `Integrity` payload with a `has_mask: bool` in
place of `mask_url`).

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
within range. Scores and the box are plausible but synthetic; `report` is built
by `build_report` (see "Report generation") from the payload's own fields and
ends with the medical-safety notice. Fixture records contain no patient name,
patient ID, or date of birth.

`generate.py` builds matching NRRD files: for each scan a volume sized to its
slice count, int16 Hounsfield-like values, and (for the two with `has_mask`) a
uint8 mask with 1s inside the reported box / suspicious region and 0 elsewhere,
sharing the volume's geometry. The committed `.nrrd` files are what the
endpoints serve; the script documents how they were made and lets us regenerate.

The fixture status fields are internally consistent by construction:
`signed_ok` has empty `tampered_slices`; `signed_tampered` has non-empty
`tampered_slices` (41-44); `unsigned` has `checked_slices` 0.

## Medical safety

The `medical-safety` steering rules shape three things in this service:

- **Report generation (`report.py`).** `build_report(data: IntegrityData) -> str`
  composes the `report` string from only the fields in the payload: `status`,
  `seal.tampered_slices`, `physics.suspicious_slices`, and `ai` (status, score,
  box). It states what those fields say (e.g. "Seal broken on slices 41-44";
  "AI (experimental) localized a suspicious region"), never a diagnosis,
  treatment, or any finding not in the input. Both `FixtureSource` and
  `LiveSource` produce their `report` through this one function, so the "only
  from findings present" rule holds in both phases (requirement 8.1). The string
  always ends with the exact notice `Research demo. Not for clinical use.`
  (requirement 8.2).
- **No PHI.** The response schemas carry no patient name, patient ID, or date of
  birth, and `extra="forbid"` keeps them from leaking in. Fixtures contain no
  such fields. In Phase 2, the Orthanc assembler reads only the geometry and
  identifier tags it needs and ignores PHI tags (requirement 8.3).
- **No accuracy claims.** The `report` text makes no clinical-accuracy claim.
  Any model metric is out of scope for this contract; if one is ever surfaced it
  is reported with its test set, per the rule (requirement 8.4). The
  "Not for clinical use." notice in every report reinforces this.

## Report generation — template and Bedrock (requirement 10)

The `report` string has two producers, chosen at request time:

- **Template (`report.build_report`).** The deterministic builder already in
  place. It composes the string from the payload's own fields and ends with the
  safety notice. It is the single source of medical-safety-correct text and
  stays the fallback.
- **Bedrock (`report_llm.generate_report`).** A new module that asks Amazon
  Bedrock to rewrite the same findings as 3–5 plain-English sentences for a
  radiologist. It never replaces the template's guarantees; it is tried first,
  validated, and discarded on any doubt.

### `report_llm.py`

```
def generate_report(data: IntegrityData, settings: Settings,
                     client_factory=_default_client) -> str
```

Flow:

1. If `settings.bedrock_model_id` is unset, return `build_report(data)`
   immediately (Bedrock not configured).
2. Build the findings JSON from the payload — `status`, `seal`, `physics`, `ai`
   only (the same fields the template uses; no PHI, nothing else) — and serialize
   it.
3. Read the system prompt from `backend/prompts/report_system.txt`.
4. Create a `bedrock-runtime` client (region from `settings.aws_region`) and call
   `converse(modelId=settings.bedrock_model_id, system=[{text: <prompt>}],
   messages=[{role: "user", content:[{text: <findings JSON + ask>}]}])`.
5. Extract the assistant text from the Converse response.
6. Accept the reply only if, after stripping, it ends with the exact notice
   `Research demo. Not for clinical use.`. Otherwise reject.
7. On any exception, missing config, or a rejected reply, return
   `build_report(data)`. The function never raises to the caller.

`client_factory` is injected so tests pass a stub `bedrock-runtime` client and no
real AWS or network call happens. The default factory calls
`boto3.client("bedrock-runtime", region_name=settings.aws_region)`, imported
lazily so fixture mode never imports boto3 for this path.

### Caching (requirement 10.7)

The final `report` (whichever producer won) is cached per scan under
`settings.cache_dir` (`backend/cache/`, already gitignored) as
`<scan_id>/report-<hash12>.txt`, where `<hash12>` is the first 12 hex chars of a
SHA-256 over the canonical findings JSON actually sent to Bedrock (`status`,
`seal`, `physics`, `ai`, with sorted keys). A present cache file is returned
verbatim and Bedrock is not called again. Keying by the findings means a changed
seal result (e.g. a scan that flips to `signed_tampered` after an edit to slice
42) produces a new cache file and a fresh report, while repeated identical
requests still hit the cache. `generate_report` reads/writes this cache.

The seal status is the authoritative tamper verdict, so `LiveSource` recomputes
it from the current slices on every `/integrity` request and never serves it
from a stale per-process cache; only the expensive volume, ML findings, mask,
and report are cached on disk.

### Where each source uses it

- **`FixtureSource`** keeps using the fixture `report` from `scans.json`
  unchanged. It never calls `generate_report`, so fixture mode never touches
  Bedrock (requirement 10.8).
- **`LiveSource`** composes its `report` through `generate_report(data,
  settings)` instead of calling `build_report` directly, so live scans get the
  Bedrock text when configured and the template otherwise. It passes the
  `Settings` it was constructed with.

### Medical safety

Both producers obey the `medical-safety` rules. The template does so by
construction. The Bedrock path does so by (a) sending only the four payload
fields, (b) the system prompt in `report_system.txt`, which forbids guessing,
diagnosis, and treatment advice and requires the safety notice, and (c) the
hard ending-notice check that rejects any reply missing the notice, falling back
to the template. No clinical-accuracy claim is produced by either path.

## Configuration (config.py)

Pydantic `BaseSettings`:

- `frontend_dev_url: str` — default `http://localhost:3000`.
- `frontend_prod_url: str | None` — the Vercel URL, from env
  (e.g. `FRONTEND_PROD_URL`); added to CORS only when set.
- `fixtures_dir: Path` — defaults to `backend/fixtures`.
- `source_mode: Literal["fixture","live"]` — defaults to `fixture`; selects
  which `ScanSource` `main.py` instantiates.
- `bedrock_model_id: str | None` — the Bedrock model id (env `BEDROCK_MODEL_ID`);
  `None` disables the Bedrock report path.
- `aws_region: str` — the AWS region for the `bedrock-runtime` client (env
  `AWS_REGION`).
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
  whose `findings["physics"]` and `findings["ai"]` map straight onto the schema;
  `report` is produced by `build_report` from those findings, so it never adds a
  diagnosis. PHI tags are not read into any field.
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
- **Medical safety:** every `report` ends with "Research demo. Not for clinical
  use." and mentions only slices/regions present in its own payload (an index in
  the report appears in `tampered_slices` or `suspicious_slices`); no response
  body contains a patient-name / patient-ID / date-of-birth field.
