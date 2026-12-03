# Zero-cost production backend image for Render Free (<= 512 MB RAM)
# Installs ONLY core runtime dependencies (DuckDB, FastAPI, rank-bm25, MCP, SQLGlot)
# without heavy PyTorch / sentence-transformers / faiss-cpu / yfinance packages.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    QUANTOUR_DUCKDB_THREADS=1 \
    QUANTOUR_DUCKDB_MEMORY_LIMIT=64MB \
    QUANTOUR_ENVIRONMENT=production \
    QUANTOUR_DEPLOYMENT_MODE=public \
    QUANTOUR_REQUEST_TIMEOUT_SECONDS=60 \
    QUANTOUR_RAG_RETRIEVAL_MODE=bm25_only \
    QUANTOUR_LLM_PROVIDER=disabled \
    QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false \
    QUANTOUR_STRUCTURED_LOGS=true \
    QUANTOUR_DB_PATH=/app/data/public_bundle/quantour_public.duckdb \
    QUANTOUR_RAG_INDEX_DIR=/app/data/public_bundle/rag/index \
    QUANTOUR_PUBLIC_SNAPSHOT_MANIFEST_PATH=/app/data/public_bundle/deployment_manifest.json

WORKDIR /app

# Copy package metadata and application code
COPY pyproject.toml README.md ./
COPY quantour ./quantour

# Install minimal runtime package (excludes optional [rag], [market], [dev] extras)
RUN pip install --upgrade pip && pip install .

# Build fail-closed public demonstration bundle cleanly without proprietary/restricted artifacts
RUN quantour build-public-bundle \
      --source-db /app/data/source_absent.duckdb \
      --output-dir /app/data/public_bundle \
      --synthetic-demo-if-empty

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/v1/ready', timeout=4)"

# Single Uvicorn worker for the Render Free resource budget
CMD ["sh", "-c", "uvicorn quantour.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --log-level info"]
