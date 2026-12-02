# Quantour Phase 2 — Data Quality & Profiling Report

**Generated:** 2026-12-01 05:02 UTC  
**Database:** `data/processed/quantour.duckdb`  
**Industry Scope:** Indian Telecommunications (`jio`, `airtel`, `vi`, `trai`) across `2025-Q2`–`2026-Q3`

---

## 1. Executive Summary Counts

| Category | Count | Share of Total | Definition |
| :--- | ---: | ---: | :--- |
| **Total Observations Stored** | 212 | 100.0% | All valid, quarantined, and explicit missing rows in `observations` |
| **Valid Observations (`validation_status='valid'`)** | 186 | 87.7% | Clean, verified, provenance-complete numeric values in `v_valid_observations` |
| **Quarantined / Unresolved (`validation_status='quarantined'`)** | 10 | 4.7% | Flagged `needs_review` anomalies or superseded conflicting filings in `v_quarantined_observations` |
| **Missing / N/A (`validation_status='missing'`)** | 16 | 7.5% | Preserved SQL `NULL` disclosures in `v_missing_observations` |
| **Unverified / Review-Flagged (`review_status='needs_review'`)** | 8 | 3.8% | Structural breaks or multi-annexure sums awaiting analyst confirmation |
| **Schema / FK / Range Validation Errors (`ERROR`)** | 0 | — | Critical integrity failures |
| **Validation Warnings (`WARNING`)** | 10 | — | Quarantined review flags & resolved cross-filing restatements |
| **Informational Audit Notices (`INFO`)** | 22 | — | Explicit missing disclosures & multi-scope guard alerts |

---

## 2. Value State Breakdown (Zero vs. Unknown vs. Not Applicable)

| value_state | count |
| --- | --- |
| non_zero_present | 196 |
| explicit_zero | 0 |
| unknown_not_disclosed | 10 |
| not_applicable | 6 |
| unclassified_null | 0 |

---

## 3. Completeness by Company & Metric (Non-Null Quarters / 6 Expected)

| company_id | metric_id | covered_quarters | expected_quarters | completeness_pct | scopes_present |
| --- | --- | --- | --- | --- | --- |
| jio | revenue | 6 | 6 | 100.0 | digital_services_jpl, rjil_standalone |
| jio | ebitda | 6 | 6 | 100.0 | digital_services_jpl, rjil_standalone |
| jio | ebitda_margin | 6 | 6 | 100.0 | digital_services_jpl, rjil_standalone |
| jio | capex | 0 | 6 | 0.0 | none |
| jio | arpu | 6 | 6 | 100.0 | digital_services_jpl |
| jio | subscribers | 6 | 6 | 100.0 | digital_services_jpl, trai_wireless_total |
| jio | market_share | 6 | 6 | 100.0 | trai_wireless_total |
| airtel | revenue | 6 | 6 | 100.0 | consolidated_group, india_mobile |
| airtel | ebitda | 6 | 6 | 100.0 | consolidated_group, india_mobile |
| airtel | ebitda_margin | 6 | 6 | 100.0 | consolidated_group, india_mobile |
| airtel | capex | 6 | 6 | 100.0 | consolidated_group, india_mobile |
| airtel | arpu | 6 | 6 | 100.0 | india_mobile |
| airtel | subscribers | 6 | 6 | 100.0 | consolidated_group, india_mobile, trai_wireless_total |
| airtel | market_share | 6 | 6 | 100.0 | trai_wireless_total |
| vi | revenue | 6 | 6 | 100.0 | consolidated_india |
| vi | ebitda | 6 | 6 | 100.0 | cash_ebitda_pre_indas116, consolidated_india |
| vi | ebitda_margin | 6 | 6 | 100.0 | cash_ebitda_pre_indas116, consolidated_india |
| vi | capex | 5 | 6 | 83.3 | consolidated_india |
| vi | arpu | 6 | 6 | 100.0 | consolidated_india |
| vi | subscribers | 6 | 6 | 100.0 | consolidated_india, trai_wireless_total |
| vi | market_share | 6 | 6 | 100.0 | trai_wireless_total |

---

## 4. Source Lineage & Provenance Completeness (Non-Null Observations)

| provenance_field | present_count | total_non_null | completeness_pct |
| --- | --- | --- | --- |
| has_source_id | 196 | 196 | 100.0 |
| has_valid_page_number | 196 | 196 | 100.0 |
| has_raw_value | 196 | 196 | 100.0 |
| has_evidence_snippet | 196 | 196 | 100.0 |
| has_source_url | 196 | 196 | 100.0 |
| has_sha256_checksum | 196 | 196 | 100.0 |

---

## 5. Duplicate Records & Cross-Document Conflicts

- **Observation IDs repeated during extraction:** `0`
- **Multi-source canonical key collisions `(company, period, metric, scope)`:** `2`

