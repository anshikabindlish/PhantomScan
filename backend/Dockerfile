# Image for the provenance seal poller (`python -m provenance`).
# Research demo. Not for clinical use.
FROM python:3.11-slim

WORKDIR /app/backend

# Install Python deps first so the layer caches across code changes.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The provenance package is imported as a top-level module, run from backend/.
COPY . .

# `python -m provenance` must run with backend/ as the working directory so the
# package resolves and relative ledger paths anchor consistently.
CMD ["python", "-m", "provenance"]
