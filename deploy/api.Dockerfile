# Image for the integrity API (live mode) and the one-shot demo loader.
# Build context is the repo root: the API imports ml/ and the loader lives in
# scripts/. torch/monai are NOT installed: the demo runs with ML_AI_MODE=off
# (physics only), and the physics path never imports them.
# Research demo. Not for clinical use.
FROM python:3.11-slim

WORKDIR /app

# Python deps first so the layer caches across code changes.
COPY backend/requirements.txt backend/requirements.txt
COPY scripts/requirements.txt scripts/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt -r scripts/requirements.txt

COPY backend/ backend/
COPY ml/ ml/
COPY scripts/ scripts/
COPY data/demo/demo.yaml data/demo/demo.yaml

# Run as an unprivileged user; it only needs to write the cache and ledger dirs.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/backend/cache /data \
    && chown -R app:app /app/backend/cache /data
USER app

# backend/ is the working directory: app.main and provenance resolve from here,
# and the live source puts the repo root (/app) on sys.path to import ml.
WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
