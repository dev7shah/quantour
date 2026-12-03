# Quantour

**Quantour** is an open-source, extensible industry intelligence platform designed for competitive benchmarking, auditable data analytics, and evidence-backed research.

Currently implemented: **Phase 1 (Project foundation & data ingestion)**, **Phase 2 (Data profiling, cleaning, validation & exploratory data analysis)**, **Phase 3 (SQL analytics and deterministic insights)**, **Phase 4 (interactive research terminal and read-only API)**, **Phase 5 (Hybrid Text-to-SQL and Verified AI Research Analyst)**, **Phase 6 (Retrieval-Augmented Generation & Financial Document Intelligence)**, **Phase 7 (AI Evaluation, Benchmarking & Reliability Engineering)**, **Phase 8 (Automated Research Briefings & Verified Report Generation)**, **Phase 9 (Multi-Industry Architecture & Indian Banking Intelligence)**, **Phase 9.5 (Staging-Only Financial Data Providers)**, and **Phase 9.6 (Universal Financial Ingestion, Reconciliation & Shared Warehouse Hardening)**.

Registered UI & analytical verticals cover Indian Telecommunications (**Reliance Jio**, **Bharti Airtel**, **Vodafone Idea**, **TRAI**; `186` valid observations) and Indian Banking (**HDFC Bank**, **ICICI Bank**, **Axis Bank**, **RBI**; `561` valid observations across `20` metrics) over `2025-Q2` / `Q1_FY26` through `2026-Q3` / `Q2_FY27`, plus config-onboarded US-GAAP SEC EDGAR workflows in the universal ingestion layer (`aapl`).

---

## Architecture Overview

Quantour uses a **simple modular monolith** separating an industry-agnostic core engine (`quantour.core`) and reusable analytics (`quantour.analytics`) from pluggable vertical adapters (`quantour.industries.<vertical>`) and deterministic rules (`quantour.intelligence`):

- **Core Engine (`quantour/core/`)**: Handles HTTP acquisition with SHA-256 caching (`ingestion.py`), PyMuPDF page-level text/table staging (`ingestion.py`), identifier/unit normalization & conflict reconciliation (`normalization.py`), reusable dataset profiling (`profiling.py`), comprehensive schema/FK/provenance/scope validation & quarantine partitioning (`validation.py`), relational DuckDB persistence with read-only analytical views (`database.py`), and parameterized read-only SQL helpers (`sql_queries.py`).
- **Analytics Layer (`quantour/analytics/`)**: Typed result schemas preserving lineage (`schemas.py`), comparability/additivity/denominator guards (`guards.py`), industry-independent QoQ/YoY/CAGR/MA/index/peer-ranking/weighted-aggregate engine (`engine.py`), Phase 2 EDA helpers (`benchmarks.py`), and reproducible Data Quality reporting (`quality_report.py`).
- **Industry Adapters (`quantour/industries/`)**: Declarative configuration, aliases, metric contracts, official source manifests, extractors, and domain analytics for both `telecom/` (ARPU, EBITDA/Ind AS 116 wedge, CAPEX intensity, gated HHI, revenue decomposition) and `banking/` (NII, NIM, CASA, CD ratio, GNPA/NNPA/PCR, CRAR/CET1, Cost-to-Income, annualised ROA vs HDFC non-annualised XBRL quarantine, and RBI SCB macro deposit/credit share).
- **Staging-Only Financial Data Providers (`quantour/providers/`)**: Reusable cache-backed adapters for SEC EDGAR (`companyfacts` & `submissions`), optional `yfinance` market/statement data (`[market]` extra, strictly marked `restricted=True`), and permitted NSE XBRL catalogs/instances (`quantour acquire`).
- **Universal Ingestion & Reconciliation (`quantour/ingestion/`)**: Versioned concept-to-metric mappings (`metric_mappings.yaml`) & company onboarding (`company_registry.yaml`), SQLite staging & content-hash incremental ledger (`staging.py`), tolerance/precedence/scope/restatement reconciliation (`reconciler.py`), crash-safe promotion recovery via `promotion_intents`, transactional idempotent DuckDB promotion preserving entity-specific fiscal calendars (`entity_fiscal_periods`) and composite `(industry_id, metric_id)` schemas (`promotion.py`), and fail-closed public snapshot & licensing audits (`licensing.py`).
- **Intelligence & AI Analyst (`quantour/intelligence/`)**: Deterministic rule-based insights (`insights.py`), provider-independent LLM client (`llm.py`: Gemini, Groq, Mock, Disabled), versioned schema-grounding catalog (`semantic_catalog.py`), SQLGlot AST validator (`sql_validator.py`), isolated read-only DuckDB Text-to-SQL runner (`text_to_sql.py`), typed Phase 3 analytical tools (`tools.py`), anti-hallucination numeric verifier (`verifier.py`), document injection shield (`rag_grounding.py`), orchestrator (`analyst.py`), and preliminary 28-question benchmark (`benchmark.py`).
- **Evaluation & Reliability Engineering (`quantour/evaluation/`)**: Reproducible Phase 7 golden benchmark builder (`68` verified cases across `14` categories with disjoint `dev` / `heldout` `leakage_group` splits), retrieval/numerical/SQL/citation/security/confusion-matrix metrics (`metrics.py`), 6-system ablation adapters (`adapters.py`), failure taxonomy (`failure_analysis.py`), optional supplementary LLM-as-a-Judge (`judge.py`), and CLI runner (`runner.py`).
- **Automated Research Briefings (`quantour/reports/`)**: Typed report configuration and stable artifact contracts (`schemas.py`), four configurable templates & 13 structured sections (`templates.py`), configurable 16-rule materiality detection (`materiality.py`), multi-stage SQL + RAG orchestrator (`orchestrator.py`), deterministic & fallback-safe AI synthesis (`synthesis.py`), company-scoped numeric/sign/scope/formula/citation claim verification + separate human review gating (`verifier.py`), and Jinja2 Markdown / self-contained HTML + inline SVG charts + print CSS / CSV / JSON renderers (`renderer.py`).
- **Research terminal**. Nine Next.js pages in `web/` (Market Overview, Benchmarking, Company Deep-Dive, Intelligence Feed, Evidence Explorer, Data Integrity, AI Analyst, Evaluation Lab, and Research Studio) consume the FastAPI endpoints in `quantour/api/`. The API opens the analytical warehouse read-only.

