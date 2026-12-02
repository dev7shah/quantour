# Quantour Phase 3 — Architecture, SQL Clause-by-Clause Walkthrough, Exercises & Interview Prep

This guide explains **every major Phase 3 component**, how the analytical SQL queries work clause by clause, why key architectural choices were made, what edge cases are guarded, and provides hands-on exercises and interview questions tailored to Data Analyst, Data Engineering, and Business Intelligence roles (such as Twimbit and S&P Global).

---

## 1. Beginner-Friendly Component Overview

Phase 3 turns the validated warehouse from Phases 1–2 (`data/processed/quantour.duckdb`) into an analytical platform while keeping raw documents and ingestion pipelines untouched:

1. **Read-Only SQL Access Layer (`quantour/core/database.py` & `quantour/core/sql_queries.py`)**
   - Opens DuckDB strictly with `read_only=True` (`open_analytics_db()`) so no analytical script, notebook, CLI command, or future LLM/text-to-SQL consumer can ever `INSERT`, `UPDATE`, `DROP`, `COPY TO`, or modify schema.
   - Materializes **6 reusable analytical SQL views** (`v_analytics_observations`, `v_kpi_timeseries`, `v_peer_benchmarks`, `v_comparable_peer_groups`, `v_source_provenance`, `v_data_coverage_gaps`) during `initialize_schema()` on ingestion.
2. **Structured Schemas & Comparability Guards (`quantour/analytics/schemas.py` & `guards.py`)**
   - Every calculation returns a typed dataclass with `.to_dict()`, carrying `unit`, `currency`, `period`, `reporting_scope`, `scope_group`, `formula`, `sources`, `diagnostics`, and `limitations`.
   - Blocks comparisons across incompatible `scope_group`s, currencies, units, or non-additive operations (e.g., summing ARPU across peers or quarters).
3. **Generic Analytics Engine (`quantour/analytics/engine.py`)**
   - Industry-independent functions (`compute_growth_rates`, `compute_cagr`, `compute_moving_average`, `compute_indexed_trend`, `compute_peer_ranking`, `compute_peer_aggregate`, `compute_time_aggregate`, `compare_periods`, `compare_entities`, `detect_significant_changes`) that work identically for telecom today and banking/IT/retail tomorrow.
4. **Telecom Financial Models (`quantour/industries/telecom/analytics.py`)**
   - Domain-specific functions layered over the core engine: `benchmark_arpu`, `analyze_subscriber_growth`, `analyze_revenue_growth`, `analyze_ebitda_margin`, `compare_indas116_vs_cash_ebitda`, `analyze_capex_intensity`, `analyze_market_share`, `compute_hhi_concentration`, and `decompose_revenue_growth`.
5. **Deterministic Evidence-Backed Insight Generator (`quantour/intelligence/insights.py`)**
   - Rule-based analytical detectors (`generate_telecom_insights()`) producing reproducible, source-cited findings without an LLM or causal leaps, exposed via `quantour analyze` and `quantour insights`.

---

## 2. Representative SQL Queries Explained Clause by Clause

### 2.1 `v_kpi_timeseries`: Calendar-Scaffolded QoQ, YoY & Rolling 4Q Window Functions

```sql
WITH period_calendar AS (
    SELECT period_id, period_start_date,
           DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
    FROM reporting_periods
),
series_keys AS (
    SELECT DISTINCT industry_id, company_id, reporting_scope, scope_group, metric_id
    FROM v_analytics_observations
),
calendar_scaffold AS (
    SELECT sk.*, pc.period_id, pc.period_seq, ao.canonical_value
    FROM series_keys sk
    CROSS JOIN period_calendar pc
    LEFT JOIN v_analytics_observations ao
      ON sk.industry_id = ao.industry_id AND sk.company_id = ao.company_id
     AND sk.reporting_scope = ao.reporting_scope AND sk.scope_group = ao.scope_group
     AND sk.metric_id = ao.metric_id AND pc.period_id = ao.period_id
),
lagged AS (
    SELECT *,
           LAG(canonical_value, 1) OVER w AS prev_1q_value,
           LAG(canonical_value, 4) OVER w AS prev_4q_value,
           COUNT(canonical_value) OVER (
               PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
               ORDER BY period_seq ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
           ) AS _rolling_4q_count,
           AVG(canonical_value) OVER (
               PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
               ORDER BY period_seq ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
           ) AS _rolling_4q_avg_raw
    FROM calendar_scaffold
    WINDOW w AS (
        PARTITION BY industry_id, company_id, reporting_scope, scope_group, metric_id
        ORDER BY period_seq
    )
)
```

