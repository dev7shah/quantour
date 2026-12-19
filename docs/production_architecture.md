# Quantour Production Architecture & Zero-Cost Deployment Guide

Quantour separates **Local Research Mode** (complete local warehouse, staging/reconciliation ledger, Hybrid FAISS + BM25 RAG, MCP server, optional LLM synthesis) from **Public Real-Data Mode** (read-only DuckDB warehouse under the owner-configured `owner_full_data` deployment policy, lightweight BM25-only retrieval over all indexed chunks, bundled RBI macro spreadsheets, Research Studio briefings, and persisted Evaluation Lab scorecards, with optional `strict_licensing` mode retained in configuration).

---

## 1. Zero-Recurring-Cost Architecture

```mermaid
flowchart LR
    U["Browser / User"] -->|"HTTPS"| V["Vercel Hobby<br/>Next.js 15 App Router (web/)<br/>First Load JS ~201 kB"]
    V -->|"REST / JSON over HTTPS<br/>Retry + Cold-Start UI"| R["Render Free Web Service<br/>Docker (python:3.12-slim)<br/>Single Uvicorn Worker"]
    V -.->|"Backend Offline / Waking"| F["Dynamic Chunk Fallback<br/>static_overview_snapshot.json<br/>(Real Warehouse Snapshot)"]
    R -->|"Read-Only"| D["DuckDB Public Warehouse<br/>quantour_public.duckdb (914 obs)"]
    R -->|"bm25_only"| B["Public BM25 Index<br/>(5,925 core + 2,613 reg chunks, zero PyTorch/FAISS)"]
    L["Local Research Mode<br/>CLI / MCP / Scheduler"] -->|"Staging -> Reconcile -> Approve"| S["SQLite Ingestion Ledger"]
    S -->|"Promote (Local Only)"| LD["Local DuckDB Warehouse"]
    L -->|"quantour build-public-bundle --policy owner_full_data"| D
```

### Free-Tier Hosting Constraint Analysis

| Platform / Layer | Free Tier Envelope | Quantour Measurement / Fit | Engineering Adaptation |
|---|---|---|---|
| **Render Free (Backend)** | `512 MB` RAM, `0.1` CPU, `15 min` idle spin-down (~30–60s cold start), `750 hrs/mo`, ephemeral local filesystem | Full `.venv` is `2.0G` and `data/rag/index` is `26M` (eager PyTorch + `sentence-transformers` + `faiss-cpu` exceeds `512 MB` RSS) | `Dockerfile` installs core package only (`pip install .`, excluding `[rag]`, `[market]`, `[dev]`); `faiss` loads lazily; `deployment_mode=public` defaults to `rag_retrieval_mode=bm25_only` & `rag_embedding_backend=disabled`; single worker (`--workers 1`); dataset-versioned `ReadonlyApiCache` avoids redundant SQL scans; measured RSS under 512 MB cap is ~`199 MiB`. |
| **Vercel Hobby (Frontend)** | Personal non-commercial `$0/mo`, `100 GB` Fast Data Transfer, `300s` max fn duration | Next.js production build generates `14` static/app routes + `2` route handlers; `/` First Load JS stays lean (~`213 kB`) | `EChart.tsx` code-splits `echarts` dynamically via `next/dynamic(..., { ssr: false })` inside `EChartCanvas.tsx`; static fallback JSON is dynamically imported via `staticFallback.ts` only if API errors occur; TanStack Query uses exponential retry backoff (`getQuantourRetryDelay`) + cold-start messaging; `/api/v1/system/capabilities` disables `/local/*` & BYOK UI automatically in public mode. |
| **LLM Providers** | Optional / Free tier (Gemini / Groq / Local Ollama) | Paid keys never required | Deterministic rules, AST SQL analytics, BM25 citations, and extractive briefings work with `QUANTOUR_LLM_PROVIDER=disabled`. Public mode blocks BYOK headers (`403`); local loopback supports in-memory BYOK only. |

A local Docker smoke test limited to 0.1 CPU and 512 MB measured 1.41 s for the banking overview, 0.30 s for the telecom overview, and 0.60 s for the default report request. Peak container memory for the smoke run was 178 MiB.

---

## 2. Operating Modes & Policies

