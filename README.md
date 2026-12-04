# PhantomScan

**A tumour that was never there.**

> Research demo. Not for clinical use. Public CT-GAN data only.

![PhantomScan landing page: 3D lungs with an injected nodule highlighted and a "seal broken" card](docs/images/landing.webp)

*The PhantomScan landing page. The scan, slice counts and scores shown here are sample data.*

**Live site:** https://phantomscan.vercel.app/3d · **API:** https://phantomscan-api.onrender.com/scans

## The problem

Once a CT scan leaves the scanner, its pixels can be edited. Researchers have shown that a
generative model can insert a convincing lung tumour into a healthy scan, or erase a real one,
and that radiologists miss it (Mirsky et al., CT-GAN, USENIX Security 2019). A faked cancer leads
to needless treatment. An erased one goes untreated. Today a hospital's image archive (PACS) has no
way to tell an edited scan from a real one.

## What PhantomScan does

PhantomScan checks whether a CT scan has been changed since it was taken. If it has, it shows you
where, slice by slice and in 3D.

- **Track 1: Provenance seal.** The moment a scan reaches the PACS, every slice is sealed: its
  pixel data and identifiers are hashed (SHA-256) and signed with an ECDSA P-256 key (a local key
  file by default, or AWS KMS). When the scan is opened later, every slice is checked against its
  seal. One changed pixel breaks the seal, and PhantomScan names the exact slice.
- **Track 2: Forensics for unsealed scans.** Older scans have no seal. For these, a physics check
  looks for breaks in the scanner's natural noise pattern and flags suspicious slices. An AI stage
  that localises the edit exists but is experimental and **off by default** (`ML_AI_MODE=off`).
- **Plain-English report.** Each scan gets a short summary of what was checked and what was found.
  It states only what the checks found, never a diagnosis (Amazon Bedrock, with a template fallback).
- **3D viewer.** The web app shows the lungs in 3D, with the changed region highlighted and
  axial, coronal and sagittal slice views.
- **MCP server for AI assistants.** Read-only tools let an assistant list scans, verify seals and
  read de-identified slice data. They never return patient identifiers.

Every scan ends up in one of three states:

| Status | Meaning |
|---|---|
| `signed_ok` | Every slice matches its seal. The scan is unchanged since it reached the PACS. |
| `signed_tampered` | One or more slices no longer match their seal. The changed slices are listed. |
| `unsigned` | No seal exists. The physics check gives a list of suspicious slices instead. |

## Who it is for

- **Radiologists:** confirm a scan is untouched before reading it.
- **Hospital security teams:** detect tampering in the PACS and see exactly what changed.
- **Researchers:** a public, reproducible baseline for medical image integrity.

## Built with Kiro

Built for Kiroween 2026 (Frankenstein category). Every feature began as a Kiro spec (requirements,
design with correctness properties, tasks) in [`.kiro/specs/`](.kiro/specs). Shared rules live in
[`.kiro/steering/`](.kiro/steering), agent hooks in [`.kiro/hooks/`](.kiro/hooks), and the custom
DICOM MCP server is registered in [`.kiro/settings/mcp.json`](.kiro/settings/mcp.json).

Team: Anshika (security and backend), Ishika (ML), Neel (frontend).

## Architecture

