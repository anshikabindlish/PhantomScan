# Design Document

## Overview

The DICOM MCP Server is a read-only Model Context Protocol server that lets an MCP client inspect PhantomScan CT scans without touching clinical systems directly. It is a Python process built on the official MCP Python SDK (`FastMCP`) that speaks the stdio transport, and it exposes exactly four tools: `list_scans`, `read_tags`, `slice_stats`, and `verify_scan`.

The server reads two data sources, both over HTTP GET only:

- The **PhantomScan Backend** (`backend/app`, endpoints `GET /scans` and `GET /scans/{id}/integrity` per `.kiro/steering/api.md`) for the scan list and seal verification result.
- **Orthanc**'s REST API for per-slice DICOM tags and pixel data.

Three cross-cutting guarantees shape the whole design:

1. **Read-only.** Every outbound request is an HTTP GET. The HTTP client exposes only a `get()` method so "only GET" is structurally true, not merely a convention a reviewer has to check.
2. **De-identified.** Every tool response passes through a single de-identification step that removes any DICOM tag whose keyword begins with `Patient` (including `PatientName`, `PatientID`, `PatientBirthDate`).
3. **Research-demo scope.** Tool output states only data derived from Orthanc or the Backend response. The server makes no clinical-accuracy claim and operates on public research datasets only.

Research demo. Not for clinical use.

### Package-name collision: the central design constraint

The feature lives under the repository `mcp/` directory, but the installed MCP Python SDK is *also* imported as `mcp` (e.g. `from mcp.server.fastmcp import FastMCP`). If the repository `mcp/` directory were a Python package (contained an `mcp/__init__.py`) and it were on `sys.path` as a top-level entry, `import mcp` could resolve to the repository folder and shadow the installed SDK. The whole package layout below is designed to make that collision impossible.

The resolution strategy:

- The server code is a package named **`dicom_mcp`** that lives *inside* `mcp/` (`mcp/dicom_mcp/`). The import name of the server code is `dicom_mcp`, never `mcp`.
- The repository `mcp/` directory is **not** a Python package. There is no `mcp/__init__.py`. So the repo `mcp/` directory is a plain folder, not an importable top-level module.
- The process is launched with `mcp/` on `sys.path[0]` (either by running `mcp/dicom_mcp/server.py` as a script, or `python -m dicom_mcp.server` with `mcp/` as the working directory). Because `mcp/` itself is not a package, `import mcp` skips the repo folder and resolves to the `mcp` package installed in `.venv`. `import dicom_mcp` resolves to the repo code.

This is why `server.py` must be runnable as a script and why the registration file points its interpreter and arguments the way it does (see Configuration & Registration).

## Architecture

```mermaid
graph TD
    Client[MCP Client] -- stdio --> Server[server.py<br/>FastMCP app + 4 tools]
    Server --> Config[config.py<br/>env config]
    Server --> Deid[deid.py<br/>strip Patient* tags]
    Server --> Clients[clients.py<br/>GET-only HTTP]
    Clients -- GET /scans<br/>GET /scans/id/integrity --> Backend[(PhantomScan Backend)]
    Clients -- GET series/instances/tags/pixel --> Orthanc[(Orthanc REST)]
```

Layering and dependency direction:

- `server.py` depends on `config.py`, `clients.py`, and `deid.py`. Nothing depends on `server.py`.
- `clients.py` depends on `config.py` for endpoints and credentials. It has no knowledge of tools or de-identification.
- `deid.py` is a pure function of a tag mapping. It has no I/O and no dependencies on the other modules.
- `config.py` reads the environment and has no dependencies on the other modules.

This keeps the pure, property-testable logic (de-identification, slice ordering, HU conversion) separate from the I/O layer (`clients.py`), which is faked in tests.

### Request flow (read_tags example)

