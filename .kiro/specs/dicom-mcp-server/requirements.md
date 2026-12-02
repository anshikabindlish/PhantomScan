# Requirements Document

## Introduction

The DICOM MCP Server is a Python Model Context Protocol (MCP) server for the PhantomScan project. The server code lives in the `mcp/dicom_mcp/` package (modules `server.py`, `config.py`, `clients.py`, and `deid.py`); the repository `mcp/` directory contains no `mcp/__init__.py` so the installed MCP Python SDK imported as `mcp` is never shadowed by the repository folder. The server is built with the official MCP Python SDK (FastMCP) and communicates over the stdio transport. The server exposes four read-only tools that let an MCP client inspect CT scans without touching clinical systems directly: list scans, read de-identified DICOM tags for a slice, compute Hounsfield-unit statistics for a slice, and report the seal verification result for a scan.

The server reads scan listings and seal results from the PhantomScan backend (`backend/app`, endpoints `GET /scans` and `GET /scans/{id}/integrity` per `.kiro/steering/api.md`) and reads per-slice DICOM data from the Orthanc REST API. All operations are read-only: only HTTP GET requests are issued to Orthanc and the backend. All configuration is supplied through environment variables, reusing names already present in `.env.example`; no secrets appear in code. Patient identity fields are removed from every tool response. The server targets public research datasets only and makes no clinical-accuracy claims.

This document covers the server behavior, its tools, de-identification and read-only safety guarantees, configuration, test obligations, the `mcp/requirements.txt` dependency manifest, and the MCP client registration file `.kiro/settings/mcp.json`.

## Glossary

- **MCP_Server**: The PhantomScan DICOM MCP server process defined in the `mcp/dicom_mcp/` package (modules `server.py`, `config.py`, `clients.py`, and `deid.py`), built on the MCP Python SDK (FastMCP) and communicating over the stdio transport. The repository `mcp/` directory is not itself a Python package and contains no `mcp/__init__.py`, so the installed MCP Python SDK imported as `mcp` is never shadowed.
- **MCP_Client**: Any Model Context Protocol client that connects to the MCP_Server over stdio and invokes the server's tools.
- **Backend**: The PhantomScan FastAPI service in `backend/app`, exposing `GET /scans` and `GET /scans/{id}/integrity` as defined in `.kiro/steering/api.md`.
- **Orthanc**: The DICOM store exposing a REST API, read by the MCP_Server to retrieve per-slice DICOM data.
- **Slice_Index_K**: A 0-based slice index into a scan, where slices are sorted by DICOM ImagePositionPatient z value from bottom to top, matching the ordering defined in `.kiro/steering/api.md`.
- **Patient_Field**: Any DICOM tag whose keyword begins with "Patient", including PatientName, PatientID, and PatientBirthDate.
- **HU**: Hounsfield Units, the CT density scale computed from raw stored pixel values using the DICOM RescaleSlope and RescaleIntercept tags (HU = stored_value * RescaleSlope + RescaleIntercept).
- **Seal_Status**: The scan integrity status enumeration from `.kiro/steering/api.md`, one of "signed_ok", "signed_tampered", or "unsigned".
- **Tool**: A read-only function the MCP_Server registers and exposes to the MCP_Client.
- **Scan_Id**: The scan identifier the Backend returns from `GET /scans`. In live mode the Scan_Id is the Orthanc series id, and the read_tags and slice_stats Tools use the Scan_Id directly as the Orthanc series id.
- **Installed_SDK**: The MCP Python SDK installed in the repository `.venv` environment and imported as `mcp` (for example `from mcp.server.fastmcp import FastMCP`), as distinct from the repository `mcp/` directory.
- **Config_File**: The MCP client registration file at `.kiro/settings/mcp.json` that records the MCP_Server entry.
- **Requirements_Manifest**: The `mcp/requirements.txt` file listing the MCP_Server's Python dependencies.

## Requirements

### Requirement 1: MCP Server Startup and Transport

**User Story:** As an MCP client developer, I want a Python MCP server that runs over stdio, so that I can connect a client to PhantomScan scan inspection tools.

#### Acceptance Criteria

1. THE MCP_Server SHALL use the MCP Python SDK FastMCP application interface to register and expose tools.
2. WHEN the MCP_Server is started, THE MCP_Server SHALL communicate with the MCP_Client over the stdio transport.
3. WHEN the MCP_Server starts, THE MCP_Server SHALL register the tools named list_scans, read_tags, slice_stats, and verify_scan.
4. THE MCP_Server SHALL reside in the `mcp/dicom_mcp/` package of the repository, comprising the modules `server.py`, `config.py`, `clients.py`, and `deid.py`.
5. THE repository `mcp/` directory SHALL contain no `mcp/__init__.py` file.
6. WHEN the MCP_Server module imports the name `mcp`, THE MCP_Server SHALL resolve the import to the Installed_SDK rather than to the repository `mcp/` directory.
7. THE MCP_Server module `mcp/dicom_mcp/server.py` SHALL be runnable as a script.