```
quantour/
├── data/
│   ├── raw/                     # Official manifests & RBI XLSX releases (PDFs & NSE XBRL XMLs git-ignored locally)
│   ├── staging/                 # Page-level PyMuPDF JSON extracts + manual verified CSVs
│   ├── provider_cache/          # Git-ignored Phase 9.5/9.6 cache & SQLite staging ledger (`ingestion_ledger.db`)
│   ├── processed/               # quantour.duckdb + cleaned & quarantined CSV exports (`telecom_*`, `banking_*`)
│   ├── rag/                     # Offline processed docs, .npz vector cache & FAISS/BM25 index
│   ├── evaluation/              # Persisted Phase 7 Telecom & Phase 9 Banking benchmark artifacts
│   └── reports/                 # Verified JSON report artifacts (Telecom & Banking)
├── quantour/
│   ├── cli.py                   # CLI entrypoint (`acquire`, `stage-provider`, `reconcile-staged`, `approve-observations`, `promote-observations`, `recover-promotions`, `build-public-snapshot`, `audit-licensing`, `ingest`, `analyze`, `insights`, `build-rag-index`, `rag-status`, `rag-eval`, `build-benchmark`, `evaluate`, `generate-report`, `validate-report`)
│   ├── core/
│   │   ├── models.py            # Shared dataclasses across core and adapters
│   │   ├── ingestion.py         # Downloader, caching, SHA-256 checksums, PyMuPDF staging
│   │   ├── normalization.py     # Canonicalization, INR/USD unit scaling, null states, reconciliation
│   │   ├── profiling.py         # Reusable profiling functions (missingness, distributions, lineage)
│   │   ├── validation.py        # Schema/FK/provenance/scope validation & quarantine partitioning
│   │   ├── database.py          # DuckDB DDL, composite `(industry_id, metric_id)` schema, `entity_fiscal_periods`, FK-safe upserts & analytical views
│   │   └── sql_queries.py       # Parameterized read-only SQL views & query helpers
│   ├── providers/               # Phase 9.5 staging-only adapters (`edgar.py`, `nse.py`, `yahoo.py`, `cache.py`, `cli.py`)
│   ├── ingestion/               # Phase 9.6 universal mapping, staging, reconciliation, recovery, licensing & promotion
│   │   ├── config/              # Declarative `company_registry.yaml` and versioned `metric_mappings.yaml`
│   │   ├── registry.py          # Registry loader, fiscal quarter alignment & mapping resolver
│   │   ├── staging.py           # SQLite ledger (`promotion_intents`, `source_snapshots`), incremental skip & validation
│   │   ├── reconciler.py        # Cross-source tolerances, precedence, restatement & conflict quarantine
│   │   ├── licensing.py         # Fail-closed `build_public_snapshot` & git/derived-artifact licensing audit
│   │   ├── promotion.py         # Two-phase approval, crash recovery & transactional DuckDB promotion
│   │   └── cli.py               # Phase 9.6 CLI subcommands
│   ├── analytics/
│   │   ├── schemas.py           # Structured JSON-safe analytical dataclasses & source refs
│   │   ├── guards.py            # Comparability, additivity, zero/negative base & period guards
│   │   ├── engine.py            # Industry-agnostic QoQ, YoY, CAGR, MA, rank & aggregate engine
│   │   ├── benchmarks.py        # Scope-safe QoQ/YoY growth, IQR outliers, safe correlations
│   │   └── quality_report.py    # Read-only Markdown Data Quality Report generator
│   ├── industries/
│   │   ├── base.py              # IndustryAdapter protocol
│   │   ├── registry.py          # Vertical adapter lookup (`telecom`, `banking`)
│   │   ├── telecom/             # Telecom config, metrics, manifest, parsers & analytics
│   │   └── banking/             # Banking config, metrics, XBRL/PDF/RBI extractors, analytics, insights, benchmarks & reports
│   ├── api/                     # Versioned FastAPI read-only endpoints + OpenAPI spec
│   ├── intelligence/
│   │   ├── insights.py          # Deterministic non-LLM evidence-backed business insight rules
│   │   ├── llm.py               # Provider-independent structured LLM layer (Gemini, Groq, Mock)
│   │   ├── semantic_catalog.py  # Compact schema-grounding catalog & alias resolvers
│   │   ├── sql_validator.py     # SQLGlot AST allowlist & semantic comparability guard
│   │   ├── text_to_sql.py       # Isolated read-only DuckDB Text-to-SQL executor + lineage
│   │   ├── tools.py             # Typed Phase 3 analytical tool wrappers
│   │   ├── verifier.py          # Numeric grounding & non-causal answer verifier
│   │   ├── rag_grounding.py     # Document injection shield, XML fencing & [DOC-k] verifier
│   │   ├── analyst.py           # Hybrid SQL + Document RAG AI Research Analyst orchestrator
│   │   └── benchmark.py         # Independent 28-question real-data benchmark suite
│   └── rag/
│       ├── schemas.py           # Phase 6 RAG Pydantic contracts & version constants
│       ├── document_processor.py# PyMuPDF text/table extraction, quality scoring & duplicate detection
│       ├── chunker.py           # Token-bounded structure-aware chunking & unknown scope discipline
│       ├── embeddings.py        # BGE/MiniLM/E5 embeddings, CPU/CUDA device mgmt & .npz cache
│       ├── index_store.py       # Pickle-free FAISS IndexIDMap2 + BM25Okapi + SHA-256 manifest
│       ├── retriever.py         # Strict metadata pre-filter, RRF fusion, reranking & conflict alerts
│       └── evaluation.py        # 26-query BM25/Vector/Hybrid/Rerank + E2E + RSS evaluator
│   └── evaluation/
│       ├── schemas.py           # Phase 7 golden benchmark & experiment schemas + read-only loader
│       ├── benchmark_builder.py # Leakage-disjoint 68-case dataset builder & live DuckDB verifier
│       ├── metrics.py           # IR metrics, numerical/scope/period gates, grounding & confusion matrix
│       ├── adapters.py          # 6-system ablation wrapper (`llm_no_tools` through `full_sql_rag`)
│       ├── failure_analysis.py  # R11 failure taxonomy classifier & root-cause card builder
│       ├── judge.py             # Supplementary rubric LLM-as-a-Judge (never overrides determinism)
│       └── runner.py            # Reproducible Phase 7 CLI experiment runner
│   └── reports/
│       ├── schemas.py           # Phase 8 report configuration, claim & artifact Pydantic schemas
│       ├── templates.py         # 4 reusable templates & 13 configurable section definitions
│       ├── materiality.py       # 16 deterministic materiality rules (revenue, ARPU, shares, gaps)
│       ├── orchestrator.py      # Multi-stage SQL analytics + sanitized RAG evidence assembler
│       ├── synthesis.py         # Deterministic + fallback-safe structured AI narrative drafting
│       ├── verifier.py          # Company-scoped numeric/sign/scope/formula/citation verifier & review gate
│       └── renderer.py          # Jinja2 HTML (+ inline SVG & print CSS), Markdown, CSV & JSON exports
├── notebooks/
│   ├── 01_telecom_ingestion.ipynb
│   ├── 02_telecom_data_profiling_and_cleaning.ipynb
│   ├── 03_telecom_exploratory_data_analysis.ipynb
│   ├── 04_sql_analytics_foundations_and_window_functions.ipynb
│   ├── 05_telecom_financial_models_and_insights.ipynb
│   ├── 06_document_processing_chunking_and_embeddings.ipynb
│   ├── 07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb
│   ├── 08_ai_evaluation_golden_datasets_and_metrics.ipynb
│   ├── 09_reliability_ablation_failure_analysis_and_security.ipynb
│   └── 10_automated_research_briefings_and_verification.ipynb
├── tests/
├── web/                         # Next.js research terminal & AI Analyst UI + Playwright tests
├── app/                         # Directory guide to the web app and API
├── docs/
│   ├── api_reference.md
│   ├── data_dictionary.md
│   ├── source_coverage_report.md
│   ├── data_quality_report.md
│   ├── methodology_and_formulas.md
│   ├── phase3_walkthrough.md
│   ├── phase4_walkthrough.md
│   ├── phase5_walkthrough.md
│   ├── phase6_walkthrough.md
│   ├── rag_learning_guide.md
│   ├── rag_evaluation_report.md
│   ├── document_chunk_coverage_report.md
│   ├── phase7_walkthrough.md
│   ├── ai_evaluation_learning_guide.md
│   ├── phase7_failure_analysis_and_ablations.md
│   ├── phase8_walkthrough.md
│   ├── research_reporting_learning_guide.md
│   └── reports/                 # Generated Markdown, HTML & CSV flagship briefings
└── pyproject.toml
```

