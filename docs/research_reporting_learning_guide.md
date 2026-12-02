# Quantour Learning Guide — Automated Research Briefings, Financial Storytelling & Claim Verification (Phase 8)

> **Who is this guide for?**  
> If you want to understand *how* an analytical platform turns raw tables and PDF filings into a board-ready quarterly research report — without fabricating numbers, dropping source provenance, or confusing automated validation with human judgment — this guide walks you through every concept using Quantour's real codebase (`quantour/reports/`, `quantour/api/routers/reports.py`, `web/src/app/reports/page.tsx`).

---

## 1. Business Research vs. Descriptive Reporting

| Dimension | Descriptive BI Dashboard (Phases 3–4) | Decision-Ready Research Briefing (Phase 8) |
| --- | --- | --- |
| **Question answered** | *"What were Airtel's, Jio's, and Vi's revenue numbers?"* | *"Which operators moved materially QoQ/YoY within comparable scopes, how much came from ARPU vs. subscriber changes, and what did filings explicitly disclose?"* |
| **Granularity** | Individual KPI cards, charts, or SQL rows | Sequenced narrative + prioritized triggers + verified tables + methodology + explicit limitations |
| **Failure handling** | Returns `null` or `status="insufficient_data"` on a single widget | Explicitly marks affected report sections `insufficient_data` or `partial_data` so incomplete peer coverage is never swept under the rug |
| **Accountability** | Chart tooltips and data dictionaries | Claim-level provenance linking prose back to exact DuckDB observations, calculated formulas, `[DOC-k]` PDF excerpts, and SHA-256 checksums |

Notice Quantour **never replaces** Phase 3 analytics inside Phase 8. Instead, `quantour/reports/orchestrator.py` calls the existing Phase 3 functions (`analyze_revenue_growth`, `benchmark_arpu`, `analyze_ebitda_margin`, `analyze_capex_intensity`, `analyze_market_share`, `compute_hhi_concentration`, `decompose_revenue_growth`) directly so there is **one authoritative copy** of every financial formula.

---

## 2. Executive Summaries & Financial Storytelling

A good institutional executive summary does **not** repeat every row of ten tables. It follows a strict four-part financial storytelling arc:

1. **Scope & Horizon Context:** Establish the reporting quarter (`2026-Q3` / `Q2 FY27`), baseline comparison (`2026-Q2`), covered operators, and exact accounting perimeter (`india_operator_reported`).
2. **Scale & Leadership:** Summarize total covered peer scale (e.g., combined revenue across comparable India operators) alongside the top-ranked operator.
3. **Prioritized Inflections (`MaterialChangeItem`):** Surface the largest QoQ/YoY swings, margin expansions/compressions in percentage points (`pp`), ranking shifts, and unresolved governance alerts (`2026-Q3` TRAI provisional shares quarantined).
4. **Honest Boundaries & Caveats:** Explicitly note where isolated scopes (`digital_services_jpl`, `consolidated_group`, `cash_ebitda_pre_indas116`) stay separate, and remind readers that short 6-quarter samples cannot establish causal proof.

In `quantour/reports/orchestrator.py`, `_build_executive_summary_section` separates statements into:
- **`observed_facts`**: Verifiable statements backed directly by DuckDB rows and Phase 3 formulas.
- **`management_commentary`**: Attributable disclosures anchored by `[DOC-k]` citations (`"According to ... disclosures ..."`).
- **`analytical_interpretation` / `limitation`**: Deterministic rule insights (`generate_telecom_insights`) and explicit perimeter disclaimers.

---

## 3. Research Workflow Automation & Python Orchestration

Rather than pulling in heavy multi-layer workflow frameworks, `quantour/reports/orchestrator.py` implements a clear, linear, debuggable Python pipeline inside `generate_research_report(...)`:

```text
ReportConfig ──▶ validate_report_config() [live read-only DuckDB catalog]
                       │
                       ▼
           Load Audited Observations + Optional Hybrid RAG Index (read-only)
                       │
                       ├──▶ detect_material_changes()        [Materiality Engine]
                       ├──▶ Phase 3 Analytics & Insights     [Zero duplicated formulas]
                       └──▶ _retrieve_commentary_passages()  [Sanitized [DOC-k] excerpts]
                       │
                       ▼
           Assemble 1..13 Typed Sections + Tables + ChartSpecs
                       │
                       ▼
           synthesize_report_narratives() [Deterministic default OR verified AI-assisted]
                       │
                       ▼
           verify_report_artifact()       [Numeric, Unit, Scope, Formula, Citation Gate]
                       │
                       ▼
           Compute Stable `report_id` & Deterministic `content_sha256` -> ReportArtifact
```