### Requirement 2: List Scans Tool

**User Story:** As an MCP client user, I want to list available scans, so that I can choose a scan to inspect.

#### Acceptance Criteria

1. WHEN the MCP_Client invokes the list_scans Tool, THE MCP_Server SHALL retrieve the scan list by issuing an HTTP GET request to the Backend `GET /scans` endpoint.
2. WHEN the list_scans Tool returns, THE MCP_Server SHALL include for each scan the scan id, the scan name, the slice count, and the Seal_Status.
3. IF the Backend returns a non-success HTTP status for the `GET /scans` request, THEN THE MCP_Server SHALL return an error result identifying the failed Backend request.

### Requirement 3: Read Tags Tool

**User Story:** As an MCP client user, I want to read the key DICOM tags of a specific slice, so that I can inspect acquisition metadata without exposing patient identity.

#### Acceptance Criteria

1. WHEN the MCP_Client invokes the read_tags Tool with a Scan_Id and a Slice_Index_K, THE MCP_Server SHALL retrieve the DICOM tags for the slice at Slice_Index_K by issuing HTTP GET requests to Orthanc using the Scan_Id as the Orthanc series id.
2. WHEN the read_tags Tool selects a slice, THE MCP_Server SHALL identify the slice using Slice_Index_K ordering.
3. WHEN the read_tags Tool returns, THE MCP_Server SHALL exclude every Patient_Field from the returned tags.
4. IF the requested Slice_Index_K is outside the range of available slices for the scan, THEN THE MCP_Server SHALL return an error result stating that the slice index is out of range.
5. IF the Scan_Id is not present as a series in Orthanc, THEN THE MCP_Server SHALL return an error result stating that the scan was not found.
6. IF the Backend operates in fixture mode such that the Scan_Id does not map to an Orthanc series, THEN THE MCP_Server SHALL return an error result stating that the scan was not found.

### Requirement 4: Slice Statistics Tool

**User Story:** As an MCP client user, I want Hounsfield-unit statistics for a slice, so that I can assess the slice's density characteristics.

#### Acceptance Criteria

1. WHEN the MCP_Client invokes the slice_stats Tool with a Scan_Id and a Slice_Index_K, THE MCP_Server SHALL retrieve the slice pixel data for the slice at Slice_Index_K by issuing HTTP GET requests to Orthanc using the Scan_Id as the Orthanc series id.
2. WHEN the slice_stats Tool computes statistics, THE MCP_Server SHALL convert stored pixel values to HU using the slice RescaleSlope and RescaleIntercept tags.
3. WHEN the slice_stats Tool returns, THE MCP_Server SHALL include the mean HU, the standard deviation of HU, the minimum HU, and the maximum HU of the slice.
4. WHEN the slice_stats Tool selects a slice, THE MCP_Server SHALL identify the slice using Slice_Index_K ordering.
5. IF the requested Slice_Index_K is outside the range of available slices for the scan, THEN THE MCP_Server SHALL return an error result stating that the slice index is out of range.
6. WHERE a slice omits the RescaleSlope or RescaleIntercept tag, THE MCP_Server SHALL apply the DICOM default of RescaleSlope 1 and RescaleIntercept 0 when converting stored pixel values to HU.
7. IF the Scan_Id is not present as a series in Orthanc, THEN THE MCP_Server SHALL return an error result stating that the scan was not found.

### Requirement 5: Verify Scan Tool

**User Story:** As an MCP client user, I want the seal verification result for a scan, so that I can tell whether the scan's pixel data was tampered with.

#### Acceptance Criteria

1. WHEN the MCP_Client invokes the verify_scan Tool with a scan_id, THE MCP_Server SHALL retrieve the integrity result by issuing an HTTP GET request to the Backend `GET /scans/{id}/integrity` endpoint.
2. WHEN the verify_scan Tool returns, THE MCP_Server SHALL include the Seal_Status, the checked_slices count, and the tampered_slices list from the Backend seal result.
3. IF the Backend returns HTTP 404 for the `GET /scans/{id}/integrity` request, THEN THE MCP_Server SHALL return an error result stating that the scan was not found.
4. IF the Backend returns a non-success HTTP status other than 404 for the `GET /scans/{id}/integrity` request, THEN THE MCP_Server SHALL return an error result identifying the failed Backend request.

### Requirement 6: Read-Only Safety

**User Story:** As a hospital security team member, I want the MCP server to be strictly read-only, so that scan inspection can never modify or delete stored data.

#### Acceptance Criteria

1. THE MCP_Server SHALL issue only HTTP GET requests to Orthanc.
2. THE MCP_Server SHALL issue only HTTP GET requests to the Backend.
3. THE MCP_Server SHALL expose only Tools that read data.

### Requirement 7: Patient De-identification

**User Story:** As a radiologist, I want all patient identity fields removed from server output, so that the demo never exposes patient identity.

#### Acceptance Criteria

1. WHEN any Tool produces output, THE MCP_Server SHALL exclude PatientName, PatientID, and PatientBirthDate from the output.
2. WHEN any Tool produces output, THE MCP_Server SHALL exclude every Patient_Field from the output.

