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
    QUANTOUR_DUCKDB_MEMORY_LIMIT=128MB \
    QUANTOUR_ENVIRONMENT=production \
    QUANTOUR_DEPLOYMENT_MODE=public \
    QUANTOUR_REQUEST_TIMEOUT_SECONDS=60 \
    QUANTOUR_RAG_RETRIEVAL_MODE=bm25_only \
    QUANTOUR_LLM_PROVIDER=disabled \
    QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false \
    QUANTOUR_STRUCTURED_LOGS=true \
    QUANTOUR_DB_PATH=/app/data/public_bundle/quantour_public.duckdb \
    QUANTOUR_RAG_INDEX_DIR=/app/data/public_bundle/rag/index \
    QUANTOUR_REGULATORY_DB_PATH=/app/data/public_bundle/regulatory_public.duckdb \
    QUANTOUR_REGULATORY_RAG_INDEX_DIR=/app/data/public_bundle/rag/regulatory_index \
    QUANTOUR_RAW_DIR=/app/data/public_bundle/raw \
    QUANTOUR_REPORTS_DIR=/app/data/public_bundle/reports \
    QUANTOUR_EVALUATION_BENCHMARK_PATH=/app/data/public_bundle/evaluation/golden_benchmark_v1.json \
    QUANTOUR_EVALUATION_RESULTS_PATH=/app/data/public_bundle/evaluation/phase7_benchmark_results.json \
    QUANTOUR_PUBLIC_SNAPSHOT_MANIFEST_PATH=/app/data/public_bundle/deployment_manifest.json

WORKDIR /app

COPY pyproject.toml README.md ./
COPY quantour ./quantour
COPY config ./config
ARG QUANTOUR_PIP_EXTRAS=""
RUN pip install --upgrade pip && \
    if [ -n "$QUANTOUR_PIP_EXTRAS" ]; then pip install ".[${QUANTOUR_PIP_EXTRAS}]"; else pip install .; fi

ARG QUANTOUR_DEPLOYMENT_POLICY=owner_full_data
ARG QUANTOUR_REQUIRE_REAL_DATA=0
ENV QUANTOUR_DEPLOYMENT_POLICY=${QUANTOUR_DEPLOYMENT_POLICY}

# The read-only build mount exposes optional deployment inputs without creating a raw-data layer.
RUN --mount=type=bind,target=/build-input \
    set -eu; \
    cd /build-input; \
    case "$QUANTOUR_REQUIRE_REAL_DATA" in \
        0) fallback=--synthetic-demo-if-empty ;; \
        1) fallback=--fail-if-empty ;; \
        *) echo 'QUANTOUR_REQUIRE_REAL_DATA must be 0 or 1' >&2; exit 1 ;; \
    esac; \
    if [ "$QUANTOUR_REQUIRE_REAL_DATA" = "1" ] && [ "$QUANTOUR_DEPLOYMENT_POLICY" = "owner_full_data" ]; then \
        test -f data/provider_cache/regulatory_intelligence.duckdb || { echo 'Missing data/provider_cache/regulatory_intelligence.duckdb for real owner_full_data build' >&2; exit 1; }; \
        test -f data/provider_cache/corporate_intelligence.duckdb || { echo 'Missing data/provider_cache/corporate_intelligence.duckdb for real owner_full_data build' >&2; exit 1; }; \
    fi; \
    quantour build-public-bundle \
      --source-db data/processed/quantour.duckdb \
      --output-dir /app/data/public_bundle \
      --regulatory-db data/provider_cache/regulatory_intelligence.duckdb \
      --regulatory-rag-dir data/rag/regulatory_index \
      --corporate-db data/provider_cache/corporate_intelligence.duckdb \
      --policy "$QUANTOUR_DEPLOYMENT_POLICY" \
      "$fallback"

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/v1/ready', timeout=8)"

# Single Uvicorn worker for the Render Free resource budget
CMD ["sh", "-c", "uvicorn quantour.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --log-level info"]