```mermaid
sequenceDiagram
    participant C as MCP Client
    participant S as server.py
    participant O as OrthancClient (GET only)
    C->>S: read_tags(scan_id, k)
    S->>O: GET /series/{scan_id} (instance ids)
    O-->>S: instance ids
    S->>O: GET /instances/{id}/tags (for ordering + selected slice)
    O-->>S: tags incl. ImagePositionPatient
    S->>S: order instances by IPP z, pick slice k
    S->>S: deid(tags) -> strip Patient*
    S-->>C: de-identified tags for slice k
```

## Components and Interfaces

### `mcp/dicom_mcp/config.py` — environment-driven configuration

Responsibility: load and validate all configuration from environment variables. No credential values appear in source. Reuses env names already present in `.env.example` (`PROVENANCE_ORTHANC_*`, `ORTHANC_*`) and adds `PHANTOMSCAN_BACKEND_URL`.

Configuration fields and sources:

| Field | Env var(s) | Default / rule |
| --- | --- | --- |
| `backend_url` | `PHANTOMSCAN_BACKEND_URL` | Default `http://127.0.0.1:8000` if absent |
| `orthanc_base_url` | `PROVENANCE_ORTHANC_BASE_URL` | Required (no default) |
| `orthanc_username` | `PROVENANCE_ORTHANC_USERNAME` or `ORTHANC_USERNAME` | Required; first present wins |
| `orthanc_password` | `PROVENANCE_ORTHANC_PASSWORD` or `ORTHANC_PASSWORD` | Required; first present wins |

Interface:

```python
@dataclass(frozen=True)
class Config:
    backend_url: str
    orthanc_base_url: str
    orthanc_username: str
    orthanc_password: str

class MissingConfigError(Exception):
    """Raised when a required env var (other than PHANTOMSCAN_BACKEND_URL) is absent.
    The message names the missing variable."""

def load_config(env: Mapping[str, str]) -> Config:
    """Build Config from an env mapping. PHANTOMSCAN_BACKEND_URL falls back to the
    default; every other required variable, when absent, raises MissingConfigError
    naming that variable. Credentials accept either the PROVENANCE_ORTHANC_* name
    or the ORTHANC_* name."""
```

`load_config` takes an explicit `env` mapping (defaulting to `os.environ`) so tests can drive it without mutating process state. When a required variable other than `PHANTOMSCAN_BACKEND_URL` is missing, it raises `MissingConfigError` whose message names the variable; `server.py` converts that into a startup error result.

### `mcp/dicom_mcp/clients.py` — read-only HTTP clients

Responsibility: issue HTTP GET requests to the Backend and Orthanc, and derive slice ordering. The read-only guarantee is enforced by structure: the client type exposes a single `get()` method and no `post`/`put`/`delete`/`patch` methods exist on it.

```python
class HttpError(Exception):
    """Carries the HTTP status code and the requested URL so callers can
    distinguish 404 from other non-success statuses and name the failed request."""
    status_code: int
    url: str

class GetClient:
    """A GET-only HTTP client. The only request method is get(). It holds a base
    URL and optional basic-auth credentials. There is deliberately no method that
    performs any non-GET verb."""
    def get(self, path: str, *, params: dict | None = None) -> httpx.Response: ...

class BackendClient:
    """Wraps a GetClient for the PhantomScan Backend."""
    def list_scans(self) -> list[dict]:        # GET /scans
    def get_integrity(self, scan_id: str) -> dict:  # GET /scans/{id}/integrity

class OrthancClient:
    """Wraps a GetClient (with Orthanc basic auth) for the Orthanc REST API."""
    def series_instance_ids(self, series_id: str) -> list[str]:
        # GET /series/{series_id} -> raises HttpError(404) if series absent
    def instance_tags(self, instance_id: str) -> dict:
        # GET /instances/{instance_id}/simplified-tags (or /tags)
    def instance_pixel_values(self, instance_id: str) -> "numpy.ndarray":
        # GET /instances/{instance_id}/numpy (or DICOM file) -> stored pixel values
    def ordered_instance_ids(self, series_id: str) -> list[str]:
        # GET instance tags, sort by ImagePositionPatient z ascending (bottom->top)
```

