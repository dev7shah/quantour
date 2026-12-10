# Quantour

**Quantour** is an open-source financial and competitive intelligence platform built for auditable multi-industry benchmarking, comparability-guarded analytics, grounded retrieval, research briefing synthesis, Model Context Protocol (MCP) tool serving, and zero-cost production deployment.

Implemented phases span **Phases 1–11**:
1. **Phases 1–3**: Source ingestion, PyMuPDF staging, normalization, validation/quarantine, DuckDB warehousing, comparability/additivity SQL & analytics engine, and deterministic rule-based insights.
2. **Phase 4**: Read-only FastAPI REST service & Next.js 15 / ECharts research terminal (`14` App Router views).
3. **Phases 5–8**: SQLGlot-guarded Text-to-SQL AI Analyst, offline BM25 + FAISS hybrid RAG, leakage-disjoint evaluation scorecards, and claim-verified research report generation.
4. **Phases 9–9.6**: Indian Banking vertical (`HDFC`, `ICICI`, `Axis` + `RBI` macro context), staging-only financial data providers (`EDGAR`, `NSE XBRL`, `yfinance`), universal metric mapping, reconciliation, crash-safe SQLite-to-DuckDB promotion recovery, and fail-closed public snapshot licensing.
5. **Phases 10–11**: Read-only MCP server (`quantour-mcp`: `11` baseline / `47` full local workstation tools, `7`–`10` static + `3` templated resources), dataset-versioned API caching, lazy ML imports (`bm25_only` for low-RAM clouds), fail-closed public deployment bundles, dynamic frontend ECharts splitting, zero-cost Render Free + Vercel Hobby deployment profile, CI workflows, and portfolio documentation.

---

## System Architecture

```mermaid
flowchart TB
    subgraph Local["Local Research Mode"]
        P["Data Providers<br/>(IR PDFs, NSE XBRL, RBI, SEC EDGAR, yfinance)"] --> ST["SQLite Ledger<br/>Stage -> Normalise -> Reconcile -> Approve"]
        ST -->|"Transactional Promote"| DB["DuckDB Warehouse<br/>data/processed/quantour.duckdb"]
        P -->|"PyMuPDF + BGE-Small"| RAG["Hybrid RAG Index<br/>BM25 + FAISS (data/rag/index)"]
    end

    subgraph Serve["Read-Only Serving & AI Layer"]
        DB -->|"Read-Only + Cache"| API["FastAPI REST Service<br/>113 Public / 125 Local Paths (/api/v1/*)"]
        RAG --> API
        DB -->|"Read-Only"| MCP["Quantour MCP Server<br/>11 Baseline / 47 Local Tools · 10–13 Resources"]
        API -->|"CORS + Retry Backoff"| WEB["Next.js 15 Research Terminal<br/>Dynamic ECharts + TanStack Query"]
    end

    subgraph Cloud["Public Demonstration Mode ($0 Fixed Cost)"]
        DB -->|"quantour build-public-bundle<br/>Fail-Closed Licensing Filter"| PUB["Public Bundle / SYNTHETIC_DEMO<br/>quantour_public.duckdb + BM25 Index"]
        PUB --> RDR["Render Free Docker API<br/>512 MB RAM · bm25_only · No LLM Keys"]
        WEB --> VCL["Vercel Hobby Static/App Shell"]
        VCL -->|"HTTPS"| RDR
        VCL -.->|"Cold-Start / Offline Fallback"| FB["static_overview_snapshot.json<br/>(Explicitly Labelled SYNTHETIC_DEMO)"]
    end
```

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Warehouse & Ingestion** | Python 3.11+, DuckDB (read-only serving & analytical views), SQLite (transactional staging ledger), Pandas, PyMuPDF (`fitz`), PyYAML |
| **Analytics & Safety** | Custom additivity/scope/CAGR comparability guards (`quantour/analytics/guards.py`), SQLGlot AST SQL validator, SHA-256 content-hash lineage |
| **RAG, AI & Briefings** | `rank-bm25`, optional `sentence-transformers` (`BAAI/bge-small-en-v1.5`) + pickle-free `faiss-cpu`, Jinja2 templates, optional Gemini/Groq adapters (deterministic zero-LLM fallback built in) |
| **APIs & Protocol** | FastAPI, Pydantic v2 / `pydantic-settings`, Uvicorn, Official Python MCP SDK (`mcp` / FastMCP) |
| **Frontend Terminal** | Next.js 15 (App Router, TypeScript strict), Tailwind CSS, TanStack Query, TanStack Table, dynamically code-split Apache ECharts |
| **CI & Hosting** | GitHub Actions (`ci.yml`), Docker (`python:3.12-slim`), Render Free Blueprint (`render.yaml`), Vercel Hobby (`web/vercel.json`) |

