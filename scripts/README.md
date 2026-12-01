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
