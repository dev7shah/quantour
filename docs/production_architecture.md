# Quantour Production Architecture & Zero-Cost Deployment Guide

Quantour separates **Local Research Mode** (complete local warehouse, staging/reconciliation ledger, Hybrid FAISS + BM25 RAG, MCP server, optional LLM synthesis) from **Public Demonstration Mode** (fail-closed, read-only DuckDB bundle, lightweight BM25-only retrieval, deterministic intelligence with zero mandatory paid LLM keys, hosted at zero recurring infrastructure cost).

---

## 1. Zero-Recurring-Cost Architecture

```mermaid
flowchart LR
    U["Browser / Recruiter"] -->|"HTTPS"| V["Vercel Hobby<br/>Next.js 15 App Router (web/)<br/>First Load JS ~201 kB"]
    V -->|"REST / JSON over HTTPS<br/>Retry + Cold-Start UI"| R["Render Free Web Service<br/>Docker (python:3.12-slim)<br/>Single Uvicorn Worker"]
    V -.->|"Backend Offline / Waking"| F["Dynamic Chunk Fallback<br/>static_overview_snapshot.json<br/>(SYNTHETIC_DEMO only)"]
    R -->|"Read-Only"| D["DuckDB Public Snapshot<br/>quantour_public.duckdb"]
    R -->|"bm25_only (optional)"| B["Public BM25 Index<br/>(zero PyTorch/FAISS on boot)"]
    L["Local Research Mode<br/>CLI / MCP / Ingestion"] -->|"Staging -> Reconcile -> Approve"| S["SQLite Ingestion Ledger"]
    S -->|"Promote (Local Only)"| LD["Local DuckDB Warehouse"]
    L -->|"quantour build-public-bundle"| D
```

### Free-Tier Hosting Constraint Analysis

| Platform / Layer | Free Tier Envelope | Quantour Measurement / Fit | Engineering Adaptation |
|---|---|---|---|
| **Render Free (Backend)** | `512 MB` RAM, `0.1` CPU, `15 min` idle spin-down (~30–60s cold start), `750 hrs/mo`, ephemeral local filesystem | Full `.venv` is `2.0G` and `data/rag/index` is `26M` (eager PyTorch + `sentence-transformers` + `faiss-cpu` exceeds `512 MB` RSS) | `Dockerfile` installs core package only (`pip install .`, excluding `[rag]`, `[market]`, `[dev]`); `faiss` loads lazily; `deployment_mode=public` defaults to `rag_retrieval_mode=bm25_only` & `rag_embedding_backend=disabled`; single worker (`--workers 1`); dataset-versioned `ReadonlyApiCache` avoids redundant SQL scans. |
| **Vercel Hobby (Frontend)** | Personal non-commercial `$0/mo`, `100 GB` Fast Data Transfer, `300s` max fn duration | Next.js production build generates 12 static/app routes; `/` First Load JS is `201 kB` | `EChart.tsx` code-splits `echarts` dynamically via `next/dynamic(..., { ssr: false })` inside `EChartCanvas.tsx`; static fallback JSON is dynamically imported via `staticFallback.ts` only if API errors occur; TanStack Query uses exponential retry backoff (`getQuantourRetryDelay`) + cold-start messaging. |
| **LLM Providers** | Optional / Free tier (Gemini / Groq) | Paid keys never required | Deterministic rules, AST SQL analytics, BM25 citations, and extractive briefings work with `QUANTOUR_LLM_PROVIDER=disabled`. |

A local Docker smoke test limited to 0.1 CPU and 512 MB measured 1.41 s for the banking overview, 0.30 s for the telecom overview, and 0.60 s for the default report request. Peak container memory for the smoke run was 178 MiB.

---

## 2. Operating Modes Comparison

| Capability | Local Research Mode (`local`) | Public Demonstration Mode (`public`) |
|---|---|---|
| **Environment Profile** | `.env.example` (`development` / `local`) | `.env.production.example` (`production` / `public`) |
| **Database** | Full local `data/processed/quantour.duckdb` (`13M`, opened read-only by API) | Fail-closed `quantour_public.duckdb` or explicitly labelled `SYNTHETIC_DEMO` DB |
| **Acquisition & Promotion** | Full EDGAR, NSE XBRL, yfinance adapters + SQLite staging/reconciliation ledger | Disabled in web runtime; read-only analytical serving only |
| **Document Retrieval (RAG)** | `auto` / `hybrid` (BM25 + FAISS RRF over local PDF chunks) | BM25 over clearly labeled synthetic passages or eligible bundled passages |
| **LLM Integration** | `auto` (Gemini/Groq if server env key set, else deterministic fallback) | Default `disabled` (zero mandatory cost; deterministic grounded mode) |
| **Research Reports** | Configurable generation and export | Read-only synthetic presets and client downloads |
| **CORS Policy** | Localhost origins allowed (`http://127.0.0.1:3000`, `http://localhost:3000`) | Wildcard `'*'` **rejected** at startup when `QUANTOUR_ENVIRONMENT=production` |
| **Path Redaction** | Host filesystem `local_path` available in local evidence API | `local_path` redacted (`None`) across evidence APIs & sanitized `/health` filename |
| **MCP Server (`quantour-mcp`)** | Full 11 tools + 7 static resources + 3 templates over `stdio` or loopback HTTP | Public non-loopback `0.0.0.0` HTTP binding blocked without auth |

---

## 3. Public Licensing & Fail-Closed Bundle Pipeline

Quantour enforces a strict **fail-closed licensing boundary** between local financial analysis and public deployment via `quantour audit-licensing` and `quantour build-public-bundle`:

