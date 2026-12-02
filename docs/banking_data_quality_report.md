# Quantour Phase 9 — Banking Data Quality & Profiling Report

**Generated:** 2026-12-02 19:24 UTC  
**Database:** `data/processed/quantour.duckdb`  
**Industry Scope:** Indian Private Sector Banking (`hdfc`, `icici`, `axis`) + RBI SCB Context (`rbi`) across `2025-Q2`–`2026-Q3`

---

## 1. Executive Summary Counts

| Category | Count | Share of Total | Definition |
| :--- | ---: | ---: | :--- |
| **Total Observations Stored** | 591 | 100.0% | All valid, quarantined, and explicit missing rows in `observations` |
| **Valid Observations (`validation_status='valid'`)** | 561 | 94.9% | Clean, verified, provenance-complete numeric values in `v_valid_observations` |
| **Quarantined / Unresolved (`validation_status='quarantined'`)** | 6 | 1.0% | Flagged `needs_review` anomalies or superseded conflicting filings in `v_quarantined_observations` |
| **Missing / N/A (`validation_status='missing'`)** | 24 | 4.1% | Preserved SQL `NULL` disclosures in `v_missing_observations` |
| **Unverified / Review-Flagged (`review_status='needs_review'`)** | 6 | 1.0% | Structural breaks or multi-annexure sums awaiting analyst confirmation |
| **Schema / FK / Range Validation Errors (`ERROR`)** | 0 | — | Critical integrity failures |
| **Validation Warnings (`WARNING`)** | 6 | — | Quarantined review flags & resolved cross-filing restatements |
| **Informational Audit Notices (`INFO`)** | 39 | — | Explicit missing disclosures & multi-scope guard alerts |

---

## 2. Value State Breakdown (Zero vs. Unknown vs. Not Applicable)

| value_state | count |
| --- | --- |
| non_zero_present | 567 |
| explicit_zero | 0 |
| unknown_not_disclosed | 6 |
| not_applicable | 18 |
| unclassified_null | 0 |

---

## 3. Completeness by Company & Metric (Non-Null Quarters / 6 Expected)

| company_id | metric_id | covered_quarters | expected_quarters | completeness_pct | scopes_present |
| --- | --- | --- | --- | --- | --- |
| hdfc | interest_income | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | interest_expense | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | net_interest_income | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | operating_income | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | operating_profit | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | profit_after_tax | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | net_interest_margin | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | cost_to_income_ratio | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | roa | 6 | 6 | 100.0 | hdfc_non_annualised_xbrl |
| hdfc | gross_npa | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | gross_npa_ratio | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | net_npa_ratio | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | provision_coverage_ratio | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | deposits | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | advances | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | casa_ratio | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | credit_to_deposit_ratio | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | total_assets | 6 | 6 | 100.0 | hdfc_consolidated, hdfc_standalone |
| hdfc | crar | 6 | 6 | 100.0 | hdfc_standalone |
| hdfc | cet1_ratio | 6 | 6 | 100.0 | hdfc_standalone |
| icici | interest_income | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | interest_expense | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | net_interest_income | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | operating_income | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | operating_profit | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | profit_after_tax | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | net_interest_margin | 6 | 6 | 100.0 | icici_standalone |
| icici | cost_to_income_ratio | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | roa | 6 | 6 | 100.0 | icici_standalone |
| icici | gross_npa | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | gross_npa_ratio | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | net_npa_ratio | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | provision_coverage_ratio | 6 | 6 | 100.0 | icici_standalone |
| icici | deposits | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | advances | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | casa_ratio | 6 | 6 | 100.0 | icici_standalone |
| icici | credit_to_deposit_ratio | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | total_assets | 6 | 6 | 100.0 | icici_consolidated, icici_standalone |
| icici | crar | 6 | 6 | 100.0 | icici_standalone |
| icici | cet1_ratio | 6 | 6 | 100.0 | icici_standalone |
| axis | interest_income | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | interest_expense | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | net_interest_income | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | operating_income | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | operating_profit | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | profit_after_tax | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | net_interest_margin | 6 | 6 | 100.0 | axis_standalone |
| axis | cost_to_income_ratio | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | roa | 6 | 6 | 100.0 | axis_standalone |
| axis | gross_npa | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | gross_npa_ratio | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | net_npa_ratio | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | provision_coverage_ratio | 6 | 6 | 100.0 | axis_standalone |
| axis | deposits | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | advances | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | casa_ratio | 6 | 6 | 100.0 | axis_standalone |
| axis | credit_to_deposit_ratio | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | total_assets | 6 | 6 | 100.0 | axis_consolidated, axis_standalone |
| axis | crar | 6 | 6 | 100.0 | axis_standalone |
| axis | cet1_ratio | 6 | 6 | 100.0 | axis_standalone |