| Capability | Local Research Mode (`local`) | Public Real-Data Mode (`public` + `owner_full_data`, Default) | Public Strict Mode (`public` + `strict_licensing`, Optional) |
|---|---|---|---|
| **Environment Profile** | `.env.example` (`development` / `local`) | `.env.production.example` (`production` / `public` / `owner_full_data`) | Build and run with `QUANTOUR_DEPLOYMENT_POLICY=strict_licensing` |
| **Database** | Full local `data/processed/quantour.duckdb` (914 obs) + Market/Corporate/Regulatory stores | Complete real `quantour_public.duckdb` (914 obs, 133 sources, 73 issues) | Filtered to `verified_public` (SEC EDGAR) or `SYNTHETIC_DEMO` |
| **Acquisition & Promotion** | Independent local scheduler (`quantour scheduler`), 17-provider registry & SQLite staging ledger | Disabled in web runtime; `/local/*` routes return `404` | Disabled in web runtime |
| **Document Retrieval (RAG)** | `auto` / `hybrid` (BM25 + FAISS RRF over local PDF chunks + corporate/regulatory BM25) | `bm25_only` over all 5,925 core + 2,613 regulatory indexed chunks | `bm25_only` over eligible or synthetic passages |
| **LLM Integration** | `auto` or ephemeral loopback BYOK (`/analyst`, never stored on disk/`localStorage`) | Default `disabled` (zero mandatory cost; BYOK headers rejected `403`) | Default `disabled` |
| **Research Reports** | Saved artifacts + custom generation and export | Bundled real reports + live custom generation (`reports_allow_disk_save=false`) | Read-only presets only |
| **Evaluation Lab** | Persisted scorecards & golden benchmark metadata | Bundled real scorecards & benchmark metadata (`evaluation/`) | Explicitly `not_evaluated` |
| **CORS & Security** | Localhost origins allowed | Wildcard `'*'` rejected; AST SQL guard; prompt-injection sanitization; `local_path=None` | Same |

---

## 3. Owner Full-Data Policy vs Optional Strict Licensing

Quantour tracks truthful source licensing classifications (`_PROVIDER_LICENSING` and `audit_repository_licensing`) separately from deployment selection via `QUANTOUR_DEPLOYMENT_POLICY`:

1. **`owner_full_data` (Default Deployment Policy, Selected by Project Owner)**:
   - Includes all 914 real financial observations (`857` valid, `21` quarantined, `36` missing), all 133 official sources (`local_path` stripped to `None`), all 73 validation issues, all 9 RBI WSS/Handbook spreadsheets (`raw/banking/rbi/*.xlsx`), all 5,925 core + 2,613 regulatory BM25 document chunks (`rag/index/` & `rag/regulatory_index/`), bundled real Research Studio briefings (`reports/`), and persisted Evaluation Lab artifacts (`evaluation/`).
   - Preserves original source attribution, provenance URLs/checksums, and truthful unresolved redistribution metadata (`strict_eligible_observations`, `original_licensing_classification`, `policy_selected_by="project_owner"`) without falsely claiming unresolved sources are third-party licensed.
   - Excludes unofficial Yahoo Finance rows and synthetic demo records from the real warehouse.
2. **`strict_licensing` (Optional Fail-Closed Policy)**:
   - Retains the strict third-party redistribution filter (`SEC EDGAR` verified public-domain filings or explicit `--synthetic-demo-if-empty` demonstration fallback) when enabled via `QUANTOUR_DEPLOYMENT_POLICY=strict_licensing` or `--policy strict_licensing`.

The API verifies `deployment_manifest.json` and SHA-256 digests of all core and optional bundled artifacts before serving public traffic.

### Building a Public Bundle Locally

```bash
# Default owner-configured full real-data bundle + frontend static fallback
.venv/bin/quantour build-public-bundle \
  --source-db data/processed/quantour.duckdb \
  --output-dir data/public_bundle \
  --static-overview-out web/src/data/static_overview_snapshot.json \
  --policy owner_full_data \
  --fail-if-empty \
  --format json

# Optional strict licensing / explicit synthetic demonstration fallback
.venv/bin/quantour build-public-bundle \
  --source-db data/absent_synthetic_demo_source.duckdb \
  --output-dir data/public_bundle \
  --static-overview-out web/src/data/static_overview_snapshot.json \
  --policy strict_licensing \
  --synthetic-demo-if-empty \
  --format json
```

### Building Docker Images

A source-only checkout builds an explicitly labelled synthetic bundle. With the local warehouse and BM25 index available, the same Dockerfile can build an owner real-data image. The build mounts the input files and writes the finished bundle into the image. The warehouse and index can stay git-ignored.

```bash
# Works from a clean checkout
docker build -t quantour-demo .

# Builds and runs the strict policy with a synthetic fallback when needed
docker build --build-arg QUANTOUR_DEPLOYMENT_POLICY=strict_licensing -t quantour-strict .

# Requires the fundamentals, regulatory and corporate databases in the build workspace
docker build --build-arg QUANTOUR_REQUIRE_REAL_DATA=1 -t quantour-real .
```

For the Corporate page, build on the machine with the populated `data/provider_cache/corporate_intelligence.duckdb`. The owner build exports a read-only `corporate_public.duckdb` with its own checksum. The corporate document index and market price cache stay local. Check the build log for a positive `corporate_events_included` count before publishing. A clean Git checkout lacks the ignored databases.

---

## 4. Deployment Walkthrough (Render Free + Vercel Hobby)

### 1. Set up the Vercel project

