# Phase 8 Walkthrough: Automated Research Briefings & Report Generation

**Scope:** Extends Quantour's verified financial data, Phase 3 SQL analytics, deterministic insights, and Phase 6 Hybrid RAG intelligence (`Phases 1–7`) into a typed, reproducible, multi-stage **Automated Research Briefings Engine** (`quantour/reports/`), FastAPI endpoints (`/api/v1/reports/*`), CLI commands (`generate-report`, `validate-report`), an interactive **Research Studio** (`web/src/app/reports/page.tsx`), self-contained export renderers (Markdown, HTML with inline SVG charts and print CSS, CSV tables, JSON), and verified institutional deliverables (`data/reports/`, `docs/reports/`).

---

## 1. Repository Audit & Phase 8 Design Foundations

Before implementing `quantour/reports/`, the existing repository (`quantour/core/`, `quantour/analytics/`, `quantour/industries/telecom/`, `quantour/intelligence/`, `quantour/rag/`, `quantour/api/`, and `web/`) was audited against environment constraints:

1. **Read-only analytical perimeter:**
   - Phase 8 reuses `open_analytics_db` (strictly `read_only=True` against `data/processed/quantour.duckdb`, `212` observations: `186` valid, `10` quarantined, `16` preserved missing) and Phase 3 telecom analytical models (`compute_revenue_growth_decomposition`, `compute_indas116_ebitda_wedge`, `compute_capex_intensity`, `compute_gated_trai_hhi`, and `generate_telecom_insights`) without modifying any stored tables or raw PDFs (`data/raw/`).
2. **TRAI regulator company ID mapping in RAG chunks:**
   - Inspecting `data/rag/index/chunks.jsonl` confirmed that TRAI regulatory filings (`1,349` of `3,080` total chunks, alongside `airtel: 1,103`, `jio: 458`, `vi: 170`) are indexed under `company_id = "industry_regulator"` (matching `TELECOM_COMPANY_ALIASES["trai"]`). Report evidence orchestration routes regulatory queries cleanly to `"industry_regulator"`.
3. **Stateless free-tier rendering & browser PDF workflow:**
   - `weasyprint` and headless Chromium PDF generation (`playwright`) are intentionally not installed in Python runtime dependencies (`weasyprint: False`, `playwright: False` in runtime `.venv`; Playwright is a dev-only frontend test runner in `web/`). Instead of adding heavyweight C/Cairo/browser system dependencies to lightweight API containers, HTML exports embed responsive **inline vector SVG charts** and `@media print` / `@page` CSS rules, while Next.js **Research Studio** provides dedicated print layout styling (`@media print` + `.no-print` chrome hiding) so users and analysts get clean print-to-PDF output directly in the browser with zero server-side memory overhead.
   - Stateless persistence: on ephemeral free-tier hosts (`reports_allow_disk_save = False` by default in `quantour/api/config.py`), `POST /api/v1/reports/generate`, `/validate`, `/review`, and `/export` run purely in memory without mutating server disk, while bundled institutional briefings remain pre-built in `data/reports/`.

---

## 2. Architecture & Module Map

```
  ReportConfig (Pydantic)
          │
          ▼
  templates.validate_report_config() ──► 4 Templates / 13 Structured Sections
          │
          ▼
  orchestrator.generate_research_report()
     ├── Read-Only DuckDB + Phase 3 Analytics + generate_telecom_insights()
     ├── materiality.detect_material_changes() (16 documented threshold rules)
     └── HybridRetriever (BM25 / Vector / Hybrid) + rag_grounding XML shield [DOC-k]
          │
          ▼
  synthesis.synthesize_report_narratives()
     ├── Deterministic Synthesis (default, zero-LLM, reproducible content_sha256)
     └── Optional ai_assisted LLMReportNarrativeDraft ──► Verifier Gate ──► Deterministic Fallback
          │
          ▼
  verifier.verify_report_artifact() + apply_human_review()
     ├── Company-scoped numeric & sign parity (`+` vs `-`, `%` vs `pp`)
     ├── Formula invariants (decomposition sum, HHI, CAPEX intensity)
     ├── `[DOC-k]` excerpt passage checks & causal/forecast bans
     └── Hard gate: `human_review` blocked (HTTP 422) if `validation_passed == False`
          │
          ▼
  renderer.py ──► Self-Contained HTML (+ SVG & Print CSS) · Markdown · UTF-8 CSV · JSON
```