---

## 4. Source Lineage & Provenance Completeness (Non-Null Observations)

| provenance_field | present_count | total_non_null | completeness_pct |
| --- | --- | --- | --- |
| has_source_id | 567 | 567 | 100.0 |
| has_valid_page_number | 567 | 567 | 100.0 |
| has_raw_value | 567 | 567 | 100.0 |
| has_evidence_snippet | 567 | 567 | 100.0 |
| has_source_url | 567 | 567 | 100.0 |
| has_sha256_checksum | 567 | 567 | 100.0 |

---

## 5. Duplicate Records & Cross-Document Conflicts

- **Observation IDs repeated during extraction:** `0`
- **Multi-source canonical key collisions `(company, period, metric, scope)`:** `0`

_None._

---

## 6. Quarantined & Unresolved Observations (`v_quarantined_observations`)

These rows remain auditable in `observations` and `data/processed/banking_quarantined_observations.csv`, but are excluded from `v_valid_observations` and default EDA comparisons unless explicitly requested:

| company_id | period_id | metric_id | reporting_scope | canonical_value | source_id | review_status | review_reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| hdfc | 2025-Q2 | roa | hdfc_non_annualised_xbrl | 0.48 | hdfc_xbrl_standalone_2025_q2 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |
| hdfc | 2025-Q3 | roa | hdfc_non_annualised_xbrl | 0.49 | hdfc_xbrl_standalone_2025_q3 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |
| hdfc | 2025-Q4 | roa | hdfc_non_annualised_xbrl | 0.48 | hdfc_xbrl_standalone_2025_q4 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q1 | roa | hdfc_non_annualised_xbrl | 0.48 | hdfc_xbrl_standalone_2026_q1 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q2 | roa | hdfc_non_annualised_xbrl | 0.46 | hdfc_xbrl_standalone_2026_q2 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q3 | roa | hdfc_non_annualised_xbrl | 0.45 | hdfc_xbrl_standalone_2026_q3 | needs_review | HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa. |

---

## 7. Explicit Missing & Structurally N/A Disclosures (`v_missing_observations`)

| company_id | period_id | metric_id | reporting_scope | null_reason_type | review_reason |
| --- | --- | --- | --- | --- | --- |
| hdfc | 2025-Q2 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q2 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q2 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q2 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |
| hdfc | 2025-Q3 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q3 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q3 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q3 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |
| hdfc | 2025-Q4 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q4 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q4 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2025-Q4 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q1 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q1 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q1 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q1 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q2 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q2 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q2 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q2 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |
| hdfc | 2026-Q3 | gross_npa | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q3 | gross_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q3 | net_npa_ratio | hdfc_consolidated | not_applicable | Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone. |
| hdfc | 2026-Q3 | roa | hdfc_standalone | unknown_not_disclosed | HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa. |

---

## 8. Scope Consistency & Comparability Limitations