Push the reviewed changes to the GitHub branch you intend to deploy. Import that repository in Vercel with the **Next.js** preset and **Root Directory** set to `web`. Use **Settings → Domains** to find the production hostname. [Vercel root directory and build settings](https://vercel.com/docs/builds/configure-a-build)

### 2. Publish private GHCR image & deploy the API on Render

Before syncing `render.yaml`, publish the locally verified real-data image (`quantour-real` from the build above) to the private GitHub Container Registry package `ghcr.io/dev7shah/quantour`.

1. Create a GitHub Personal Access Token (PAT classic with `write:packages` and `read:packages` for pushing from CLI, plus a read-only `read:packages` token for Render).
2. Log in locally, tag the verified real-data image, and push to GHCR:
   ```bash
   echo "$GHCR_WRITE_PAT" | docker login ghcr.io -u dev7shah --password-stdin
   docker tag quantour-real ghcr.io/dev7shah/quantour:owner_full_data
   docker tag quantour-real "ghcr.io/dev7shah/quantour:$(git rev-parse --short HEAD)"
   docker push ghcr.io/dev7shah/quantour:owner_full_data
   docker push "ghcr.io/dev7shah/quantour:$(git rev-parse --short HEAD)"
   ```
3. In Render **Workspace Settings → Container Registry Credentials**, add a GitHub Container Registry credential named **`ghcr-dev7shah`** (matching `fromRegistryCreds.name` in `render.yaml`) using `dev7shah` and a read-only `read:packages` token.
4. Update/replace the Render Web Service (`plan: free`) with `runtime: image` pointing to `ghcr.io/dev7shah/quantour:owner_full_data` via Blueprint sync (`render.yaml`) or Dashboard **Settings → Build > Source → Existing Image**; set `QUANTOUR_CORS_ORIGINS=https://quantour.vercel.app`. [Render Blueprint configuration](https://render.com/docs/blueprint-spec) · [Image-backed services](https://render.com/docs/deploying-an-image)

After deployment, check that `/api/v1/ready` returns `200` and that `/api/v1/health` reports `data_origin: "owner_full_data"`, `deployment_policy: "owner_full_data"`, and `is_synthetic_demo: false`.

Verify `/api/v1/corporate/entities` and `/api/v1/corporate/events?limit=1` return `200` with populated results. If both return `404` while health succeeds, check the image digest running on Render and manually deploy the updated image. If `/api/v1/corporate/providers/status?live_probe=false` reports `coverage.storage_ready: false`, check the archive input and manifest in the deployed image.

### 3. Connect the frontend to the API

In Vercel **Settings → Environment Variables**, add `NEXT_PUBLIC_API_BASE_URL=https://your-service.onrender.com` to **Production**. Use the service origin by itself. Generate the browser fallback with the same input dataset and policy as the backend before building the frontend. After redeploying, confirm the top bar matches the expected data origin. [Vercel environment variables](https://vercel.com/docs/environment-variables)

### 4. Cold-Start & Troubleshooting Notes

- *Cold start timeout on first load*: Render Free sleeps after 15 minutes idle. TanStack Query retries up to 3 times with exponential backoff, TopBar explains wakeup latency, and `/` falls back to the lazy-loaded real-warehouse preview snapshot until live API recovers.

The synthetic demo needs no API keys or data uploads. If you opt into AI synthesis later, set the provider and its key in Render along with `QUANTOUR_ANALYST_DAILY_LLM_BUDGET`.

---

## 5. Observability, Health Checks & Troubleshooting

- **`GET /api/v1/ready`** verifies public bundle integrity and checks read-only DuckDB connectivity on the first probe for each database revision. Later probes reuse that connectivity result while still checking bundle integrity. Docker and Render use this endpoint for health checks.
- **`HEAD /`** provides a bodyless response for startup probes. After startup, the public API warms catalog and dashboard caches through ordinary API requests, one request at a time.
- **`GET /api/v1/health`**: Reports `status`, sanitized `db_path` filename (`quantour_public.duckdb` in public mode — never full host path), `data_origin`, `is_synthetic_demo`, and `rag_retrieval_mode`.
- **`GET /api/v1/meta/dataset`**: Consolidated SQL inventory counts + period span + `public_warning` (cached per DuckDB file fingerprint `(path, size, mtime_ns)`).
- **Headers**: Successful production GET responses use `Cache-Control: public, max-age=120`. Health checks and GET errors, including timeouts, use `no-store`. Structured logs include timeout status and elapsed time.
- **Common Issues**:
  - *Cold start timeout on first load*: Render Free sleeps after 15 minutes idle. TanStack Query retries up to 3 times with exponential backoff, TopBar explains wakeup latency, and `/` falls back to the lazy-loaded `SYNTHETIC DEMONSTRATION PREVIEW` until live API recovers.
  - *Startup failure with `Wildcard CORS origin '*' is forbidden`*: Replace `*` in `QUANTOUR_CORS_ORIGINS` with explicit comma-separated `https://...` origins.
