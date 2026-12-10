# Quantour Phase 10 Read-Only MCP Server Guide

Quantour exposes its analytical DuckDB warehouse, domain models, document RAG store, audit provenance, and deterministic briefing generator over the **Model Context Protocol (MCP)** through the `quantour-financial-intelligence` (`v0.1.0`) server implemented in [`quantour/mcp/`](../quantour/mcp/__init__.py).

Every MCP tool and resource operates strictly **read-only**, **zero-LLM**, and **bounded**, delegating all financial math, comparability checks, retrieval sanitization, and verification directly to Quantour's existing core modules with zero duplicated calculations.

---

## 1. Tools & `quantour://` Resources Overview

All **11 tools** declare `ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)` and `structured_output=True` in [`quantour/mcp/server.py`](../quantour/mcp/server.py).

### Typed MCP Tools (11)

| Tool Name | Purpose | Key Parameters & Bounds |
|---|---|---|
| `discover_industries_and_companies` | List registered industries, companies, reporting periods, scope groups with their available `metric_ids`, and coverage. | `industry_id` (optional) |
| `get_metric_definitions` | Inspect canonical metric metadata (`canonical_unit`, `aggregation_method`, `expected_min`/`expected_max`, `comparability_notes`), formulas, and aggregation rules. | `industry_id` (`"telecom"` or `"banking"`, default `"telecom"`), `metric_id` (optional) |
| `query_historical_observations` | Query validated time-series observations with unit, `reporting_scope`, `scope_group`, period range, source lineage, and coverage summary. | `industry_id`, `metric_id` (required); `company_ids`, `reporting_scope`, `scope_group`, `start_period_id`, `end_period_id`, `limit` (`1..250`, default `100`) |
| `analyze_financial_growth` | Compute deterministic QoQ and YoY changes (separating `%` deltas on flows/stocks from `pp` deltas on ratios/shares), rolling trends, and gated CAGR (`>= 8` quarters). | `industry_id`, `metric_id` (required); `company_ids`, `reporting_scope`, `scope_group`, `start_period_id`, `end_period_id`, `include_cagr` (default `false`), `limit` (`1..250`, default `100`) |
| `benchmark_competitors` | Compute cross-company peer rankings, comparable peer aggregates (mean/median/min/max; peer sums disabled), and optional pairwise comparisons. | `industry_id`, `metric_id`, `period_id` (required); `company_ids`, `scope_group`, `reporting_scope`, `compare_company_a` & `compare_company_b` (supply both distinct IDs or neither), `higher_is_better` (`true`), `tie_method` (`"min"` \| `"dense"` \| `"average"`) |
| `analyze_industry_vertical` | Run domain-specific Telecom or Banking analytical modules (`analysis_type` prefix must match `industry_id`). | `industry_id`, `analysis_type` (required; 12 variants below); `period_id`, `company_id`, `reporting_scope`, `scope_group`, `start_period_id`, `end_period_id`, `min_covered_share` (`80.0`) |
| `get_research_insights` | Return rule-based, zero-LLM insights with quantitative support, formulas, source references, and explicit `NON_CAUSAL_DISCLAIMER`. | `industry_id` (`"telecom"`), `company_id`, `metric_id`, `period_id`, `category`, `scope_group`, `limit` (`1..50`, default `25`) |
| `search_financial_documents` | Retrieve industry-isolated filing and regulatory passages (TRAI/RBI/earnings PDFs) via BM25 + FAISS RRF with SHA-256 manifest verification and prompt-injection defense. | `query` (required, `1..500` chars); `industry_id` (`"telecom"`), `company_ids`, `period_ids`, `reporting_scopes`, `document_types`, `source_ids`, `retrieval_mode` (`"auto"` \| `"hybrid"` \| `"bm25_only"`), `top_k` (`1..12`, default `6`), `exclude_disclaimers` (`true`), `exclude_ocr_noisy` (`false`), `only_management_commentary` (`false`) |
| `inspect_source_evidence` | Inspect observation-level provenance (`v_observation_audit`, `v_source_provenance`), raw vs. canonical scaling, `document_url`, `sha256_checksum`, page numbers, and snippets. | At least one of `industry_id`, `observation_id`, `source_id`, `company_id`, `period_id`, `metric_id`; optional `reporting_scope`, `scope_group`, `validation_status` (`"valid"` \| `"quarantined"` \| `"missing"` \| `"pending"`), `limit` (`1..250`, default `50`) |
| `get_data_quality_diagnostics` | Inspect completeness matrix (`coverage_cells`), `value_state_breakdown`, `comparable_scopes`, `quarantined_observations`, `missing_observations`, and `validation_issues`. | `industry_id` (`"telecom"`), `company_id`, `period_id`, `metric_id`, `reporting_scope`, `scope_group`, `only_gaps` (`false`), `include_quarantined_records` (`true`), `limit` (`1..250`, default `50`) |
| `generate_deterministic_report` | Generate a verified, zero-LLM Phase 8 briefing in memory with claim/unit/scope checks, source registry, and optional Markdown export (omits raw `charts` and `observations` list, returning `observation_count`). | `industry_id` (`"telecom"`), `report_type` (`"quarterly_industry_benchmark"` \| `"quarterly_banking_benchmark"` \| `"company_intelligence_briefing"` \| `"competitive_benchmarking_report"` \| `"data_integrity_coverage_report"`), `company_ids`, `reporting_period` (`"2026-Q3"`), `comparison_period` (`"2026-Q2"`), `reporting_scope`, `research_depth` (`"executive"` \| `"standard"` \| `"deep_dive"`), `include_rag_evidence` (`true`), `include_markdown` (`true`) |

