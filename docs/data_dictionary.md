# Quantour Data Dictionary (Phases 1–3)

This document defines the relational DuckDB schema (`data/processed/quantour.duckdb`), canonical units, reporting scopes, comparability rules, analytical SQL views, and provenance fields used across Quantour.

## 1. Relational Schema Overview

```
industries (1) ──< companies (N) ──< observations (N) >── sources (1)
     │                                       │
     └──────────< metrics (N) ───────────────┤
                                             │
                 reporting_periods (1) ──────┘
```

All tables use explicit primary keys and foreign keys. Re-runs execute FK-safe idempotent upserts (`INSERT` new keys + `UPDATE` non-key payload columns) so parent dimension updates never break child referential integrity.

---

## 2. Table Definitions

### 2.1 `industries`
Registry of industry verticals supported by Quantour.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `industry_id` | `VARCHAR` | `PRIMARY KEY` | Canonical vertical identifier (e.g., `telecom`; planned: `banking`, `it_services`, `retail`). |
| `industry_name` | `VARCHAR` | `NOT NULL` | Display name of the industry vertical. |
| `description` | `VARCHAR` | | Scope and coverage summary for the industry. |
| `default_currency` | `VARCHAR` | `NOT NULL` | ISO-4217 base currency (e.g., `INR`). |
| `created_at` | `TIMESTAMP` | `NOT NULL` | UTC timestamp when the industry record was initialized/updated. |

### 2.2 `companies`
Entities benchmarked within an industry.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `company_id` | `VARCHAR` | `PRIMARY KEY` | Canonical slug (`jio`, `airtel`, `vi`). |
| `industry_id` | `VARCHAR` | `NOT NULL, FK -> industries` | Parent industry vertical. |
| `company_name` | `VARCHAR` | `NOT NULL` | Short common name (`Reliance Jio`, `Bharti Airtel`, `Vodafone Idea`). |
| `legal_entity_name` | `VARCHAR` | `NOT NULL` | Registered legal reporting entity name. |
| `ticker` | `VARCHAR` | | Primary exchange symbol (`BHARTIARTL.NS`, `IDEA.NS`, `RELIANCE.NS`). |
| `exchange` | `VARCHAR` | | Listing exchange(s) (`NSE/BSE`). |
| `parent_company` | `VARCHAR` | | Ultimate parent entity if reporting via parent filings. |
| `reporting_fiscal_start_month` | `INTEGER` | `NOT NULL` | Starting month of fiscal year (`4` for Indian April–March FY). |
| `default_reporting_scope` | `VARCHAR` | `NOT NULL` | Company's primary operational scope (`india_mobile`, `digital_services_jpl`, `consolidated_india`). |

### 2.3 `reporting_periods`
Standardized quarterly calendar aligned to Indian fiscal quarters (`April–March`).

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `period_id` | `VARCHAR` | `PRIMARY KEY` | Canonical calendar quarter (`2025-Q2` through `2026-Q3`). |
| `fiscal_period_code` | `VARCHAR` | `NOT NULL` | Indian fiscal quarter code (`Q1_FY26` through `Q2_FY27`). |
| `fiscal_year` | `VARCHAR` | `NOT NULL` | Indian fiscal year (`FY26`, `FY27`). |
| `period_label` | `VARCHAR` | `NOT NULL` | Human-readable label (`Apr-Jun 2025 (Q1 FY26)`). |
| `period_start_date` | `DATE` | `NOT NULL` | Quarter start date. |
| `period_end_date` | `DATE` | `NOT NULL` | Quarter end date (`2025-06-30` to `2026-09-30`). |
| `duration_days` | `INTEGER` | `NOT NULL` | Exact calendar days in quarter (`90`, `91`, or `92`). |