---

## Data Pipeline, Verticals & Licensing Boundaries

### 1. Explicit 7-Stage Pipeline
`Acquire → Stage → Normalise → Validate → Reconcile → Approve → Promote`
- Provider payloads remain isolated in staging caches (`data/provider_cache/`) until mapped against versioned `company_registry.yaml` and `metric_mappings.yaml`, cross-reconciled with metric tolerances, approved, and committed cleanly to DuckDB with crash-safe recovery via SQLite `promotion_intents`.
- Undisclosed metrics remain explicit `NULL` (`unknown_not_disclosed` or `not_applicable`) rather than coerced zeros; structural breaks (e.g., *HDFC Bank* non-annualized quarterly XBRL ROA or *Vodafone Idea* Ind AS 116 lease wedges) are isolated cleanly.

### 2. Supported Verticals & Coverage (`2025-Q2` – `2026-Q3`)
- **Indian Telecommunications (`telecom`)**: *Reliance Jio*, *Bharti Airtel*, *Vodafone Idea*, and *TRAI* regulatory series (`281` valid observations, `15` quarantined, `12` explicit nulls). TRAI national wireless, mobile-only, and rural wireless series have separate accounting scopes.
- **Indian Private Banking (`banking`)**: *HDFC Bank*, *ICICI Bank*, *Axis Bank*, and *RBI* Scheduled Commercial Bank (SCB) macro coverage (`576` valid observations across `21` metrics from `104` sources). The quarterly and annualised ROA series have separate metric IDs.