- **Orthanc** (`docker-compose.yml`): the PACS that receives scans over DICOM (AE title `PHANTOMSCAN`, port 4242; REST on 8042).
- **Sealer** (`backend/provenance/`, run as `python -m provenance`): polls Orthanc's change log, signs each new slice (local key or AWS KMS) and stores the seal in a SQLite ledger. A re-uploaded slice with a known SOPInstanceUID is never re-signed.
- **Backend API** (`backend/app/`, FastAPI): `/scans`, `/scans/{id}/integrity`, plus NRRD volume and mask endpoints. Runs in `fixture` mode (committed synthetic scans, no AWS needed) or `live` mode (Orthanc + ledger + forensics).
- **Forensics** (`ml/`): physics check and the experimental AI stage. See [ml/MODEL_CARD.md](ml/MODEL_CARD.md).
- **DICOM MCP server** (`mcp/dicom_mcp/`): read-only tools (`list_scans`, `verify_scan`, `read_tags`, `slice_stats`) for AI assistants. It never returns patient identifiers. Registered in `.kiro/settings/mcp.json`.
- **Frontend** (`frontend/`, Next.js): scan list, scan report and VTK.js 3D viewer, plus a standalone 3D demo page at `/3d/index.html` (sample data). By Neel.
- **Scripts** (`scripts/`): `send_scan.py` (C-STORE a folder to Orthanc), `tamper_slice.py` (attacker simulation), `prepare_demo.py`. See [scripts/README.md](scripts/README.md).

## Quick start: fixture mode

No Docker or AWS needed. The API serves three committed synthetic scans: signed and clean, signed and tampered, and unsigned.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd backend && ../.venv/bin/uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000/scans.

## Quick start: live mode

```bash
cp .env.example .env          # set ORTHANC_PASSWORD; no AWS needed (local signer)
docker compose up -d orthanc sealer
.venv/bin/pip install -r scripts/requirements.txt -r ml/requirements.txt
.venv/bin/python scripts/send_scan.py path/to/scan_folder
.venv/bin/python scripts/tamper_slice.py <orthanc-series-id> <k>
cd backend && SOURCE_MODE=live ../.venv/bin/uvicorn app.main:app
```

The sealer container and the API share one ledger in `backend/data/`
(`PROVENANCE_LEDGER_PATH=data/provenance_ledger.db`). After tampering, the scan reports
`signed_tampered` with the edited slice listed.

## Deploy

Free, with no AWS account needed. See [deploy/README.md](deploy/README.md):
- an always-on API on Render's free plan (`render.yaml`, fixture scans)
- the full live demo on your laptop with Docker
- an optional free Cloudflare tunnel for a public live URL

[deploy/EC2.md](deploy/EC2.md) is the optional paid route: AWS KMS on one EC2
instance, about $1.25/day.

## Environment

All settings come from environment variables. [.env.example](.env.example) lists each one with
placeholder values. Copy it to `.env`, which is gitignored. The default setup needs no AWS. If you
turn on KMS or Bedrock, AWS credentials come from the standard AWS environment variables, a profile, or an IAM role. They are never
committed and never baked into images. Key settings:

- `SOURCE_MODE`: `fixture` (default) or `live`.
- `PROVENANCE_SIGNER`: `local` (default, free; key file `backend/data/signing_key.pem`, never committed) or `kms` (with `PROVENANCE_KMS_KEY_ID`).
- `PROVENANCE_ORTHANC_*`, `PROVENANCE_LEDGER_PATH`: shared by the sealer and the API.
- `ML_AI_MODE`: `off` (default), `experimental` or `ok`.
- `BEDROCK_MODEL_ID`: leave unset to use the template report.

## Data

Public data only. No real patient data is used or stored.

- **Forensics research and demo scans:** the CT-GAN tampered CT dataset (Mirsky et al., "CT-GAN: Malicious
  Tampering of 3D Medical Imagery using Deep Learning", USENIX Security 2019; UCI ML Repository
  #520, CC BY 4.0). It has 100 lung CT scans from 98 patients, with injected and removed tumours.
- **API fixtures:** `backend/fixtures/` holds synthetic volumes generated by
  `backend/fixtures/generate.py`. They contain no patient identifiers.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest tests -q
```

```bash
.venv/bin/python -m pytest ml/tests -q
```

```bash
.venv/bin/python -m pytest mcp/tests -q
```

```bash
.venv/bin/python -m pytest scripts/tests -q
```

The ml, mcp and scripts suites need their own `requirements.txt` installed. The
ml suite needs `torch` for the older CNN tests.

## License

MIT. See [LICENSE](LICENSE).