Supported `analysis_type` values for `analyze_industry_vertical`:
- **Telecom**: `telecom_market_share_hhi` (enforces `min_covered_share` and zero quarantined rows), `telecom_revenue_decomposition` (requires `company_id`, `reporting_scope`, `start_period_id`, and `end_period_id`), `telecom_indas116_reconciliation` (defaults `company_id` to `"vi"`), `telecom_capex_intensity` (defaults `scope_group` to `"india_operator_reported"`).
- **Banking** (defaults `scope_group` to `"banking_standalone"`): `banking_overview`, `banking_nii_nim`, `banking_deposits_advances`, `banking_funding_casa`, `banking_asset_quality`, `banking_profitability_efficiency`, `banking_capital_adequacy`, `banking_sector_context`.

Revenue decomposition uses `start_period_id` and `end_period_id` for its comparison. For other analyses, select one quarter with `period_id` or matching start and end periods. Multi-quarter and open-ended ranges return an argument error for those analyses. A company-specific banking overview uses the selected quarter for headline KPIs and earlier quarters for growth and trend calculations.

When an evidence request includes both `observation_id` and `source_id`, the observation must belong to that source. A mismatched pair returns an empty result.

### Read-Only `quantour://` Resources (`application/json`)

- **7 Static Resources**:
  - `quantour://catalog/summary` (`quantour_catalog_summary`): Cross-vertical catalog summary (`industries`, `companies`, `reporting_periods`, `metrics_count`, `scope_groups`, `approved_views`, `comparability_constraints`, `provenance_requirements`).
  - `quantour://catalog/telecom` (`quantour_catalog_telecom`), `quantour://catalog/banking` (`quantour_catalog_banking`): Industry-scoped companies, periods, scope groups, and aliases.
  - `quantour://metrics/telecom` (`quantour_metrics_telecom`), `quantour://metrics/banking` (`quantour_metrics_banking`): Canonical metrics, bounds, formulas, and aggregation rules.
  - `quantour://methodology/telecom` (`quantour_methodology_telecom`), `quantour://methodology/banking` (`quantour_methodology_banking`): Primary analytical scope group, formulas, comparability constraints, and accounting notes.
- **3 Templated Resources**:
  - `quantour://catalog/{industry_id}` (`quantour_catalog_by_industry`)
  - `quantour://metrics/{industry_id}` (`quantour_metrics_by_industry`)
  - `quantour://methodology/{industry_id}` (`quantour_methodology_by_industry`)

---

## 2. Installation & Local `stdio` Launch

The core install in [`pyproject.toml`](../pyproject.toml) includes the MCP SDK, DuckDB, BM25, SQLGlot, and Jinja2. The wheel bundles the Markdown and HTML report templates.

```bash
# 1. Create virtual environment and install Quantour (core + BM25 lexical search)
uv venv .venv --python 3.14
source .venv/bin/activate
uv pip install -e .

# Optional: add local dense FAISS + SentenceTransformer CPU embeddings for hybrid RAG
uv pip install -e ".[rag]" --extra-index-url https://download.pytorch.org/whl/cpu
```

Ensure the local warehouse (`data/processed/quantour.duckdb`) and optional RAG index (`data/rag/index/manifest.json`) are populated before connecting a client:

```bash
.venv/bin/quantour ingest --industry telecom --offline
.venv/bin/quantour ingest --industry banking --offline
# Optional RAG index across both verticals (add --bm25-only on <= 512 MB RAM hosts)
.venv/bin/quantour build-rag-index --industry all
```

### Launching over `stdio`

Quantour provides three equivalent `stdio` launch commands (all delegating to `run_mcp_cli()` in [`quantour/mcp/server.py`](../quantour/mcp/server.py)):

```bash
# 1. Dedicated console script ([project.scripts] in pyproject.toml)
.venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only

# 2. Quantour CLI subcommand (quantour/cli.py)
.venv/bin/quantour mcp --transport stdio --rag-mode bm25_only

# 3. Direct Python module execution
.venv/bin/python -m quantour.mcp.server --transport stdio --rag-mode bm25_only
```

> **Stdio Stream Hygiene:** `serve_stdio()` calls `configure_stdio_runtime_env()` (`TOKENIZERS_PARALLELISM=false`, `HF_HUB_DISABLE_PROGRESS_BARS=1`, `HF_HUB_VERBOSITY=error`) and routes logging to `sys.stderr` so `stdout` stays strictly reserved for JSON-RPC frames. Note that `python -m quantour.mcp.server` emits a benign `runpy` `RuntimeWarning` to `stderr` because `quantour/mcp/__init__.py` imports `quantour.mcp.server`; `stdout` remains unaffected.

### Shared CLI Flags (`quantour-mcp` and `quantour mcp`)

| Flag | Default | Description |
|---|---|---|
| `--transport` | `stdio` | Transport protocol: `stdio` or `streamable-http` |
| `--db-path` | `data/processed/quantour.duckdb` | Path to DuckDB warehouse (always opened with `read_only=True`) |
| `--rag-index-dir` | `data/rag/index` | Persisted RAG index directory (`rag_processed_dir` resolves to `<parent>/processed`) |
| `--rag-mode` | `auto` | Retrieval mode: `auto`, `hybrid`, `bm25_only` (skips dense model load), or `disabled` |
| `--device` | `cpu` | Embedding inference device (`auto`, `cpu`, `cuda`) when hybrid vectors are enabled |
| `--host` | `127.0.0.1` | Loopback bind host for `streamable-http` (`127.0.0.1`, `localhost`, or `::1` only) |
| `--port` | `8765` | Local port option for `streamable-http` (see Section 5 for `mcp` v2 note) |

---

## 3. Testing with MCP Inspector

### Web UI Mode

Launch the interactive browser Inspector against Quantour's `stdio` server:

```bash
npx @modelcontextprotocol/inspector .venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only
```

### Non-Interactive `--cli` Mode

Verify tool schemas, execute tool calls, and inspect `quantour://` resources directly from the terminal:

```bash
# 1. List all 11 registered tools and their input/output schemas + annotations
npx @modelcontextprotocol/inspector --cli .venv/bin/quantour-mcp --rag-mode bm25_only --method tools/list

# 2. Call a tool using key=value arguments
npx @modelcontextprotocol/inspector --cli .venv/bin/quantour-mcp --rag-mode bm25_only \
  --method tools/call --tool-name discover_industries_and_companies --tool-arg industry_id=banking

# 3. Call a tool with structured JSON arguments
npx @modelcontextprotocol/inspector --cli .venv/bin/quantour-mcp --rag-mode bm25_only \
  --method tools/call --tool-name benchmark_competitors \
  --tool-args-json '{"industry_id":"banking","metric_id":"net_interest_margin","period_id":"2026-Q3","compare_company_a":"hdfc","compare_company_b":"icici"}'

# 4. Read static or templated quantour:// resources
npx @modelcontextprotocol/inspector --cli .venv/bin/quantour-mcp --rag-mode bm25_only \
  --method resources/read --uri quantour://catalog/summary

npx @modelcontextprotocol/inspector --cli .venv/bin/quantour-mcp --rag-mode bm25_only \
  --method resources/read --uri quantour://methodology/telecom

# 5. Test an example client config directly (with .venv/bin on PATH)
PATH="$PWD/.venv/bin:$PATH" npx @modelcontextprotocol/inspector --cli \
  --config examples/mcp/generic_stdio_mcp.json --server quantour --method tools/list
```

---

## 4. Client Configuration Examples (`examples/mcp/`)