The [verified source backfill](docs/source_coverage_report.md#december-2026-source-backfill) documents the new filings, extraction methods, and remaining gaps.
In the web overview, choose **TRAI Mobile Only** or **TRAI Rural Wireless** from the scope filter, or select **HDFC quarterly ROA** in Banking’s **Quarterly performance** chart. MCP clients can discover the matching scopes and metric IDs through `discover_industries_and_companies`.

The optional **Local Market Intelligence Engine** (`quantour/market/`) tracks 41 Yahoo Finance instruments (with a 16-symbol default scheduler watchlist including `JPL.NS` and separately tracked `RELIANCE.NS` across NSE/BSE, US equities, 24x5 FX, and CME futures) inside an isolated local DuckDB store (`data/provider_cache/market_intelligence.duckdb`). Enable it in local mode (`QUANTOUR_LOCAL_MARKET_ENABLED=1`) via `quantour market ...` CLI, `/markets` web workspace, Terminal **F8 Watch**, local AI Analyst, or `quantour-mcp --local-market` (`stdio`). See [`docs/market_intelligence_guide.md`](docs/market_intelligence_guide.md).

The **Corporate Intelligence Engine (Part 2)** (`quantour/corporate/`) continuously discovers, classifies, deduplicates, analyzes, and indexes company disclosures, corporate actions, earnings calendars/digests, NSE/BSE/IR/EDGAR provenance, and market event-window reactions across `airtel`, `reliance`, `jio` (`JPL`), `rjil`, `vi`, `hdfc`, `icici`, and `axis` inside isolated `data/provider_cache/corporate_intelligence.duckdb` and `data/rag/corporate_index/`. Access it via `quantour corporate ...` CLI, `/corporate` web view (+ disclosure markers on `/markets`), Terminal **F9 Corporate**, AI Analyst, or `quantour-mcp --corporate` (`stdio`). See [`docs/corporate_intelligence_guide.md`](docs/corporate_intelligence_guide.md).

The **Regulatory & Macroeconomic Intelligence Engine (Part 3)** (`quantour/regulatory/`) acquires and validates official Reserve Bank of India (`RBI` / `FBIL` reference rates, policy corridor & MPC events, MMO system liquidity & WACR/TREPS spreads, G-Sec/T-Bill yields without curve interpolation, SCB deposits/credit vs peer banks, hierarchical sectoral credit, monetary aggregates & FX reserves, secondary macro series) and `TRAI` Monthly (`>= 36m`) + Quarterly `QPIR` (`>= 5y`) telecom indicators into isolated `data/provider_cache/regulatory_intelligence.duckdb` and BM25 `data/rag/regulatory_index/`. Access it via `quantour regulatory ...` CLI, Web `/macro` & `/regulatory`, Terminal **F10 Macro & Reg**, AI Analyst, or `quantour-mcp --regulatory`. See [`docs/regulatory_intelligence_guide.md`](docs/regulatory_intelligence_guide.md) and [`docs/rbi_trai_acquisition_guide.md`](docs/rbi_trai_acquisition_guide.md).
- **US-GAAP Universal Ingestion (`sec_edgar`)**: Config-driven EDGAR workflows (`aapl` validated against shared warehouse schema compatibility).

### 3. Fail-Closed Public Licensing & Redistribution Discipline
- Third-party exchange filings (`NSE XBRL`), `yfinance` feeds (`restricted=True`), RBI workbooks, and company IR PDFs/derived artifacts are excluded automatically from public snapshots (`quantour audit-licensing`). Note: historical NSE XBRL XML artifacts remain in 2 earlier Git commits without history rewrite; `HEAD` is clean and git-ignored.
- `quantour build-public-bundle` enforces strict eligibility filtering across DuckDB rows, derived CSV exports, RAG passages, reports, evaluation artifacts, and frontend fallback assets — falling back to an explicitly labelled `SYNTHETIC_DEMO` profile only when authorized via `--synthetic-demo-if-empty`.

---

## Local Research Mode vs Public Demonstration Mode

| Feature | Local Research Mode (`local`) | Public Demonstration Mode (`public`) |
|---|---|---|
| **Profile Config** | [`.env.example`](.env.example) (`development` / `local`) | [`.env.production.example`](.env.production.example) (`production` / `public`) |
| **Database** | Complete local `data/processed/quantour.duckdb` | Fail-closed `quantour_public.duckdb` / `SYNTHETIC_DEMO` bundle |
| **Document Retrieval** | `auto` / `hybrid` (`BM25 + FAISS RRF`) | Forced default `bm25_only` (`Heavy on boot: []`, fits `512 MB` RAM) |
| **AI Analyst LLM** | Optional server-side Gemini/Groq or deterministic fallback | Default `disabled` (zero mandatory cost) |
| **Disk Mutations / Paths** | Report export toggleable; full local path evidence | `reports_allow_disk_save=false`; `local_path` redacted across APIs; CORS `*` forbidden |
| **MCP Integration** | Full `quantour-mcp` server (`11` tools, `7` resources, `3` templates) | Loopback-only guard prevents anonymous `0.0.0.0` exposure |

---

## Quickstart (Local Research Mode)

### 1. Install Dependencies
```bash
uv venv .venv --python 3.12
source .venv/bin/activate
# Core API, analytics, ingestion, MCP & BM25 retrieval:
uv pip install -e ".[dev]"
# Optional local dense FAISS + SentenceTransformer CPU embeddings:
uv pip install -e ".[dev,rag]" --extra-index-url https://download.pytorch.org/whl/cpu
```

### 2. Initialize Workspace & Launch App
```bash
# Option A: Initialize a clean writable workspace + synthetic demo databases immediately
.venv/bin/quantour init --demo

# Option B: Populate local DuckDB from cached sources (Telecom + Banking)
.venv/bin/quantour ingest --industry telecom --offline --verbose
.venv/bin/quantour ingest --industry banking --offline --verbose

# Build optional offline FAISS + BM25 index
.venv/bin/quantour build-rag-index --industry telecom

# Start read-only FastAPI backend
.venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1 --port 8000

# In a second terminal, launch Next.js terminal
cd web && npm ci && npm run dev
```
Open [http://localhost:3000](http://localhost:3000) or the interactive API docs at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

### 3. MCP Server Integration (Claude Desktop / Cursor / MCP Inspector)
```bash
# Default read-only baseline MCP server (11 tools + 7 static + 3 templated resources)
.venv/bin/quantour-mcp --db-path data/processed/quantour.duckdb --rag-mode bm25_only

# Full local unified workstation MCP server across Market, Corporate, Regulatory & Ops (47 tools + 10 static + 3 templated resources)
.venv/bin/quantour-mcp --all --rag-mode bm25_only --init-demo-if-missing
```
See [`docs/mcp_server_guide.md`](docs/mcp_server_guide.md) and [`examples/mcp/`](examples/mcp/) for copy-paste Claude Desktop, Cursor, and MCP Inspector configurations.

### 4. Terminal Workstation

```bash
uv pip install -e ".[terminal]"
.venv/bin/quantour terminal
```

The terminal opens the local DuckDB warehouse and renders interactive charts directly in your shell. To use the deployed warehouse, run `.venv/bin/quantour terminal --api-url https://quantour-api.onrender.com`. The top bar distinguishes **Local Warehouse** vs **Hosted API**.

Use **F1–F11** to open Markets, Peers, Filings, Analyst, Reports, Quality, Evaluation, **Watch** (`QUANTOUR_LOCAL_MARKET_ENABLED=1`), **Corporate** (Part 2 disclosure events, corporate actions, calendar, event study, document search, and provider diagnostics), **Macro & Reg** (Part 3 official FX, RBI policy/liquidity/yields, SCB banking, sectoral credit, TRAI telecom, and regulatory docs/freshness), and **Operations** (Part 4 unified freshness, 17-provider registry, jobs/backfills, dataset versions, and pending review status), plus **Ctrl+K** for unified cross-domain search. Inside **Watch**, filter across 41 verified symbols, switch intervals (`1m..1mo`), inspect RSI/SMA/MACD indicators and benchmark comparisons, toggle `Auto: ON/OFF`, or click rows in the instrument table. Use **Tab** to reach the filters/controls, **Ctrl+R** to reload, and **Ctrl+Q** to exit. A terminal at least 110 columns wide gives the charts and tables room side by side.

Click a chart or use **Tab** to focus it, then press **←** or **→** to inspect the original values. Markers show reported values, and a missing quarter breaks the trend line.

### 5. Public Bundle & Zero-Cost Deployment (Render Free + Vercel Hobby)
- Build a verified fail-closed bundle or `SYNTHETIC_DEMO` preview:
  ```bash
  .venv/bin/quantour build-public-bundle \
    --source-db data/processed/quantour.duckdb \
    --output-dir data/public_bundle \
    --static-overview-out web/src/data/static_overview_snapshot.json \
    --synthetic-demo-if-empty \
    --format json
  ```
- Deploy the backend with the Render Blueprint and set `QUANTOUR_CORS_ORIGINS` to the frontend origin. Set Vercel’s root directory to `web` and `NEXT_PUBLIC_API_BASE_URL` to the Render service origin.
- Full walkthrough & free-tier troubleshooting: [`docs/production_architecture.md`](docs/production_architecture.md).

### 6. Continuous Acquisition, Scheduler & Unified Operations (Part 4)

```bash
# Audit environment, dependencies, warehouses, RAG manifests, and scheduler config
.venv/bin/quantour doctor

# Run incremental sync (dry-run or live), resumable backfills, or source-aware local scheduler
.venv/bin/quantour sync --all --dry-run
.venv/bin/quantour scheduler run --profile lightweight --poll-seconds 30

# Docker Compose workstation + optional automation profile (strictly loopback 127.0.0.1)
docker compose --profile automation up -d

# Create & verify consistent DuckDB + SQLite backups
.venv/bin/quantour data backup
```

Open [`/operations`](http://localhost:3000/operations) or press `⌘K` (Global Search) in the Next.js workspace, or configure ephemeral loopback-only BYOK LLM settings directly inside [`/analyst`](http://localhost:3000/analyst) when `deployment_mode=local`. See [`docs/scheduler_and_operations_guide.md`](docs/scheduler_and_operations_guide.md), [`docs/cli_reference.md`](docs/cli_reference.md), and [`docs/backup_and_recovery_guide.md`](docs/backup_and_recovery_guide.md).

---

## Visual Tour (Verified Terminal Captures)

| Executive Overview (`/`) | Competitive Benchmarking (`/benchmarking`) |
|---|---|
| ![Market Overview](docs/screenshots/phase4/01_market_overview.png) | ![Benchmarking](docs/screenshots/phase4/02_benchmarking.png) |
| **Company Intelligence (`/companies`)** | **AI Analyst Hybrid SQL + RAG (`/analyst`)** |
| ![Company Intelligence](docs/screenshots/phase4/03_company_intelligence.png) | ![AI Analyst](docs/screenshots/phase6/02_analyst_hybrid_sql_rag.png) |
| **AI Evaluation Lab (`/evaluation-lab`)** | **Research Studio Briefings (`/reports`)** |
| ![Evaluation Lab](docs/screenshots/phase7/01_evaluation_lab_overview.png) | ![Research Studio](docs/screenshots/phase8/01_research_studio_flagship_report.png) |

---

## Limitations & Known Trade-Offs

1. **Redistribution Rights**: Public deployments cannot republish restricted Indian corporate/NSE disclosures without license grants and therefore default to SEC EDGAR or an explicitly badged `SYNTHETIC_DEMO` fallback dataset.
2. **Render Free Cold Starts**: Free web services sleep after 15 minutes of inactivity (~30–60s first wakeup); the frontend shows wakeup feedback, retries automatically with backoff, and falls back to the lazy-loaded synthetic snapshot on `/`.
3. **Memory-Constrained Cloud Retrieval**: Render Free (`512 MB` RAM) disables PyTorch/FAISS dense embeddings (`bm25_only`); hybrid semantic+BM25 retrieval executes in full Local Research Mode.
4. **Non-Causal Guardrail**: Correlation and peer concentration metrics never imply causal drivers without controlled econometric design.

---

## Repository Directory & Documentation Index

- **Architecture, Case Study & Operations**:
  - [`docs/production_architecture.md`](docs/production_architecture.md) — Zero-cost Vercel/Render blueprint, mode separation, bundle licensing & cold-start tuning
  - [`docs/portfolio_case_study.md`](docs/portfolio_case_study.md) — End-to-end engineering case study across Data Engineering, Analytics, and Applied AI
  - [`docs/codebase_inventory.md`](docs/codebase_inventory.md) — Reproducible tracked/disk SLOC, dependency & artifact audit
  - [`docs/final_audit_checklist.md`](docs/final_audit_checklist.md) — 14-category pre-release verification checklist
- **Platform Guides & Reports**:
  - [`docs/api_reference.md`](docs/api_reference.md) · [`docs/data_dictionary.md`](docs/data_dictionary.md) · [`docs/cli_reference.md`](docs/cli_reference.md) · [`docs/methodology_and_formulas.md`](docs/methodology_and_formulas.md)
  - [`docs/scheduler_and_operations_guide.md`](docs/scheduler_and_operations_guide.md) · [`docs/backup_and_recovery_guide.md`](docs/backup_and_recovery_guide.md)
  - [`docs/banking_guide.md`](docs/banking_guide.md) · [`docs/market_intelligence_guide.md`](docs/market_intelligence_guide.md) · [`docs/corporate_intelligence_guide.md`](docs/corporate_intelligence_guide.md) · [`docs/corporate_action_methodology.md`](docs/corporate_action_methodology.md) · [`docs/earnings_ingestion_guide.md`](docs/earnings_ingestion_guide.md) · [`docs/regulatory_intelligence_guide.md`](docs/regulatory_intelligence_guide.md) · [`docs/rbi_trai_acquisition_guide.md`](docs/rbi_trai_acquisition_guide.md) · [`docs/financial_data_providers.md`](docs/financial_data_providers.md) · [`docs/universal_ingestion_guide.md`](docs/universal_ingestion_guide.md)
  - [`docs/mcp_server_guide.md`](docs/mcp_server_guide.md) · [`docs/rag_evaluation_report.md`](docs/rag_evaluation_report.md) · [`docs/phase7_failure_analysis_and_ablations.md`](docs/phase7_failure_analysis_and_ablations.md)
  - Walkthroughs: [`phase3`](docs/phase3_walkthrough.md), [`phase4`](docs/phase4_walkthrough.md), [`phase5`](docs/phase5_walkthrough.md), [`phase6`](docs/phase6_walkthrough.md), [`phase7`](docs/phase7_walkthrough.md), [`phase8`](docs/phase8_walkthrough.md)