- **`WITH ... AS (...)` (Common Table Expressions / CTEs):** Breaks complex logic into readable named steps (`period_calendar` -> `series_keys` -> `calendar_scaffold` -> `lagged`).
- **`CROSS JOIN period_calendar` + `LEFT JOIN v_analytics_observations`:** *Crucial financial bug prevention!* If a company skips `2026-Q2` (e.g., Vi Capex), a naive `LAG(canonical_value, 1)` on raw non-null rows would compare `2026-Q3` against `2026-Q1`! Scaffolding every calendar quarter guarantees `LAG(..., 1)` always lands on `2026-Q2` (`NULL`) so QoQ stays `NULL`.
- **`DENSE_RANK() OVER (ORDER BY period_start_date)`:** Assigns sequential integers `1, 2, 3, 4, 5, 6` to quarters chronologically regardless of string sorting.
- **`WINDOW w AS (...)`:** Named window specification defining the grouping boundary (`PARTITION BY company, scope, metric`) and ordering (`ORDER BY period_seq`).
- **`ROWS BETWEEN 3 PRECEDING AND CURRENT ROW`:** Looks back across the 4 contiguous calendar rows; paired with `_rolling_4q_count = 4`, returns a rolling 4-quarter average **only** when all 4 contiguous quarters are present.

### 2.2 `v_peer_benchmarks`: Scope-Isolated Competition Rankings (`RANK` vs `DENSE_RANK`)

```sql
SELECT
    company_id, period_id, scope_group, reporting_scope, metric_id, canonical_value,
    RANK() OVER (
        PARTITION BY industry_id, period_id, scope_group, metric_id, canonical_unit
        ORDER BY canonical_value DESC
    ) AS peer_rank,
    DENSE_RANK() OVER (...) AS peer_dense_rank,
    canonical_value - AVG(canonical_value) OVER w_peer AS delta_vs_peer_mean
FROM v_analytics_observations
WINDOW w_peer AS (
    PARTITION BY industry_id, period_id, scope_group, metric_id, canonical_unit
);
```

- **`PARTITION BY ... scope_group, metric_id, canonical_unit`:** Physically isolates peers by `scope_group` and `canonical_unit` inside SQL so Airtel's `consolidated_group` never enters `india_operator_reported` rankings and Vi's `pre_indas116_cash` stays out of post-Ind AS 116 rankings.
- **`RANK()` vs `DENSE_RANK()`:** On tied values `[40, 30, 30, 20]`, `RANK()` yields `[1, 2, 2, 4]` (leaving gap for tie), whereas `DENSE_RANK()` yields `[1, 2, 2, 3]`.

### 2.3 `v_source_provenance`: Conditional Aggregations (`FILTER (WHERE ...)`)

```sql
SELECT
    source_id,
    COUNT(*) AS total_observations,
    COUNT(*) FILTER (WHERE validation_status = 'valid' AND canonical_value IS NOT NULL) AS valid_count,
    COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quarantined_count,
    COUNT(*) FILTER (WHERE validation_status = 'missing') AS missing_count
FROM observations
GROUP BY source_id;
```

- **`COUNT(*) FILTER (WHERE ...)`:** DuckDB/PostgreSQL SQL shorthand for conditional counting inside a single scan—cleaner and faster than `SUM(CASE WHEN ... THEN 1 ELSE 0 END)`.

---

## 3. Key Architectural Decisions & Rejected Alternatives

1. **Dual-Layer Read-Only SQL Protection (`validate_readonly_sql` + `duckdb.extract_statements` + `read_only=True`)**
   - *Rejected Alternative:* Regex keyword blocklist (`r"\b(DROP|DELETE)\b"`). Regex fails on legitimate string literals like `'DROP'`, function names like `REPLACE(...)`, or parser differentials like DuckDB C-escape strings (`E'\''; DROP TABLE ...`) and backtick comments. Combining a lexical quote/comment scanner with DuckDB's native C++ AST check (`duckdb.extract_statements`) eliminates parser differentials cleanly.
2. **Ordered View DDL Separation (`TABLES_DDL`, `PHASE12_VIEW_DDLS`, `PHASE3_VIEW_DDLS`)**
   - *Rejected Alternative:* Splitting a single big SQL string on `"CREATE OR REPLACE VIEW"`. Breaks whenever view queries contain nested formatting or `ALTER TABLE` schema migrations. Ordered tuples guarantee Phase 3 views compile deterministically after table upgrades.
3. **Partial-Market Bounded HHI vs. Re-Normalizing Covered Peers to 100%**
   - *Rejected Alternative:* Scaling Jio + Airtel + Vi shares (`~92.8%`) by $1 / 0.928$ to sum to `100%`. Re-normalizing fabricates market shares and overstates operator power; Quantour preserves TRAI's full-market denominator, reports bounded $[\text{HHI}_{\text{lower}}, \text{HHI}_{\text{upper}}]$, and blocks `2025-Q4` / `2026-Q3` until quarantined issues resolve.
4. **Same-Scope Gate for Revenue Decomposition**
   - *Rejected Alternative:* Borrowing JPL ARPU/subscribers to decompose RJIL standalone revenue. Mixing legal entities violates accounting alignment; Quantour blocks `rjil_standalone` (`insufficient_data`) and `airtel/consolidated_group` (`blocked`) cleanly while running exact decomposition on `india_mobile`, `consolidated_india`, and `digital_services_jpl` (with residual and scope caveats).