| Module / File | Role |
|---|---|
| [`quantour/reports/schemas.py`](../quantour/reports/schemas.py) | Strict Pydantic v2 models (`REPORT_SCHEMA_VERSION = "phase8-reports-v1"`, `extra="forbid"`), `build_stable_report_id`, and `compute_report_content_sha256` |
| [`quantour/reports/templates.py`](../quantour/reports/templates.py) | `TEMPLATE_VERSION = "phase8-template-v1"`, `REPORT_TEMPLATES` (4 reusable templates), `SECTION_CATALOG` (13 sections), `validate_report_config` |
| [`quantour/reports/materiality.py`](../quantour/reports/materiality.py) | `DEFAULT_MATERIALITY_RULES` (16 rules covering revenue, EBITDA, EBITDA margin in `pp`, CAPEX intensity in `pp`, ARPU, subscribers, TRAI share in `pp`, rank changes, and data quality alerts) + `STATISTICAL_VS_MATERIALITY_NOTE` |
| [`quantour/reports/orchestrator.py`](../quantour/reports/orchestrator.py) | Multi-stage report pipeline collecting analytical facts, material events, sanitized `[DOC-k]` excerpts, inline chart specifications, structured tables, and diagnostics |
| [`quantour/reports/synthesis.py`](../quantour/reports/synthesis.py) | `synthesize_report_narratives` supporting reproducible deterministic prose and schema-validated optional LLM narrative enhancement with automatic fallback |
| [`quantour/reports/verifier.py`](../quantour/reports/verifier.py) | `verify_report_artifact` (company-isolated numeric pools, sign/unit checks, formula verification, passage verification, unlabeled isolated scope detection, date/heading token masking) + `apply_human_review` |
| [`quantour/reports/renderer.py`](../quantour/reports/renderer.py) | Jinja2 rendering (`templates/report_article.html.j2`, `templates/report_document.md.j2`), UTF-8 BOM CSV bundles + per-table CSVs, JSON export, and safe artifact loading (`load_saved_report_artifacts`, `load_saved_report_artifact`) |
| [`quantour/api/routers/reports.py`](../quantour/api/routers/reports.py) | 9 FastAPI endpoints (`/api/v1/reports/*`) with rate limiting (`12` rpm default) and path-safe artifact reads |
| [`web/src/app/reports/page.tsx`](../web/src/app/reports/page.tsx) | Next.js **Research Studio** (`ReportBuilderPanel`, `ReportEditorialView`, `ReportChartCard`, `ReportValidationAndEvidence`) |

---

## 3. Flagship Verified Deliverables (`2026-Q3` / `Q2_FY27`)

All four report templates were generated cleanly against `dataset_version = "8b40f7b0941d0636"` and `index_version = "phase6-rag-v1-8b40f7b0-a21ce720"`, passed `100%` of automated claim, numeric, and citation checks (`review_state = "validated"`, `automated_validation_is_not_human_review = True`), and exported to Markdown, self-contained HTML, JSON, and CSV:

| Deliverable (`data/reports/` & `docs/reports/`) | Report ID | Sections / Charts / Tables | Claims & Numeric / Citations Passed | Content SHA-256 Prefix |
|---|---|---|---|---|
| [`quarterly_telecom_benchmark_2026_q3.md`](reports/quarterly_telecom_benchmark_2026_q3.md) ([HTML](reports/quarterly_telecom_benchmark_2026_q3.html), [CSV tables](reports/tables/rpt_qib_telecom_2026q3_22a2b8bd89_tables.csv)) | `rpt_qib_telecom_2026q3_22a2b8bd89` | `13` / `6` / `14` | `63/63` (`184/184` num, `161/161` cit) | `417b5a627e73f288` |
| [`company_briefing_airtel_2026_q3.md`](reports/company_briefing_airtel_2026_q3.md) ([HTML](reports/company_briefing_airtel_2026_q3.html)) | `rpt_cib_telecom_airtel_2026q3_8175ba4579` | `10` / `6` / `10` | `38/38` (`123/123` num, `85/85` cit) | `2846c71c71545145` |
| [`competitive_benchmark_telecom_2026_q3.md`](reports/competitive_benchmark_telecom_2026_q3.md) ([HTML](reports/competitive_benchmark_telecom_2026_q3.html)) | `rpt_cbr_telecom_2026q3_ea02227aae` | `10` / `6` / `11` | `49/49` (`132/132` num, `121/121` cit) | `fe210094ca249363` |
| [`data_integrity_coverage_telecom_2026_q3.md`](reports/data_integrity_coverage_telecom_2026_q3.md) ([HTML](reports/data_integrity_coverage_telecom_2026_q3.html)) | `rpt_dic_telecom_2026q3_a7f9617d70` | `6` / `2` / `6` | `20/20` (`58/58` num, `56/56` cit) | `c78e581037df442e` |