| company_id | period_id | metric_id | reporting_scope | record_count | distinct_non_null_values | sources | values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| vi | 2025-Q4 | ebitda | consolidated_india | 2 | 2 | vi_bse_qr_2026_q3, vi_qr_2025_q4 | 4816.0, 4818.0 |
| vi | 2025-Q4 | ebitda_margin | consolidated_india | 2 | 2 | vi_bse_qr_2026_q3, vi_qr_2025_q4 | 42.6, 42.5 |

---

## 6. Quarantined & Unresolved Observations (`v_quarantined_observations`)

These rows remain auditable in `observations` and `data/processed/telecom_quarantined_observations.csv`, but are excluded from `v_valid_observations` and default EDA comparisons unless explicitly requested:

| company_id | period_id | metric_id | reporting_scope | canonical_value | source_id | review_status | review_reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| airtel | 2025-Q4 | market_share | trai_wireless_total | 37.06 | trai_qpir_2025_q4 | needs_review | Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation. |
| airtel | 2025-Q4 | subscribers | trai_wireless_total | 466.46 | trai_qpir_2025_q4 | needs_review | Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation. |
| airtel | 2026-Q3 | market_share | trai_wireless_total | 37.78 | trai_sub_pr_2026_q3 | needs_review | Calculated market share pending Q2 FY27 QPIR. |
| airtel | 2026-Q3 | subscribers | trai_wireless_total | 498.38 | trai_sub_pr_2026_q3 | needs_review | Annexure totals pending Q2 FY27 QPIR. |
| jio | 2026-Q3 | market_share | trai_wireless_total | 39.89 | trai_sub_pr_2026_q3 | needs_review | Calculated market share pending Q2 FY27 QPIR. |
| jio | 2026-Q3 | subscribers | trai_wireless_total | 526.25 | trai_sub_pr_2026_q3 | needs_review | Annexure totals pending Q2 FY27 QPIR. |
| vi | 2025-Q4 | ebitda | consolidated_india | 4816.0 | vi_qr_2025_q4 | verified | Superseded by authoritative restatement in vi_bse_qr_2026_q3 (4816.0 -> 4818.0) |
| vi | 2025-Q4 | ebitda_margin | consolidated_india | 42.5 | vi_qr_2025_q4 | verified | Superseded by authoritative restatement in vi_bse_qr_2026_q3 (42.5 -> 42.6) |
| vi | 2026-Q3 | market_share | trai_wireless_total | 15.17 | trai_sub_pr_2026_q3 | needs_review | Calculated market share pending Q2 FY27 QPIR. |
| vi | 2026-Q3 | subscribers | trai_wireless_total | 200.12 | trai_sub_pr_2026_q3 | needs_review | Annexure totals pending Q2 FY27 QPIR. |

---

## 7. Explicit Missing & Structurally N/A Disclosures (`v_missing_observations`)

| company_id | period_id | metric_id | reporting_scope | null_reason_type | review_reason |
| --- | --- | --- | --- | --- | --- |
| airtel | 2025-Q2 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| airtel | 2025-Q3 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| airtel | 2025-Q4 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| airtel | 2026-Q1 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| airtel | 2026-Q2 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| airtel | 2026-Q3 | arpu | consolidated_group | not_applicable | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. |
| jio | 2025-Q2 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| jio | 2025-Q3 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| jio | 2025-Q4 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| jio | 2025-Q4 | ebitda_margin | rjil_standalone | unknown_not_disclosed | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. |
| jio | 2026-Q1 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| jio | 2026-Q1 | ebitda_margin | rjil_standalone | unknown_not_disclosed | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. |
| jio | 2026-Q2 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| jio | 2026-Q2 | ebitda_margin | rjil_standalone | unknown_not_disclosed | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. |
| jio | 2026-Q3 | capex | digital_services_jpl | unknown_not_disclosed | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). |
| vi | 2026-Q2 | capex | consolidated_india | unknown_not_disclosed | Primary BSE Reg 33 filing omits Capex; Q1 FY27 standalone Quarterly Report PDF is not statically exposed on portal. |

---

## 8. Scope Consistency & Comparability Limitations