1. **SEC EDGAR (`sec_edgar`)**: Eligible public-domain US regulatory disclosures. Allowed in public bundles only when source lineage is verified, URLs match official `sec.gov/Archives/edgar/data/`, and SHA-256 checksums are present.
2. **Synthetic Demonstration Dataset (`synthetic_demo`)**: Generated only when `--synthetic-demo-if-empty` is explicitly requested and zero third-party redistribution-cleared rows exist. Every row carries `source_type='synthetic_demo'`, `review_status='synthetic_demo'`, `data_origin='synthetic_demo'`, and `is_synthetic_demo=true`, triggering prominent `SYNTHETIC DEMONSTRATION` UI/API banners.
3. **Excluded Third-Party Data (`fail-closed`)**:
   - **NSE XBRL corporate filings** (`excluded_nse_exchange_restricted`): untracked in `HEAD` (historical exposure remains in 2 earlier commits unless authorized git rewrite occurs) and excluded from public bundles.
   - **Yahoo Finance (`yfinance`)**: excluded from git and public snapshots.
   - **RBI WSS workbooks & Company IR PDFs / derived CSVs / derived HTML/MD reports / PDF RAG chunks**: excluded by default due to unresolved third-party redistribution/derived-data rights.
   - **Local evaluation scorecards and saved reports**: excluded from the bundle. Public report presets are generated at build time from the synthetic snapshot. Local research mode supports custom report generation.
   - **Frontend Static Assets**: audited by `audit-licensing` verifying `web/src/data/*.json` carries `is_synthetic_demo=true` and `data_origin="synthetic_demo"`.

The API verifies the manifest and the SHA-256 digests of the warehouse, BM25 index, overview snapshots, and report presets before it serves public data. The synthetic bundle prepares standard overview periods and report presets at build time. Rebuild the bundle after upgrading from an older manifest format.

### Building a Public Bundle Locally

```bash
# Strict fail-closed check (exits with PermissionError if 0 rights-cleared public rows exist)
.venv/bin/quantour build-public-bundle \
  --source-db data/processed/quantour.duckdb \
  --output-dir data/public_bundle \
  --fail-if-empty

# Or generate an explicitly labelled synthetic bundle and frontend fallback
.venv/bin/quantour build-public-bundle \
  --source-db data/absent_synthetic_demo_source.duckdb \
  --output-dir data/public_bundle \
  --static-overview-out web/src/data/static_overview_snapshot.json \
  --synthetic-demo-if-empty \
  --format json
```

---

## 4. Deployment Walkthrough (Render Free + Vercel Hobby)

### 1. Set up the Vercel project

Push the reviewed changes to the GitHub branch you intend to deploy. Import that repository in Vercel with the **Next.js** preset and **Root Directory** set to `web`. Use **Settings → Domains** to find the production hostname. [Vercel root directory and build settings](https://vercel.com/docs/builds/configure-a-build)

### 2. Deploy the API on Render

In Render, choose **New → Blueprint** and select the same repository and branch. The root `render.yaml` sets up a Free Docker web service with `/api/v1/ready` as its health check. Set `QUANTOUR_CORS_ORIGINS` to your exact Vercel production origin, such as `https://your-project.vercel.app`. Render prompts for it on first Blueprint setup. For an existing service, change it in the service’s **Environment** tab. Use comma-separated HTTPS origins if you serve the frontend on several domains. Enter origins without a path or trailing slash. [Render Blueprint configuration](https://render.com/docs/blueprint-spec)

Copy the service’s `https://…onrender.com` URL after deployment. Check that appending `/api/v1/ready` returns `200` and appending `/api/v1/health` reports `is_synthetic_demo: true`. Future backend updates use **Manual Deploy → Deploy latest commit**. [Render deployment controls](https://render.com/docs/deploys)

### 3. Connect the frontend to the API

In Vercel **Settings → Environment Variables**, add `NEXT_PUBLIC_API_BASE_URL=https://your-service.onrender.com` to **Production**. Use the service origin by itself. Redeploy the Vercel production build so Next.js picks up the value. Open the deployed site and confirm the top bar shows **Synthetic demo** and the overview displays the demo data notice. [Vercel environment variables](https://vercel.com/docs/environment-variables)

The default demo needs no API keys or data uploads. If you opt into AI synthesis later, set the provider and its key in Render along with `QUANTOUR_ANALYST_DAILY_LLM_BUDGET`.

---

## 5. Observability, Health Checks & Troubleshooting

- **`GET /api/v1/ready`** verifies the public bundle and read-only DuckDB connectivity. Docker and Render use this endpoint for health checks.
- **`GET /api/v1/health`**: Reports `status`, sanitized `db_path` filename (`quantour_public.duckdb` in public mode — never full host path), `data_origin`, `is_synthetic_demo`, and `rag_retrieval_mode`.
- **`GET /api/v1/meta/dataset`**: Consolidated SQL inventory counts + period span + `public_warning` (cached per DuckDB file fingerprint `(path, size, mtime_ns)`).
- **Headers**: Successful production GET responses use `Cache-Control: public, max-age=120`. Health checks and GET errors use `no-store`.
- **Common Issues**:
  - *Cold start timeout on first load*: Render Free sleeps after 15 minutes idle. TanStack Query retries up to 3 times with exponential backoff, TopBar explains wakeup latency, and `/` falls back to the lazy-loaded `SYNTHETIC DEMONSTRATION PREVIEW` until live API recovers.
  - *Startup failure with `Wildcard CORS origin '*' is forbidden`*: Replace `*` in `QUANTOUR_CORS_ORIGINS` with explicit comma-separated `https://...` origins.