**Slice ordering.** Orthanc returns the instances of a series in an unspecified order. `ordered_instance_ids` fetches each instance's tags, reads `ImagePositionPatient` (the third component is the z coordinate), and sorts the instance ids by z ascending. This yields the 0-based, bottom-to-top ordering mandated by `.kiro/steering/api.md`, so slice index `k` means the same thing here as everywhere else in PhantomScan. Slice `k` is `ordered_instance_ids(series_id)[k]`; an index outside `[0, len)` is out of range.

**Error mapping.** `GetClient.get` raises `HttpError(status_code, url)` on any non-2xx response. `series_instance_ids` surfaces a 404 (or empty/unknown series) as a not-found condition the tool layer turns into a scan-not-found error. Backend non-success is likewise surfaced with status and URL so `verify_scan` can distinguish 404 from other failures.

### `mcp/dicom_mcp/deid.py` — patient de-identification

Responsibility: remove every patient-identity tag from a tag mapping. Pure function, no I/O.

```python
def is_patient_field(keyword: str) -> bool:
    """True if the DICOM keyword begins with 'Patient' (e.g. PatientName,
    PatientID, PatientBirthDate, PatientAge)."""

def deidentify(tags: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of tags with every key whose keyword begins with 'Patient'
    removed. Non-patient tags are preserved unchanged."""
```

`deidentify` is applied to the tag mapping of every tool that returns DICOM tags (`read_tags`), and the rule is also respected by `slice_stats` (which returns only numeric HU statistics, never tags). The pure-function shape makes the de-identification invariant directly property-testable over arbitrary tag mappings.

### `mcp/dicom_mcp/server.py` — FastMCP application

Responsibility: construct the `FastMCP` app, build the clients from `Config`, register the four tools, and run over stdio. Must be runnable as a script.

```python
from mcp.server.fastmcp import FastMCP   # resolves to the INSTALLED SDK, not the repo mcp/ dir

mcp_app = FastMCP("phantomscan-dicom")

@mcp_app.tool()
def list_scans() -> list[dict]: ...
@mcp_app.tool()
def read_tags(scan_id: str, k: int) -> dict: ...
@mcp_app.tool()
def slice_stats(scan_id: str, k: int) -> dict: ...
@mcp_app.tool()
def verify_scan(scan_id: str) -> dict: ...

def main() -> None:
    # load_config(os.environ); on MissingConfigError, emit an error result naming the var
    mcp_app.run()   # stdio transport

if __name__ == "__main__":
    main()
```

The module-level import `from mcp.server.fastmcp import FastMCP` is the load-bearing line: because `mcp/` is not a package, `mcp` resolves to the installed SDK. A test asserts this resolution (`mcp.__file__` points inside `.venv`, not inside the repo `mcp/`).

### Tool designs

**`list_scans()`** — `BackendClient.list_scans()` issues `GET /scans`. For each returned scan, the tool returns the scan id, name, slice count, and seal status (the `status` field). A non-success Backend status produces an error result that identifies the failed Backend request (URL + status).

**`read_tags(scan_id, k)`** — `scan_id` is used directly as the Orthanc series id (in live mode the Backend scan id is the Orthanc series id). The tool calls `OrthancClient.ordered_instance_ids(scan_id)`, selects the instance at index `k`, reads its tags, runs `deidentify`, and returns the de-identified tags.
- If `k` is outside `[0, len(instances))` → slice-index-out-of-range error.
- If `scan_id` is not a series in Orthanc (including a fixture-mode id that maps to no series) → scan-not-found error.