Ready-to-use `stdio` client templates live under [`examples/mcp/`](../examples/mcp/):

- **[`claude_desktop_config.json`](../examples/mcp/claude_desktop_config.json)**: Uses `.venv/bin/quantour-mcp` with `--rag-mode bm25_only` for fast, offline startup inside Claude Desktop. Replace `/path/to/quantour` with your local repository checkout path (for example, `/home/user/projects/quantour`). Switch `--rag-mode` to `auto` if `[rag]` extras are installed.
- **[`cursor_mcp.json`](../examples/mcp/cursor_mcp.json)**: Uses `${workspaceFolder}/.venv/bin/quantour-mcp` with `--rag-mode auto --device cpu` for Cursor (copy into `.cursor/mcp.json`). Automatically uses hybrid BM25 + FAISS when `[rag]` and `faiss.index` exist, or falls back to BM25.
- **[`generic_stdio_mcp.json`](../examples/mcp/generic_stdio_mcp.json)**: Launches `python -m quantour.mcp.server --transport stdio --rag-mode bm25_only` using relative repository paths, suitable for any generic MCP host run from the repository root with `.venv` activated (or by replacing `"python"` with `.venv/bin/python`).

For personal Yahoo Finance Market Intelligence (`--local-market`, restricted to `--transport stdio`), add `--local-market` to your local stdio client arguments. This registers **7 additional read-only, annotated market tools** (`18` total) backed by the isolated local store (`data/provider_cache/market_intelligence.duckdb`):
- `list_market_instruments` — Filter the 41 verified instruments, session states, and cached bar counts.
- `get_market_overview_tool` — Aggregated watchlist overview, market session states, and quote readiness summary.
- `get_local_market_snapshot` — Single-instrument quote, recent OHLCV bars, and summary metrics (defaults to `offline=true` cached read-only; pass `offline=false` to force live refresh).
- `get_market_history` — Bounded historical OHLCV bars across verified intervals (`1m..1mo`) and `raw_unadjusted` vs `dividend_split_adjusted`.
- `get_market_indicators` — Deterministic returns, SMA/EMA, MACD, RSI(14), Bollinger, ATR(14), volatility, and `candle_vwap_approx`.
- `compare_market_performance` — Aligned base-100 curves, excess returns, correlation matrix, and beta across up to 10 symbols.
- `get_market_data_status` — Read-only table counts, interval watermarks, and run diagnostics with path redaction.

