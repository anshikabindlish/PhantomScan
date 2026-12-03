# scripts

Utility scripts for running PhantomScan locally.

> Research demo. Not for clinical use. Use public datasets only; do not send
> real patient data to this Orthanc.

## 1. Configure credentials

Orthanc's REST API is protected by basic auth, read from the environment. Copy
the example env file and set a username and password:

```sh
cp .env.example .env
# edit .env: set ORTHANC_USERNAME and ORTHANC_PASSWORD
```

`.env` is gitignored. `docker-compose.yml` reads these variables when it starts
Orthanc.

## 2. Start Orthanc

From the repo root:

```sh
docker compose up -d
```

This runs the `orthancteam/orthanc` image with:

- **8042** — REST API and web UI (`http://localhost:8042`, basic auth from
  `.env`).
- **4242** — DICOM, AE title **PHANTOMSCAN** (used for C-STORE).
- a named volume `orthanc-data`, so stored scans survive restarts.

Check it is up:

```sh
curl -u "$ORTHANC_USERNAME:$ORTHANC_PASSWORD" http://localhost:8042/system
```

Stop it with `docker compose down` (data is kept). To also delete the stored
scans, add `-v`: `docker compose down -v`.

## 3. Send a scan

`send_scan.py` takes a folder of `.dcm` files and stores each slice in Orthanc
over DICOM C-STORE, printing one line per slice.

Install the dependencies once:

```sh
pip install -r scripts/requirements.txt
```

Then send a folder:

```sh
python scripts/send_scan.py path/to/scan_folder
```

Connection defaults (host `127.0.0.1`, port `4242`, called AE title
`PHANTOMSCAN`, calling AE title `SEND_SCAN`) come from the environment
(`ORTHANC_HOST`, `ORTHANC_DICOM_PORT`, `ORTHANC_AET`, `SENDER_AET`) and can be
overridden per run:

```sh
python scripts/send_scan.py path/to/scan_folder \
    --host 127.0.0.1 --port 4242 \
    --called-aet PHANTOMSCAN --calling-aet SEND_SCAN
```

Example output:

```
Connecting to PHANTOMSCAN@127.0.0.1:4242 as SEND_SCAN ...
[1/64] slice-001.dcm: stored
[2/64] slice-002.dcm: stored
...
[64/64] slice-064.dcm: stored
Done: 64 stored, 0 failed, 64 total.
```

The script exits non-zero if any slice fails, so it can be used in a pipeline.
Stored slices then appear in the Orthanc web UI at `http://localhost:8042`.

## 4. Tamper with a stored slice (attacker simulation)

`tamper_slice.py` edits one slice of a series that is already stored in
Orthanc, to simulate an attacker changing a scan after it left the scanner. It
downloads the slice over the REST API, adds `+150 HU` to a `20x20` pixel patch
(converted to stored pixel values with the slice's RescaleSlope /
RescaleIntercept and clipped to the pixel dtype range), and uploads the edited
instance back in place of the original (same SOPInstanceUID: the old instance
is deleted, then the edited bytes are POSTed to `/instances`).

It deliberately does **not** re-sign the slice, so a sealed (Track 1) scan
fails signature verification afterwards.

> Research demo. Not for clinical use. Use public datasets only.

Connection settings come from the environment (see `.env.example`):
`PROVENANCE_ORTHANC_BASE_URL` (REST base URL, default
`http://127.0.0.1:8042`), `ORTHANC_USERNAME`, `ORTHANC_PASSWORD`.

Pass the Orthanc **series ID** (copy it from the web UI or the REST API) and a
0-based slice index `k`, sorted by `ImagePositionPatient` z (bottom to top), the
same order the rest of the app uses:

```sh
python scripts/tamper_slice.py <series-id> <k>
```

By default the patch is centred in the slice. Override the top-left corner,
patch size, or HU delta:

```sh
python scripts/tamper_slice.py <series-id> <k> --i0 100 --j0 120 \
    --patch 20 --delta-hu 150
```

Example output:

```
Research demo. Not for clinical use. Use public datasets only.
series:          6f1b...e2
k:               12 (z=37.5)
SOPInstanceUID:  1.2.840.113619.2.55.3.6...
patch:           i=246..266, j=246..266 (20x20 px in a 512x512 slice)
delta:           +150 HU (slope=1, intercept=-1024)
mean HU before:  -412.30
mean HU after:   -262.30
re-stored as:    Orthanc instance 9ac3...71
NOTE: the slice was NOT re-signed; a sealed scan will now fail signature verification.
```

## 5. Seal new scans (Track 1 poller)

The `sealer` service runs `python -m provenance`, which watches Orthanc's change
log and seals every new instance into the provenance ledger (SHA-256 digest +
AWS KMS signature). It reads only `PROVENANCE_*` from the environment; no secret
is baked into the image.

> Research demo. Not for clinical use. Use public datasets only.

### Configure

Set these in `.env` (see `.env.example`):

- `PROVENANCE_KMS_KEY_ID` — the asymmetric ECC_NIST_P256 KMS key (id or ARN).
- `PROVENANCE_AWS_REGION` — region for the KMS client.
- `ORTHANC_USERNAME` / `ORTHANC_PASSWORD` — Orthanc REST basic auth (the service
  maps these onto `PROVENANCE_ORTHANC_USERNAME` / `PROVENANCE_ORTHANC_PASSWORD`).
- `PROVENANCE_POLL_INTERVAL_SECONDS` — seconds between polls (default `10`).

AWS credentials for KMS come from the environment (`AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN` for temporary credentials).

### Run under Docker Compose

From the repo root:

```sh
docker compose up -d sealer
```

This builds `backend/Dockerfile`, waits for `orthanc`, and loops `poll_once`
every `PROVENANCE_POLL_INTERVAL_SECONDS`, logging one line per sealed slice. A
transient Orthanc error is logged and retried on the next tick; the service does
not crash on it. The ledger and poll-state SQLite files live in `backend/data/`
on the host, bind-mounted at `/data` in the container, so seals and poll progress
survive restarts. Keep `PROVENANCE_LEDGER_PATH=data/provenance_ledger.db` in
`.env`: the API resolves relative paths against `backend/`, so the API on the
host and the sealer in Docker read and write the one ledger file.

Follow the logs:

```sh
docker compose logs -f sealer
```

### Run directly (one-shot or local loop)

From `backend/` (so the `provenance` package resolves), with the same
`PROVENANCE_*` environment:

```sh
# Seal everything currently in the change log once, then exit:
python -m provenance --once

# Or run the continuous loop (Ctrl-C to stop):
python -m provenance
```

Relative ledger/poll-state paths resolve against `backend/`, so a local run and
the API share the same ledger regardless of the directory you launch from.

## Load and warm the demo scans

`load_demo.py` sends every scan in `data/demo/demo.yaml` to Orthanc, waits for
the sealer to seal them, then requests each scan's integrity, volume and mask
once so the slow first-time analysis is cached before anyone opens the viewer.
It is safe to re-run. The deploy compose file runs it as the one-shot
`demo-loader` service.

```sh
python scripts/load_demo.py                       # local: API on :8000, Orthanc on :4242
python scripts/load_demo.py --api http://api:8000 --orthanc-host orthanc
```

The demo.yaml paths are relative to the repo root, or to `DEMO_DATA_ROOT` when
set. Put the three CT-GAN scans at `data/ctgan/scans/exp1/{1356,4142,1779}`
(public CT-GAN dataset, UCI #520). It ends by printing each scan's API id, which
is also the Orthanc series id that `tamper_slice.py` takes.

> Research demo. Not for clinical use. Public CT-GAN scans only.