1. **Standalone vs. Consolidated Scope Isolation:** Never mix `banking_standalone` (bank entity Indian GAAP) with `banking_consolidated` (includes insurance, AMC, broking, and NBFC subsidiaries) or `banking_rbi_system` (system-wide SCB totals).
2. **Gross vs. Net Advances Distinction:** Balance sheet statutory filings (`NSE XBRL Advances`, `ICICI Summary Balance Sheet`, `Axis PR`) report **Net Advances**, whereas HDFC Bank press releases headline **Gross Advances** separately from Abridged Balance Sheet **Net Advances**.
3. **Annualised vs. Non-Annualised Ratios:** In NSE XBRL `ReturnOnAssets`, HDFC Bank tags non-annualised quarterly ROA (`~0.45%–0.49%`) whereas ICICI Bank and Axis Bank tag annualised ROA (`~1.23%–2.49%`). Analytical views harmonize on annualised ratios and block incompatible comparisons.
4. **SEBI Reg 33 Balance Sheet Cadence & Hybrid Structured+PDF Extraction:** NSE Integrated Filing XBRL provides 100% structured P&L, GNPA/NNPA, and Total Assets across all 6 quarters, plus half-yearly (`Sep`, `Mar`) Deposits/Advances, while Q1/Q3 Deposits/Advances and bank-reported NIM/CASA/CRAR ratios fall back cleanly to official bank disclosures.
5. **RBI System Benchmarks vs. Covered Peers:** `rbi` system-wide Scheduled Commercial Bank metrics (from official RBI WSS `.XLSX` and Financial Stability Report / Trend & Progress) serve as macro reference only and are never summed with covered private banks or mislabeled as peer totals.

### Active Metric × Scope Matrix