**`slice_stats(scan_id, k)`** — selects slice `k` by the same ordering as `read_tags`, fetches stored pixel values, converts to HU with `HU = stored * RescaleSlope + RescaleIntercept`, applying DICOM defaults `RescaleSlope = 1`, `RescaleIntercept = 0` when either tag is absent, and returns `mean`, `std`, `min`, `max` HU. Same out-of-range and not-found errors as `read_tags`.

**`verify_scan(scan_id)`** — `BackendClient.get_integrity(scan_id)` issues `GET /scans/{id}/integrity` and returns the seal status (`status`) and the seal object's `checked_slices` and `tampered_slices`.
- Backend 404 → scan-not-found error.
- Other non-success status → error result identifying the failed Backend request.

## Data Models

The server works with lightweight dict/dataclass structures; the Backend's JSON contract is defined in `.kiro/steering/api.md` and `backend/app/schemas.py`.

**Config** (from `config.py`): `backend_url`, `orthanc_base_url`, `orthanc_username`, `orthanc_password` — all `str`.

**list_scans result item**:
```json
{ "id": "str", "name": "str", "slices": 0, "status": "signed_ok | signed_tampered | unsigned" }
```
`status` is the `Seal_Status` enumeration from `api.md` (`signed_ok`, `signed_tampered`, `unsigned`).

**read_tags result**: a mapping of DICOM keyword → value, with every `Patient*` keyword removed. Example keys: `Modality`, `SliceThickness`, `ImagePositionPatient`, `RescaleSlope`, `RescaleIntercept`.

**slice_stats result**:
```json
{ "mean_hu": 0.0, "std_hu": 0.0, "min_hu": 0.0, "max_hu": 0.0 }
```

**verify_scan result**:
```json
{ "status": "signed_ok | signed_tampered | unsigned", "checked_slices": 0, "tampered_slices": [0] }
```

**Error result**: every tool returns a structured error (rather than raising to the client) carrying a machine-readable `error` kind and a human message. Kinds:

| Kind | Meaning |
| --- | --- |
| `slice_index_out_of_range` | `k` not in `[0, slice_count)` |
| `scan_not_found` | series absent in Orthanc / Backend 404 |
| `backend_request_failed` | Backend non-success other than 404 (message names URL + status) |
| `config_missing` | required env var absent at startup (message names the variable) |

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

The pure, deterministic logic of this server (de-identification, slice ordering, HU conversion, config resolution, error mapping) is well suited to property-based testing. I/O against Orthanc and the Backend is faked, so request-level invariants (GET-only, error mapping) are exercised over generated inputs against recording fakes. The properties below were derived from the prework analysis after de-duplication.

### Property 1: De-identification removes every patient field

*For any* mapping of DICOM tags — including an arbitrary selection of keys whose keyword begins with `Patient` (e.g. `PatientName`, `PatientID`, `PatientBirthDate`, `PatientAge`) — the output of `deidentify`, and the full output of any tool, contains no key whose keyword begins with `Patient`, while every non-patient key is preserved unchanged.

**Validates: Requirements 3.3, 7.1, 7.2**

### Property 2: Every outbound request is a GET

*For any* sequence of tool invocations (`list_scans`, `read_tags`, `slice_stats`, `verify_scan`) with arbitrary valid arguments, every HTTP request recorded against the Orthanc fake and the Backend fake uses the `GET` method and no other.

**Validates: Requirements 6.1, 6.2**

### Property 3: Slice ordering is z-ascending and 0-based

*For any* set of DICOM instances with distinct `ImagePositionPatient` z values presented to the server in any order, `ordered_instance_ids` returns the instances sorted by z ascending (bottom to top), and selecting Slice_Index_K returns the instance with the (k+1)-th smallest z, treating index 0 as the bottom slice.

**Validates: Requirements 8.1, 8.2, 3.2, 4.4**

### Property 4: HU conversion applies rescale with DICOM defaults