- Quarterly benchmark reports (`quarterly_industry_benchmark`, `competitive_benchmarking_report`, `data_integrity_coverage_report`) triggered `23` materiality events, while the single-company Airtel briefing triggered `10` materiality events.

---

## 4. Measured Resource Benchmarks & Free-Tier Deployment Guide

Direct process measurements on `quarterly_industry_benchmark` (`2026-Q3`, deterministic mode) compare low-memory lexical retrieval against full local CPU hybrid retrieval:

| Retrieval Mode | Generation Time | Export Time (HTML + MD + CSV) | Peak RSS Memory | HTML Output Size | Recommended Host Tier |
|---|---|---|---|---|---|
| `bm25_only` | `2,990.2 ms` | `25.1 ms` | `391.9 MiB` | `143.1 KB` (`139.7 KiB`) | **Free tier (`512 MiB` RAM)** — no PyTorch / FAISS / BGE load |
| `hybrid` (`cpu` BGE + FAISS) | `6,830.0 ms` | — | `2,933.6 MiB` | `143.1 KB` (`139.7 KiB`) | Local workstation / >= `4 GiB` container |

**Operating rules for public/free-tier hosting:**
- Set `QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false` (default in `quantour/api/config.py`) so API routes generate, validate, annotate review state, and export artifacts statelessly in HTTP responses without writing to container disk.
- Run with lexical `bm25_only` retrieval (`~392 MiB` peak RSS) inside constrained `512 MiB` containers, reserving full dense `BAAI/bge-small-en-v1.5` + FAISS `hybrid` mode for higher-memory environments or pre-generated artifacts served from `data/reports/`.

---

## 5. Reproducible CLI & Verification Commands

```bash
# 1. Generate a verified flagship report & all export formats
.venv/bin/quantour generate-report \
  --type quarterly_industry_benchmark \
  --period 2026-Q3 \
  --retrieval-mode bm25_only \
  --json-out data/reports/quarterly_telecom_benchmark_2026_q3.json \
  --markdown-out docs/reports/quarterly_telecom_benchmark_2026_q3.md \
  --html-out docs/reports/quarterly_telecom_benchmark_2026_q3.html \
  --csv-dir docs/reports/tables

# 2. Statelessly re-verify a saved report artifact JSON
.venv/bin/quantour validate-report data/reports/quarterly_telecom_benchmark_2026_q3.json

# 3. Execute educational Phase 8 notebook headlessly
.venv/bin/jupyter nbconvert --to notebook --execute --inplace \
  notebooks/10_automated_research_briefings_and_verification.ipynb

# 4. Run full Python + frontend + Playwright verification sequentially
QUANTOUR_RAG_EMBEDDING_DEVICE=cpu .venv/bin/pytest -v
cd web && npm run typecheck && npm run lint && npm run test:unit && npm run build
CI=1 QUANTOUR_RAG_EMBEDDING_DEVICE=cpu npx playwright test --reporter=list
```

---

## 6. Requirement Traceability Matrix (R1–R15)

