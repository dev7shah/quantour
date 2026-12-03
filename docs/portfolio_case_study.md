# Quantour Engineering Case Study — Portfolio Reference

Quantour is an end-to-end financial and competitive intelligence platform spanning auditable ingestion, financial comparability guards, DuckDB warehousing, hybrid document RAG, guarded Text-to-SQL, evaluation scorecards, automated research briefings, Model Context Protocol (MCP) tooling, and a zero-cost production deployment architecture.

---

## 1. Engineering Problem Statement

Public company financial analysis breaks down quickly across real corporate disclosures due to subtle, high-impact pitfalls:
- **Boundary mixing**: Combining standalone subsidiary disclosures (e.g., *Reliance Jio Infocomm Ltd*) with consolidated digital holding companies (*Jio Platforms Ltd*) or group banking results.
- **Additivity violations**: Summing non-additive ratios/averages (`ARPU`, `EBITDA Margin %`, `Net Interest Margin %`, `Gross NPA %`) or cumulative period-end stocks (`Total Deposits`, `Subscribers`).
- **Silent null zeroing**: Treating undisclosed metrics (e.g., Vodafone Idea CAPEX in specific quarters) as `0.0`, corrupting averages and trends.
- **Unverified AI claims**: Generating fluent LLM commentary without SQL verification, citation lineage, or refusal when data is insufficient.
- **Public redistribution risk**: Publishing third-party exchange/corporate disclosures (`NSE XBRL`, `yfinance`, private IR PDFs) publicly without verified redistribution rights.

Quantour resolves these failure modes deterministically across the data, analytics, AI, API, UI, and deployment layers.

---

## 2. Role-Aligned Highlights

### For Data Engineering Roles

- **Multi-Vertical Analytical Warehouse (`quantour/core/database.py`, `quantour/core/sql_queries.py`)**:
  - DuckDB relational schema enforcing industry-scoped composite semantics (`industries`, `companies`, `reporting_periods`, `metrics`, `sources`, `observations`, `validation_issues`) and analytical views (`v_analytics_observations`, `v_comparable_peer_groups`, `v_observation_audit`, `v_source_provenance`).
- **Explicit 7-Stage Ingestion & Reconciliation Pipeline (`quantour/ingestion/`)**:
  - `Acquire → Stage → Normalise → Validate → Reconcile → Approve → Promote` using reusable `EDGAR`, `NSE XBRL`, and `yfinance` adapters cached cleanly in `data/provider_cache/`.
  - Immutable SQLite ingestion ledger tracks versions, reconciliation discrepancies across taxonomies/scopes, human approvals, atomic DuckDB promotion checkpoints, and idempotent crash recovery if interrupted mid-promotion.
- **Fail-Closed Public Snapshot & Bundle Compiler (`quantour/ingestion/licensing.py`)**:
  - Excludes restricted exchange filings (`NSE XBRL`), unofficial feeds (`yfinance`), and unverified derived artifacts (`CSV`, `HTML/MD` briefings, PDF chunks) from public deployment bundles, offering an explicitly flagged `SYNTHETIC_DEMO` fallback when public rows are absent.

### For Data & Financial Analytics Roles

- **Comparability & Additivity Engine (`quantour/analytics/guards.py`, `quantour/analytics/engine.py`)**:
  - Every metric carries canonical units, accounting standard notes, and `aggregation_method` (`flow_sum`, `point_in_time`, `ratio`, `share_percent`).
  - Attempts to sum `ARPU`, `NIM %`, or stocks across peers raise structured **HTTP 422 `COMPARABILITY_ERROR`** diagnostics rather than returning plausible-looking nonsense.
  - Strict scope isolation: non-annualized quarterly HDFC Bank XBRL ROA (`~0.45%–0.49%`) is isolated into `hdfc_non_annualised_roa`; Vodafone Idea Ind AS 116 lease liability effects are quantified separately in cash-EBITDA reconciliation (`indas116-reconciliation`); multi-year CAGR requires `>= 8` quarters unless explicitly overridden.