| metric_id | reporting_scope | scope_group | canonical_unit | accounting_standard | total_rows | non_null_rows |
| --- | --- | --- | --- | --- | --- | --- |
| advances | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (Net Advances) | 3 | 3 |
| advances | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (Net Advances) | 3 | 3 |
| advances | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Net Advances) | 3 | 3 |
| advances | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (Summary Balance Sheet Net Advances) | 3 | 3 |
| casa_ratio | axis_standalone | banking_standalone | PERCENT | Period-End MEB CASA | 6 | 6 |
| casa_ratio | hdfc_standalone | banking_standalone | PERCENT | Period-End MEB CASA | 6 | 6 |
| casa_ratio | icici_standalone | banking_standalone | PERCENT | Quarterly Average CASA (QAB) | 6 | 6 |
| cet1_ratio | axis_standalone | banking_standalone | PERCENT | Basel III Capital Norms | 6 | 6 |
| cet1_ratio | hdfc_standalone | banking_standalone | PERCENT | Basel III Capital Norms | 6 | 6 |
| cet1_ratio | icici_standalone | banking_standalone | PERCENT | Basel III CET1 (incl. interim profits) | 6 | 6 |
| cost_to_income_ratio | axis_consolidated | banking_consolidated | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| cost_to_income_ratio | hdfc_consolidated | banking_consolidated | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| cost_to_income_ratio | icici_consolidated | banking_consolidated | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| cost_to_income_ratio | axis_standalone | banking_standalone | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| cost_to_income_ratio | hdfc_standalone | banking_standalone | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| cost_to_income_ratio | icici_standalone | banking_standalone | PERCENT | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| crar | axis_standalone | banking_standalone | PERCENT | Basel III Capital Norms | 6 | 6 |
| crar | hdfc_standalone | banking_standalone | PERCENT | Basel III Capital Norms | 6 | 6 |
| crar | icici_standalone | banking_standalone | PERCENT | Basel III Capital (incl. interim profits) | 6 | 6 |
| credit_to_deposit_ratio | axis_consolidated | banking_consolidated | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| credit_to_deposit_ratio | hdfc_consolidated | banking_consolidated | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| credit_to_deposit_ratio | icici_consolidated | banking_consolidated | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| credit_to_deposit_ratio | axis_standalone | banking_standalone | PERCENT | Derived Balance Sheet Ratio (Net Advances / Deposits) | 3 | 3 |
| credit_to_deposit_ratio | axis_standalone | banking_standalone | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| credit_to_deposit_ratio | hdfc_standalone | banking_standalone | PERCENT | Derived Balance Sheet Ratio (Net Advances / Deposits) | 3 | 3 |
| credit_to_deposit_ratio | hdfc_standalone | banking_standalone | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| credit_to_deposit_ratio | icici_standalone | banking_standalone | PERCENT | Derived Balance Sheet Ratio (Net Advances / Deposits) | 3 | 3 |
| credit_to_deposit_ratio | icici_standalone | banking_standalone | PERCENT | Indian GAAP (Derived Balance Sheet Ratio) | 3 | 3 |
| deposits | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (Period-End Deposits) | 3 | 3 |
| deposits | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (Period-End Deposits) | 3 | 3 |
| deposits | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Balance Sheet) | 3 | 3 |
| deposits | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (Summary Balance Sheet) | 3 | 3 |
| gross_npa | axis_consolidated | banking_consolidated | INR_CRORE | RBI IRAC Norms | 6 | 6 |
| gross_npa | hdfc_consolidated | banking_consolidated | INR_CRORE | Not Applicable | 6 | 0 |
| gross_npa | icici_consolidated | banking_consolidated | INR_CRORE | RBI IRAC Norms | 6 | 6 |
| gross_npa | axis_standalone | banking_standalone | INR_CRORE | RBI IRAC Norms | 6 | 6 |
| gross_npa | hdfc_standalone | banking_standalone | INR_CRORE | RBI IRAC Norms | 6 | 6 |
| gross_npa | icici_standalone | banking_standalone | INR_CRORE | RBI IRAC Norms | 6 | 6 |
| gross_npa_ratio | axis_consolidated | banking_consolidated | PERCENT | RBI IRAC Norms | 6 | 6 |
| gross_npa_ratio | hdfc_consolidated | banking_consolidated | PERCENT | Not Applicable | 6 | 0 |
| gross_npa_ratio | icici_consolidated | banking_consolidated | PERCENT | RBI IRAC Norms | 6 | 6 |
| gross_npa_ratio | axis_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| gross_npa_ratio | hdfc_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| gross_npa_ratio | icici_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| interest_expense | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_expense | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_expense | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_expense | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_expense | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_expense | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| interest_income | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_income | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| net_interest_margin | axis_standalone | banking_standalone | PERCENT | Annualised NIM | 6 | 6 |
| net_interest_margin | hdfc_standalone | banking_standalone | PERCENT | Annualised NIM on IEA | 6 | 6 |
| net_interest_margin | icici_standalone | banking_standalone | PERCENT | Annualised NIM on IEA | 6 | 6 |
| net_npa_ratio | axis_consolidated | banking_consolidated | PERCENT | RBI IRAC Norms | 6 | 6 |
| net_npa_ratio | hdfc_consolidated | banking_consolidated | PERCENT | Not Applicable | 6 | 0 |
| net_npa_ratio | icici_consolidated | banking_consolidated | PERCENT | RBI IRAC Norms | 6 | 6 |
| net_npa_ratio | axis_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| net_npa_ratio | hdfc_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| net_npa_ratio | icici_standalone | banking_standalone | PERCENT | RBI IRAC Norms | 6 | 6 |
| operating_income | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_income | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_income | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_income | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_income | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_income | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| operating_profit | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| profit_after_tax | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| provision_coverage_ratio | axis_standalone | banking_standalone | PERCENT | Specific PCR (excl. TWO) | 6 | 6 |
| provision_coverage_ratio | hdfc_standalone | banking_standalone | PERCENT | Specific PCR (excl. TWO) | 6 | 6 |
| provision_coverage_ratio | icici_standalone | banking_standalone | PERCENT | Specific PCR (excl. TWO) | 6 | 6 |
| roa | axis_standalone | banking_standalone | PERCENT | Annualised ROA (%) | 6 | 6 |
| roa | hdfc_standalone | banking_standalone | PERCENT | Not Disclosed | 6 | 0 |
| roa | icici_standalone | banking_standalone | PERCENT | Annualised ROA (%) | 6 | 6 |
| roa | hdfc_non_annualised_xbrl | hdfc_non_annualised_roa | PERCENT | Non-Annualised Quarterly ROA | 6 | 6 |
| total_assets | axis_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| total_assets | hdfc_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| total_assets | icici_consolidated | banking_consolidated | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| total_assets | axis_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| total_assets | hdfc_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |
| total_assets | icici_standalone | banking_standalone | INR_CRORE | Indian GAAP (SEBI Reg 33 Banking) | 6 | 6 |