*For any* stored pixel array and any `RescaleSlope` and `RescaleIntercept` values (including the case where either tag is absent, in which case slope defaults to 1 and intercept to 0), the computed HU array equals `stored * slope + intercept` elementwise, and the reported `mean_hu`, `std_hu`, `min_hu`, and `max_hu` equal the mean, standard deviation, minimum, and maximum of that HU array.

**Validates: Requirements 4.2, 4.3, 4.6**

### Property 5: Out-of-range slice index produces a slice-index error

*For any* scan with `n` ordered slices and any integer `k` outside the range `[0, n)`, both `read_tags` and `slice_stats` return a `slice_index_out_of_range` error result and perform no slice read.

**Validates: Requirements 3.4, 4.5**

### Property 6: An absent series produces a scan-not-found error

*For any* `scan_id` that Orthanc does not expose as a series (including a fixture-mode id that maps to no Orthanc series), `read_tags` and `slice_stats` return a `scan_not_found` error result.

**Validates: Requirements 3.5, 3.6, 4.7**

### Property 7: verify_scan maps Backend status to the correct error kind

*For any* non-success HTTP status the Backend returns for `GET /scans/{id}/integrity`, `verify_scan` returns `scan_not_found` when the status is 404 and `backend_request_failed` (naming the failed request) for every other non-success status; and for any success response it returns the seal status, `checked_slices`, and `tampered_slices`.

**Validates: Requirements 5.2, 5.3, 5.4**

### Property 8: list_scans output carries exactly the source-derived fields

*For any* `GET /scans` payload, every item `list_scans` returns contains exactly the scan id, name, slice count, and Seal_Status, each equal to the corresponding value in the source payload.

**Validates: Requirements 2.2**

### Property 9: Configuration resolution honors defaults, name precedence, and missing-var naming

*For any* environment mapping: when `PHANTOMSCAN_BACKEND_URL` is absent, `backend_url` resolves to `http://127.0.0.1:8000`; when both `PROVENANCE_ORTHANC_USERNAME` and `ORTHANC_USERNAME` (respectively the password pair) are present, the `PROVENANCE_ORTHANC_*` value is chosen; and when any required variable other than `PHANTOMSCAN_BACKEND_URL` is absent, `load_config` raises `MissingConfigError` whose message names that variable.

**Validates: Requirements 9.2, 9.4, 9.5, 9.8**

## Error Handling

Tools never leak exceptions to the MCP client. Each tool catches the typed exceptions below and returns a structured error result with an `error` kind and a human-readable message.

| Condition | Source | Error kind | Message content |
| --- | --- | --- | --- |
| `k` outside `[0, slice_count)` | tool layer | `slice_index_out_of_range` | states the index is out of range |
| Orthanc series absent / fixture-mode id | `OrthancClient` → `HttpError(404)` or empty series | `scan_not_found` | states the scan was not found |
| Backend `GET /scans/{id}/integrity` → 404 | `BackendClient` → `HttpError(404)` | `scan_not_found` | states the scan was not found |
| Backend non-success other than 404 | `BackendClient` → `HttpError(other)` | `backend_request_failed` | names the failed Backend request (URL + status) |
| `GET /scans` non-success | `BackendClient` → `HttpError` | `backend_request_failed` | names the failed Backend request |
| Required env var missing at startup | `config.load_config` → `MissingConfigError` | `config_missing` | names the missing variable |

Design decisions:

- **404 is distinguished from other non-success statuses** because `verify_scan` must report scan-not-found separately from a generic Backend failure (Requirements 5.3 vs 5.4). `HttpError` carries `status_code` so the tool layer can branch.
- **Missing-config is a startup error that names the variable** (Requirement 9.8), surfaced as a `config_missing` result rather than an unhandled traceback, so an operator sees exactly which variable to set.
- **Out-of-range is checked before any slice read**, so an invalid index never triggers an Orthanc fetch (keeps Property 5 and the GET-only property both clean).

## Testing Strategy