### 2.4 `metrics`
Canonical metric definitions, units, aggregation behavior, and validation bounds.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `metric_id` | `VARCHAR` | `PRIMARY KEY` | Metric slug (`revenue`, `ebitda`, `ebitda_margin`, `capex`, `arpu`, `subscribers`, `market_share`). |
| `industry_id` | `VARCHAR` | `NOT NULL, FK -> industries` | Parent industry vertical. |
| `metric_name` | `VARCHAR` | `NOT NULL` | Human-readable metric title. |
| `category` | `VARCHAR` | `NOT NULL` | `financial`, `operational`, or `regulatory_market`. |
| `canonical_unit` | `VARCHAR` | `NOT NULL` | Target standardized unit (`INR_CRORE`, `PERCENT`, `INR_PER_USER_MONTH`, `MILLION_SUBSCRIBERS`). |
| `aggregation_method` | `VARCHAR` | `NOT NULL` | `flow_sum`, `point_in_time`, `ratio`, or `share_percent`. |
| `comparability_notes` | `VARCHAR` | `NOT NULL` | Domain rules explaining cross-company alignment constraints. |
| `expected_min` | `DOUBLE` | | Lower bound sanity check threshold. |
| `expected_max` | `DOUBLE` | | Upper bound sanity check threshold. |

### 2.5 `sources`
Auditable manifest and download state of all primary corporate and regulatory documents.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `source_id` | `VARCHAR` | `PRIMARY KEY` | Deterministic source identifier (e.g., `airtel_ir_pack_2025_q2`). |
| `industry_id` | `VARCHAR` | `NOT NULL, FK -> industries` | Industry vertical. |
| `company_id` | `VARCHAR` | `FK -> companies` | Target company, or `NULL` for sector-wide regulator reports (TRAI). |
| `period_id` | `VARCHAR` | `NOT NULL, FK -> reporting_periods` | Primary reporting quarter covered. |
| `source_type` | `VARCHAR` | `NOT NULL` | `investor_presentation`, `quarterly_report`, `media_release`, `financial_results`, `regulator_report`, `regulator_press_release`. |
| `publisher` | `VARCHAR` | `NOT NULL` | Issuing institution. |
| `title` | `VARCHAR` | `NOT NULL` | Official document title. |
| `document_url` | `VARCHAR` | | Direct PDF URL (`NULL` only when `expected_status='not_published'`). |
| `landing_page_url` | `VARCHAR` | `NOT NULL` | Official IR or regulator portal page where link was discovered. |
| `publication_date` | `DATE` | | Official release/filing date (`YYYY-MM-DD`). |
| `expected_status` | `VARCHAR` | `NOT NULL` | `available`, `not_published`, or `restricted`. |
| `download_status` | `VARCHAR` | `NOT NULL` | Runtime status: `downloaded`, `cached`, `failed`, `blocked`, `not_published`, or `pending`. |
| `http_status` | `INTEGER` | | Observed HTTP status code (e.g., `200`). |
| `local_path` | `VARCHAR` | | Local preserved PDF path under `data/raw/`. |
| `sha256_checksum` | `VARCHAR` | | SHA-256 integrity hash of the raw PDF. |
| `file_size_bytes` | `BIGINT` | | Raw file byte length. |
| `page_count` | `INTEGER` | | Total PDF page count verified by PyMuPDF. |
| `downloaded_at` | `TIMESTAMP` | | File acquisition/verification timestamp. |
| `notes` | `VARCHAR` | | Coverage remarks, access restriction details, or cross-reference notes. |