1. **Company Perimeter Differences:** Never compare `airtel_consolidated_group` (global India + Africa + Indus Towers) directly against `india_operator_reported` (`india_mobile` / `vi` `consolidated_india` / `jio` `rjil_standalone`), or `jpl_digital_consolidated` against pure-play telecom EBITDA without accounting for digital platform revenue.
2. **Ind AS 116 Lease Accounting:** Vodafone Idea reports both post-Ind AS 116 EBITDA (`india_operator_reported`) and Cash EBITDA excluding lease rentals (`pre_indas116_cash`). Mixing these scopes understates/overstates EBITDA margin by ~20 percentage points.
3. **TRAI Structural Break (`2025-Q4`):** Bharti Airtel's Dec 2025 TRAI wireless subscriber base reflects M2M cellular connection consolidation (`+71.72M` QoQ); quarantined for analyst adjustment prior to QoQ share modeling.
4. **TRAI Q2 FY27 Pending QPIR (`2026-Q3`):** Sep 2026 subscriber shares are derived from `PR No. 140/2026` Annexures II+V+VI and remain quarantined until TRAI releases the official Q2 FY27 Performance Indicators Report.
5. **Small Sample Horizon (`n = 6` quarters):** Only 5 QoQ transitions and 2 YoY comparisons (`2026-Q2`, `2026-Q3`) exist in Phase 1 data; statistical correlations must be treated as descriptive, not causal.

### Active Metric × Scope Matrix

| metric_id | reporting_scope | scope_group | canonical_unit | accounting_standard | total_rows | non_null_rows |
| --- | --- | --- | --- | --- | --- | --- |
| arpu | consolidated_group | airtel_consolidated_group | INR_PER_USER_MONTH | Not Applicable | 6 | 0 |
| arpu | consolidated_india | india_operator_reported | INR_PER_USER_MONTH | Operational KPI | 6 | 6 |
| arpu | india_mobile | india_operator_reported | INR_PER_USER_MONTH | Operational KPI | 6 | 6 |
| arpu | digital_services_jpl | jpl_digital_consolidated | INR_PER_USER_MONTH | Operational KPI | 6 | 6 |
| capex | consolidated_group | airtel_consolidated_group | INR_CRORE | Ind AS 116 | 6 | 6 |
| capex | consolidated_india | india_operator_reported | INR_CRORE | Ind AS 116 | 5 | 5 |
| capex | consolidated_india | india_operator_reported | INR_CRORE | Not Disclosed | 1 | 0 |
| capex | india_mobile | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| capex | digital_services_jpl | jpl_digital_consolidated | INR_CRORE | Not Disclosed | 6 | 0 |
| ebitda | consolidated_group | airtel_consolidated_group | INR_CRORE | Ind AS 116 | 6 | 6 |
| ebitda | consolidated_india | india_operator_reported | INR_CRORE | Ind AS 116 | 7 | 7 |
| ebitda | india_mobile | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| ebitda | rjil_standalone | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| ebitda | digital_services_jpl | jpl_digital_consolidated | INR_CRORE | Ind AS 116 | 6 | 6 |
| ebitda | cash_ebitda_pre_indas116 | pre_indas116_cash | INR_CRORE | Pre-Ind AS 116 | 6 | 6 |
| ebitda_margin | consolidated_group | airtel_consolidated_group | PERCENT | Ind AS 116 | 6 | 6 |
| ebitda_margin | consolidated_india | india_operator_reported | PERCENT | Ind AS 116 | 7 | 7 |
| ebitda_margin | india_mobile | india_operator_reported | PERCENT | Ind AS 116 | 6 | 6 |
| ebitda_margin | rjil_standalone | india_operator_reported | PERCENT | Ind AS 116 | 3 | 3 |
| ebitda_margin | rjil_standalone | india_operator_reported | PERCENT | Not Disclosed | 3 | 0 |
| ebitda_margin | digital_services_jpl | jpl_digital_consolidated | PERCENT | Ind AS 116 | 6 | 6 |
| ebitda_margin | cash_ebitda_pre_indas116 | pre_indas116_cash | PERCENT | Pre-Ind AS 116 | 6 | 6 |
| market_share | trai_wireless_total | trai_regulatory_wireless | PERCENT | TRAI Regulatory (Mobile + FWA) | 18 | 18 |
| revenue | consolidated_group | airtel_consolidated_group | INR_CRORE | Ind AS 116 | 6 | 6 |
| revenue | consolidated_india | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| revenue | india_mobile | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| revenue | rjil_standalone | india_operator_reported | INR_CRORE | Ind AS 116 | 6 | 6 |
| revenue | digital_services_jpl | jpl_digital_consolidated | INR_CRORE | Ind AS 116 | 6 | 6 |
| subscribers | consolidated_group | airtel_consolidated_group | MILLION_SUBSCRIBERS | Ind AS 116 | 6 | 6 |
| subscribers | consolidated_india | india_operator_reported | MILLION_SUBSCRIBERS | Operational KPI | 6 | 6 |
| subscribers | india_mobile | india_operator_reported | MILLION_SUBSCRIBERS | Operational KPI | 6 | 6 |
| subscribers | digital_services_jpl | jpl_digital_consolidated | MILLION_SUBSCRIBERS | Operational KPI | 6 | 6 |
| subscribers | trai_wireless_total | trai_regulatory_wireless | MILLION_SUBSCRIBERS | TRAI Regulatory (Mobile + FWA) | 18 | 18 |