---

## Setup & Reproducibility Commands

### 1. Create Isolated Virtual Environment & Install Dependencies
```bash
uv venv .venv --python 3.14
source .venv/bin/activate
# Core Phases 1-5 + BM25 lexical fallback:
uv pip install -e ".[dev]"
# Include Phase 6 local dense FAISS + SentenceTransformer CPU embeddings:
uv pip install -e ".[dev,rag]" --extra-index-url https://download.pytorch.org/whl/cpu
```

### 2. Run the Pipeline, Analytical CLI & Insight Engine
```bash
# Offline cached run (reproduces staging, reconciliation, validation, CSV exports, DuckDB views & DQ report)
.venv/bin/quantour ingest --industry telecom --offline --verbose

# Or regenerate only the Markdown Data Quality Report from DuckDB:
.venv/bin/quantour quality-report --industry telecom

# Read-only Phase 3 benchmarks, gated HHI, and revenue decomposition:
.venv/bin/quantour analyze --industry telecom --period 2026-Q3

# Read-only deterministic, source-cited business insights:
.venv/bin/quantour insights --industry telecom

# Phase 6: Build offline processed corpus, embeddings, FAISS & BM25 index (3,080 chunks):
.venv/bin/quantour build-rag-index --industry telecom
# (Use `--bm25-only` on <= 512 MB RAM hosts to skip dense PyTorch/FAISS index loading.)

# Verify index checksums, live DuckDB compatibility, and run 26-query evaluation:
.venv/bin/quantour rag-status
.venv/bin/quantour rag-eval --top-k 5

# Phase 7: Verify golden benchmark & run reproducible 6-system ablation suite:
.venv/bin/quantour build-benchmark
.venv/bin/quantour evaluate --split all

# Phase 8: Generate & verify institutional research briefings and exports:
QUANTOUR_RAG_RETRIEVAL_MODE=bm25_only .venv/bin/quantour generate-report --type quarterly_industry_benchmark --period 2026-Q3 --json-out data/reports/quarterly_telecom_benchmark_2026_q3.json --markdown-out docs/reports/quarterly_telecom_benchmark_2026_q3.md --html-out docs/reports/quarterly_telecom_benchmark_2026_q3.html --csv-dir docs/reports/tables
.venv/bin/quantour validate-report data/reports/quarterly_telecom_benchmark_2026_q3.json
# Banking vertical analytics & offline ingestion (HDFC, ICICI, Axis + RBI SCB context):
.venv/bin/quantour ingest --industry banking --offline --verbose
.venv/bin/quantour analyze --industry banking --period 2026-Q3
.venv/bin/quantour insights --industry banking

# Phase 9.5 & 9.6: Staging-only acquisition & universal controlled ingestion (SEC EDGAR example on isolated DB copy):
.venv/bin/quantour stage-provider --provider edgar --company aapl --offline --since 2025-06-01
.venv/bin/quantour reconcile-staged --company aapl
.venv/bin/quantour approve-observations --company aapl --approver analyst
.venv/bin/quantour promote-observations --company aapl --target-db data/provider_cache/demo_warehouse.duckdb --dry-run
.venv/bin/quantour promote-observations --company aapl --target-db data/provider_cache/demo_warehouse.duckdb
.venv/bin/quantour build-public-snapshot --source-db data/provider_cache/demo_warehouse.duckdb --output-db data/provider_cache/public_snapshot.duckdb
.venv/bin/quantour audit-licensing
```
*(Omit `--offline` on `ingest` / `stage-provider` to fetch uncached official files live; SEC EDGAR requires `QUANTOUR_SEC_USER_AGENT`.)*