### 2.6 `observations`
Fact table containing unit-normalized, scope-tagged, evidence-backed observations.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `observation_id` | `VARCHAR` | `PRIMARY KEY` | Deterministic hash key from `(company_id, period_id, metric_id, reporting_scope, source_id)`. |
| `industry_id` | `VARCHAR` | `NOT NULL, FK -> industries` | Parent industry vertical. |
| `company_id` | `VARCHAR` | `NOT NULL, FK -> companies` | Benchmarked company (`jio`, `airtel`, `vi`). |
| `period_id` | `VARCHAR` | `NOT NULL, FK -> reporting_periods` | Reporting quarter (`2025-Q2`..`2026-Q3`). |
| `metric_id` | `VARCHAR` | `NOT NULL, FK -> metrics` | Canonical metric identifier. |
| `source_id` | `VARCHAR` | `NOT NULL, FK -> sources` | Evidence document (`sources.source_id`). |
| `raw_value` | `VARCHAR` | | Verbatim value printed in source document (`NULL` if missing). |
| `raw_unit` | `VARCHAR` | | Original source unit (`INR_MILLION`, `INR_BILLION`, `INR_CRORE`, `THOUSAND_SUBSCRIBERS`, etc.). |
| `canonical_value` | `DOUBLE` | | Standardized numeric value in `canonical_unit`. Strictly `NULL` for missing disclosures. |
| `canonical_unit` | `VARCHAR` | `NOT NULL` | Standardized target unit matching `metrics.canonical_unit`. |
| `reporting_scope` | `VARCHAR` | `NOT NULL` | Exact perimeter (`india_mobile`, `consolidated_group`, `digital_services_jpl`, `rjil_standalone`, `consolidated_india`, `cash_ebitda_pre_indas116`, `trai_wireless_total`). |
| `scope_group` | `VARCHAR` | `NOT NULL` | Comparability bucket preventing accidental cross-perimeter mixing. |
| `accounting_standard` | `VARCHAR` | `NOT NULL` | `Ind AS 116`, `Pre-Ind AS 116`, `Operational KPI`, `TRAI Regulatory (Mobile + FWA)`, or `Not Disclosed`. |
| `extraction_method` | `VARCHAR` | `NOT NULL` | `automated_pdf_text`, `manual_verified_from_pdf`, or `missing_disclosed_gap`. |
| `source_page_number` | `INTEGER` | | 1-indexed PDF page number (`NULL` only when `review_status='missing'`). |
| `evidence_snippet` | `VARCHAR` | | Verbatim row/prose snippet from the cited PDF page. |
| `confidence_score` | `DOUBLE` | `NOT NULL` | Extraction confidence (`0.0` to `1.0`). |
| `review_status` | `VARCHAR` | `NOT NULL` | `verified`, `needs_review`, or `missing`. |
| `review_reason` | `VARCHAR` | | Explanation for review flags, manual recovery, restatements, or missingness. |
| `ingested_at` | `TIMESTAMP` | `NOT NULL` | Ingestion timestamp. |
| `null_reason_type` | `VARCHAR` | | Semantic state: `NULL` (non-zero value), `zero`, `unknown_not_disclosed`, or `not_applicable`. |
| `transformation_factor` | `DOUBLE` | | Exact scale multiplier applied from `raw_unit` to `canonical_unit` (e.g., `0.1`, `100.0`, `1.0`). |
| `transformation_note` | `VARCHAR` | | Human-readable transformation metadata (e.g., `scaled INR_MILLION -> INR_CRORE (x0.1)`). |
| `validation_status` | `VARCHAR` | `NOT NULL` | Partition state: `valid`, `quarantined`, `missing`, or `pending`. |

### 2.7 `validation_issues`
Persistent audit log generated by `quantour.core.validation.validate_observations` and `deduplicate_and_reconcile`.

| Column | DuckDB Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `issue_seq` | `INTEGER` | `PRIMARY KEY` | Sequential issue number for the latest validation run. |
| `run_timestamp` | `TIMESTAMP` | `NOT NULL` | Validation execution timestamp. |
| `rule_id` | `VARCHAR` | `NOT NULL` | Validation rule code (e.g., `VAL_CONFLICTING_SOURCES`, `VAL_NEEDS_MANUAL_REVIEW`, `VAL_MISSING_DISCLOSURE`). |
| `severity` | `VARCHAR` | `NOT NULL` | `ERROR`, `WARNING`, or `INFO`. |
| `category` | `VARCHAR` | `NOT NULL` | `schema`, `foreign_key`, `type`, `duplicate`, `missing`, `unit`, `scope`, `provenance`, `bounds`, or `review`. |
| `entity_ref` | `VARCHAR` | `NOT NULL` | Observation ID, metric ID, or composite key affected. |
| `message` | `VARCHAR` | `NOT NULL` | Human-readable diagnostic summary. |
| `details_json` | `VARCHAR` | `NOT NULL` | JSON payload with structured diagnostic fields. |

