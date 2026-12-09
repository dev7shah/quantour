# Quantour Intelligence API Reference (`v0.1.0`)

The **Quantour Intelligence API** is a strictly **read-only FastAPI REST service** exposing validated telecommunications financial/regulatory data, scope-isolated Phase 3 analytical models, deterministic non-LLM insights, primary-source PDF provenance, and data quality governance metrics backed by `data/processed/quantour.duckdb`.

Every calculation is computed on demand from read-only DuckDB views (`v_analytics_observations`, `v_kpi_timeseries`, `v_peer_benchmarks`, `v_comparable_peer_groups`, `v_source_provenance`, `v_data_coverage_gaps`, `v_observation_audit`) and serialized through strict Pydantic v2 response models (`quantour/api/schemas.py`).

---

## Table of Contents

1. [Base URL, Versioning & Interactive Docs](#1-base-url-versioning--interactive-docs)
2. [Environment Variables (`QUANTOUR_*`)](#2-environment-variables-quantour_)
3. [Read-Only DuckDB, Sanitization & CORS Guarantees](#3-read-only-duckdb-sanitization--cors-guarantees)
4. [Standardized `ErrorEnvelope` Contract](#4-standardized-errorenvelope-contract)
5. [Endpoint Index](#5-endpoint-index)
6. [System & Metadata Endpoints](#6-system--metadata-endpoints)
7. [Catalog Endpoints](#7-catalog-endpoints)
8. [Analytics Endpoints](#8-analytics-endpoints)
9. [Intelligence Endpoints](#9-intelligence-endpoints)
10. [Evidence & Provenance Endpoints](#10-evidence--provenance-endpoints)
11. [Data Quality & Governance Endpoints](#11-data-quality--governance-endpoints)
12. [AI Analyst & Constrained Text-to-SQL Endpoints (Phase 5)](#12-ai-analyst--constrained-text-to-sql-endpoints-phase-5)
13. [Document Intelligence & Hybrid RAG Endpoints (Phase 6)](#13-document-intelligence--hybrid-rag-endpoints-phase-6)
14. [Evaluation Lab Endpoints (Phase 7 — Read-Only Artifacts)](#14-evaluation-lab-endpoints-phase-7--read-only-artifacts)
15. [Research Studio & Automated Report Endpoints (Phase 8)](#15-research-studio--automated-report-endpoints-phase-8)

---

## 1. Base URL, Versioning & Interactive Docs

| Property | Default Value / Path | Source |
| :--- | :--- | :--- |
| **Default Base URL** | `http://127.0.0.1:8000` | `quantour/api/config.py` (`ApiSettings.host`, `port`) |
| **Versioned API Prefix** | `/api/v1` | `quantour/api/config.py` (`ApiSettings.api_prefix`) |
| **Root Metadata Route** | `GET /` *(unprefixed)* | `quantour/api/main.py` (`api_root`) |
| **Swagger UI** | `GET /docs` | `quantour/api/main.py` (`docs_url="/docs"`) |
| **ReDoc UI** | `GET /redoc` | `quantour/api/main.py` (`redoc_url="/redoc"`) |
| **Live OpenAPI 3.1 Schema** | `GET /openapi.json` | `quantour/api/main.py` (`openapi_url="/openapi.json"`) |
| **Committed OpenAPI Snapshot** | `quantour/api/openapi.json` | `113` paths (default local config; `96` in explicit `deployment_mode=public` and `125` with `local_market_enabled=true` in `openapi.local_market.json`) across `16` OpenAPI tags |

### Launching the API Locally

```bash
# From the repository root with the virtual environment activated:
.venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1 --port 8000 --reload
```

> **Note:** `quantour/api/main.py` uses an application factory `create_app(settings: ApiSettings | None = None)` and instantiates a module-level `app = create_app()` for ASGI servers such as Uvicorn.

---

## 2. Environment Variables (`QUANTOUR_*`)

Backend configuration is loaded via Pydantic v2 `BaseSettings` (`ApiSettings` in `quantour/api/config.py`) with `env_prefix="QUANTOUR_"`, `case_sensitive=False`, and `extra="ignore"`. See `.env.example` and `web/.env.example` for reference templates.

| Environment Variable | Type | Default | Validation / Normalization Rules |
| :--- | :--- | :--- | :--- |
| `QUANTOUR_DB_PATH` | `Path` | `data/processed/quantour.duckdb` | Relative paths are resolved against the repo root (when `pyproject.toml` is present) or CWD. |
| `QUANTOUR_API_PREFIX` | `str` | `/api/v1` | Normalized to start with `/` and strip trailing `/`; `"/"` becomes `""`. |
| `QUANTOUR_API_TITLE` | `str` | `Quantour Intelligence API` | Appears in OpenAPI metadata and `/api/v1/health`. |
| `QUANTOUR_API_VERSION` | `str` | `0.1.0` | Semantic version reported in OpenAPI, `/`, and `/api/v1/health`. |
| `QUANTOUR_HOST` | `str` | `127.0.0.1` | Bind host for Uvicorn. |
| `QUANTOUR_PORT` | `int` | `8000` | Must satisfy `1 <= port <= 65535`. |
| `QUANTOUR_CORS_ORIGINS` | `list[str]` | `["http://127.0.0.1:3000", "http://localhost:3000"]` | Annotated with `NoDecode`; parses either comma-separated origins or a JSON string array. |
| `QUANTOUR_LOG_LEVEL` | `str` | `INFO` | Normalized uppercase; must be `CRITICAL`, `ERROR`, `WARNING`, `INFO`, or `DEBUG`. |
| `QUANTOUR_LLM_PROVIDER` | `str` | `auto` | Server-side LLM backend (`auto`, `disabled`, `gemini`, `groq`, `mock`). |
| `QUANTOUR_ANALYST_RATE_LIMIT_RPM` | `int` | `20` | Sliding 60-second request cap shared by `/analyst/*` and `/rag/search`. |
| `QUANTOUR_RAG_RETRIEVAL_MODE` | `str` | `auto` | Document retrieval mode (`auto`, `hybrid`, `vector_only`, `bm25_only`, `disabled`). |
| `QUANTOUR_RAG_EMBEDDING_BACKEND` | `str` | `sentence_transformers` | Embedder backend (`sentence_transformers`, `hashing`, `disabled`). |
| `QUANTOUR_RAG_EMBEDDING_MODEL` | `str` | `BAAI/bge-small-en-v1.5` | HuggingFace embedding model ID (`384`-d default). |
| `QUANTOUR_RAG_EMBEDDING_DEVICE` | `str` | `auto` | Torch runtime device (`auto`, `cpu`, `cuda`). |
| `QUANTOUR_RAG_INDEX_DIR` | `Path` | `data/rag/index` | Persisted FAISS + BM25 + JSONL + SHA-256 manifest directory. |
| `QUANTOUR_EVALUATION_BENCHMARK_PATH` | `Path` | `tests/data/golden_benchmark_v1.json` | Versioned Phase 7 golden evaluation dataset JSON path. |
| `QUANTOUR_EVALUATION_RESULTS_PATH` | `Path` | `data/evaluation/phase7_benchmark_results.json` | Sanitized persisted Phase 7 benchmark comparison artifact path. |
| `NEXT_PUBLIC_API_BASE_URL` | `str` | `http://127.0.0.1:8000` | Consumed by the Next.js frontend (`web/src/lib/api/client.ts`), not the FastAPI server. |

---

## 3. Read-Only DuckDB, Sanitization & CORS Guarantees

### Read-Only Database Enforcement
- Every request handler acquires its database connection via `Depends(get_ro_db)` in `quantour/api/dependencies.py`.
- `get_ro_db` opens `open_analytics_db(settings.db_path)` (`quantour/core/sql_queries.py`), which constructs `QuantourDatabase(db_path, read_only=True)` (`quantour/core/database.py`) using `duckdb.connect(..., read_only=True)`, yields the handle, and closes it inside `finally`.
- **Dual-Layer SQL Guard:** Any SQL executed via `execute_readonly_sql()` or `QuantourDatabase.execute()` in `read_only=True` mode is validated by `validate_readonly_sql()` (lexical comment/string scanner + `duckdb.extract_statements`), allowing only `SELECT` / `WITH` queries. Write methods (`_require_writable`) raise `PermissionError` -> HTTP `403 READONLY_PERMISSION_DENIED`.

### Strict JSON Serialization (`NaN` / `inf` Prevention)
- Financial SQL views deliberately preserve missing or non-adjacent cells as SQL `NULL`, which Pandas converts into `NaN` or `pd.NA`. Standard JSON does not permit `NaN` or `Infinity`.
- All scalars, Pandas `Timestamp`s, NumPy primitives, dataclasses, and error `details` pass through `sanitize_json_value()` and `clean_*` helpers in `quantour/api/utils.py`, converting `NaN`, `inf`, `pd.NA`, and `pd.NaT` cleanly into JSON `null`.

### CORS Policy
- Configured via `CORSMiddleware` in `quantour/api/main.py`:
  - `allow_origins`: `active_settings.cors_origins` (defaults to `http://127.0.0.1:3000` and `http://localhost:3000`)
  - `allow_credentials`: `True`
  - `allow_methods`: `["GET", "POST", "HEAD", "OPTIONS"]` (`POST` is restricted solely to stateless read-only query/synthesis/verification/export payloads on `/api/v1/analyst/ask`, `/api/v1/rag/search`, and `/api/v1/reports/{generate,validate,review,export}`; mutating verbs `PUT`, `PATCH`, `DELETE` remain omitted)
  - `allow_headers`: `["*"]`
- Verified `OPTIONS /api/v1/analytics/market-overview` with `Origin: http://localhost:3000` returns HTTP `200` with `access-control-allow-origin: http://localhost:3000`, `access-control-allow-methods: GET, POST, HEAD, OPTIONS`, and `access-control-allow-credentials: true`.

---

## 4. Standardized `ErrorEnvelope` Contract

All API error handlers registered in `quantour/api/errors.py` (`register_exception_handlers`) serialize failures into a uniform `ErrorEnvelope` JSON payload:

```json
{
  "error": {
    "code": "STRING_MACHINE_CODE",
    "message": "Human-readable explanation of the failure.",
    "status_code": 422,
    "path": "/api/v1/...",
    "diagnostics": [
      {
        "code": "DIAGNOSTIC_CODE",
        "severity": "ERROR",
        "message": "Structured guard explanation.",
        "details": {}
      }
    ],
    "details": {}
  }
}
```

### Handled HTTP Status Codes & Exception Mapping

| HTTP Status | Exception Type | Error `code` Values | When Triggered |
| :--- | :--- | :--- | :--- |
| **`400 Bad Request`** | `InvalidParameterError` | `INVALID_PARAMETER`, `INVALID_PERIOD_RANGE` | Domain validation failure on parameters (e.g., `end_period_id <= start_period_id` in `/api/v1/analytics/growth`). |
| **`403 Forbidden`** | `PermissionError` | `READONLY_PERMISSION_DENIED` | Any attempt to execute a write operation or mutating SQL against a `read_only=True` DuckDB handle. |
| **`404 Not Found`** | `UnsupportedIndustryError`, `ResourceNotFoundError` | `UNSUPPORTED_INDUSTRY`, `UNKNOWN_METRIC`, `UNKNOWN_PERIOD`, `UNKNOWN_COMPANY`, `UNKNOWN_SCOPE_GROUP`, `UNKNOWN_REPORTING_SCOPE`, `OBSERVATION_NOT_FOUND`, `SOURCE_NOT_FOUND`, `RESOURCE_NOT_FOUND` | Unknown/unimplemented industry adapter, unknown catalog identifier, or missing observation/source ID. |
| **`422 Unprocessable Content`** | `ComparabilityError` | `COMPARABILITY_ERROR` | Phase 3 guard blocks arithmetic across incompatible `scope_group`, `canonical_unit`, `currency`, or non-additive aggregation (e.g., `peer_sum` on `arpu` or `ebitda_margin`). Carries structured `diagnostics[]`. |
| **`422 Unprocessable Content`** | `RequestValidationError` | `REQUEST_VALIDATION_ERROR` | FastAPI/Pydantic parameter validation failure (e.g., missing required query param or `ma_window=0`). Overrides FastAPI's default `detail` array with `ErrorEnvelope`. |
| **`503 Service Unavailable`** | `FileNotFoundError` | `DATABASE_UNAVAILABLE` | DuckDB file configured by `QUANTOUR_DB_PATH` does not exist on disk. |

### Verified ErrorEnvelope Examples

#### `400 Bad Request` (`INVALID_PERIOD_RANGE`)
`GET /api/v1/analytics/growth?metric_id=revenue&start_period_id=2026-Q3&end_period_id=2025-Q2`

```json
{
  "error": {
    "code": "INVALID_PERIOD_RANGE",
    "message": "Invalid growth period range '2026-Q3..2025-Q2': end_period_id must be strictly after start_period_id.",
    "status_code": 400,
    "path": "/api/v1/analytics/growth",
    "diagnostics": [],
    "details": {
      "start_period_id": "2026-Q3",
      "end_period_id": "2025-Q2"
    }
  }
}
```

#### `404 Not Found` (`UNSUPPORTED_INDUSTRY` & `UNKNOWN_METRIC`)
`GET /api/v1/industries/banking/companies`

```json
{
  "error": {
    "code": "UNSUPPORTED_INDUSTRY",
    "message": "Unsupported industry 'banking'. Implemented industries: ['telecom'].",
    "status_code": 404,
    "path": "/api/v1/industries/banking/companies",
    "diagnostics": [],
    "details": {
      "industry_id": "banking",
      "supported_industries": ["telecom"]
    }
  }
}
```

#### `422 Unprocessable Content` (`COMPARABILITY_ERROR` — Non-Additive Peer Sum)
`GET /api/v1/analytics/benchmarks?metric_id=arpu&period_id=2026-Q3&scope_group=india_operator_reported&include_sum=true&strict=true`

```json
{
  "error": {
    "code": "COMPARABILITY_ERROR",
    "message": "Per-unit, rate, or unspecified-unit point-in-time metric ('INR_PER_USER_MONTH') cannot be summed across peers.",
    "status_code": 422,
    "path": "/api/v1/analytics/benchmarks",
    "diagnostics": [
      {
        "code": "NON_ADDITIVE_AGGREGATION",
        "severity": "ERROR",
        "message": "Per-unit, rate, or unspecified-unit point-in-time metric ('INR_PER_USER_MONTH') cannot be summed across peers.",
        "details": {
          "aggregation_method": "point_in_time",
          "canonical_unit": "INR_PER_USER_MONTH"
        }
      }
    ],
    "details": {
      "diagnostic_count": 1
    }
  }
}
```

#### `422 Unprocessable Content` (`REQUEST_VALIDATION_ERROR` — Parameter Bounds)
`GET /api/v1/analytics/timeseries?metric_id=revenue&ma_window=0`

```json
{
  "error": {
    "code": "REQUEST_VALIDATION_ERROR",
    "message": "One or more request parameters failed validation.",
    "status_code": 422,
    "path": "/api/v1/analytics/timeseries",
    "diagnostics": [
      {
        "code": "REQUEST_VALIDATION_ERROR",
        "severity": "ERROR",
        "message": "query.ma_window: Input should be greater than or equal to 1",
        "details": {
          "location": "query.ma_window",
          "type": "greater_than_equal"
        }
      }
    ],
    "details": {
      "errors": [
        {
          "location": "query.ma_window",
          "message": "Input should be greater than or equal to 1",
          "type": "greater_than_equal"
        }
      ]
    }
  }
}
```

#### `503 Service Unavailable` (`DATABASE_UNAVAILABLE`)
`GET /api/v1/health` *(when `QUANTOUR_DB_PATH` points to a missing file)*

```json
{
  "error": {
    "code": "DATABASE_UNAVAILABLE",
    "message": "DuckDB database does not exist for read-only access: /tmp/nonexistent_quantour_test.duckdb",
    "status_code": 503,
    "path": "/api/v1/health",
    "diagnostics": [],
    "details": {}
  }
}
```

---

## 5. Endpoint Index

All **43 routes** across the **10 OpenAPI tags** defined in `quantour/api/main.py`:

| Tag | Method & Path | Response Schema | Router Module |
| :--- | :--- | :--- | :--- |
| System & Metadata | `GET /` | `ApiRootResponse` | `quantour/api/main.py` |
| System & Metadata | `GET /api/v1/health` | `HealthResponse` | `quantour/api/routers/system.py` |
| System & Metadata | `GET /api/v1/meta/dataset` | `DatasetMetadataResponse` | `quantour/api/routers/system.py` |
| Catalog | `GET /api/v1/industries` | `IndustryListResponse` | `quantour/api/routers/catalog.py` |
| Catalog | `GET /api/v1/industries/{industry_id}/companies` | `CompanyListResponse` | `quantour/api/routers/catalog.py` |
| Catalog | `GET /api/v1/industries/{industry_id}/periods` | `PeriodListResponse` | `quantour/api/routers/catalog.py` |
| Catalog | `GET /api/v1/industries/{industry_id}/metrics` | `MetricListResponse` | `quantour/api/routers/catalog.py` |
| Catalog | `GET /api/v1/industries/{industry_id}/scopes` | `ScopeCatalogResponse` | `quantour/api/routers/catalog.py` |
| Analytics | `GET /api/v1/analytics/market-overview` | `MarketOverviewResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/timeseries` | `TimeseriesResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/growth` | `GrowthAnalyticsResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/benchmarks` | `CompetitiveBenchmarkResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/benchmarks/matrix` | `BenchmarkMatrixResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/compare/entities` | `HistoricalComparisonModel` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/telecom/market-share` | `MarketShareHHIResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/telecom/decomposition` | `TelecomDecompositionResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/telecom/indas116-reconciliation` | `IndAs116ReconciliationResponse` | `quantour/api/routers/analytics.py` |
| Analytics | `GET /api/v1/analytics/telecom/capex-intensity` | `CapexIntensityResponse` | `quantour/api/routers/analytics.py` |
| Intelligence | `GET /api/v1/insights` | `InsightsListResponse` | `quantour/api/routers/intelligence.py` |
| Evidence & Provenance | `GET /api/v1/evidence/observations` | `ObservationEvidenceListResponse` | `quantour/api/routers/evidence.py` |
| Evidence & Provenance | `GET /api/v1/evidence/observations/{observation_id}` | `ObservationEvidenceModel` | `quantour/api/routers/evidence.py` |
| Evidence & Provenance | `GET /api/v1/evidence/sources` | `SourceProvenanceListResponse` | `quantour/api/routers/evidence.py` |
| Evidence & Provenance | `GET /api/v1/evidence/sources/{source_id}` | `SourceDetailResponse` | `quantour/api/routers/evidence.py` |
| Data Quality & Governance | `GET /api/v1/quality/overview` | `DataQualityOverviewResponse` | `quantour/api/routers/quality.py` |
| AI Analyst | `GET /api/v1/analyst/status` | `AnalystStatusResponse` | `quantour/api/routers/analyst.py` |
| AI Analyst | `GET /api/v1/analyst/catalog` | `AnalystCatalogResponse` | `quantour/api/routers/analyst.py` |
| AI Analyst | `GET /api/v1/analyst/suggestions` | `AnalystSuggestionsResponse` | `quantour/api/routers/analyst.py` |
| AI Analyst | `POST /api/v1/analyst/ask` | `AnalystAskResponse` | `quantour/api/routers/analyst.py` |
| Document Intelligence (RAG) | `GET /api/v1/rag/status` | `RagStatusResponse` | `quantour/api/routers/rag.py` |
| Document Intelligence (RAG) | `GET /api/v1/rag/coverage` | `RagCoverageResponse` | `quantour/api/routers/rag.py` |
| Document Intelligence (RAG) | `POST /api/v1/rag/search` | `RagSearchResponse` | `quantour/api/routers/rag.py` |
| Evaluation Lab | `GET /api/v1/evaluation/latest` | `EvaluationLatestResponse` | `quantour/api/routers/evaluation.py` |
| Evaluation Lab | `GET /api/v1/evaluation/cases` | `EvaluationCasesResponse` | `quantour/api/routers/evaluation.py` |
| Evaluation Lab | `GET /api/v1/evaluation/benchmark-meta` | `EvaluationBenchmarkMetaResponse` | `quantour/api/routers/evaluation.py` |
| Research Reports | `GET /api/v1/reports/config` | `ReportConfigOptionsResponse` | `quantour/api/routers/reports.py` |
| Research Reports | `GET /api/v1/reports/templates` | `ReportTemplatesResponse` | `quantour/api/routers/reports.py` |
| Research Reports | `GET /api/v1/reports/artifacts` | `ReportArtifactListResponse` | `quantour/api/routers/reports.py` |
| Research Reports | `GET /api/v1/reports/artifacts/{report_id}` | `ReportArtifact` | `quantour/api/routers/reports.py` |
| Research Reports | `GET /api/v1/reports/artifacts/{report_id}/export` | `Response (HTML/MD/CSV/JSON)` | `quantour/api/routers/reports.py` |
| Research Reports | `POST /api/v1/reports/generate` | `ReportArtifact` | `quantour/api/routers/reports.py` |
| Research Reports | `POST /api/v1/reports/validate` | `ReportArtifact` | `quantour/api/routers/reports.py` |
| Research Reports | `POST /api/v1/reports/review` | `ReportArtifact` | `quantour/api/routers/reports.py` |
| Research Reports | `POST /api/v1/reports/export` | `Response (HTML/MD/CSV/JSON)` | `quantour/api/routers/reports.py` |

---

## 6. System & Metadata Endpoints

### `GET /` — API Root Metadata and Links
- **Router:** `quantour/api/main.py` (`api_root`)
- **Parameters:** None
- **Response Model:** `ApiRootResponse` (`ApiRootLinksModel`)
- **Behavior:** Returns service identity (`read_only: true`) and discovery URLs built dynamically using `QUANTOUR_API_PREFIX`.

```json
{
  "service": "Quantour Intelligence API",
  "version": "0.1.0",
  "read_only": true,
  "links": {
    "docs": "/docs",
    "redoc": "/redoc",
    "openapi": "/openapi.json",
    "health": "/api/v1/health",
    "dataset_meta": "/api/v1/meta/dataset",
    "industries": "/api/v1/industries"
  }
}
```

### `GET /api/v1/health` — Readiness & Read-Only DuckDB Health Check
- **Router:** `quantour/api/routers/system.py` (`get_health`)
- **Parameters:** None
- **Response Model:** `HealthResponse`
- **Behavior:** Executes `SELECT 1 AS ok` against `Depends(get_ro_db)` and computes the deterministic 16-character SHA-256 `dataset_version` fingerprint (`compute_dataset_version()` over file size, mtime, observation count, latest ingestion timestamp, validation issue count, and latest validation run). Raises `503 DATABASE_UNAVAILABLE` if the DuckDB file is missing.

```json
{
  "status": "ok",
  "api_title": "Quantour Intelligence API",
  "api_version": "0.1.0",
  "database_ready": true,
  "read_only": true,
  "db_path": "/home/dev7shah/Desktop/projects/quantour/data/processed/quantour.duckdb",
  "dataset_version": "1e72c056c097d8c0",
  "supported_industries": ["telecom"]
}
```

### `GET /api/v1/meta/dataset` — Dataset Fingerprint & Audit Counts
- **Router:** `quantour/api/routers/system.py` (`get_dataset_metadata`)
- **Parameters:** None
- **Response Model:** `DatasetMetadataResponse` (`DatasetCountsModel`, `PeriodSpanModel`)
- **Behavior:** Returns DuckDB file size, UTC modification timestamp, record counts across `industries`, `companies`, `reporting_periods`, `metrics`, `sources`, `observations` (`total`/`valid`/`quarantined`/`missing`), `validation_issues`, chronological `period_span`, and `NON_CAUSAL_DISCLAIMER`.

```json
{
  "dataset_version": "1e72c056c097d8c0",
  "db_path": "/home/dev7shah/Desktop/projects/quantour/data/processed/quantour.duckdb",
  "db_size_bytes": 8925184,
  "db_modified_at": "2026-12-01T05:02:51.539442+00:00",
  "read_only": true,
  "supported_industries": ["telecom"],
  "counts": {
    "industries": 1,
    "companies": 3,
    "periods": 6,
    "metrics": 7,
    "sources": 28,
    "observations_total": 212,
    "observations_valid": 186,
    "observations_quarantined": 10,
    "observations_missing": 16,
    "validation_issues": 32
  },
  "latest_ingested_at": "2026-12-01T05:02:50.733978",
  "latest_validation_run": "2026-12-01T05:02:51.467329",
  "period_span": {
    "min_period_id": "2025-Q2",
    "max_period_id": "2026-Q3",
    "period_count": 6
  },
  "non_causal_disclaimer": "Descriptive, evidence-backed finding only; numerical co-movement or period deltas across financial disclosures do not establish causal proof."
}
```

---

## 7. Catalog Endpoints

All catalog routes in `quantour/api/routers/catalog.py` validate `{industry_id}` via `validate_supported_industry()`, returning `404 UNSUPPORTED_INDUSTRY` for unimplemented verticals.

### `GET /api/v1/industries` — List Implemented Industry Verticals
- **Router:** `quantour/api/routers/catalog.py` (`list_industries`)
- **Parameters:** None
- **Response Model:** `IndustryListResponse` (`items: list[IndustryItem]`, `total: int`)
- **Guarantee:** Filters `industries` strictly to `list_supported_industries()` registered in `quantour/industries/registry.py` (never exposes unimplemented placeholders).

```json
{
  "items": [
    {
      "industry_id": "telecom",
      "industry_name": "Indian Telecommunications",
      "description": "Indian wireless and wireline telecommunications operators and sector regulatory disclosures (Reliance Jio, Bharti Airtel, Vodafone Idea, TRAI).",
      "default_currency": "INR",
      "company_count": 3,
      "metric_count": 7,
      "valid_observation_count": 186
    }
  ],
  "total": 1
}
```

### `GET /api/v1/industries/{industry_id}/companies` — List Companies & Observed Scopes
- **Router:** `quantour/api/routers/catalog.py` (`list_industry_companies`)
- **Path Parameters:**
  - `industry_id` (`str`, required): Canonical industry ID (e.g., `telecom`).
- **Response Model:** `CompanyListResponse` (`items: list[CompanyProfile]`, `total: int`)
- **Behavior:** Returns company identifiers, legal entity names, NSE/BSE tickers, April fiscal start month (`4`), `default_reporting_scope`, and every distinct `observed_reporting_scopes` and `observed_scope_groups` stored in `observations`.

```json
{
  "industry_id": "telecom",
  "items": [
    {
      "company_id": "airtel",
      "industry_id": "telecom",
      "company_name": "Bharti Airtel",
      "legal_entity_name": "Bharti Airtel Limited",
      "ticker": "BHARTIARTL.NS",
      "exchange": "NSE/BSE",
      "parent_company": "Bharti Enterprises",
      "reporting_fiscal_start_month": 4,
      "default_reporting_scope": "india_mobile",
      "observed_reporting_scopes": ["consolidated_group", "india_mobile", "trai_wireless_total"],
      "observed_scope_groups": ["airtel_consolidated_group", "india_operator_reported", "trai_regulatory_wireless"]
    }
  ],
  "total": 3
}
```

### `GET /api/v1/industries/{industry_id}/periods` — List Chronological Reporting Periods
- **Router:** `quantour/api/routers/catalog.py` (`list_industry_periods`)
- **Path Parameters:**
  - `industry_id` (`str`, required): Canonical industry ID (e.g., `telecom`).
- **Response Model:** `PeriodListResponse` (`items: list[PeriodProfile]`, `total: int`)
- **Behavior:** Orders quarters chronologically by `period_start_date ASC`, assigns 1-indexed `period_seq`, maps calendar quarters (`2025-Q2`..`2026-Q3`) to Indian fiscal quarters (`Q1_FY26`..`Q2_FY27`), and counts total vs. valid observations per quarter.

```json
{
  "industry_id": "telecom",
  "items": [
    {
      "period_id": "2025-Q2",
      "period_seq": 1,
      "fiscal_period_code": "Q1_FY26",
      "fiscal_year": "FY26",
      "period_label": "Apr-Jun 2025 (Q1 FY26)",
      "period_start_date": "2025-04-01",
      "period_end_date": "2025-06-30",
      "duration_days": 91,
      "observation_count": 35,
      "valid_count": 33
    },
    {
      "period_id": "2026-Q3",
      "period_seq": 6,
      "fiscal_period_code": "Q2_FY27",
      "fiscal_year": "FY27",
      "period_label": "Jul-Sep 2026 (Q2 FY27)",
      "period_start_date": "2026-07-01",
      "period_end_date": "2026-09-30",
      "duration_days": 92,
      "observation_count": 35,
      "valid_count": 27
    }
  ],
  "total": 6
}
```

### `GET /api/v1/industries/{industry_id}/metrics` — List Canonical KPIs & Additivity Rules
- **Router:** `quantour/api/routers/catalog.py` (`list_industry_metrics`)
- **Path Parameters:**
  - `industry_id` (`str`, required): Canonical industry ID.
- **Response Model:** `MetricListResponse` (`items: list[MetricProfile]`, `total: int`)
- **Comparability Rules:** Calls `enforce_aggregation_rule(..., "peer_sum", raise_on_violation=False)` so consumers discover programmatically which KPIs permit summation over time (`is_additive_over_time`: `flow_sum` only, i.e., `revenue`, `ebitda`, `capex`) or across peers (`is_peer_summable`: `revenue`, `ebitda`, `capex`, `subscribers`, `market_share`, vs. `False` for `arpu` and `ebitda_margin`).

```json
{
  "industry_id": "telecom",
  "items": [
    {
      "metric_id": "arpu",
      "industry_id": "telecom",
      "metric_name": "Average Revenue Per User (ARPU)",
      "category": "operational",
      "canonical_unit": "INR_PER_USER_MONTH",
      "aggregation_method": "point_in_time",
      "is_additive_over_time": false,
      "is_peer_summable": false,
      "comparability_notes": "Airtel India Mobile vs. Vi Consolidated India are comparable under india_operator_reported. Jio ARPU is published at Jio Platforms (JPL) consolidated scope and isolated in jpl_digital_consolidated.",
      "expected_min": 50.0,
      "expected_max": 500.0,
      "observed_scope_groups": ["india_operator_reported", "jpl_digital_consolidated"],
      "valid_observation_count": 18
    }
  ],
  "total": 7
}
```

### `GET /api/v1/industries/{industry_id}/scopes` — Scope Groups & Comparable Peer Matrix
- **Router:** `quantour/api/routers/catalog.py` (`list_industry_scopes`)
- **Path Parameters:**
  - `industry_id` (`str`, required): Canonical industry ID.
- **Response Model:** `ScopeCatalogResponse` (`scope_groups: list[ScopeGroupMetadata]`, `comparable_series: list[ComparableSeriesItem]`, `total_series: int`, `peer_comparable_series: int`, `limitations: list[str]`)
- **Behavior:** Combines declarative `scope_groups` from `quantour/industries/telecom/config.yaml` with `v_comparable_peer_groups` via `get_comparable_scopes()`. Exposes the 5 configured scope groups (`india_operator_reported`, `jpl_digital_consolidated`, `airtel_consolidated_group`, `pre_indas116_cash`, `trai_regulatory_wireless`) and identifies which of the `25` valid series belong to multi-peer comparable groups (`18` peer-comparable series).

---

## 8. Analytics Endpoints

All routes in `quantour/api/routers/analytics.py` are mounted under `/api/v1/analytics`.

### `GET /api/v1/analytics/market-overview` — Executive Sector Overview
- **Router:** `quantour/api/routers/analytics.py` (`get_market_overview`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`): Supported industry vertical (telecom-only endpoint).
  - `period_id` (`str | None`, default `None`): Target quarter ID; defaults to the latest quarter in `reporting_periods` (`2026-Q3`).
  - `scope_group` (`str`, default `"india_operator_reported"`): Primary comparable scope group.
- **Response Model:** `MarketOverviewResponse` (`MarketOverviewKpisModel`, `MarketOverviewHistoricalSeriesModel`, `MarketShareHHIResponse`, `MarketOverviewCoverageSummaryModel`)
- **Comparability & Domain Rules:**
  - Sets `is_full_market_total = false` everywhere and attaches `covered_market_label` confirming covered top-3 sums exclude BSNL/MTNL and enterprise operators.
  - Computes revenue-weighted `ebitda_margin` (`56.78%` in `2026-Q3` vs. `53.67%` unweighted mean) and subscriber-weighted `arpu` (`₹246.17` across Airtel `377.224M` + Vi `194.4M`).
  - Returns Jio JPL ARPU (`₹218.8`) strictly in `jpl_reference_arpu` outside `india_operator_reported` peer math.
  - Attaches full `trai_market_share` (blocking HHI in `2025-Q4` & `2026-Q3` and reporting the last valid HHI at or before the selected quarter), up to five deterministic insights for the same scope whose comparison ends in the selected quarter, and `coverage_summary` (`228` cells).

```json
{
  "industry_id": "telecom",
  "period_id": "2026-Q3",
  "scope_group": "india_operator_reported",
  "dataset_version": "1e72c056c097d8c0",
  "is_full_market_total": false,
  "headline_kpis": {
    "is_full_market_total": false,
    "covered_market_label": "Covered operators (airtel, jio, vi) inside scope_group='india_operator_reported' — partial covered peer sum, never a 100% total industry market figure.",
    "revenue_aggregate": { "aggregate_sum": 78134.1, "companies": ["airtel", "jio", "vi"] },
    "ebitda_aggregate": { "aggregate_sum": 44359.5, "companies": ["airtel", "jio", "vi"] },
    "ebitda_margin_weighted": { "weighted_mean": 56.784495, "unweighted_mean": 53.666667, "weight_metric_id": "revenue" },
    "arpu_benchmark": { "aggregate": { "weighted_mean": 246.173891, "companies": ["airtel", "vi"], "weight_metric_id": "subscribers" } },
    "jpl_reference_arpu": { "company_id": "jio", "reporting_scope": "digital_services_jpl", "scope_group": "jpl_digital_consolidated", "value": 218.8 }
  },
  "total_insights_count": 8,
  "coverage_summary": {
    "total_cells": 228,
    "counts_by_status": { "valid": 186, "unrecorded_gap": 18, "missing_unknown_not_disclosed": 10, "quarantined": 8, "missing_not_applicable": 6 },
    "source_provenance_count": 28
  }
}
```
*(Abbreviated excerpt of live `GET /api/v1/analytics/market-overview?period_id=2026-Q3` output.)*

---

### `GET /api/v1/analytics/timeseries` — Growth, Moving Average, Base-100 Index, CAGR & Anomalies
- **Router:** `quantour/api/routers/analytics.py` (`get_timeseries_analytics`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `metric_id` (`str`, **required**): Canonical metric ID (e.g., `revenue`, `arpu`, `ebitda_margin`, `capex`, `subscribers`, `market_share`).
  - `scope_group` (`str | None`, default `None`)
  - `company_ids` (`list[str] | None`, default `None`): Repeatable (`?company_ids=airtel&company_ids=jio`) or comma-separated (`?company_ids=airtel,jio`), parsed via `parse_multi_value_param()`.
  - `reporting_scope` (`str | None`, default `None`)
  - `base_period_id` (`str | None`, default `None`): Anchor quarter for Base-100 index (defaults to earliest valid quarter per series).
  - `ma_window` (`int`, default `4`, `1 <= ma_window <= 20`): Trailing contiguous calendar moving-average window.
  - `min_cagr_periods` (`int`, default `8`, `2 <= min_cagr_periods <= 40`): Minimum valid observations to unlock CAGR.
  - `min_cagr_years` (`float`, default `2.0`, `0.0 < min_cagr_years <= 20.0`): Minimum elapsed years to unlock CAGR.
- **Response Model:** `TimeseriesResponse`
- **Comparability & Domain Rules:**
  - Calls `compute_growth_series`, `compute_moving_average`, `compute_indexed_trend`, `detect_metric_anomalies` with `raise_on_incompatible=True`. Mixing multiple `scope_group`s (e.g., `company_ids=airtel` without `scope_group` or `reporting_scope`) raises **`422 COMPARABILITY_ERROR`**.
  - Calendar-scaffolding prevents missing-quarter QoQ/MA distortion: e.g., Vi `capex` omits `2026-Q2`, so `2026-Q3` sets `qoq_pct: null` with `NON_ADJACENT_PERIOD`, while preserving `yoy_pct: 125.49` against `2025-Q3`.
  - Default `min_cagr_periods=8` / `min_cagr_years=2.0` gates the 6-quarter (`1.25`-year) dataset (`status="insufficient_data"` + `INSUFFICIENT_CAGR_HISTORY`). Setting `min_cagr_periods=5&min_cagr_years=1.0` unlocks CAGR with an explicit short-horizon limitation.
  - When `metric_id="subscribers"` in `trai_regulatory_wireless` or `metric_id="market_share"`, attaches TRAI M2M structural break caveats via `analyze_subscriber_growth()` / `analyze_market_share()`.

```json
{
  "industry_id": "telecom",
  "metric_id": "capex",
  "scope_group": "india_operator_reported",
  "status": "ok",
  "unit": "INR_CRORE",
  "currency": "INR",
  "ma_window": 4,
  "min_cagr_periods": 5,
  "min_cagr_years": 1.0,
  "growth_series": [
    {
      "company_id": "vi",
      "metric_id": "capex",
      "period": "2026-Q3",
      "period_seq": 8107,
      "value": 3946.0,
      "qoq_pct": null,
      "prev_4q_period": "2025-Q3",
      "prev_4q_value": 1750.0,
      "yoy_abs_change": 2196.0,
      "yoy_pct": 125.485714,
      "diagnostics": [
        {
          "code": "NON_ADJACENT_PERIOD",
          "severity": "WARNING",
          "message": "Expected prior period (lag=1, seq=8106) is missing before 2026-Q3 in vi QoQ; change is suppressed rather than bridged across missing quarters.",
          "details": { "current_period": "2026-Q3", "expected_lag": 1, "target_seq": 8106 }
        }
      ]
    }
  ],
  "cagr_results": [
    {
      "company_id": "vi",
      "start_period": "2025-Q2",
      "end_period": "2026-Q3",
      "start_value": 2440.0,
      "end_value": 3946.0,
      "periods_observed": 5,
      "quarters_elapsed": 5,
      "years_elapsed": 1.25,
      "cagr_pct": 46.897297,
      "status": "ok",
      "limitations": ["Short horizon (1.25 years): annualized rate extrapolates seasonal/short-term fluctuations."]
    }
  ]
}
```
*(Representative live excerpt from `GET /api/v1/analytics/timeseries?metric_id=capex&company_ids=vi&reporting_scope=consolidated_india&min_cagr_periods=5&min_cagr_years=1.0`.)*

---

### `GET /api/v1/analytics/growth` — QoQ/YoY Growth, Endpoint Comparison & Gated CAGR
- **Router:** `quantour/api/routers/analytics.py` (`get_growth_analytics`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `metric_id` (`str`, **required**)
  - `scope_group` (`str | None`, default `None`)
  - `company_id` (`str | None`, default `None`)
  - `reporting_scope` (`str | None`, default `None`)
  - `start_period_id` (`str | None`, default `None`)
  - `end_period_id` (`str | None`, default `None`)
  - `min_cagr_periods` (`int`, default `8`, `2..40`)
  - `min_cagr_years` (`float`, default `2.0`, `>0.0..20.0`)
- **Response Model:** `GrowthAnalyticsResponse`
- **Validation & Rules:** If both `start_period_id` and `end_period_id` are supplied and `start_seq >= end_seq`, raises `400 INVALID_PERIOD_RANGE`. Computes `period_comparisons` via `compute_period_change()` and coverage-gated `cagr_results`.

```json
{
  "industry_id": "telecom",
  "metric_id": "revenue",
  "scope_group": "india_operator_reported",
  "company_id": "airtel",
  "reporting_scope": "india_mobile",
  "start_period_id": "2025-Q2",
  "end_period_id": "2026-Q3",
  "status": "ok",
  "unit": "INR_CRORE",
  "currency": "INR",
  "period_comparisons": [
    {
      "comparison_kind": "period_vs_period",
      "metric_id": "revenue",
      "subject_a": "2025-Q2",
      "subject_b": "2026-Q3",
      "value_a": 27396.6,
      "value_b": 30943.1,
      "abs_change": 3546.5,
      "pct_change": 12.945037,
      "pp_change": null,
      "bps_change": null,
      "period": "2025-Q2->2026-Q3",
      "reporting_scope": "india_mobile",
      "scope_group": "india_operator_reported",
      "status": "ok"
    }
  ],
  "cagr_results": [
    {
      "company_id": "airtel",
      "cagr_pct": 10.228455,
      "periods_observed": 6,
      "quarters_elapsed": 5,
      "years_elapsed": 1.25,
      "status": "ok"
    }
  ]
}
```
*(Excerpt from `GET /api/v1/analytics/growth?metric_id=revenue&company_id=airtel&reporting_scope=india_mobile&start_period_id=2025-Q2&end_period_id=2026-Q3&min_cagr_periods=5&min_cagr_years=1.0`.)*

---

### `GET /api/v1/analytics/benchmarks` — Cross-Sectional Peer Rankings & Aggregates
- **Router:** `quantour/api/routers/analytics.py` (`get_competitive_benchmarks`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `metric_id` (`str`, **required**)
  - `period_id` (`str`, **required**)
  - `scope_group` (`str | None`, default `None`)
  - `company_ids` (`list[str] | None`, default `None`)
  - `reporting_scope` (`str | None`, default `None`)
  - `tie_method` (`"min" | "dense" | "average"`, default `"min"`)
  - `higher_is_better` (`bool`, default `True`)
  - `weight_metric_id` (`str | None`, default `None`): Optional peer weight metric (e.g., `revenue` for `ebitda_margin`, `subscribers` for `arpu`).
  - `include_sum` (`bool`, default `False`): Requests `aggregate_sum`; blocked for non-summable metrics (`arpu`, `ebitda_margin`).
  - `strict` (`bool`, default `True`): When `True`, comparability or additivity violations raise HTTP `422 COMPARABILITY_ERROR`. When `False`, returns `status: "blocked"` inside HTTP `200`.
- **Response Model:** `CompetitiveBenchmarkResponse`
- **Comparability Rules:**
  - Uses `benchmark_arpu()` automatically when `metric_id="arpu"` with default options (subscriber-weighted mean across Airtel + Vi, emitting `INCOMPATIBLE_SCOPE` `INFO` diagnostic explaining why Jio's JPL ARPU is isolated).
  - Enriches `diagnostics` via `collect_unavailable_peer_diagnostics()` whenever peers are quarantined or not disclosed in the requested period.

```json
{
  "industry_id": "telecom",
  "metric_id": "ebitda_margin",
  "period_id": "2026-Q3",
  "scope_group": "india_operator_reported",
  "status": "ok",
  "unit": "PERCENT",
  "currency": "INR",
  "tie_method": "min",
  "higher_is_better": true,
  "rankings": [
    { "company_id": "airtel", "rank": 1, "value": 61.0, "delta_vs_peer_mean": 7.333333 },
    { "company_id": "jio", "rank": 2, "value": 58.1, "delta_vs_peer_mean": 4.433333 },
    { "company_id": "vi", "rank": 3, "value": 41.9, "delta_vs_peer_mean": -11.766667 }
  ],
  "aggregate": {
    "metric_id": "ebitda_margin",
    "company_count": 3,
    "companies": ["airtel", "jio", "vi"],
    "unweighted_mean": 53.666667,
    "weighted_mean": 56.784495,
    "median": 58.1,
    "min_value": 41.9,
    "max_value": 61.0,
    "aggregate_sum": null,
    "weight_metric_id": "revenue",
    "weights_used": { "airtel": 30943.1, "jio": 35307.0, "vi": 11884.0 }
  }
}
```
*(Excerpt from `GET /api/v1/analytics/benchmarks?metric_id=ebitda_margin&period_id=2026-Q3&scope_group=india_operator_reported&weight_metric_id=revenue`.)*

---

### `GET /api/v1/analytics/benchmarks/matrix` — Multi-Period Competitive Matrix
- **Router:** `quantour/api/routers/analytics.py` (`get_benchmark_matrix`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `metric_id` (`str`, **required**)
  - `scope_group` (`str`, **required**)
  - `company_ids` (`list[str] | None`, default `None`)
  - `tie_method` (`"min" | "dense" | "average"`, default `"min"`)
- **Response Model:** `BenchmarkMatrixResponse`
- **Behavior:** Iterates across all chronological quarters with `strict=False`, automatically weighting `arpu` by `subscribers`, `ebitda_margin` by `revenue`, enabling `include_sum=True` only for `flow_sum` metrics, and pairing rankings with `coverage_cells` from `v_data_coverage_gaps` so heatmaps display `Q`, `N/A`, and `N/D` tags honestly.

---

### `GET /api/v1/analytics/compare/entities` — Pairwise Head-to-Head Comparison
- **Router:** `quantour/api/routers/analytics.py` (`compare_two_entities`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `company_a` (`str`, **required**): Baseline company ID.
  - `company_b` (`str`, **required**): Comparison company ID.
  - `metric_id` (`str`, **required**)
  - `period_id` (`str`, **required**)
  - `scope_group` (`str | None`, default `None`)
  - `reporting_scope` (`str | None`, default `None`)
- **Response Model:** `HistoricalComparisonModel`
- **Behavior:** Compares `V_B - V_A` strictly inside identical `scope_group`, `canonical_unit`, and `currency`. Explicitly separates `abs_change`, `pct_change`, `pp_change`, and `bps_change` (`pp_change`/`bps_change` remain `null` for level metrics like `revenue`).

```json
{
  "comparison_kind": "entity_vs_entity",
  "metric_id": "revenue",
  "subject_a": "airtel",
  "subject_b": "jio",
  "value_a": 30943.1,
  "value_b": 35307.0,
  "abs_change": 4363.9,
  "pct_change": 14.102983,
  "pp_change": null,
  "bps_change": null,
  "unit": "INR_CRORE",
  "currency": "INR",
  "period": "2026-Q3",
  "reporting_scope": "india_mobile, rjil_standalone",
  "scope_group": "india_operator_reported",
  "formula": "abs_diff = V_B - V_A; rel_diff_pct = (V_B - V_A) / V_A * 100",
  "status": "ok"
}
```
*(From `GET /api/v1/analytics/compare/entities?company_a=airtel&company_b=jio&metric_id=revenue&period_id=2026-Q3&scope_group=india_operator_reported`.)*

---

### `GET /api/v1/analytics/telecom/market-share` — TRAI Market Share & Bounded HHI
- **Router:** `quantour/api/routers/analytics.py` (`get_telecom_market_share`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `period_id` (`str | None`, default `None`)
  - `min_covered_share` (`float`, default `80.0`, `0.0..100.0`): Coverage threshold below which HHI is blocked.
- **Response Model:** `MarketShareHHIResponse`
- **Comparability & Coverage Gate Rules:**
  - Uses TRAI full-market wireless denominator (never re-normalizing top-3 shares to 100%; ~7.2% uncovered share represents BSNL/MTNL/others).
  - Computes `[hhi_lower_bound, hhi_upper_bound]` (`HHI_lower = sum(s_i^2)`, `HHI_upper = sum(s_i^2) + uncovered^2`).
  - Blocks HHI (`status="insufficient_data"`) in **`2025-Q4`** (Airtel M2M consolidation quarantined -> covered share drops to `55.56% < 80%`) and **`2026-Q3`** (provisional Press Release 140 shares quarantined pending QPIR -> covered share `0.0%`). Clean `2026-Q2` yields `[3242.17, 3293.58]`.

```json
{
  "industry_id": "telecom",
  "metric_id": "market_share",
  "scope_group": "trai_regulatory_wireless",
  "min_covered_share": 80.0,
  "latest_valid_hhi": {
    "period": "2026-Q2",
    "hhi_lower_bound": 3242.17,
    "hhi_upper_bound": 3293.58,
    "covered_share_sum": 92.83,
    "concentration_band": "highly_concentrated",
    "is_partial_market": true,
    "status": "ok"
  },
  "quarantined_records": [
    {
      "company_id": "airtel",
      "period_id": "2025-Q4",
      "canonical_value": 37.06,
      "source_id": "trai_qpir_2025_q4",
      "review_reason": "Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation."
    }
  ]
}
```

---

### `GET /api/v1/analytics/telecom/decomposition` — Revenue Growth Decomposition
- **Router:** `quantour/api/routers/analytics.py` (`get_telecom_revenue_decomposition`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `company_id` (`str | None`, default `None`)
  - `reporting_scope` (`str | None`, default `None`)
  - `scope_group` (`str | None`, default `None`)
  - `start_period_id` (`str`, default `"2025-Q2"`)
  - `end_period_id` (`str`, default `"2026-Q3"`)
- **Response Model:** `TelecomDecompositionResponse` (`items: list[TelecomDecompositionModel]`)
- **Same-Scope Gate:**
  - Formula: $\text{Model\_Rev} = \text{Subs(M)} \times \text{ARPU(INR)} \times 0.3$ (exact 3-month quarterly revenue in INR Cr). Decomposes $\Delta \text{Model\_Rev}$ into `subscriber_effect`, `arpu_effect`, and `interaction_effect`, reporting `unexplained_residual` vs. reported revenue change.
  - Strictly enforces identical `(company_id, reporting_scope)`: succeeds (`status="ok"`) for `airtel/india_mobile`, `jio/digital_services_jpl`, and `vi/consolidated_india`; returns `insufficient_data` for `jio/rjil_standalone` (missing standalone ARPU) and `blocked` for `airtel/consolidated_group` (multi-currency global ARPU structurally N/A).

---

### `GET /api/v1/analytics/telecom/indas116-reconciliation` — Ind AS 116 vs. Cash EBITDA Wedge
- **Router:** `quantour/api/routers/analytics.py` (`get_indas116_reconciliation`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `company_id` (`str`, default `"vi"`)
- **Response Model:** `IndAs116ReconciliationResponse`
- **Behavior:** Reconciles Post-Ind AS 116 (`consolidated_india`) against Pre-Ind AS 116 Cash EBITDA (`cash_ebitda_pre_indas116`) inside `scope_group="reconciliation_only"`. Returns `20.9–22.0 pp` margin wedges and implied lease adjustments (`~₹2,431–2,559 Cr`) for `vi`; returns `insufficient_data` for `airtel` and `jio` because peers do not publish standalone Pre-Ind AS 116 Cash EBITDA series.

---

### `GET /api/v1/analytics/telecom/capex-intensity` — Null-Preserving CAPEX Intensity (%)
- **Router:** `quantour/api/routers/analytics.py` (`get_capex_intensity`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `scope_group` (`str`, default `"india_operator_reported"`)
  - `company_id` (`str | None`, default `None`)
  - `period_id` (`str | None`, default `None`)
- **Response Model:** `CapexIntensityResponse`
- **Behavior:** Computes `CAPEX / Operating Revenue * 100`. Preserves missing CAPEX quarters (e.g., Vi `2026-Q2` omitted in BSE Reg 33 filing) explicitly with `status="insufficient_data"` and `value=null` rather than zero-filling (`ok_count: 5`, `insufficient_data_count: 1` for Vi).

---

## 9. Intelligence Endpoints

### `GET /api/v1/insights` — Deterministic Evidence-Backed Insights
- **Router:** `quantour/api/routers/intelligence.py` (`list_insights`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `company_id` (`str | None`, default `None`): e.g., `jio`, `airtel`, `vi`, `sector_top3`.
  - `metric_id` (`str | None`, default `None`): Matches supporting metrics, rule IDs, or formulas (`revenue`, `arpu`, `ebitda_margin`, `capex`, `subscribers`, `market_share`).
  - `category` (`InsightCategoryLiteral | None`, default `None`): One of `growth_divergence`, `monetization`, `margin_dynamics`, `peer_leadership`, `market_structure`, `capital_intensity`, `accounting_reconciliation`.
  - `period_id` (`str | None`, default `None`): Matches exact quarter or enclosing `start..end` range via `period_in_range()`.
  - `scope_group` (`str | None`, default `None`)
- **Response Model:** `InsightsListResponse`
- **Guarantee:** Executes `generate_telecom_insights(db=db)` (`quantour/intelligence/insights.py`) — **zero LLM usage**. All 10 current findings include exact `formula`, `calculation_methodology`, `supporting_metrics`, primary `sources`, `limitations`, and `non_causal_note`.

```json
{
  "industry_id": "telecom",
  "total": 1,
  "categories_available": [
    "growth_divergence", "monetization", "margin_dynamics", "peer_leadership",
    "market_structure", "capital_intensity", "accounting_reconciliation"
  ],
  "non_causal_disclaimer": "Descriptive, evidence-backed finding only; numerical co-movement or period deltas across financial disclosures do not establish causal proof.",
  "items": [
    {
      "insight_id": "ins_indas116_wedge_vi_2026-Q3",
      "rule_id": "RULE_INDAS116_ACCOUNTING_WEDGE",
      "category": "accounting_reconciliation",
      "company_id": "vi",
      "reporting_scope": "consolidated_india vs cash_ebitda_pre_indas116",
      "scope_group": "reconciliation_only",
      "period_range": "2025-Q2..2026-Q3"
    }
  ]
}
```
*(Abbreviated live response for `GET /api/v1/insights?company_id=vi&category=accounting_reconciliation`.)*

---

## 10. Evidence & Provenance Endpoints

### `GET /api/v1/evidence/observations` — Search Audited Observations
- **Router:** `quantour/api/routers/evidence.py` (`list_observation_evidence`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `company_id`, `period_id`, `metric_id`, `reporting_scope`, `scope_group` (`str | None`)
  - `validation_status` (`"valid" | "quarantined" | "missing" | "pending" | None`)
  - `source_id`, `extraction_method` (`str | None`)
  - `search` (`str | None`): Case-insensitive substring match across IDs, titles, publisher, snippets, raw values, and review reasons.
  - `limit` (`int`, default `250`, `1..1000`)
  - `offset` (`int`, default `0`, `>= 0`)
- **Response Model:** `ObservationEvidenceListResponse`
- **Behavior:** Queries `v_observation_audit` enriched with `v_source_provenance` via `observation_evidence_from_frames()`, preserving raw values, transformation scaling factors, PDF page numbers, SHA-256 checksums, and explicit `null_reason_type`.

### `GET /api/v1/evidence/observations/{observation_id}` — Single Observation Audit Detail
- **Router:** `quantour/api/routers/evidence.py` (`get_observation_evidence`)
- **Path Parameters:**
  - `observation_id` (`str`, **required**)
- **Response Model:** `ObservationEvidenceModel`
- **Errors:** Raises `404 OBSERVATION_NOT_FOUND` if no record matches `observation_id`.

### `GET /api/v1/evidence/sources` — List Primary Source Manifest
- **Router:** `quantour/api/routers/evidence.py` (`list_sources`)
- **Query Parameters:** `industry_id` (default `"telecom"`), `company_id`, `period_id`, `source_type`, `download_status`, `source_id`.
- **Response Model:** `SourceProvenanceListResponse`
- **Behavior:** Queries `v_source_provenance` returning all `28` regulatory/IR documents with `http_status`, `sha256_checksum`, `file_size_bytes`, `page_count`, `download_status` (`27` `cached`, `1` `not_published`), and observation breakdown (`total_observations`, `valid_count`, `quarantined_count`, `missing_count`).

### `GET /api/v1/evidence/sources/{source_id}` — Source Detail & Linked Observations
- **Router:** `quantour/api/routers/evidence.py` (`get_source_detail`)
- **Path Parameters:**
  - `source_id` (`str`, **required**)
- **Response Model:** `SourceDetailResponse` (`source: SourceProvenanceModel`, `observation_count: int`, `observations: list[ObservationEvidenceModel]`)
- **Errors:** Raises `404 SOURCE_NOT_FOUND` if `source_id` does not exist.

---

## 11. Data Quality & Governance Endpoints

### `GET /api/v1/quality/overview` — Profiling, Coverage Matrix, Quarantine & Limitations
- **Router:** `quantour/api/routers/quality.py` (`get_quality_overview`)
- **Query Parameters:**
  - `industry_id` (`str`, default `"telecom"`)
  - `only_gaps` (`bool`, default `False`): Filters `coverage_matrix` strictly to non-valid gap cells (`quarantined`, `missing_not_applicable`, `missing_unknown_not_disclosed`, `unrecorded_gap`).
- **Response Model:** `DataQualityOverviewResponse`
- **Behavior & Audit Reconciliation:**
  - Runs Phase 2 `run_full_profile()` and Phase 3 `get_coverage_diagnostics()` + `query_data_coverage_gaps()` read-only.
  - Explains row-level vs. cell-level counts: `212` observation rows (`186` valid, `10` quarantined, `16` missing) map to `228` coverage cells (`186` valid, `8` quarantined-only, `6` N/A, `10` unknown/not disclosed, `18` unrecorded gaps). Two superseded Vodafone Idea `2025-Q4` restatement rows remain quarantined in `observations` while their cells hold newer `valid` rows.
  - Emits structured `unresolved_limitations` (`LimitationItem[]`) covering M2M structural breaks, pending TRAI QPIR, superseded restatements, multi-currency N/A ARPU, unreported quarterly disclosures, Ind AS 116 lease wedge, and the 6-quarter sample horizon.

```json
{
  "industry_id": "telecom",
  "only_gaps": true,
  "counts": {
    "total_observations": 212,
    "valid_count": 186,
    "quarantined_count": 10,
    "missing_count": 16,
    "needs_review_count": 8,
    "coverage_cells_total": 228,
    "coverage_valid_count": 186,
    "coverage_quarantined_count": 8,
    "coverage_missing_na_count": 6,
    "coverage_missing_unknown_count": 10,
    "coverage_unrecorded_gap_count": 18,
    "validation_errors": 0,
    "validation_warnings": 10,
    "validation_info": 22,
    "source_provenance_count": 28
  }
}
```
*(Excerpt from `GET /api/v1/quality/overview?only_gaps=true`.)*

---

## 12. AI Analyst & Constrained Text-to-SQL Endpoints (Phase 5)

All AI Analyst endpoints operate strictly read-only against `Depends(get_ro_db)` and never accept raw SQL strings from the public client. External LLM credentials remain server-side only (`QUANTOUR_GEMINI_API_KEY`, `QUANTOUR_GROQ_API_KEY`); when unconfigured or rate-limited, Quantour transparently uses its deterministic non-LLM fallback path.

### `GET /api/v1/analyst/status` — AI Analyst Runtime Configuration & Quota Counters
- **Router:** `quantour/api/routers/analyst.py` (`get_analyst_status`)
- **Response Model:** `AnalystStatusResponse`
- **Behavior:** Reports `configured_provider`, `active_provider`, `active_model`, `llm_enabled`, `deterministic_fallback_available`, `rate_limit_rpm`, `rpm_used_last_60s`, `rpm_remaining`, `daily_llm_budget`, `daily_llm_calls_remaining`, SQL timeout/row/memory/concurrency bounds, `dataset_version`, and `catalog_version`. Never exposes secret keys.

### `GET /api/v1/analyst/catalog` — Versioned Semantic Catalog
- **Router:** `quantour/api/routers/analyst.py` (`get_analyst_catalog`)
- **Response Model:** `AnalystCatalogResponse`
- **Behavior:** Exposes approved DuckDB views (`7` `v_*` views excluding raw system tables and server `local_path`), canonical companies, metrics, periods, scope groups, financial formulas, aggregation rules, and comparability constraints.

### `GET /api/v1/analyst/suggestions` — Curated Analytical Prompt Library
- **Router:** `quantour/api/routers/analyst.py` (`get_analyst_suggestions`)
- **Query Parameters:** `industry_id` (`str`, default `"telecom"`)
- **Response Model:** `AnalystSuggestionsResponse`
- **Behavior:** Returns suggested questions demonstrating peer benchmarking, revenue decomposition, Ind AS 116 reconciliation, TRAI market share / HHI, constrained SQL quarantine/avg queries, CAPEX intensity, and scope-guardrail abstention.

### `POST /api/v1/analyst/ask` — Hybrid Text-to-SQL & Tool-Calling Analyst
- **Router:** `quantour/api/routers/analyst.py` (`ask_analyst`)
- **Request Model:** `AnalystAskRequest` (`extra="forbid"` — rejects any rogue `sql` field with HTTP `422 REQUEST_VALIDATION_ERROR`):
  - `question` (`str`, 1..1200 chars, required)
  - `industry_id` (`str`, default `"telecom"`)
  - `preferred_scope_group` (`str | None`, optional)
  - `preferred_period_id` (`str | None`, optional)
- **Response Model:** `AnalystAskResponse`
- **Status Codes & Errors:**
  - `200 OK`: Structured response (`status`: `"answered" | "partial" | "needs_clarification" | "abstained"`) with verified tabular rows, optional ECharts spec, `executed_sql` or `tool_invocation`, `sources`, `diagnostics`, `limitations`, `clarification_options`, `dataset_version`, and `llm_telemetry`.
  - `403 READONLY_PERMISSION_DENIED`: Rejects non-read-only DB handles.
  - `404 UNSUPPORTED_INDUSTRY`: Unsupported industry vertical.
  - `422 REQUEST_VALIDATION_ERROR`: Invalid payload or prohibited extra fields (such as raw client SQL).
  - `429 ANALYST_RATE_LIMIT_EXCEEDED`: Application-level RPM limiter triggered.

---

## 13. Document Intelligence & Hybrid RAG Endpoints (Phase 6)

All Phase 6 RAG endpoints verify SHA-256 artifact integrity on index load, check live DuckDB `dataset_version` parity, strip document prompt-injection instructions, preserve explicit `unknown` reporting scope separation, and fall back to BM25-only lexical search when dense vector embeddings are disabled.

### `GET /api/v1/rag/status` — RAG Index Integrity, Version & Artifact Telemetry
- **Router:** `quantour/api/routers/rag.py` (`get_rag_status`)
- **Response Model:** `RagStatusResponse`
- **Behavior:** Returns index readiness (`status`: `"ready" | "degraded_bm25_only" | "unavailable"`), `compatible`, `checksum_verified`, `dataset_version_match`, `vector_index_ready`, `bm25_ready`, `active_retrieval_mode`, `embedding_model_id`, `embedding_dimension`, `chunk_count`, `source_count`, `inaccessible_sources`, `artifact_sizes_bytes`, and non-fatal `warnings`/`errors`.

### `GET /api/v1/rag/coverage` — Document Quality & Chunk Inventory
- **Router:** `quantour/api/routers/rag.py` (`get_rag_coverage`)
- **Query Parameters:** `industry_id` (`str`, default `"telecom"`)
- **Response Model:** `RagCoverageResponse`
- **Behavior:** Returns `total_manifest_sources`, `indexed_sources`, `inaccessible_sources`, `total_chunks`, `chunks_by_type`, `chunks_by_quality`, and per-source rows (`RagSourceCoverageItem`) detailing extraction status, page counts, quality distribution, and table/narrative/disclaimer chunk counts. Returns HTTP `404` for unsupported industries.

### `POST /api/v1/rag/search` — Metadata-Filtered Hybrid Document Passage Search
- **Router:** `quantour/api/routers/rag.py` (`search_documents`)
- **Request Model:** `RagSearchRequest` (`extra="forbid"`):
  - `query` (`str`, 2..600 chars)
  - `industry_id` (`str`, default `"telecom"`)
  - `company_ids`, `period_ids`, `reporting_scopes`, `document_types`, `source_ids` (`list[str]`)
  - `mode` (`"auto" | "hybrid" | "vector_only" | "bm25_only"`, default `"auto"`)
  - `top_k` (`int`, 1..20, default `6`)
  - `exclude_disclaimers` (`bool`, default `True`), `exclude_ocr_noisy` (`bool`, default `False`), `only_management_commentary` (`bool`, default `False`), `use_reranker` (`bool`, default `False`)
- **Response Model:** `RagSearchResponse`
- **Behavior:** Pre-filters candidates strictly BEFORE scoring, refuses unknown scopes on explicit scope filters, never broadens empty filters (`insufficient_evidence=True`), fuses BM25 + FAISS via RRF, sanitizes retrieved passages, and returns ranked `RetrievedEvidenceChunkModel` items with `[DOC-k]` citation IDs, page references, `conflicts`, and per-stage latency telemetry. Respects application-level RPM rate limits (HTTP `429`).

### Extended `POST /api/v1/analyst/ask` & `GET /api/v1/analyst/status` Fields (Phase 6)
- `AnalystAskRequest` accepts optional `rag_mode` (`"auto" | "hybrid" | "vector_only" | "bm25_only" | "disabled"`), `rag_top_k` (`1..20`), and `rag_source_types` (`list[str]`).
- `AnalystAskResponse` adds `retrieved_evidence`, `retrieval_metadata`, `answer_sections` (`verified_numerical_facts`, `qualitative_disclosures`, `hypotheses_and_limitations`), and page-level `citations` (`ClaimCitationModel`).
- `AnalystStatusResponse` exposes `rag_index_ready`, `rag_mode`, `rag_index_version`, `rag_embedding_model`, `rag_vector_ready`, `rag_bm25_ready`, and `rag_chunk_count`.

---

## 14. Evaluation Lab Endpoints (Phase 7 — Read-Only Artifacts)

All Phase 7 evaluation endpoints operate strictly as **read-only `GET` artifact readers** (`quantour/api/routers/evaluation.py`). They NEVER trigger live LLM benchmark sweeps on HTTP requests, preventing external API quota abuse in public deployments. When persisted evaluation JSON artifacts are absent, endpoints return an explicit `evaluated: false` / `status: "not_evaluated"` state rather than fabricating zeroed metrics.

### `GET /api/v1/evaluation/latest` — Latest Evaluation & Ablation Scorecard Bundle
- **Router:** `quantour/api/routers/evaluation.py` (`get_evaluation_latest`)
- **Response Model:** `EvaluationLatestResponse`
- **Behavior:** Returns `evaluated`, `status` (`"ready" | "not_evaluated"`), `experiment_id`, `benchmark_version`, `dataset_version`, `index_version`, `split_counts`, `leakage_groups_disjoint`, 6-configuration `runs` summary cards (including `latency_buckets`, `confusion_matrix`, and `category_breakdown`), `failures`, `judge_sample`, `live_provider_status`, and `environment_notes`.

### `GET /api/v1/evaluation/cases` — Filterable Per-Case Evaluation Outcomes
- **Router:** `quantour/api/routers/evaluation.py` (`get_evaluation_cases`)
- **Query Parameters:** `system_id`, `split` (`dev | heldout`), `category`, `answerability`, `passed` (`bool`), `failure_category`, `search`, `limit` (`1..500`, default `100`), `offset` (`>= 0`, default `0`).
- **Response Model:** `EvaluationCasesResponse`
- **Behavior:** Filters persisted per-case outcomes across evaluated systems with pagination (`total`, `limit`, `offset`, `items`) so analysts can inspect Ground Truth vs. Actual Answer, Numerical/SQL/Retrieval/Grounding/Security verification flags, and linked Failure Cards cleanly.

### `GET /api/v1/evaluation/benchmark-meta` — Golden Benchmark Metadata
- **Router:** `quantour/api/routers/evaluation.py` (`get_evaluation_benchmark_meta`)
- **Response Model:** `EvaluationBenchmarkMetaResponse`
- **Behavior:** Reads `QUANTOUR_EVALUATION_BENCHMARK_PATH` and returns `available`, `benchmark_version`, `dataset_version`, `index_version`, `total_cases`, `split_counts`, `category_counts`, and `leakage_groups_disjoint`.

---

## 15. Research Studio & Automated Report Endpoints (Phase 8)

All Phase 8 report endpoints (`quantour/api/routers/reports.py`) keep historical DuckDB observations strictly read-only, separate any pre-generated or saved report artifacts (`data/reports/`), run deterministically with zero external LLM key required, support stateless export/validation/review for read-only cloud deployments (`QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false` by default), and enforce RPM limits on generation jobs.

### `GET /api/v1/reports/config` — Report Templates, Catalog Dimensions & Thresholds
- **Query Parameters:** `industry_id` (`str`, default `"telecom"`)
- **Response Model:** `ReportConfigOptionsResponse`
- **Behavior:** Returns implemented industries, companies, reporting periods, canonical metrics, scope groups, 4 supported report templates, section catalog, default materiality rules, live RAG/LLM availability, and rate/section limits.

### `GET /api/v1/reports/templates` — Supported Report Templates
- **Response Model:** `ReportTemplatesResponse`
- **Behavior:** Returns template metadata (`quarterly_industry_benchmark`, `company_intelligence_briefing`, `competitive_benchmarking_report`, `data_integrity_coverage_report`) including min/max companies and default section lists per depth.

### `GET /api/v1/reports/artifacts` — List Bundled & Saved Report Summaries
- **Response Model:** `ReportArtifactListResponse`
- **Behavior:** Reads lightweight summary cards from `QUANTOUR_REPORTS_DIR` without touching DuckDB.

### `GET /api/v1/reports/artifacts/{report_id}` — Retrieve Full Saved Report Artifact
- **Response Model:** `ReportArtifact`
- **Behavior:** Validates `report_id` strictly against `[A-Za-z0-9_-]{4,120}` and returns the full versioned `ReportArtifact`. Returns HTTP `400` on invalid IDs or HTTP `404` if absent.

### `GET /api/v1/reports/artifacts/{report_id}/export` — Export Saved Artifact
- **Query Parameters:** `format` (`"html" | "markdown" | "csv" | "json"`, default `"markdown"`)
- **Behavior:** Renders the saved report into Jinja2 standalone print-ready HTML (with SVG charts), GFM Markdown, UTF-8 BOM CSV tables, or formatted JSON.

### `POST /api/v1/reports/generate` — Generate & Verify a Structured Research Report
- **Request Model:** `ReportGenerateRequest` (`config: ReportConfig`, `save_artifact: bool = False`)
- **Response Model:** `ReportArtifact`
- **Status Codes & Errors:**
  - `200 OK`: Verified report artifact with deterministic `report_id`, `content_sha256`, `material_changes`, `sections`, `financial_observations`, `calculated_metrics`, `methodology_appendix`, `source_references`, and `validation`.
  - `400 INVALID_REPORT_CONFIG` / `REPORT_SECTION_LIMIT_EXCEEDED`: Invalid template company count, chronological period error, unknown metric/scope, or excess sections.
  - `403 REPORT_DISK_SAVE_DISABLED`: Raised when `save_artifact=true` while `QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false`.
  - `429 REPORT_RATE_LIMIT_EXCEEDED`: Exceeded configured `QUANTOUR_REPORTS_RATE_LIMIT_RPM`.

### `POST /api/v1/reports/validate` — Independent Claim, Formula, Scope & Citation Audit
- **Request Model:** `ReportValidateRequest` (`artifact: ReportArtifact`)
- **Response Model:** `ReportArtifact`
- **Behavior:** Re-audits every claim against artifact observations, tables, calculated identities, scope rules, and `[DOC-k]` excerpts. Marks failing artifacts `review_state="validation_failed"` and clears any prior review approval.

### `POST /api/v1/reports/review` — Record Human-in-the-Loop Analyst Review
- **Request Model:** `ReportReviewRequest` (`artifact`, `reviewer_name`, `notes`, `approved`)
- **Response Model:** `ReportArtifact`
- **Status Codes & Errors:**
  - `200 OK`: Updates `validation.review_state` to `"reviewed"` and records `human_review` metadata cleanly separate from automated verification.
  - `422 REPORT_VALIDATION_FAILED`: Hard-blocks failed-validation artifacts from being labeled `"reviewed"` or approved.

### `POST /api/v1/reports/export` — Stateless Report Export
- **Request Model:** `ReportExportRequest` (`artifact: ReportArtifact`, `format: "html" | "markdown" | "csv" | "json"`)
- **Behavior:** Renders any client-side/session `ReportArtifact` cleanly into HTML, Markdown, CSV, or JSON without requiring server-side writable disk storage.

---

## 16. Local-Only Market Intelligence Endpoints (`QUANTOUR_LOCAL_MARKET_ENABLED=1`)

Mounted strictly when `deployment_mode == "local"` AND `local_market_enabled=True` (`quantour/api/routers/local_market.py`, schemas in `quantour/api/schemas_market.py`, separate local OpenAPI snapshot at [`quantour/api/openapi.local_market.json`](../quantour/api/openapi.local_market.json)). Every route enforces loopback client IP, loopback Host/Origin, zero `forwarded` / `x-forwarded-*` headers, and `Cache-Control: private, no-store` (returning HTTP `404` otherwise, and completely absent in public mode).

| Method & Path | Response / Request Model | Purpose |
|---|---|---|
| `GET /api/v1/local/market` | `MarketSnapshot` | Backward-compatible single-instrument quote + bars snapshot across 41 instruments and 9 intervals (`1m..1mo`). |
| `GET /api/v1/local/market/instruments` | `MarketInstrumentsResponse` | Filter verified instruments (`group`, `instrument_type`, `exchange`, `industry`, `search`) with live session state and cached bar counts. |
| `GET /api/v1/local/market/overview` | `MarketOverviewResponse` | Group-wise quotes, 1W/1M returns, 20d volatility, freshness state, and stream status. |
| `GET /api/v1/local/market/quotes` | `MarketQuotesResponse` | Batch normalized quotes (`symbols` CSV query, `refresh`, `offline`). |
| `GET /api/v1/local/market/candles` | `MarketCandlesResponse` | Bounded OHLCV history (`interval`, `start`, `end`, `limit`, `include_provisional`, `adjustment_policy`, `offline`). |
| `GET /api/v1/local/market/indicators` | `MarketIndicatorsResponse` | Deterministic returns, SMA/EMA, MACD, RSI(14), Bollinger Bands, ATR(14), volatility/drawdown, and `candle_vwap_approx`. |
| `GET /api/v1/local/market/compare` | `MarketCompareResponse` | Aligned base-100 curves, excess returns, correlation matrix, and beta vs benchmark. |
| `GET /api/v1/local/market/status` | `MarketStatusResponse` | Local DuckDB inventory counts, stream manager health, coverage watermarks, and recent acquisition runs. |
| `GET /api/v1/local/market/quality` | `MarketQualityResponse` | Non-destructive validation and gap events (`symbol`, `interval`, `severity`, `limit`). |
| `GET / POST /api/v1/local/market/watchlist` | `MarketWatchlistResponse` / `MarketWatchlistRequest` | Read or persist custom local watchlist symbols. |
| `POST /api/v1/local/market/refresh` | `MarketRefreshResponse` / `MarketRefreshRequest` | Trigger quote refresh and/or multi-interval historical backfill (+ optional Parquet export). |
| `POST /api/v1/local/market/stream` | `MarketStreamControlResponse` / `MarketStreamControlRequest` | Start, stop, or inspect the local WebSocket stream manager (`action`: `"start" \| "stop" \| "status"`). |

---

## 17. Corporate Intelligence Endpoints (`Part 2` — `/api/v1/corporate/*` & Loopback `/api/v1/local/corporate/*`)

Implemented in [`quantour/api/routers/corporate.py`](../quantour/api/routers/corporate.py) (`schemas_corporate.py`), backed by isolated `data/provider_cache/corporate_intelligence.duckdb` (`CorporateService`) and `data/rag/corporate_index/`.

### Read-Only Analytical & Report Endpoints (`/api/v1/corporate/*`)
Mounted on the versioned `/api/v1` router cleanly (`open` read-only DuckDB connection per service instance):

| Method & Path | Response / Summary | Purpose |
|---|---|---|
| `GET /api/v1/corporate/entities` | `CorporateEntitiesResponse` | List all 8 covered entities (`airtel`, `reliance`, `jio`, `rjil`, `vi`, `hdfc`, `icici`, `axis`) with NSE/BSE/ISIN/CIN/CIK & summary counts. |
| `GET /api/v1/corporate/entities/{entity_id}` | Dict profile | Identity history, parent/subsidiary/operating-unit relationships, recent events, actions, and releases. |
| `GET /api/v1/corporate/announcements` | `CorporateAnnouncementsResponse` | Filter raw exchange/IR/EDGAR announcements (`entity_id`, `industry`, `category`, `provider`, `materiality`, date range, `search`, pagination). |
| `GET /api/v1/corporate/events` | `CorporateEventsResponse` | Query deduplicated canonical corporate events with `source_count`, `providers`, and `dedup_match_reason`. |
| `GET /api/v1/corporate/events/{event_id}` | `CorporateEventDetailResponse` | Single canonical event with linked source announcements, provenance URLs/hashes, and single-event Part 1 market reaction. |
| `GET /api/v1/corporate/earnings-calendar` | `CorporateCalendarResponse` | Unified board meeting / earnings release / AGM calendar distinguishing `confirmed` vs. `tentative` vs. `completed` statuses. |
| `GET /api/v1/corporate/earnings-releases` | `CorporateEarningsReleasesResponse` | Quarterly releases partitioned strictly by `reporting_scope` (`standalone` vs. `consolidated` / `digital_services_jpl`). |
| `GET /api/v1/corporate/earnings-digest/{entity_id}` | Dict digest | Quarterly scopes, fundamental QoQ/YoY deltas (`quantour.duckdb` read-only lookup), revisions, significant updates, and RAG evidence citations. |
| `GET /api/v1/corporate/actions` | `CorporateActionsResponse` | Filter validated dividends, splits, bonus/rights issues, buybacks, and demergers (`validation_status`, `source_references`). |
| `GET /api/v1/corporate/actions/{entity_id}/analytics` | Dict analytics | Trailing 12M DPS, dividend frequency, split/bonus timeline, and trailing yield (using Part 1 `MarketService` without double-adjusting). |
| `GET /api/v1/corporate/market-reactions/{entity_id}` | Dict event study | Disclosure effective session mapping, `T0/T+1/T+3/T+5/T+10` returns, 20D relative volume, benchmark excess returns (`^NSEBANK`/`^NSEI`), and `/markets` chart markers. |
| `GET /api/v1/corporate/documents` | `CorporateDocumentsResponse` | Track documents across `discovered`, `downloaded`, `extracted`, `chunked`, `indexed`, `registered`, `skipped`, and `failed`. |
| `GET /api/v1/corporate/documents/search` | `CorporateDocumentSearchResponse` | Lexical BM25 retrieval across `data/rag/corporate_index/` and Quantour's baseline index (`has_page_numbers`, sanitization). |
| `GET /api/v1/corporate/coverage` | Dict telemetry | Entity/provider counts, cursor watermarks, acquisition runs, and `corporate_data_quality_events`. |
| `GET /api/v1/corporate/providers/status` | `CorporateProvidersStatusResponse` | Provider capabilities, explicit `blocked_403` / `unconfigured` health, and database coverage summary. |
| `GET /api/v1/corporate/reports/templates` | `{total, templates}` | List the 5 Part 2 Corporate Research report presets cleanly separate from Phase 8 templates. |
| `POST /api/v1/corporate/reports/generate` | Structured Markdown + JSON report | Generate `corporate_earnings_digest`, `corporate_action_summary`, `disclosure_event_timeline_report`, `company_event_study_summary`, or `disclosure_coverage_and_health_report`. |

### Local-Only Mutating Acquisition Endpoints (`/api/v1/local/corporate/*`)
Mounted **only** when `deployment_mode == "local"`, guarded by `require_local_corporate` (strict loopback IP, Host, Origin, and zero `forwarded` / `x-forwarded-*` headers; unmounted `404` in `public` mode):

| Method & Path | Request Model | Purpose |
|---|---|---|
| `POST /api/v1/local/corporate/sync` | `CorporateSyncRequest` | Trigger incremental multi-provider sync (`nse_corporate`, `official_ir`, `yahoo_actions`, `sec_edgar`) for a single entity. |
| `POST /api/v1/local/corporate/backfill` | `CorporateBackfillRequest` | Trigger bounded historical multi-entity disclosure and annual-report backfill. |
| `POST /api/v1/local/corporate/import-bse` | `CorporateBseImportRequest` | Ingest authorized manual BSE disclosure or corporate-action CSV/JSON rows transparently. |
| `POST /api/v1/local/corporate/process-documents` | `CorporateProcessDocsRequest` | Download, SHA-256 verify, extract PDF/XBRL/HTML/XLSX/CSV text, and rebuild `data/rag/corporate_index/`. |

---

## 18. Regulatory & Macroeconomic Intelligence Endpoints (`Part 3` — `/api/v1/macro/*`, `/api/v1/regulatory/*`, `/api/v1/banking/*`, `/api/v1/telecom/regulatory`, & Loopback `/api/v1/local/regulatory/*`)

Implemented in [`quantour/api/routers/regulatory.py`](../quantour/api/routers/regulatory.py), backed by isolated `data/provider_cache/regulatory_intelligence.duckdb` (`RegulatoryService`) and `data/rag/regulatory_index/` (BM25-only). OpenAPI snapshots: `quantour/api/openapi.json` (`93` paths) and `quantour/api/openapi.local_market.json` (`105` paths).

### Read-Only Analytical & Regulatory Document Endpoints

| Method & Path | Query Params / Summary | Purpose |
|---|---|---|
| `GET /api/v1/regulatory/overview` | `as_of_date` | Unified RBI & TRAI macro/regulatory overview, dataset counts, cadence freshness matrix, and provider health (`fx`, `policy`, `liquidity`, `yields`, `banking`, `sectoral`, `reserves`, `telecom`). |
| `GET /api/v1/regulatory/series` | `category` (optional) | List registered regulatory time-series contracts from `series_registry.yaml`. |
| `GET /api/v1/regulatory/series/{series_id}` | `target_frequency`, `rate_method` (`period_end` \| `average`), `operator_id`, `reporting_scope`, `start_date`, `end_date`, `as_of_date`, `limit` (`1..5000`) | Query series observations with point-in-time `as_of_date` filtering and stock/flow-safe temporal resampling. |
| `GET /api/v1/regulatory/freshness` | — | Cadence-aware dataset freshness states, provider health (`status="blocked"` documented for direct `fbil.org.in`), quality findings, and observation revisions. |
| `GET /api/v1/regulatory/documents` | `category`, `provider`, `limit` (`1..500`) | List registered RBI MPC statements/minutes and TRAI Monthly/QPIR PDFs with SHA-256 checksums and lifecycle status. |
| `GET /api/v1/regulatory/documents/search` | `q`, `institution`, `document_type`, `period_id`, `top_k` (`1..20`) | Lexical BM25 search over `data/rag/regulatory_index/` with prompt-injection neutralization. |
| `GET /api/v1/regulatory/reports` | — | List all 6 deterministic Part 3 report presets (`REGULATORY_REPORT_SPECS`). |
| `GET /api/v1/regulatory/reports/{report_type}` | `format` (`markdown` \| `json`) | Generate deterministic Markdown + structured JSON report (`rbi_monetary_policy_liquidity_report`, `india_banking_system_health_report`, `sectoral_credit_deployment_report`, `trai_monthly_telecom_regulatory_report`, `fx_macro_environment_report`, `bank_margin_vs_policy_rate_study`). |
| `GET /api/v1/macro/fx` | `series_id` (`fx_usd_inr_ref`, `fx_eur_inr_ref`, `fx_gbp_inr_ref`, `fx_jpy_inr_ref`, `fx_aed_inr_ref`), `start_date`, `end_date`, `as_of_date` | Official FBIL/RBI reference FX analytics, daily/1W/1M/YTD changes, volatility, normalized comparisons, and MPC event windows. |
| `GET /api/v1/macro/policy` | `as_of_date` | Effective policy rates (`Repo`, `SDF`, `MSF`, `Reverse Repo`, `CRR`, `SLR`), corridor width, MPC timeline, and HDFC/ICICI/Axis standalone NIM comparison. |
| `GET /api/v1/macro/liquidity` | `as_of_date` | Daily MMO Net Liquidity (`Sec F` sign convention), VRR/VRRR/SDF/MSF components, OMO, and `WACR`/`TREPS`/Market Repo spreads vs Repo. |
| `GET /api/v1/macro/yields` | `as_of_date` | SGL secondary-market G-Sec yield curve (actual maturities only, zero fabricated interpolation), FBIL `10Y` Par Yield, and `91D`/`182D`/`364D` T-Bill cutoffs. |
| `GET /api/v1/macro/context` | `as_of_date` | RBI monetary aggregates (`M0`/`M3`), FX reserves composition, and secondary NSO/DPIIT macro indicators (`CPI`, `WPI`, `IIP`, `GDP`, Trade). |
| `GET /api/v1/banking/system` | `as_of_date` | SCB aggregate/demand/time deposits, credit, CD ratio, investments, and covered peer bank standalone shares vs system aggregates. |
| `GET /api/v1/banking/sectoral-credit` | `as_of_date` | Hierarchical non-food sectoral credit (`L0`/`L1`/`L2`, parent+child rollup safeguard) across Agriculture, Industry/Telecom, Services/NBFC, and Personal/Housing Loans. |
| `GET /api/v1/telecom/subscribers` & `GET /api/v1/telecom/regulatory` | `as_of_date` | Scope-segregated TRAI monthly wireless/mobile-only/wireline/FWA/VLR/rural indicators, full-market gated HHI, `2025-04`/`2025-12` methodology breaks, and QPIR sector GR/AGR/ARPU. |

### Local-Only Mutating Acquisition Endpoints (`/api/v1/local/regulatory/*`)
Mounted **only** when `deployment_mode == "local"`, guarded by `require_local_regulatory` (strict loopback IP, Host, Origin, zero `forwarded`/`x-forwarded-*` headers; HTTP `404` in public mode or non-loopback requests):

| Method & Path | Request Model | Purpose |
|---|---|---|
| `POST /api/v1/local/regulatory/sync` | `RegulatorySyncRequest` | Trigger incremental or historical backfill across RBI & TRAI datasets (+ optional BM25 doc indexing). |
| `POST /api/v1/local/regulatory/import` | `RegulatoryManualImportRequest` | Ingest authorized CSV/JSON regulatory or FBIL reference observations transparently. |
| `POST /api/v1/local/regulatory/process-docs` | `limit` query (`1..200`) | Download missing RBI/TRAI PDFs, verify SHA-256, extract narrative text, and rebuild `data/rag/regulatory_index/`. |

---

## 19. Part 4 Unified Operations, Capabilities, Search, Briefings & Loopback Automation (`/api/v1/system/*`, `/api/v1/search`, `/api/v1/operations/*`, `/api/v1/local/operations/*`)

Implemented in [`quantour/api/routers/operations.py`](../quantour/api/routers/operations.py), unifying operational control (`quantour_ops.db`), unified cross-source search, deterministic unified briefings, and loopback BYOK LLM connectivity testing. OpenAPI snapshots updated to `quantour/api/openapi.json` (`113` paths / `113` operations) and `quantour/api/openapi.local_market.json` (`125` paths / `126` operations).

### Read-Only Cross-Mode Endpoints

| Method & Path | Query / Body | Purpose |
|---|---|---|
| `GET /api/v1/system/capabilities` | — | Authoritative runtime flags (`deployment_mode`, `deployment_policy`, `loopback_request`, `local_market_enabled`, `local_corporate_enabled`, `local_regulatory_enabled`, `local_ops_enabled`, `byok_supported`, `llm_provider`, `llm_enabled`, `rag_retrieval_mode`). |
| `GET /api/v1/search` | `q`, `domain`, `limit` | Unified search across companies, metrics, markets, corporate events, regulatory series, and BM25 document chunks, plus scope disambiguation notices. |
| `GET /api/v1/operations/overview` | — | Consolidated freshness summary, dataset versions, provider counts, storage buckets, and cross-store record counts. |
| `GET /api/v1/operations/freshness` | — | Domain-by-domain freshness matrix with explicit delay cause attribution (`none`, `local_processing_delay`, `source_publication_delay`, `deployment_snapshot_delay`). |
| `GET /api/v1/operations/providers` | `category` (optional) | Unified `17`-provider catalog with host allowlists, schedules, health status, consecutive errors, and cooldowns. |
| `GET /api/v1/operations/versions` | `refresh_manifest` | Dataset version registry across `fundamentals_warehouse`, `market_dataset`, `corporate_events`, `regulatory_observations`, `rag_core`, `rag_corporate`, `rag_regulatory`, and `deployment_bundle`. |
| `GET /api/v1/operations/briefings/catalog` | — | Unified 6-preset Part 4 briefing catalog. |
| `POST /api/v1/operations/briefings/generate` | `UnifiedBriefingRequest` (`briefing_id`, `company_id`, `as_of_date`, `format`) | Deterministic evidence-backed cross-source briefings (Daily Intelligence, Weekly Banking/Telecom, Earnings, Macro, Company Research). |

### Local-Only Mutating Control Endpoints (`/api/v1/local/operations/*`)
Mounted **only** when `deployment_mode == "local"`, guarded by strict loopback verification (returning `404` in public mode or non-loopback requests):

| Method & Path | Request Model / Purpose |
|---|---|
| `GET /api/v1/local/operations/jobs` | Inspect persisted job queue (`ops_jobs`) across states and priorities. |
| `POST /api/v1/local/operations/sync` | `LocalSyncRequest` — plan (`dry_run=true`, leaving queue untouched) or run incremental synchronization (`category`, `provider_id`, `company_id`). |
| `POST /api/v1/local/operations/backfill` | `LocalBackfillRequest` — launch or dry-run resumable low-priority backfills with explicit lookback bounds (`years`/`months`). |
| `POST /api/v1/local/operations/jobs/{job_id}/retry` & `.../cancel` | Retry failed/interrupted/cancelled jobs or request graceful cancellation. |
| `GET /api/v1/local/operations/review-queue` | Inspect staged fundamental candidates, corporate review-needed releases (`extracted_needs_review` / `staged_needs_review` / conflicts), and regulatory quarantined rows. |
| `POST /api/v1/local/operations/review-queue/action` | `ReviewActionRequest` — approve (with optional `promote`), or reject staged fundamental observations with audit reason. |
| `POST /api/v1/local/operations/documents/process-pending` | Process newly downloaded/pending corporate and regulatory documents and refresh RAG indexes incrementally. |
| `POST /api/v1/local/operations/backup` | Trigger consistent DuckDB + SQLite verified backup (`backup_manifest.json`). |
| `POST /api/v1/local/operations/llm/test-connection` | `LocalLLMTestRequest` + ephemeral loopback `X-Quantour-LLM-*` / `X-Quantour-Ollama-Url` headers — verify Gemini, Groq, or Ollama connectivity without writing credentials to disk or logs. |