| Req | Requirement Summary | Verification & Evidence |
|---|---|---|
| **R1** | Repository audit, regression suite & reuse of completed modules | Preserved Phases 1–7, reused read-only DuckDB views, Phase 3 analytics, deterministic insights, `HybridRetriever`, and `LLMProvider` |
| **R2** | Typed report configuration & artifact schemas with version/provenance metadata | [`quantour/reports/schemas.py`](../quantour/reports/schemas.py) (`REPORT_SCHEMA_VERSION`, `ReportConfig`, `ReportArtifact`, `content_sha256`, `dataset_version`, `index_version`, limitations) |
| **R3** | Four reusable templates (`quarterly_industry_benchmark`, `company_intelligence_briefing`, `competitive_benchmarking_report`, `data_integrity_coverage_report`) | [`quantour/reports/templates.py`](../quantour/reports/templates.py) + 13 customizable sections |
| **R4** | Multi-stage report generation pipeline (analytics, materiality, RAG evidence, tables, charts, diagnostics) | [`quantour/reports/orchestrator.py`](../quantour/reports/orchestrator.py) (strict read-only SQL + injection-shielded `[DOC-k]`) |
| **R5** | Configurable rule-based materiality triggers distinct from statistical significance | [`quantour/reports/materiality.py`](../quantour/reports/materiality.py) (`16` documented rules + `STATISTICAL_VS_MATERIALITY_NOTE`) |
| **R6** | Deterministic prose default + optional `ai_assisted` synthesis with verification & fallback | [`quantour/reports/synthesis.py`](../quantour/reports/synthesis.py) (tested offline, under `MockLLMProvider`, and under hallucination-fallback injection) |
| **R7** | Claim verification (company-scoped numerics, signs, units, formulas, citations, causal/forecast bans, unlabeled isolated scope) | [`quantour/reports/verifier.py`](../quantour/reports/verifier.py) (`63/63` claims, `184/184` numerics, `161/161` citations on flagship report) |
| **R8** | Explicit separation between `automated_validation` and `human_review`, blocking sign-off on failed validation | `apply_human_review` + `HTTP 422` enforcement in [`reports.py`](../quantour/api/routers/reports.py) |
| **R9** | Structured Jinja2 exports (Markdown, self-contained HTML with inline SVG + `@media print`, CSV bundles & per-table CSVs, JSON) | [`quantour/reports/renderer.py`](../quantour/reports/renderer.py) + `templates/` |
| **R10** | Interactive Next.js Research Studio UI (`/reports`) with configuration, editorial reader, charts, claim audit & export triggers | [`web/src/app/reports/page.tsx`](../web/src/app/reports/page.tsx) + [`web/src/components/reports/`](../web/src/components/reports) |
| **R11** | Versioned FastAPI `/api/v1/reports/*` endpoints preserving OpenAPI parity, rate limits, path security, read-only DB & raw PDF immutability | [`quantour/api/routers/reports.py`](../quantour/api/routers/reports.py) (`43` total API routes synced into [`openapi.generated.ts`](../web/src/lib/api/openapi.generated.ts)) |
| **R12** | Lightweight free-tier execution profile & stateless hosting safety | Measured `bm25_only` at `391.9 MiB` peak RSS / `2.99 s`; `reports_allow_disk_save=False` default |
| **R13** | Automated unit, integration, contract & browser E2E coverage | Phase 8 Python test suites (`orchestration/materiality` + `synthesis/verification/API`) + Playwright `Research Studio` test |
| **R14** | Verified institutional research briefings generated & exported for flagship, Airtel single-company, competitive & data integrity templates | 4 JSON + 4 MD + 4 HTML + 15 CSV files under `data/reports/` and `docs/reports/` |
| **R15** | Beginner-friendly documentation & executable Jupyter tutorial | [`docs/research_reporting_learning_guide.md`](research_reporting_learning_guide.md), [`docs/phase8_walkthrough.md`](phase8_walkthrough.md), updated [`docs/api_reference.md`](api_reference.md) & [`README.md`](../README.md), and [`notebooks/10_automated_research_briefings_and_verification.ipynb`](../notebooks/10_automated_research_briefings_and_verification.ipynb) |

---

## 7. Known Analytical Limitations Preserved Honestly in Generated Briefings

- **`2026-Q3` TRAI regulatory revenue & market share (`trai_qpir_2026_q3`)**: TRAI's quarterly performance indicator report for `2026-Q3` is officially marked `not_published` at capture; downstream HHI and revenue market share sections are explicitly gated rather than extrapolated.
- **Reporting scope incompatibility**: Jio standalone (`rjil_standalone`), Jio Platforms digital consolidated (`jpl_digital_consolidated`), Bharti Airtel consolidated global (`airtel_consolidated_group`), and India operator disclosures (`india_operator_reported`) cannot be silently conflated; isolated scopes raise explicit comparability notices and are excluded from peer averages.
- **Vodafone Idea missing `2026-Q2` CAPEX & pre-Ind AS 116 reconciliation**: Missing periods remain preserved `NULL` and flagged as `insufficient_data` rather than interpolated; pre-Ind AS 116 cash EBITDA/margin rows are analyzed separately via EBITDA wedge tables rather than mixed into headline reported margins.
- **Deterministic vs. live LLM testing**: Automated test suites run deterministically and with `MockLLMProvider` without requiring live external API keys; live Gemini/Groq network calls in `ai_assisted` mode execute only when `QUANTOUR_GEMINI_API_KEY` or `QUANTOUR_GROQ_API_KEY` is configured at runtime.