### 2.8 Analytical Views
- **`v_observation_audit`**: Joins `observations` with `companies`, `reporting_periods`, `metrics`, and `sources` for complete lineage and transformation metadata inspection.
- **`v_valid_observations`**: Clean analytical slice (`validation_status = 'valid' AND canonical_value IS NOT NULL`) used for benchmarking and EDA.
- **`v_quarantined_observations`**: Quarantined rows (`validation_status = 'quarantined'`) holding `needs_review` structural breaks and superseded cross-filing restatements.
- **`v_missing_observations`**: Preserved SQL `NULL` rows (`validation_status = 'missing'`) distinguishing `unknown_not_disclosed` from `not_applicable`.
- **`v_source_coverage`**: Summarizes manifest status, publication date, checksum, page count, and local artifact path per entity and quarter.
- **`v_analytics_observations` (Phase 3)**: Enriches `v_valid_observations` with `default_currency`, `aggregation_method`, `metric_category`, calendar bounds, `fiscal_year`, chronological `period_seq`, `publisher`, `publication_date`, `sha256_checksum`, and `landing_page_url`.
- **`v_kpi_timeseries` (Phase 3)**: Calendar-scaffolded time series (`DENSE_RANK` + `CROSS JOIN` + `LAG`) providing strictly adjacent `qoq_diff`, `qoq_pct`, `yoy_diff`, `yoy_pct`, contiguous `rolling_4q_avg`, and base-100 `indexed_value`.
- **`v_peer_benchmarks` (Phase 3)**: Scope- and unit-isolated peer windows computing `peer_count`, `peer_rank` (`RANK`), `peer_dense_rank` (`DENSE_RANK`), `peer_mean`, `peer_min`, `peer_max`, and `delta_vs_peer_mean` / `pct_vs_peer_mean`.
- **`v_comparable_peer_groups` (Phase 3)**: Summarizes valid quarter counts, start/end period coverage, and distinct peer counts per `(industry_id, scope_group, metric_id, canonical_unit, default_currency, aggregation_method)`.
- **`v_source_provenance` (Phase 3)**: Joins `sources`, `industries`, `reporting_periods`, and `companies` with `observations` status tallies (`valid_count`, `quarantined_count`, `missing_count`).
- **`v_data_coverage_gaps` (Phase 3)**: Full `(company, active scope) × metric × quarter` matrix classifying every expected cell as `valid`, `quarantined`, `missing_not_applicable`, `missing_unknown_not_disclosed`, or `unrecorded_gap`.

---

## 3. Canonical Units & Conversions (`quantour/core/normalization.py`)

| Canonical Unit | Used For | Accepted Raw Units & Conversion Multipliers |
| :--- | :--- | :--- |
| `INR_CRORE` | `revenue`, `ebitda`, `capex` | `INR_CRORE` (`×1.0`), `INR_MILLION` (`×0.1`), `INR_BILLION` (`×100.0`), `INR_LAKH` (`×0.01`), `INR` (`×1e-7`) |
| `MILLION_SUBSCRIBERS` | `subscribers` | `MILLION_SUBSCRIBERS` (`×1.0`), `CRORE_SUBSCRIBERS` (`×10.0`), `LAKH_SUBSCRIBERS` (`×0.1`), `THOUSAND_SUBSCRIBERS` (`×0.001`), `SUBSCRIBERS` (`×1e-6`) |
| `PERCENT` | `ebitda_margin`, `market_share` | `PERCENT` (`×1.0`), `RATIO` (`×100.0`) |
| `INR_PER_USER_MONTH` | `arpu` | `INR_PER_USER_MONTH` (`×1.0`) |

---

## 4. Reporting Scopes & Comparability Rules

**Strict Rule:** Never aggregate or compare observations side-by-side across distinct `scope_group` values. Use `quantour.core.validation.assert_comparable_selection()` or filter SQL queries by `scope_group`.