### Scope-Isolated Descriptive Distributions

| metric_id | scope_group | canonical_unit | count | mean | std | min | q25 | median | q75 | max | iqr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| arpu | india_operator_reported | INR_PER_USER_MONTH | 12 | 223.58 | 38.24 | 177.0 | 189.0 | 224.0 | 257.5 | 271.0 | 68.5 |
| arpu | jpl_digital_consolidated | INR_PER_USER_MONTH | 6 | 213.72 | 3.44 | 208.8 | 211.97 | 213.85 | 215.2 | 218.8 | 3.22 |
| capex | airtel_consolidated_group | INR_CRORE | 6 | 12229.1 | 2547.29 | 8307.0 | 11468.45 | 12126.85 | 13156.2 | 16065.6 | 1687.75 |
| capex | india_operator_reported | INR_CRORE | 11 | 3587.36 | 1490.59 | 1750.0 | 2367.0 | 3599.9 | 4337.6 | 6968.7 | 1970.6 |
| ebitda | airtel_consolidated_group | INR_CRORE | 6 | 31684.28 | 2538.14 | 28166.8 | 30225.15 | 31590.9 | 33208.5 | 35239.5 | 2983.35 |
| ebitda | india_operator_reported | INR_CRORE | 19 | 13230.49 | 6654.42 | 4612.1 | 4935.0 | 17301.0 | 18297.55 | 20505.0 | 13362.55 |
| ebitda | jpl_digital_consolidated | INR_CRORE | 6 | 19833.17 | 1387.41 | 18135.0 | 18893.5 | 19681.5 | 20663.75 | 21879.0 | 1770.25 |
| ebitda | pre_indas116_cash | INR_CRORE | 6 | 2364.98 | 128.35 | 2181.0 | 2273.93 | 2395.0 | 2464.25 | 2498.0 | 190.32 |
| ebitda_margin | airtel_consolidated_group | PERCENT | 6 | 57.52 | 0.37 | 56.9 | 57.4 | 57.55 | 57.77 | 57.9 | 0.38 |
| ebitda_margin | india_operator_reported | PERCENT | 16 | 51.86 | 8.73 | 41.8 | 42.58 | 56.05 | 60.35 | 61.0 | 17.77 |
| ebitda_margin | jpl_digital_consolidated | PERCENT | 6 | 52.5 | 1.0 | 51.6 | 51.8 | 52.1 | 53.07 | 54.1 | 1.27 |
| ebitda_margin | pre_indas116_cash | PERCENT | 6 | 20.73 | 0.66 | 19.8 | 20.28 | 20.9 | 21.15 | 21.5 | 0.87 |
| market_share | trai_regulatory_wireless | PERCENT | 18 | 30.86 | 11.0 | 15.17 | 17.22 | 37.3 | 39.76 | 41.64 | 22.53 |
| revenue | airtel_consolidated_group | INR_CRORE | 6 | 55064.9 | 4172.3 | 49462.6 | 52604.45 | 54682.4 | 57750.12 | 60877.5 | 5145.68 |
| revenue | india_operator_reported | INR_CRORE | 18 | 24483.48 | 9732.76 | 11022.5 | 11737.75 | 28741.05 | 31628.53 | 35307.0 | 19890.78 |
| revenue | jpl_digital_consolidated | INR_CRORE | 6 | 37755.5 | 1967.02 | 35032.0 | 36564.5 | 37760.5 | 38944.5 | 40475.0 | 2380.0 |
| subscribers | airtel_consolidated_group | MILLION_SUBSCRIBERS | 6 | 652.3 | 33.74 | 605.49 | 628.99 | 655.64 | 677.16 | 692.58 | 48.17 |
| subscribers | india_operator_reported | MILLION_SUBSCRIBERS | 12 | 282.51 | 91.92 | 192.8 | 194.07 | 280.25 | 369.72 | 377.22 | 175.64 |
| subscribers | jpl_digital_consolidated | MILLION_SUBSCRIBERS | 6 | 519.98 | 16.64 | 498.1 | 508.62 | 519.85 | 531.07 | 542.4 | 22.45 |
| subscribers | trai_regulatory_wireless | MILLION_SUBSCRIBERS | 18 | 386.48 | 139.69 | 198.48 | 203.16 | 473.97 | 496.85 | 526.25 | 293.69 |

---

## 9. Validation Rule Summary

| severity | category | rule_id | count |
| --- | --- | --- | --- |
| INFO | missing | VAL_MISSING_DISCLOSURE | 16 |
| INFO | scope | VAL_MULTI_SCOPE_METRIC_GUARD | 6 |
| WARNING | duplicate | VAL_CONFLICTING_SOURCES | 2 |
| WARNING | review | VAL_NEEDS_MANUAL_REVIEW | 8 |
