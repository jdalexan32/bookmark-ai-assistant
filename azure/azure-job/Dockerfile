# azure-job/Dockerfile

# ── builder stage: install Python deps ────────────────────────────────────────
FROM python:3.12-slim

WORKDIR /app

# Minimal system deps
RUN apt-get update && apt-get install -y \
    build-essential \
    git \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first (better caching)
COPY azure-job/requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Copy only what the job needs
COPY azure-job/azure_ingest_upsert.py .
COPY vector_db.py .
COPY text_normalization.py .

CMD ["python", "azure_ingest_upsert.py"]