### Launch the Phase 4 terminal

Use a populated DuckDB from the ingestion step above. From the repository root, start the API in one terminal.

```bash
.venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1 --port 8000 --reload
```

In a second terminal, install the locked frontend dependencies and start Next.js.

```bash
cd web
npm ci
npm run dev
```

Open [the dashboard](http://localhost:3000) or [the API explorer](http://127.0.0.1:8000/docs). For a local production run, start Uvicorn with the same command omitting `--reload`. In `web/`, run `npm run build` followed by `npm run start`. To use different hosts, set the API URL before building and configure the API's allowed browser origins. See the [API settings](.env.example) and [frontend settings](web/.env.example).

The [Phase 4 walkthrough](docs/phase4_walkthrough.md) explains the dashboard pages and verification results; [Phase 5](docs/phase5_walkthrough.md), [Phase 6](docs/phase6_walkthrough.md), [Phase 7](docs/phase7_walkthrough.md), and [Phase 8](docs/phase8_walkthrough.md) add the AI Analyst, Document RAG, Evaluation Lab, and Research Studio workspaces. The [API reference](docs/api_reference.md) describes all 43 endpoints.

### 3. Run Automated Tests
```bash
# Backend regression suite (231 tests covering Phases 1-9.6)
.venv/bin/pytest -v

# Frontend lint, typecheck, unit tests (6/6), production build, and Playwright E2E
cd web && npm run lint && npm run typecheck && npm run test:unit && npm run build
```

### 4. Re-Execute or Open Educational Notebooks
```bash
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/01_telecom_ingestion.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/02_telecom_data_profiling_and_cleaning.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/03_telecom_exploratory_data_analysis.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/04_sql_analytics_foundations_and_window_functions.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/05_telecom_financial_models_and_insights.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/06_document_processing_chunking_and_embeddings.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/08_ai_evaluation_golden_datasets_and_metrics.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/09_reliability_ablation_failure_analysis_and_security.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/10_automated_research_briefings_and_verification.ipynb
```

---

## Documentation & Audit Artifacts

- **[Data Dictionary](docs/data_dictionary.md)**: Full DuckDB relational schema, Phase 2 & Phase 3 SQL views, transformation metadata fields, canonical units, and `scope_group` comparability rules.
- **[Methodology & Formulas](docs/methodology_and_formulas.md)**: Mathematical formulas, worked examples, additivity matrix, HHI/CAGR/decomposition gates, and unresolved limitations.
- **[Phase 3 Walkthrough & Exercises](docs/phase3_walkthrough.md)**: Beginner-friendly architecture walkthrough, clause-by-clause SQL breakdown, edge cases, exercises, and interview questions.
- **[Phase 4 Walkthrough & Verification](docs/phase4_walkthrough.md)**: Full-stack FastAPI + Next.js research terminal architecture, design rationale, and API parity report.
- **[Phase 5 AI Analyst Guide](docs/phase5_walkthrough.md)**: Beginner-friendly guide to LLMs, schema grounding, semantic layers, Pydantic structured outputs, tool calling, SQLGlot AST security, isolated DuckDB execution, verification, exercises, and interview prep.
- **[Phase 6 Walkthrough](docs/phase6_walkthrough.md)**, **[RAG Learning Guide](docs/rag_learning_guide.md)**, **[RAG Evaluation Report](docs/rag_evaluation_report.md)**, & **[Document & Chunk Coverage Report](docs/document_chunk_coverage_report.md)**: Reproducible PDF processing, `3,080`-chunk coverage audit, BM25/FAISS/Hybrid/Rerank benchmarks, prompt-injection security, and R11 resource budgets.
- **[Phase 7 Walkthrough](docs/phase7_walkthrough.md)**, **[AI Evaluation Learning Guide](docs/ai_evaluation_learning_guide.md)**, & **[Failure Analysis & Ablations Report](docs/phase7_failure_analysis_and_ablations.md)**: Leakage-disjoint `68`-case golden benchmark, retrieval/numerical/SQL/citation/security/confusion-matrix verification, 6-system ablation study, and root-cause failure cards.
- **[Phase 8 Walkthrough](docs/phase8_walkthrough.md)** & **[Research Reporting Learning Guide](docs/research_reporting_learning_guide.md)**: End-to-end report orchestration architecture, 16-rule materiality engine, company-scoped claim verification, free-tier BM25 vs. Hybrid RSS benchmarks, print/PDF workflow, and example institutional briefings in `docs/reports/`.
- **[API Reference](docs/api_reference.md)**: Complete REST contract for all 43 FastAPI endpoints including `/api/v1/analyst/*`, `/api/v1/rag/*`, read-only `/api/v1/evaluation/*`, and `/api/v1/reports/*`.
- **[Source Coverage Report](docs/source_coverage_report.md)**: Verified manifest inventory (`28` sources: `27` downloaded & cached, `1` genuinely `not_published`), manual extraction rationale, and unresolved source gaps.
- **[Data Quality Report](docs/data_quality_report.md)**: Live profiling & validation output (`212` observations: `186` valid, `10` quarantined, `16` preserved `NULL`s split into `10` unknown vs. `6` N/A, `0` schema/FK errors).
- **[Banking Guide](docs/banking_guide.md)** & **[Banking Data Quality Report](docs/banking_data_quality_report.md)**: Indian Banking vertical architecture (`561` valid, `6` quarantined, `24` preserved `NULL`s across `20` metrics & `101` sources), scope/annualisation guards, and RBI SCB benchmarks.
- **[Financial Data Providers Guide](docs/financial_data_providers.md)** & **[Universal Ingestion & Reconciliation Guide](docs/universal_ingestion_guide.md)**: Phase 9.5 staging-only acquisition adapters (`edgar`, `nse`, `yahoo`), Phase 9.6 mapping/reconciliation/recovery/shared-warehouse pipeline, fail-closed `build-public-snapshot`, and repository licensing/redistribution findings.
- **[MCP Server Guide (Phase 10)](docs/mcp_server_guide.md)** & **[Example Client Configs](examples/mcp/)**: Read-only Model Context Protocol server (`quantour-mcp` / `quantour mcp`) exposing `11` typed financial tools and `7` static + `3` templated `quantour://` resources over `stdio` or loopback `streamable-http`, MCP Inspector testing, comparability/redaction boundaries, and sample configs for Claude Desktop, Cursor, and generic stdio clients.
- **Cleaned & Quarantined Exports**: `data/processed/telecom_cleaned_observations.csv`, `data/processed/telecom_quarantined_observations.csv`, `data/processed/banking_cleaned_observations.csv`, and `data/processed/banking_quarantined_observations.csv`.