5. **Deterministic Insights Over LLMs in Phase 3**
   - *Rejected Alternative:* Prompting an LLM to summarize CSV tables. Deterministic threshold rules (`quantour/intelligence/insights.py`) guarantee `0` hallucinated figures, exact formula auditability, and 100% repeatable CI tests—creating a rock-solid foundation before any Phase 4 conversational/MCP layer.

---

## 4. Critical Edge Cases Handled

| Edge Case | Behavior in Quantour | Module / Guard |
| :--- | :--- | :--- |
| Zero prior-period value | Keeps `%` growth / CAGR `NULL`, preserves `abs_change`, emits `ZERO_DENOMINATOR` | `safe_pct_change`, `compute_cagr` |
| Negative base (`V_{t-1} < 0`) | Suppresses `%` growth (`NULL`) to prevent sign-inversion nonsense, emits `NEGATIVE_BASE` | `safe_pct_change`, `compute_indexed_trend` |
| Missing intermediate quarter | Scaffolds calendar grid; breaks adjacency so `2026-Q3 / 2026-Q1` QoQ & partial 4Q MA return `NULL` | `v_kpi_timeseries`, `compute_moving_average` |
| Fewer than 8 observations or less than 2 elapsed years | The six-quarter sample spans 1.25 years. Lowering only `min_periods` to 5 still returns `INSUFFICIENT_CAGR_HISTORY`. Setting both `min_periods=5` and `min_years=1.0` admits this sample. | `compute_cagr` |
| Summing non-additive KPIs | Blocks `time_sum` for `arpu`/`subscribers`/`ebitda_margin`; blocks `peer_sum` for `arpu`/`ebitda_margin` | `enforce_aggregation_rule` |
| Mixed scopes / currencies / units | Raises `ComparabilityError` before arithmetic | `validate_comparability` |
| Quarantined / low-coverage HHI | Blocks `2025-Q4` & `2026-Q3` (`QUARANTINED_DATA_EXCLUDED`, `INSUFFICIENT_COVERAGE`) | `compute_hhi_concentration` |

---

## 5. Practical Exercises You Can Do Independently

1. **SQL CTE + Window Challenge:** Using `execute_readonly_sql()`, write a SQL query on `v_analytics_observations` that calculates each operator's `2025-Q2 -> 2026-Q3` cumulative 6-quarter CAPEX sum (verifying why CAPEX is safe to sum while ARPU is not!).
2. **Weighted vs. Unweighted Sensitivity:** Call `compute_peer_aggregate(metric_id="ebitda_margin", period_id="2026-Q3", scope_group="india_operator_reported", weight_metric_id="revenue")` and compare the weighted margin (`56.78%`) vs. arithmetic mean (`53.67%`). Explain why high-margin Jio & Airtel pull the weighted sector margin higher.
3. **CAGR Horizon Experiment:** Run `compute_cagr(..., min_periods=8)` vs. `compute_cagr(..., min_periods=5, min_years=1.0)` on Airtel `india_mobile` vs. Vi `consolidated_india` revenues and inspect the attached `limitations`.
4. **Write Your Own Deterministic Insight Rule:** Add a helper rule in a scratch script that flags whenever `capex_intensity_pct` exceeds `ebitda_margin` QoQ or rises `>= +10 pp` YoY, checking Vi `2026-Q3` (`33.20%` vs `15.63%` in `2025-Q3`).

---

## 6. Interview Questions Grounded in Phase 3 (Twimbit & S&P Global)

1. **Revenue Decomposition & Residual Interpretation:** *"In our decomposition, Airtel India Mobile's model revenue accounts for ~99% of reported revenue while Jio Platforms accounts for ~89%. What business lines live inside that 11% residual, and why would borrowing JPL ARPU to decompose RJIL standalone revenue fail audit standards?"*
2. **HHI & Missing Denominators:** *"If your dataset only covers the top 3 telecom operators (~92.8% of TRAI wireless subscribers), why is dividing each share by 0.928 mathematically wrong for HHI, and how do lower/upper HHI bounds solve this cleanly?"*
3. **Additive vs. Non-Additive KPIs in BI & Text-to-SQL:** *"How should an analytical semantic layer or MCP tool stop an AI agent from running `SUM(arpu)` across four quarters or summing Post-Ind AS 116 and Pre-Ind AS 116 margins?"*
4. **Calendar Scaffolding in Window Functions:** *"What subtle financial bug occurs when you run `LAG(revenue, 1) OVER (PARTITION BY company ORDER BY period)` directly on an `observations` table that omits unreported quarters, and how do you fix it in SQL?"*
5. **SQL Sandbox Security:** *"Why did regex blacklists fail to secure read-only SQL execution in DuckDB, and how do lexical tokenization plus `duckdb.extract_statements` stop `E'...'` and backtick comment smuggling?"*