### Requirement 8: Slice Ordering Consistency

**User Story:** As an MCP client user, I want slice indexing to match the rest of PhantomScan, so that a slice index means the same thing across the app.

#### Acceptance Criteria

1. WHEN any Tool selects a slice by Slice_Index_K, THE MCP_Server SHALL order the scan slices by DICOM ImagePositionPatient z value from bottom to top.
2. WHEN any Tool selects a slice by Slice_Index_K, THE MCP_Server SHALL treat Slice_Index_K as 0-based.

### Requirement 9: Environment-Driven Configuration

**User Story:** As an operator, I want all configuration supplied through environment variables, so that endpoints and credentials stay out of the source code.

#### Acceptance Criteria

1. WHEN the MCP_Server starts, THE MCP_Server SHALL read the Backend base URL from the PHANTOMSCAN_BACKEND_URL environment variable.
2. IF the PHANTOMSCAN_BACKEND_URL environment variable is absent when the MCP_Server starts, THEN THE MCP_Server SHALL use the Backend base URL default `http://127.0.0.1:8000`.
3. WHEN the MCP_Server starts, THE MCP_Server SHALL read the Orthanc base URL from the PROVENANCE_ORTHANC_BASE_URL environment variable.
4. WHEN the MCP_Server starts, THE MCP_Server SHALL read the Orthanc basic-auth username from the PROVENANCE_ORTHANC_USERNAME environment variable or the ORTHANC_USERNAME environment variable.
5. WHEN the MCP_Server starts, THE MCP_Server SHALL read the Orthanc basic-auth password from the PROVENANCE_ORTHANC_PASSWORD environment variable or the ORTHANC_PASSWORD environment variable.
6. WHEN the MCP_Server issues an HTTP GET request to Orthanc, THE MCP_Server SHALL authenticate using the configured Orthanc basic-auth username and password.
7. THE MCP_Server source code SHALL contain no credential values.
8. IF a required environment variable other than PHANTOMSCAN_BACKEND_URL is absent when the MCP_Server starts, THEN THE MCP_Server SHALL return an error result that names the missing environment variable.
9. THE `.env.example` file SHALL declare the PHANTOMSCAN_BACKEND_URL environment variable with the default value `http://127.0.0.1:8000`.

### Requirement 10: Dependency Manifest

**User Story:** As a developer, I want the MCP server to declare its own dependencies, so that I can install it independently of the other PhantomScan components.

#### Acceptance Criteria

1. THE Requirements_Manifest SHALL exist at `mcp/requirements.txt`.
2. THE Requirements_Manifest SHALL list the MCP Python SDK dependency used by the MCP_Server.
3. THE Requirements_Manifest SHALL list every third-party Python dependency the MCP_Server imports at run time.

### Requirement 11: MCP Client Registration File

**User Story:** As an MCP client user, I want a ready-to-use registration entry, so that I can connect the client to the MCP server.

#### Acceptance Criteria

1. THE Config_File SHALL exist at `.kiro/settings/mcp.json`.
2. THE Config_File SHALL contain an entry for the MCP_Server whose launch command references the repository `.venv` Python interpreter.
3. THE Config_File SHALL contain an entry for the MCP_Server whose arguments reference the MCP_Server module `mcp/dicom_mcp/server.py` in the repository.
4. WHERE the Config_File entry defines environment values for the MCP_Server, THE Config_File SHALL set those values to placeholders.
5. THE Config_File SHALL contain no credential values.

### Requirement 12: Test Coverage With Fakes

**User Story:** As a developer, I want the test suite to run without live services, so that tests are fast, deterministic, and safe.

#### Acceptance Criteria

1. THE MCP_Server test suite SHALL reside in the `mcp/tests/` directory.
2. THE MCP_Server test suite SHALL NOT shadow the Installed_SDK.
3. WHEN the MCP_Server test suite runs, THE MCP_Server test suite SHALL use fake HTTP responses in place of live Orthanc and live Backend services.
4. WHEN the MCP_Server test suite exercises DICOM slice behavior, THE MCP_Server test suite SHALL use synthetic pydicom slices.
5. THE MCP_Server test suite SHALL include a test asserting that no Tool output contains any Patient_Field.
6. THE MCP_Server test suite SHALL include a test asserting that only HTTP GET requests are issued to Orthanc and the Backend.
7. THE MCP_Server test suite SHALL include a test asserting that the MCP_Server module resolves the name `mcp` to the Installed_SDK.

### Requirement 13: Research-Demo Scope

**User Story:** As a project maintainer, I want the server confined to research-demo use, so that PhantomScan's medical-safety rules are upheld.

#### Acceptance Criteria

1. THE MCP_Server SHALL operate only on public research dataset scans.
2. WHEN any Tool reports findings, THE MCP_Server SHALL state only data derived from Orthanc or the Backend response.
3. THE MCP_Server SHALL omit any claim of clinical accuracy from Tool output.
