# Running and sharing the PhantomScan demo for free

> Research demo. Not for clinical use. Public CT-GAN scans only.

It costs nothing and needs no AWS account:

| Part | Where it runs | Cost |
|---|---|---|
| Always-on API for judges and the frontend (fixture scans) | Render free plan (`render.yaml`) | $0 |
| Full live demo: Orthanc, sealer, API, tamper | Your laptop with Docker Desktop | $0 |
| Public URL for the live demo while you present | Cloudflare quick tunnel | $0 |
| Slice signing | Local ECDSA P-256 key file (`PROVENANCE_SIGNER=local`) | $0 |
| Plain-English report | Built-in template (`BEDROCK_MODEL_ID` empty) | $0 |

The local key uses the same algorithm as AWS KMS (ECDSA P-256 over the SHA-256
digest), so seals, verification and tamper detection behave the same.
Switching to KMS later only needs `PROVENANCE_SIGNER=kms` and a key id. See
[EC2.md](EC2.md) for that paid route.

## 1. Always-on API on Render

1. Sign in at https://render.com with GitHub. The free plan needs no card.
2. Go to **New → Blueprint** and pick the PhantomScan repo. Render reads
   `render.yaml` and creates `phantomscan-api`.
3. When asked for `FRONTEND_PROD_URL`, enter Neel's Vercel URL, for example
   `https://phantomscan.vercel.app`. You can fill it in later under
   **Environment**.
4. After the build, open `https://phantomscan-api.onrender.com/scans`. Your URL
   may differ. You should see 3 scans.

Send Neel that URL for `NEXT_PUBLIC_API_URL`. The free plan sleeps after 15
minutes without traffic, so the first request after that takes about a minute.
Open the URL yourself just before judging or recording.

## 2. Full live demo on your laptop

One-time setup: install Docker Desktop, put the three CT-GAN scans in
`data/ctgan/scans/exp1/{1356,4142,1779}`, then:

```bash
cp .env.example .env        # set a real ORTHANC_PASSWORD; leave the AWS lines empty
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt -r scripts/requirements.txt
```

Each time:

```bash
docker compose up -d orthanc sealer
cd backend && SOURCE_MODE=live ../.venv/bin/uvicorn app.main:app --port 8000
```

In a second terminal:

```bash
.venv/bin/python scripts/load_demo.py
.venv/bin/python scripts/tamper_slice.py <scan id> 42
curl http://127.0.0.1:8000/scans/<scan id>/integrity
```

The sealer creates `backend/data/signing_key.pem` (mode 0600, gitignored) on its
first run. It writes seals to `backend/data/provenance_ledger.db`, which the API
on your laptop reads. Never commit or share the key file.

To start over, stop everything, delete `backend/data/`, and run
`docker compose down -v`.

## 3. Public URL for the live demo (optional)

```bash
brew install cloudflared
cloudflared tunnel --url http://localhost:8000
```

It prints a `https://<random>.trycloudflare.com` URL that works while the
command runs, with no account needed. To point the deployed frontend at your
laptop during a live demo, use that URL as its API URL. Also start the laptop
API with `FRONTEND_PROD_URL=<Neel's Vercel URL>` so the browser allows the calls
(CORS).