The test suite lives in `mcp/tests/` and must not shadow the Installed_SDK (no `tests/mcp/` package, no `mcp` module inside the suite). Tests run with no live services: Orthanc and the Backend are replaced with fake HTTP responses, and DICOM behavior uses synthetic `pydicom` slices built in-memory.

### Dual testing approach

- **Property-based tests** verify the universal properties above across generated inputs.
- **Unit / example tests** cover specific wiring, integration points, and edge cases that do not vary meaningfully with input.

### Property-based testing

- Library: **Hypothesis** (already present in the repo `.venv`; see the existing `.hypothesis/` cache).
- Each of the nine correctness properties is implemented by a **single** Hypothesis test running a **minimum of 100 iterations** (`@settings(max_examples=100)` or higher).
- Each property test is tagged with a comment in the form:
  `# Feature: dicom-mcp-server, Property {number}: {property_text}`
- Generators:
  - Property 1: tag mappings mixing arbitrary non-patient keywords with a random subset of `Patient*` keywords.
  - Property 3: lists of synthetic instances with distinct random z values, shuffled before ordering.
  - Property 4: random `int16` pixel arrays with random or absent slope/intercept, compared to a NumPy reference.
  - Property 5: random slice counts `n` and random `k` drawn outside `[0, n)`.
  - Property 7: statuses drawn from `{404}` and from other non-success codes.
  - Property 9: env mappings with/without each variable and with both credential names present.

### Mandatory tests (Requirement 12.5–12.7)

1. **No patient field in any tool output** — drives every tool against fakes whose DICOM data includes `Patient*` tags and asserts no output key begins with `Patient` (Property 1 at the tool-output level).
2. **Only GET requests issued** — a recording fake transport captures every request method across all four tools and asserts the method set is exactly `{"GET"}` (Property 2).
3. **`mcp` resolves to the Installed_SDK** — imports the server module and asserts `mcp.__file__` lives under `.venv` (site-packages), not under the repository `mcp/` directory.

### Unit / integration (example) tests

- `list_scans` / `verify_scan` happy path and the Backend-failure / 404 branches (Requirements 2.1/2.3, 5.1/5.3/5.4) — 1–2 fake-response examples each.
- Orthanc wiring for `read_tags` / `slice_stats` using synthetic `pydicom` instances (Requirements 3.1, 4.1).
- Server registers exactly the four tool names `list_scans`, `read_tags`, `slice_stats`, `verify_scan` (Requirements 1.1, 1.3).
- Structural read-only check: `GetClient` exposes no `post`/`put`/`delete`/`patch` attribute (Requirement 6.3).

### Static / smoke checks

- No `mcp/__init__.py`; the four modules exist under `mcp/dicom_mcp/` (Requirements 1.4, 1.5).
- `mcp/requirements.txt` exists and lists the MCP SDK plus every third-party runtime import (Requirement 10).
- `.kiro/settings/mcp.json` exists; `command` references the `.venv` interpreter, `args` reference `mcp/dicom_mcp/server.py`, env values are placeholders, and no credential values appear (Requirement 11).
- `.env.example` declares `PHANTOMSCAN_BACKEND_URL=http://127.0.0.1:8000` (Requirement 9.9) and source contains no credential values (Requirement 9.7).
- Tool output contains no clinical-accuracy claim (Requirement 13.3); every reported field is derived from a fake source response (Requirements 13.2).

## Medical-Safety Constraints

- **Public data only.** The server operates on public research dataset scans; no real patient data (Requirement 13.1).
- **De-identification.** Every tool output is stripped of `Patient*` tags before it leaves the server (Property 1).
- **Findings only from source.** Tool output states only data derived from Orthanc or the Backend response — no guesses, no diagnosis, no treatment advice (Requirement 13.2).
- **No clinical-accuracy claim.** Output carries no claim of clinical accuracy (Requirement 13.3).
- Research demo. Not for clinical use.