### Why keep orchestration plain Python?
- **Deterministic & Reproducible:** Running `generate_research_report(config)` twice in deterministic mode with identical DuckDB + RAG inputs produces identical `report_id` and identical `content_sha256`.
- **Single Read-Only Safety Boundary:** Both DuckDB (`open_analytics_db`) and the RAG index (`load_index`) are accessed read-only. Raw PDFs under `data/raw/` and historical observations are never touched.

---

## 4. Structured Report Schemas (`quantour/reports/schemas.py`)

Why serialize reports into strict Pydantic v2 models (`ReportArtifact`) instead of generating plain Markdown strings right away?

Because **structured artifacts separate content from presentation**:
- A single `ReportArtifact` drives:
  1. Interactive **Next.js Research Studio** views (`/reports`) with sortable tables, ECharts canvases, and click-to-inspect claim drawers.
  2. Standalone **HTML** reports for browser printing / PDF export.
  3. **GitHub-Flavored Markdown** documents.
  4. Exact numeric **CSV** tables (`utf-8-sig` BOM encoded).
  5. Machine-auditable **JSON** snapshots checked in CI and CLI (`quantour validate-report`).

Every `ReportArtifact` uses `ConfigDict(extra="forbid")` via `ReportBaseModel` so silent key typos fail loudly during testing and serialization.

---

## 5. Jinja2 and Template Rendering (`quantour/reports/renderer.py`)

Hardcoding HTML or Markdown inside long f-strings mixes presentation styling with financial logic and introduces XSS risks if untrusted filing strings contain `<script>` or `&`. Quantour delegates rendering to **Jinja2**:

```python
_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
```

- **`autoescape=select_autoescape(["html", "xml"])`**: Automatically escapes HTML special characters in document excerpts, preventing markup injection when rendering retrieved PDF text.
- **Inline Vector SVG Charts (`_render_chart_svg`)**: Instead of spinning up Matplotlib, headless Chromium, or heavy native PDF binaries (such as WeasyPrint + Cairo/Pango) on a constrained server, `renderer.py` turns each `ReportChartSpec` directly into clean `Markup(...)` vector SVG charts inside [`report_article.html.j2`](../quantour/reports/templates/report_article.html.j2). Combined with `@page` and `@media print` CSS rules, users export crisp vector PDFs directly via browser printing (`window.print()`).

---

## 6. Materiality Thresholds & Period-over-Period Analysis (`quantour/reports/materiality.py`)

When evaluating 3 operators across 7 metrics and 6 quarters, showing *every* change equally drowns analysts in noise (`+0.04%` revenue jitter sits next to a `-3.20 pp` margin shock). Quantour solves this with transparent, configurable heuristic thresholds (`DEFAULT_MATERIALITY_RULES`):

| Metric | Basis | Medium Trigger | High Trigger | Example Formula |
| --- | --- | --- | --- | --- |
| `revenue` | `qoq_pct` | `±2.0%` | `±5.0%` | `(Rev_t - Rev_{t-1}) / Rev_{t-1} * 100` |
| `ebitda_margin` | `qoq_pp` | `±0.50 pp` (50 bps) | `±1.50 pp` (150 bps) | `Margin_t - Margin_{t-1}` |
| `arpu` | `yoy_pct` | `±4.0%` | `±8.0%` | `(ARPU_t - ARPU_{t-4}) / ARPU_{t-4} * 100` |
| `capex_intensity` | `qoq_pp` | `±2.00 pp` | `±5.00 pp` | `(CAPEX/Rev)_t*100 - (CAPEX/Rev)_{t-1}*100` |
| `market_share` | `qoq_pp` | `±0.25 pp` | `±0.75 pp` | `Share_t - Share_{t-1}` (clean TRAI only) |
| `rank_shift` | `rank_shift` | `|Δrank| >= 1` | `>= 2` or `#1` | `rank_{t-1} - rank_t` |
| `data_quality` | `data_quality` | `>= 1` event | `>= 1` regulatory | Quarantined or `unknown_not_disclosed` gap |

### Critical Analytical Distinction: Operational Materiality vs. Statistical Significance
> *"A `>= 2.0%` revenue threshold is an editorial prioritization heuristic — **not** a t-test or p-value."*

With only `n = 6` quarters in the dataset, claiming statistical significance (`p < 0.05`) would be mathematically invalid. Quantour therefore embeds `STATISTICAL_VS_MATERIALITY_NOTE` directly into every `MaterialChangeItem` and report table.

---

## 7. Claim-Level Verification (`quantour/reports/verifier.py`)

Even deterministic code — and especially optional LLM prose — can suffer from subtle bugs: slicing a formatted number mid-token (`6,556` into `6,55`), swapping `+6.05%` to `-6.05%`, leaking a peer's number under another company's name, or dropping a reporting-scope qualifier.

`verify_report_artifact(...)` audits **every structured claim** across **five deterministic dimensions**:

1. **Company-Scoped Numeric & Sign Matching:** Extracts numbers (after masking benign period/table tags like `2026-Q3`, `Ind AS 116`, `Table 1.25`, `30.09.25`), resolves named companies in that sentence, and verifies values strictly within `by_company[company]` (including sign parity via `Decimal` exponent matching in `_matches_displayed_number`).
2. **Unit & Percentage-Point (`pp`) Parity:** Ensures `pp` deltas trace back to percentage/ratio changes rather than raw currency levels.
3. **Mathematical Formula Identities:** Re-checks decomposition sum (`Sub_Effect + ARPU_Effect + Interaction_Effect == Model_Rev_Delta` within `0.2` INR Cr rounding), HHI bounds (`0 <= HHI_lower <= HHI_upper <= 10000`), and CAPEX intensity ratio (`capex / revenue * 100`).
4. **Passage-Level `[DOC-k]` Citation Support:** Reuses Phase 7's `_passage_supports_claim(...)` so every number and entity inside a quoted disclosure exists inside its *exact cited passage*.
5. **Causal & Unverified Forecast Ban:** Flags unsupported causal verbs (`"caused by"`, `"due to"`, `"because of"`) and fabricated future forecasts outside verbatim attributed `[DOC-k]` management quotes.

---

## 8. Human-in-the-Loop Review & Verification States (`R8`)

Automated verification catches syntax, citation, sign, and scope defects — **not** strategic judgment, materiality nuance, or newly published regulatory updates. Therefore Quantour enforces four explicit states:

1. **`draft`**: Assembled prior to verification.
2. **`validated`**: Passed all automated checks (`validation_passed=True`), always tagged with `automated_validation_is_not_human_review=True` and `"Validated (Not Human-Reviewed)"`.
3. **`validation_failed`**: Failed one or more automated checks (`validation_passed=False`). **Hard blocked** from approval via HTTP `422` (`REPORT_VALIDATION_FAILED`) in `apply_human_review(...)`.
4. **`reviewed`**: Transitioned *only* when an analyst submits explicit `reviewer_name`, timestamp, and review notes on an already-passing report.

---

## 9. Practical Exercises You Can Try Yourself

1. **Custom Materiality Sensitivity:** Call CLI `.venv/bin/quantour generate-report --type quarterly_industry_benchmark --depth executive` vs. `--depth standard` and inspect how section counts and `content_sha256` respond reproducibly.
2. **Watch the Verifier Catch a Sign Flip:** Save a report JSON via `--json-out`, edit one figure inside `sections[0].observed_facts[0].statement` from positive `+6.16%` to negative `-6.16%`, and run `.venv/bin/quantour validate-report <edited.json>`. Observe `SIGN_CONTRADICTION` fire with exit code `1` and `state=validation_failed`.
3. **Inspect Inline SVG vs. ECharts:** Open `docs/reports/quarterly_telecom_benchmark_2026_q3.html` in a browser alongside `http://127.0.0.1:3000/reports` and press `Print / Save PDF` to compare standalone Jinja2 SVG vector rendering against interactive React ECharts canvases.

---

## 10. Interview Questions Based on Quantour Phase 8

1. **Q:** *Why distinguish `validated` from `reviewed` in automated reporting systems?*  
   **A:** Automated checks verify internal consistency (numbers match SQL, citations resolve, scopes don't leak), whereas human review validates external judgment, completeness, and decision readiness. Conflating the two creates automation bias; Quantour enforces this mechanically by locking failed reports out of `"reviewed"` and setting `automated_validation_is_not_human_review=True`.
2. **Q:** *How do you keep optional AI-assisted narrative synthesis safe against financial hallucinations without sacrificing deterministic reliability?*  
   **A:** Run deterministic orchestration first so all tables and baseline facts already pass `verify_report_artifact`, optionally call `LLMProvider.generate_structured(...)` over fenced sanitized evidence, immediately run the exact same verifier on the LLM output, and fall back to verified deterministic text if *any* number, sign, citation, scope, or causal rule fails.
3. **Q:** *Why use browser-side `@media print` + inline vector SVGs instead of installing Chromium/WeasyPrint inside the FastAPI container?*  
   **A:** Server-side HTML-to-PDF renderers require heavy binary dependencies (hundreds of MB of shared libraries, high peak RAM per PDF job) that break free-tier containers and risk OOM crashes. Declarative SVG charts + print CSS achieve vector PDF quality at near-zero server cost (`<5 ms` template render).
4. **Q:** *How should a reporting engine treat incomplete peer coverage (such as missing Jio RJIL ARPU or unreported Vi Q1 FY27 CAPEX)?*  
   **A:** Preserve missing values as `NULL`/`N/A`, emit structured `insufficient_data` or `partial_data` diagnostics, and isolate alternate consolidation perimeters (`jpl_digital_consolidated`, `airtel_consolidated_group`, `pre_indas116_cash`) into explicitly labeled reference callouts instead of silently substituting them into peer averages.