| `scope_group` | Included `reporting_scope`(s) | Entities Covered | Analytical Meaning & Caveats |
| :--- | :--- | :--- | :--- |
| `india_operator_reported` | `india_mobile` (Airtel), `rjil_standalone` (Jio), `consolidated_india` (Vi) | Airtel, Jio (RJIL), Vi | Closest company-reported India telecom operating perimeter under Ind AS 116. Note: Airtel `india_mobile` excludes Homes/DTH/Enterprise, whereas Vi `consolidated_india` is ~99% mobility + minor enterprise, and Jio `rjil_standalone` omits Q1 FY26 in the Q2 FY27 presentation trend chart. |
| `jpl_digital_consolidated` | `digital_services_jpl` | Jio | Jio Platforms Limited consolidated perimeter (RJIL connectivity + digital apps/cloud). Revenue from Operations is net of GST (`₹40,475 Cr` vs Gross Revenue `₹47,485 Cr` in Q2 FY27). |
| `airtel_consolidated_group` | `consolidated_group` | Airtel | Global Bharti Airtel Group including India, Airtel Africa, Enterprise, DTH, and Indus Towers consolidation. **Incompatible** with India-only peers. |
| `pre_indas116_cash` | `cash_ebitda_pre_indas116` | Vi | Vodafone Idea Cash EBITDA after deducting lease rentals (pre-Ind AS 116 basis). **Incompatible** with post-Ind AS 116 reported EBITDA. |
| `trai_regulatory_wireless` | `trai_wireless_total` | Airtel, Jio, Vi | Official TRAI Wireless (Mobile + 5G FWA + UBR FWA) subscriber counts and market shares. Note structural break in `2025-Q4` (Dec 2025) when Airtel consolidated M2M SIMs into TRAI wireless figures. |

---

## 5. Isolated Local Market Intelligence Schema (`data/provider_cache/market_intelligence.duckdb`)

Managed by [`quantour/market/storage.py`](../quantour/market/storage.py) (`MarketStore`), completely separate from `data/processed/quantour.duckdb` (`914` audited observations). Supports DuckDB-native Parquet snapshots (`COPY ... TO ... (FORMAT PARQUET)`) in `data/provider_cache/market_parquet/`.

| Table | Primary Key | Purpose |
| :--- | :--- | :--- |
| `market_instruments` | `instrument_id` (`symbol` UNIQUE) | Registry snapshot for 41 verified market instruments, exchange calendars, and optional `related_company_id` links (`null` for market-only instruments). |
| `market_quotes` | `symbol` | Latest normalized Yahoo Finance quote fields (price, OHLC, 52W, volume, market cap, optional valuation metadata, freshness & session state, JSON payload). |
| `market_ticks` | `(symbol, timestamp_utc, price)` | Bounded deduplicated streaming WebSocket ticks (`day_volume`, `last_size`, `exchange`, `received_at_utc`). |
| `market_candles` | `(symbol, interval, timestamp_utc, is_provisional)` | Finalized OHLCV bars (`1m..1mo`) + isolated unfinished streaming bars (`is_provisional=TRUE`), preserving both raw `close` and `adj_close`. |
| `market_provider_status` | `(symbol, interval)` | Watermarks (`earliest_bar_utc`, `latest_bar_utc`, `bar_count`, `provisional_bar_count`), quote/tick timestamps, rate-limit backoffs, and errors. |
| `market_acquisition_runs` | `run_id` | Operational audit ledger across `quote_refresh`, `history_backfill`, `snapshot`, `stream_flush`, and `parquet_export`. |
| `market_data_quality_events` | `event_id` | Non-destructive anomaly flags (`ohlc_bounds_violation`, `duplicate_timestamp`, `missing_intraday_bars`, `stale_open_session_quote`, `potential_split_discontinuity`, etc.). |
| `market_watchlists` | `watchlist_id` | Local user watchlist customizations (`symbols_json`). |