[Market Intelligence guide](market_intelligence_guide.md) · [Provider setup](financial_data_providers.md#local-market-watch)

---

## 4.6 Corporate Intelligence Tools (`--corporate`, Part 2 Opt-In Stdio)

Passing `--corporate` alongside stdio transport exposes **13 read-only Corporate Intelligence tools** (`24` total) querying isolated `data/provider_cache/corporate_intelligence.duckdb` and `data/rag/corporate_index/` without mutating `data/processed/quantour.duckdb` (`streamable-http` rejects `--corporate`, preserving the clean 11-tool remote/default contract):

```bash
.venv/bin/quantour-mcp --db-path data/processed/quantour.duckdb --rag-mode bm25_only --corporate
```

- `get_corporate_entities` — Covered entities, NSE/BSE/ISIN/CIN/CIK identifiers, corporate parent/subsidiary relationships, and per-entity disclosure counts.
- `list_corporate_announcements` — Filter raw exchange/IR/EDGAR announcements by `entity_id`, `category`, `provider`, `search`, and `limit`.
- `list_corporate_events` — Query deduplicated canonical corporate events with provenance source counts and categories.
- `get_corporate_event_detail` — Full canonical event record plus linked source announcements, SHA-256 metadata, and single-event market reaction.
- `get_earnings_calendar` — Unified board meeting, earnings release, AGM, and IR calendar distinguishing exchange-confirmed dates from tentative third-party dates.
- `get_earnings_digest` — Entity earnings digest combining quarterly release scopes (`standalone` vs. `consolidated`), fundamental QoQ/YoY deltas, disclosure revisions, and RAG citations.
- `list_corporate_actions` — Validated corporate actions (dividends, stock splits, bonus/rights issues, buybacks, demergers).
- `get_corporate_action_analytics` — Dividend timeline, trailing 12M DPS, payment frequency, split/bonus history, and trailing dividend yield (no double-adjustment).
- `get_event_market_reactions` — Pre/post-disclosure return windows (`T0..T+10`), 20-day relative volume, benchmark excess return (`^NSEBANK` / `^NSEI`), and non-causal disclosure note.
- `list_corporate_documents_tool` — List tracked corporate filings and lifecycle states (`indexed`, `discovered`, `duplicate`, `quarantined`, `failed`).
- `search_corporate_documents` — Lexical BM25 retrieval across `data/rag/corporate_index/` and Quantour's baseline index with `has_page_numbers` accuracy and passage sanitization.
- `generate_corporate_report_tool` — Generate any of the 5 deterministic Part 2 corporate research reports (`format="markdown"` \| `"json"`).
- `get_corporate_coverage_status` — Entity/provider database counts, cursor freshness, and explicit provider health status (including BSE HTTP `403` `blocked_403`).

[Corporate Intelligence guide](corporate_intelligence_guide.md) · [Earnings & XBRL guide](earnings_ingestion_guide.md) · [Corporate action methodology](corporate_action_methodology.md)

---

## 5. Security, Read-Only & Comparability Boundaries

Implemented in [`quantour/mcp/config.py`](../quantour/mcp/config.py), [`quantour/mcp/server.py`](../quantour/mcp/server.py), and [`quantour/mcp/service.py`](../quantour/mcp/service.py):

- **Strict Read-Only DuckDB**: `QuantourMCPConfig.open_ro_db()` opens `db_path` via `open_analytics_db()` (`read_only=True`). Research reports run in memory. The opt-in local market tool stores price snapshots in its private provider cache.
- **No Raw SQL Tool**: Unlike the internal Phase 5 Text-to-SQL pathway, the MCP server exposes **zero arbitrary SQL execution tools**. Queries run exclusively through the 11 typed methods and approved read-only views (`v_analytics_observations`, `v_kpi_timeseries`, `v_peer_benchmarks`, `v_comparable_peer_groups`, `v_data_coverage_gaps`, `v_observation_audit`, `v_source_provenance`).
- **Bounded Limits & Input Validation**: `QuantourMCPConfig` sets `extra="forbid"`, `max_result_rows` (`1..250`, default `100`; `get_research_insights` capped at `50`), `max_passages` (`1..12`, default `10`; `search_financial_documents` `top_k` capped at `12`), and `query` length capped at `500` chars. `validate_identifier()` rejects empty values, `/`, `\`, `..`, null bytes, and characters outside `^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$`.
- **No Arbitrary Filesystem Access & Sensitive Field Redaction**: No tool reads arbitrary host files or directories. `redact_sensitive_fields()` recursively strips path-disclosure keys (`local_path`, `file_path`, `filepath`, `disk_path`, `root_path`) and credential-like keys (`api_key`, `secret`, `token`, `password`, `credential`, `private_key`), while `sanitize_json_value()` converts `NaN`/`Inf` floats to `None`.
- **Zero Credentials & Zero Live LLM Calls**: `QuantourMCPConfig` pins `allow_live_llm: Literal[False] = False`. Both `get_research_insights` and `generate_deterministic_report` run strictly deterministically (`llm_provider=None`) without API keys or paid LLM calls.
- **Prompt-Injection Defense**: `search_financial_documents` passes retrieved chunks through `sanitize_retrieved_passages()`, neutralizing injected instruction lines (`[UNTRUSTED_DIRECTIVE_STRIPPED]`) and holding back passages if no safe content remains.
- **Industry & `scope_group` Isolation**:
  - Cross-industry mixing (`telecom` vs `banking`) is rejected; `analysis_type` must match the selected `industry_id`, and `inspect_source_evidence` rejects `observation_id`/`source_id` lookups belonging to another industry.
  - `_extract_catalog_constraints()` detects incompatible `(reporting_scope, scope_group)` pairs and returns `status: "incompatible_scope"` rather than mixing scopes (`india_operator_reported` vs `airtel_consolidated_group`, `jpl_digital_consolidated`, `pre_indas116_cash`, or `trai_regulatory_wireless`; `banking_standalone` vs `banking_consolidated`).
  - Non-additive ratios and point-in-time stocks never sum across peers (`include_sum=False`) or quarters; QoQ/YoY growth separates `%` from `pp`; CAGR gates to `>= 8` quarters; Telecom HHI requires `min_covered_share >= 80%` and zero quarantined rows; HDFC Bank's non-annualised XBRL ROA stays quarantined under `hdfc_non_annualised_roa`; covered 3-company peer totals are explicitly disallowed from being labeled full sector totals.
- **Out-of-Coverage Period Refusal**: Any `period_id`, `start_period_id`, `end_period_id`, `reporting_period`, or `comparison_period` outside the covered catalog (`2025-Q2`..`2026-Q3`) fails closed with `ValueError` instead of falling back to an adjacent quarter.

---

## 6. Remote Streamable HTTP Transport Design

### Local Loopback Execution (Implemented in Phase 10)

Quantour supports local `streamable-http` execution for development and HTTP client integration:

```bash
.venv/bin/quantour-mcp --transport streamable-http --host 127.0.0.1 --port 8765 --rag-mode bm25_only
```

- `run_mcp_cli()` enforces **loopback-only** binding (`127.0.0.1`, `localhost`, `::1`) and raises a `ValueError` if a non-loopback `--host` is requested.
- Under the installed `mcp>=1.2.0` (`mcp 2.3.0` `MCPServer` v2), `run_mcp_cli()` forwards `host` and `port` directly to `server.run(transport="streamable-http", host=args.host, port=args.port)` (with fallback to `mcp.settings` for `mcp` v1.x `FastMCP`), exposing `/mcp` cleanly at `http://127.0.0.1:8765/mcp` by default.

### Production Remote Deployment Architecture (Out of Scope for Phase 10)

Public network binding and authentication are intentionally **out of scope for Phase 10**. Promoting Quantour MCP to a multi-user remote service requires adding the following layers around the loopback server:

1. **Reverse Proxy & TLS Termination**: Front the `/mcp` endpoint with Nginx, Envoy, or Caddy terminating TLS 1.3, validating `Host` and `Origin` headers (DNS-rebinding protection), and forwarding traffic over a private loopback or Unix domain socket.
2. **Authentication & Authorization Middleware**: Enable `OAuth 2.1` resource-server validation or bearer JWT verification via `MCPServer`'s `AuthSettings` / `TokenVerifier`, enforcing scoped tool permissions and audit identities.
3. **Rate Limiting & Session Quotas**: Enforce per-identity request rate limits, concurrency caps, request body size limits, and idle session timeouts—particularly around heavier tools such as `generate_deterministic_report` and `search_financial_documents`.
4. **Container & Storage Isolation**: Package as a non-root container with `quantour.duckdb` and `data/rag/index` mounted read-only (`:ro`), outbound internet egress disabled, and structured audit logs routed to `stderr`.

---

## 7. Example Multi-Step Research Workflows

### Workflow A: Indian Banking (`2026-Q3` / `Q2_FY27` Benchmark & Source Audit)

1. **Ground scope & entities**:
   Call `discover_industries_and_companies(industry_id="banking")` (or read `quantour://catalog/banking` and `quantour://methodology/banking`) to confirm `hdfc`, `icici`, `axis`, periods `2025-Q2`..`2026-Q3`, and primary `scope_group="banking_standalone"`.
2. **Peer benchmark + head-to-head delta**:
   Call `benchmark_competitors(industry_id="banking", metric_id="net_interest_margin", period_id="2026-Q3", scope_group="banking_standalone", compare_company_a="hdfc", compare_company_b="icici")` to get ranks, peer mean/median, and head-to-head bps/pp spread.
3. **Domain pillars & macro context**:
   Call `analyze_industry_vertical(industry_id="banking", analysis_type="banking_asset_quality", period_id="2026-Q3", scope_group="banking_standalone")` and `analyze_industry_vertical(industry_id="banking", analysis_type="banking_sector_context", period_id="2026-Q3")` for GNPA/NNPA/PCR plus RBI SCB deposit and credit share context.
4. **Qualitative filing evidence**:
   Call `search_financial_documents(query="net interest margin deposit repricing", industry_id="banking", company_ids=["hdfc", "icici"], period_ids=["2026-Q3"], retrieval_mode="bm25_only", top_k=4)`.
5. **Observation provenance & data gaps**:
   Call `inspect_source_evidence(industry_id="banking", company_id="hdfc", period_id="2026-Q3", metric_id="cet1_ratio")` to inspect source URL/checksum/raw scaling, and `get_data_quality_diagnostics(industry_id="banking", only_gaps=True)` to inspect quarantined/missing items (including `hdfc_non_annualised_roa`).
6. **Verified deterministic briefing**:
   Call `generate_deterministic_report(industry_id="banking", report_type="quarterly_banking_benchmark", reporting_period="2026-Q3", comparison_period="2026-Q2", research_depth="executive")`.

### Verified Telecom and Banking Series

Use these filters with `query_historical_observations`. Its results include the source and page for each observation. Restrict document search to the filing with `search_financial_documents(source_ids=[...])` when investigating the disclosure.

| Series | Industry | Metric | Scope |
| --- | --- | --- | --- |
| TRAI national mobile subscribers | `telecom` | `subscribers` | `trai_regulatory_mobile` |
| TRAI rural share of an operator’s national wireless subscribers | `telecom` | `rural_wireless_mix` | `trai_regulatory_rural_wireless` |
| HDFC as-filed quarterly ROA | `banking` | `quarterly_roa` | `banking_standalone`, company `hdfc` |
| ICICI consolidated deposits and advances | `banking` | `deposits` or `advances` | `banking_consolidated`, company `icici` |

### Workflow B: Indian Telecom (ARPU Growth, TRAI HHI & Ind AS 116 Wedge)

1. **Inspect canonical contracts**:
   Call `get_metric_definitions(industry_id="telecom")` (or read `quantour://metrics/telecom` and `quantour://methodology/telecom`) to review `india_operator_reported`, `jpl_digital_consolidated`, `pre_indas116_cash`, and `trai_regulatory_wireless` boundaries.
2. **ARPU growth trajectory**:
   Call `analyze_financial_growth(industry_id="telecom", metric_id="arpu", scope_group="india_operator_reported", start_period_id="2025-Q2", end_period_id="2026-Q3")` for QoQ/YoY deltas without mixing RJIL vs JPL scopes.
3. **Market concentration & Ind AS 116 reconciliation**:
   Call `analyze_industry_vertical(industry_id="telecom", analysis_type="telecom_market_share_hhi", period_id="2026-Q3", min_covered_share=80.0)` for the September 2026 QPIR and `analyze_industry_vertical(industry_id="telecom", analysis_type="telecom_indas116_reconciliation", company_id="vi", period_id="2026-Q3")` to compare post-Ind AS 116 EBITDA vs pre-Ind AS 116 Cash EBITDA.
4. **Management commentary search**:
   Call `search_financial_documents(query="5G tariff upgrade ARPU expansion", industry_id="telecom", company_ids=["airtel", "jio"], period_ids=["2026-Q3"], retrieval_mode="bm25_only", only_management_commentary=True)`.
5. **Verified briefing**:
   Call `generate_deterministic_report(industry_id="telecom", report_type="quarterly_industry_benchmark", reporting_period="2026-Q3", comparison_period="2026-Q2", research_depth="standard")`.

---

## 8. Known Limitations

- **Static Historical Window (`2025-Q2`..`2026-Q3`)**: Only the 6 covered quarters (`Q1_FY26`..`Q2_FY27`) exist in the catalog. Out-of-coverage quarters fail closed, and CAGR calculations (`>= 8` quarters gate) are blocked cleanly on 6-quarter history.
- **Registered Verticals Only**: MCP discovery, resources, and tools cover the registered vertical adapters (`telecom`, `banking`). Phase 9.5/9.6 staging-only providers (such as `aapl` in isolated demo DuckDB copies) are not part of the default MCP adapter registry.
- **Deterministic No-LLM Synthesis**: `allow_live_llm` is fixed to `False`; insights and report narratives rely strictly on deterministic templates and never call Gemini, Groq, or external LLM APIs.
- **Local Warehouse & RAG Artifacts Required**: `data/processed/quantour.duckdb` must exist locally for all analytics tools and resources. `search_financial_documents` (and RAG citations inside `generate_deterministic_report`) requires a matching `data/rag/index/manifest.json` (`dataset_version` aligned with live DuckDB).
- **`bm25_only` vs. Dense Embedding Tradeoff**: `--rag-mode bm25_only` avoids importing PyTorch/`sentence-transformers` (`BAAI/bge-small-en-v1.5`), giving fast offline startup and low memory usage at the cost of lexical-only matching without FAISS semantic vector recall. `--rag-mode auto` uses hybrid BM25 + FAISS when `[rag]` extras and `faiss.index` are available and falls back to `bm25_only` otherwise.
- **Local-Only HTTP Transport**: Phase 10 rejects non-loopback `--host` binding on `streamable-http`; remote multi-user access requires external TLS, OAuth/JWT auth, and rate limiting.

---

## 9. Opt-In Regulatory & Macroeconomic MCP Tools (`--regulatory`, Part 3)

By default, `quantour-mcp` and `create_mcp_server()` expose strictly the **11 baseline tools** and **10 resources** documented above so existing client contracts remain unchanged. Passing `--regulatory` (or `create_mcp_server(local_regulatory=True)`) additionally registers **11 read-only Part 3 regulatory & macroeconomic tools** (`22` total) backed by isolated `data/provider_cache/regulatory_intelligence.duckdb` and `data/rag/regulatory_index/` (with zero mutating sync/import tools exposed over MCP):

```bash
.venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only --regulatory
```

| Part 3 MCP Tool | Purpose |
|---|---|
| `get_regulatory_overview` | RBI & TRAI counts, dataset cadence freshness states, provider health, and headline snapshots (`as_of_date`). |
| `list_regulatory_series_catalog` | Browse registered RBI/FBIL/TRAI series definitions, categories, units, frequencies, and source provenance. |
| `query_regulatory_series` | Query any registered `series_id` with point-in-time `as_of_date`, `reporting_scope`, `operator_id`, and stock/flow-safe resampling. |
| `get_fx_reference_rates` | Official FBIL/RBI FX reference rates, changes, realized volatility, comparisons, and MPC event windows. |
| `get_monetary_policy_and_liquidity` | Effective policy corridor (`Repo`/`SDF`/`MSF`), MPC events, MMO net liquidity regime (`Sec F`), and `WACR`/`TREPS` spreads. |
| `get_gsec_yield_curve` | Observed SGL secondary-market G-Sec curve (zero interpolated points), `10Y` FBIL par yield, and T-Bill cutoffs. |
| `get_banking_system_health` | SCB aggregate deposits, bank credit, CD ratio, `M0`/`M3`/FX reserves, and HDFC/ICICI/Axis comparative shares. |
| `get_sectoral_credit_breakdown` | Hierarchical non-food sectoral credit allocation (`Agriculture`, `Industry`/`Telecom`, `Services`/`NBFC`, `Personal`/`Housing`) without parent+child double counting. |
| `get_telecom_regulatory_summary` | Scope-segregated TRAI monthly wireless/mobile-only/wireline/FWA/VLR metrics, gated HHI, methodology break markers, and QPIR revenue/ARPU. |
| `search_regulatory_documents` | Lexical BM25 search across indexed RBI MPC PDFs and TRAI releases with prompt-injection sanitization. |
| `generate_regulatory_report_tool` | Generate any of the 6 deterministic Part 3 research reports in Markdown and JSON (`format="markdown"` \| `"json"`). |

---

## 10. Part 4 Unified Operations, Cross-Source & Local Full Suite (`--unified`, `--all`)

Pass `--unified` (or `create_mcp_server(unified_ops=True)`) to add **5 Part 4 read-only tools** and **3 read-only resources**, or pass `--all` to enable **all 47 read-only tools** (`11` baseline + `7` Market + `13` Corporate + `11` Regulatory + `5` Unified Ops), **10 static resources**, and **3 templated resources**:

```bash
# Add strictly Part 4 unified ops/cross-source tools (16 tools, 10 static + 3 templated resources)
.venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only --unified

# Enable full local workstation read-only suite (47 tools, 10 static + 3 templated resources)
.venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only --all
```

| Part 4 Tool / Resource | Purpose |
|---|---|
| `search_quantour_unified` | Cross-domain search over companies, metrics, instruments, corporate events, regulatory series, and document chunks with scope disambiguations. |
| `get_cross_source_timeline` | Chronological multi-source timeline joining market events, corporate filings/actions, and MPC regulatory decisions (`as_of_date`). |
| `get_cross_source_analytics` | Deterministic cross-source banking, telecom, and macro-market analytics (`point-in-time` aware). |
| `get_platform_operations_status` | Freshness matrix, dataset versions, provider health, and persistent scheduler/job status. |
| `generate_unified_research_briefing` | Deterministic cross-source Markdown/JSON briefings (`daily_intelligence_briefing`, `weekly_banking_intelligence`, `weekly_telecom_intelligence`, etc.). |
| `quantour://providers/catalog` | Unified 17-provider catalog resource (`application/json`). |
| `quantour://datasets/versions` | Multi-store dataset version manifest resource (`application/json`). |
| `quantour://operations/status` | Live platform operations & freshness snapshot resource (`application/json`). |