- **Two Complete Industry Verticals**:
  - **Indian Telecom**: Reliance Jio, Bharti Airtel, Vodafone Idea + TRAI regulatory wireless subscriber & HHI concentration benchmarks across `2025-Q2`–`2026-Q3`.
  - **Indian Private Banking**: HDFC Bank, ICICI Bank, Axis Bank + RBI WSS Schedule 4 Scheduled Commercial Bank macro context (`3-Bank Share ~24–25% of SCB Deposits`, explicitly boundary-disclosed).

### For Applied AI / GenAI Engineering Roles

- **Guarded Text-to-SQL + Verified Tool AI Analyst (`quantour/intelligence/analyst.py`, `sql_guard.py`)**:
  - SQLGlot AST allowlist permits strictly single read-only `SELECT` statements over approved semantic views, injects row limits (`<= 200`), execution timeouts (`<= 5s`), memory bounds (`96–128 MB`), and prompt-injection blocking (`PROMPT_INJECTION_BLOCKED`), with zero mandatory paid API dependency.
- **Offline Document Intelligence & Hybrid RAG (`quantour/rag/`)**:
  - PDF/tabular extraction (`PyMuPDF`), structural chunking, Reciprocal Rank Fusion (`RRF`) combining lexical `BM25` + `BAAI/bge-small-en-v1.5` `FAISS` locally (`5,433` source chunks indexed; abstains with `"Insufficient Matching Document Evidence"` cleanly rather than hallucinating), plus lightweight `bm25_only` mode on low-memory free cloud hosting.
- **AI Evaluation Lab (`quantour/evaluation/`) & Research Studio (`quantour/reports/`)**:
  - Versioned golden benchmark evaluation measuring numeric accuracy, citation precision/recall, answerability confusion matrices, security rejection, and failure taxonomy cards.
  - Claim-verified Jinja2 briefing synthesis linking every numeric claim to DB observations or PDF chunk citations with human review state tracking and HTML/Markdown/CSV export.
- **Model Context Protocol Server (`quantour/mcp/`)**:
  - Official Python MCP SDK server exposing **11 read-only tools**, **7 static catalog/methodology resources**, and **3 parameterized resource templates** over `stdio` and loopback `streamable-http` for Claude Desktop, Cursor, and generic MCP clients.

---

## 3. Production Optimization & Portfolio Readiness (Phase 11)

- **Zero-Cost Cloud Profile (Vercel Hobby + Render Free)**:
  - The public Docker image verifies bundle checksums and uses BM25 without loading PyTorch or FAISS. A local smoke test limited to 0.1 CPU and 512 MB measured 178 MiB of peak container memory. Requests for the banking overview and a default report took 1.41 s and 0.60 s, respectively.
- **Frontend Performance**:
  - Consolidated catalog/overview caching keyed by DuckDB `(path, size, mtime_ns)` fingerprint; dynamic `next/dynamic` code-splitting of ECharts; `/` initial bundle held at `201 kB`; cold-start exponential retry backoff; collapsible `RecruiterDemoBar`; and dynamically loaded synthetic fallback preview when backend instances sleep.

---

## 4. Known Limitations & Honest Trade-offs

1. **Redistribution Rights**: Public demos default to `SYNTHETIC_DEMO` unless explicit SEC EDGAR or rights-cleared datasets are promoted; historical NSE XBRL XMLs remain in 2 prior Git commits unless repository history rewrite is authorized.
2. **Cold Starts**: Free-tier Render instances sleep after 15 minutes of inactivity (~30–60s first-request latency), mitigated via retry backoff, wakeup banners, and lazy synthetic fallback on `/`.
3. **Ephemeral Container Storage**: Public web containers never persist uploaded reports or sqlite ingestion ledgers across restarts; full ingestion pipelines and MCP document workflows run locally or on persistent self-hosted storage.