### Scope-Isolated Descriptive Distributions

| metric_id | scope_group | canonical_unit | count | mean | std | min | q25 | median | q75 | max | iqr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| advances | banking_consolidated | INR_CRORE | 9 | 2018713.17 | 828520.71 | 1161625.74 | 1431452.73 | 1644657.97 | 2853902.56 | 3316057.54 | 1422449.83 |
| advances | banking_standalone | INR_CRORE | 18 | 1879223.61 | 768755.21 | 1059724.0 | 1287207.0 | 1510023.48 | 2716869.83 | 3195566.06 | 1429662.83 |
| casa_ratio | banking_standalone | PERCENT | 18 | 36.77 | 2.86 | 31.6 | 33.95 | 38.05 | 39.0 | 40.0 | 5.05 |
| cet1_ratio | banking_standalone | PERCENT | 18 | 16.06 | 1.2 | 14.38 | 14.65 | 16.33 | 17.25 | 17.5 | 2.6 |
| cost_to_income_ratio | banking_consolidated | PERCENT | 18 | 56.35 | 6.88 | 44.89 | 49.49 | 57.93 | 62.12 | 66.43 | 12.62 |
| cost_to_income_ratio | banking_standalone | PERCENT | 18 | 41.85 | 4.83 | 32.79 | 39.16 | 40.25 | 45.27 | 51.11 | 6.12 |
| crar | banking_standalone | PERCENT | 18 | 17.74 | 1.44 | 16.27 | 16.67 | 16.98 | 19.43 | 20.0 | 2.75 |
| credit_to_deposit_ratio | banking_consolidated | PERCENT | 9 | 96.08 | 4.21 | 89.87 | 92.53 | 96.67 | 98.7 | 101.99 | 6.17 |
| credit_to_deposit_ratio | banking_standalone | PERCENT | 18 | 92.13 | 3.97 | 84.81 | 89.06 | 92.14 | 94.97 | 98.65 | 5.9 |
| deposits | banking_consolidated | INR_CRORE | 9 | 2086123.66 | 796785.94 | 1201655.6 | 1450287.83 | 1830020.12 | 2798169.83 | 3324146.36 | 1347882.0 |
| deposits | banking_standalone | INR_CRORE | 18 | 2020847.24 | 760140.86 | 1161615.0 | 1392718.55 | 1727117.99 | 2792366.58 | 3327448.93 | 1399648.03 |
| gross_npa | banking_consolidated | INR_CRORE | 12 | 20543.09 | 3698.88 | 16083.65 | 17156.17 | 20595.97 | 24074.62 | 24938.87 | 6918.45 |
| gross_npa | banking_standalone | INR_CRORE | 18 | 25390.28 | 7827.53 | 16083.65 | 17421.97 | 23802.24 | 34232.41 | 37040.8 | 16810.44 |
| gross_npa_ratio | banking_consolidated | PERCENT | 12 | 1.41 | 0.17 | 1.16 | 1.27 | 1.4 | 1.54 | 1.7 | 0.27 |
| gross_npa_ratio | banking_standalone | PERCENT | 18 | 1.34 | 0.17 | 1.11 | 1.21 | 1.33 | 1.44 | 1.67 | 0.24 |
| interest_expense | banking_consolidated | INR_CRORE | 18 | 29875.3 | 12856.57 | 17971.47 | 20629.6 | 22555.26 | 45671.18 | 50667.43 | 25041.57 |
| interest_expense | banking_standalone | INR_CRORE | 18 | 28431.78 | 12610.32 | 17225.68 | 19513.05 | 21166.89 | 43984.23 | 48807.42 | 24471.18 |
| interest_income | banking_consolidated | INR_CRORE | 18 | 57996.72 | 23755.13 | 32309.77 | 36178.34 | 49336.85 | 87048.67 | 95131.63 | 50870.33 |
| interest_income | banking_standalone | INR_CRORE | 18 | 51804.16 | 20048.34 | 30970.23 | 34593.91 | 43111.15 | 76670.53 | 83426.6 | 42076.62 |
| net_interest_income | banking_consolidated | INR_CRORE | 18 | 28121.42 | 11338.91 | 14109.62 | 15534.08 | 27018.23 | 40105.58 | 44464.2 | 24571.49 |
| net_interest_income | banking_standalone | INR_CRORE | 18 | 23372.39 | 7844.48 | 13559.75 | 14827.43 | 22455.65 | 31523.12 | 34619.18 | 16695.69 |
| net_interest_margin | banking_standalone | PERCENT | 18 | 3.78 | 0.4 | 3.3 | 3.47 | 3.63 | 4.27 | 4.36 | 0.8 |
| net_npa_ratio | banking_consolidated | PERCENT | 12 | 0.4 | 0.04 | 0.32 | 0.37 | 0.4 | 0.43 | 0.45 | 0.06 |
| net_npa_ratio | banking_standalone | PERCENT | 18 | 0.39 | 0.04 | 0.3 | 0.37 | 0.39 | 0.42 | 0.47 | 0.05 |
| operating_income | banking_consolidated | INR_CRORE | 18 | 52846.9 | 24312.85 | 21798.38 | 23183.95 | 55766.63 | 71789.7 | 85484.73 | 48605.75 |
| operating_income | banking_standalone | INR_CRORE | 18 | 33148.12 | 11517.76 | 20369.13 | 21511.63 | 30213.71 | 45893.35 | 53167.8 | 24381.72 |
| operating_profit | banking_consolidated | INR_CRORE | 18 | 21805.23 | 8678.28 | 10819.26 | 12285.1 | 21160.85 | 30850.99 | 36163.46 | 18565.89 |
| operating_profit | banking_standalone | INR_CRORE | 18 | 19684.94 | 8014.83 | 10013.42 | 11551.15 | 18472.47 | 27626.64 | 35733.96 | 16075.49 |
| profit_after_tax | banking_consolidated | INR_CRORE | 18 | 13990.04 | 5591.27 | 5557.51 | 7651.39 | 15002.83 | 19035.97 | 20700.03 | 11384.57 |
| profit_after_tax | banking_standalone | INR_CRORE | 18 | 12867.17 | 5317.87 | 5089.64 | 7081.96 | 13234.94 | 18519.76 | 19509.96 | 11437.8 |
| provision_coverage_ratio | banking_standalone | PERCENT | 18 | 70.68 | 3.63 | 66.0 | 67.0 | 70.0 | 74.92 | 75.8 | 7.92 |
| roa | banking_standalone | PERCENT | 12 | 1.89 | 0.49 | 1.23 | 1.48 | 1.84 | 2.37 | 2.49 | 0.89 |
| roa | hdfc_non_annualised_roa | PERCENT | 6 | 0.47 | 0.02 | 0.45 | 0.47 | 0.48 | 0.48 | 0.49 | 0.01 |
| total_assets | banking_consolidated | INR_CRORE | 18 | 3177782.5 | 1256439.54 | 1653489.68 | 2018329.18 | 2833984.49 | 4500068.06 | 5165841.58 | 2481738.88 |
| total_assets | banking_standalone | INR_CRORE | 18 | 2791904.02 | 1088930.9 | 1603307.68 | 1953034.64 | 2281560.51 | 3990775.44 | 4577759.77 | 2037740.81 |

---

## 9. Validation Rule Summary

| severity | category | rule_id | count |
| --- | --- | --- | --- |
| INFO | missing | VAL_MISSING_DISCLOSURE | 24 |
| INFO | scope | VAL_MULTI_SCOPE_METRIC_GUARD | 15 |
| WARNING | review | VAL_NEEDS_MANUAL_REVIEW | 6 |
