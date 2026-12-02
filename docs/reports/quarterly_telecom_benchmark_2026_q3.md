# Indian Telecom Quarterly Industry Performance Benchmark

**Subtitle:** 2026-Q3 (Q2_FY27) vs. 2026-Q2 (Q1_FY27) | India Operator Reported (Ind AS 116) | Reliance Jio, Bharti Airtel, Vodafone Idea  
**Report ID:** `rpt_qib_telecom_2026q3_22a2b8bd89`  
**Report Type:** `quarterly_industry_benchmark` (`phase8-template-v1`)  
**Dataset Version:** `8b40f7b0941d0636` | **Document Index Version:** `phase6-rag-v1-8b40f7b0-a21ce720`  
**Synthesis Mode:** `deterministic` (Provider: `deterministic`)  
**Validation & Review State:** `validated` (`validation_passed=True`, `automated_validation_is_not_human_review=True`)  
**Generated:** 2026-12-02T11:54:00.139902+00:00  
**Content Hash (SHA-256):** `417b5a627e73f28812097c47610c2a8df0ce7cdce654c72f3bc39605cbd0b339`

---

## Executive Summary

This quarterly industry benchmark evaluates Reliance Jio, Bharti Airtel, Vodafone Idea in 2026-Q3 (Q2_FY27) under india_operator_reported. Across 3 covered operators under india_operator_reported in 2026-Q3 (Q2_FY27), combined operating revenue totaled INR 78,134.1 Cr (peer mean INR 26,044.7 Cr) and revenue-weighted EBITDA margin averaged 56.78%.


### Prioritized Material Changes & Governance Alerts

> *Operational prioritization via configured business materiality thresholds, not a statistical hypothesis test (short horizon n<=6 quarters); co-movement does not imply causation.*

| Priority | Severity | Company | Dimension | Period Delta | Threshold Triggered | Summary | Sources |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 86.0 | `HIGH` | Bharti Airtel, Reliance Jio, Vodafone Idea | Quarantined TRAI Wireless Market Share | 2026-Q2 -> 2026-Q3 | `quarantined_records >= 1 in reporting_period` | 3 market_share observation(s) in 2026-Q3 (airtel, jio, vi / trai_wireless_total) are quarantined: Calculated market share pending Q2 FY27 QPIR. | trai_sub_pr_2026_q3 |
| 80.5 | `HIGH` | Vodafone Idea | Monthly ARPU | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 4.0% (high >= 8.0%)` | Vodafone Idea (consolidated_india) Monthly ARPU shifted +10.00% (+18.00) YoY from 2025-Q3 (180.00) to 2026-Q3 (198.00). | vi_bse_qr_2026_q3, vi_qr_2025_q3 |
| 80.2 | `HIGH` | Reliance Jio | EBITDA | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 6.0% (high >= 12.0%)` | Reliance Jio (rjil_standalone) EBITDA shifted +14.72% (+2631.00) YoY from 2025-Q3 (17874.00) to 2026-Q3 (20505.00). | jio_presentation_2026_q3 |
| 78.2 | `HIGH` | Reliance Jio | Operating Revenue | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 5.0% (high >= 10.0%)` | Reliance Jio (rjil_standalone) Operating Revenue shifted +10.83% (+3450.00) YoY from 2025-Q3 (31857.00) to 2026-Q3 (35307.00). | jio_presentation_2026_q3 |
| 77.1 | `HIGH` | Bharti Airtel | Operating Revenue | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 5.0% (high >= 10.0%)` | Bharti Airtel (india_mobile) Operating Revenue shifted +10.05% (+2826.40) YoY from 2025-Q3 (28116.70) to 2026-Q3 (30943.10). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 76.0 | `MEDIUM` | Vodafone Idea | EBITDA Margin Peer Rank | 2026-Q2 -> 2026-Q3 | `|rank_shift| >= 1` | Vodafone Idea moved from peer rank #2 (2026-Q2) to #3 (2026-Q3) on EBITDA Margin. | airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3 |
| 72.0 | `MEDIUM` | Bharti Airtel, Reliance Jio, Vodafone Idea | Quarantined Subscribers | 2026-Q2 -> 2026-Q3 | `quarantined_records >= 1 in reporting_period` | 3 subscribers observation(s) in 2026-Q3 (airtel, jio, vi / trai_wireless_total) are quarantined: Annexure totals pending Q2 FY27 QPIR. | trai_sub_pr_2026_q3 |
| 72.0 | `MEDIUM` | Vodafone Idea | EBITDA Margin | 2026-Q2 -> 2026-Q3 | `|qoq_pp| >= 0.5pp (high >= 1.5pp)` | Vodafone Idea (consolidated_india) EBITDA Margin shifted -1.20 pp QoQ from 2026-Q2 (43.10) to 2026-Q3 (41.90). | vi_bse_qr_2026_q3, vi_qr_2025_q3 |
| 71.0 | `MEDIUM` | Reliance Jio | EBITDA Margin | 2025-Q3 -> 2026-Q3 | `|yoy_pp| >= 1.0pp (high >= 2.5pp)` | Reliance Jio (rjil_standalone) EBITDA Margin shifted +2.00 pp YoY from 2025-Q3 (56.10) to 2026-Q3 (58.10). | jio_presentation_2026_q3 |
| 68.8 | `MEDIUM` | Bharti Airtel | EBITDA | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 6.0% (high >= 12.0%)` | Bharti Airtel (india_mobile) EBITDA shifted +11.34% (+1922.00) YoY from 2025-Q3 (16951.50) to 2026-Q3 (18873.50). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 64.6 | `MEDIUM` | Bharti Airtel | CAPEX Intensity (% Revenue) | 2026-Q2 -> 2026-Q3 | `|capex_intensity_pp| >= 2.00 pp` | Bharti Airtel (india_mobile) CAPEX intensity shifted -3.66 pp from 2026-Q2 (15.29%) to 2026-Q3 (11.63%). | airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 63.4 | `MEDIUM` | Bharti Airtel | Monthly ARPU | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 1.5% (high >= 4.0%)` | Bharti Airtel (india_mobile) Monthly ARPU shifted +2.65% (+7.00) QoQ from 2026-Q2 (264.00) to 2026-Q3 (271.00). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 61.9 | `MEDIUM` | Bharti Airtel | Operating Revenue | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 2.0% (high >= 5.0%)` | Bharti Airtel (india_mobile) Operating Revenue shifted +3.39% (+1014.20) QoQ from 2026-Q2 (29928.90) to 2026-Q3 (30943.10). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 60.3 | `MEDIUM` | Bharti Airtel | Monthly ARPU | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 4.0% (high >= 8.0%)` | Bharti Airtel (india_mobile) Monthly ARPU shifted +5.86% (+15.00) YoY from 2025-Q3 (256.00) to 2026-Q3 (271.00). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 60.0 | `MEDIUM` | Reliance Jio | Operating Revenue | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 2.0% (high >= 5.0%)` | Reliance Jio (rjil_standalone) Operating Revenue shifted +3.20% (+1095.00) QoQ from 2026-Q2 (34212.00) to 2026-Q3 (35307.00). | jio_presentation_2026_q3 |
| 59.6 | `MEDIUM` | Bharti Airtel | Subscribers | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 2.5% (high >= 5.0%)` | Bharti Airtel (india_mobile) Subscribers shifted +3.58% (+13.03) YoY from 2025-Q3 (364.19) to 2026-Q3 (377.22). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 59.1 | `MEDIUM` | Reliance Jio | EBITDA | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 3.0% (high >= 6.0%)` | Reliance Jio (rjil_standalone) EBITDA shifted +4.67% (+915.00) QoQ from 2026-Q2 (19590.00) to 2026-Q3 (20505.00). | jio_presentation_2026_q3 |
| 58.0 | `MEDIUM` | Vodafone Idea | Disclosure Gap (Capital Expenditure (CAPEX)) | 2026-Q2 -> 2026-Q2 | `unknown_not_disclosed gap present` | Disclosure gap preserved as NULL for Vodafone Idea capex in 2026-Q2 (consolidated_india): Primary BSE Reg 33 filing omits Capex; Q1 FY27 standalone Quarterly Report PDF is not statically exposed on portal. | audit_db |
| 58.0 | `MEDIUM` | Reliance Jio | Disclosure Gap (EBITDA Margin) | 2026-Q2 -> 2026-Q2 | `unknown_not_disclosed gap present` | Disclosure gap preserved as NULL for Reliance Jio ebitda_margin in 2026-Q2 (rjil_standalone): Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. | audit_db |
| 55.6 | `MEDIUM` | Vodafone Idea | Operating Revenue | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 5.0% (high >= 10.0%)` | Vodafone Idea (consolidated_india) Operating Revenue shifted +6.16% (+689.30) YoY from 2025-Q3 (11194.70) to 2026-Q3 (11884.00). | vi_bse_qr_2026_q3, vi_qr_2025_q3 |
| 53.2 | `MEDIUM` | Bharti Airtel | EBITDA | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 3.0% (high >= 6.0%)` | Bharti Airtel (india_mobile) EBITDA shifted +3.77% (+686.40) QoQ from 2026-Q2 (18187.10) to 2026-Q3 (18873.50). | airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3 |
| 52.1 | `MEDIUM` | Vodafone Idea | EBITDA | 2025-Q3 -> 2026-Q3 | `|yoy_pct| >= 6.0% (high >= 12.0%)` | Vodafone Idea (consolidated_india) EBITDA shifted +6.32% (+295.90) YoY from 2025-Q3 (4685.10) to 2026-Q3 (4981.00). | vi_bse_qr_2026_q3, vi_qr_2025_q3 |
| 48.5 | `MEDIUM` | Vodafone Idea | Monthly ARPU | 2026-Q2 -> 2026-Q3 | `|qoq_pct| >= 1.5% (high >= 4.0%)` | Vodafone Idea (consolidated_india) Monthly ARPU shifted +1.54% (+3.00) QoQ from 2026-Q2 (195.00) to 2026-Q3 (198.00). | vi_bse_qr_2026_q3, vi_qr_2025_q3 |


---

## 01. Executive Summary

**Section Status:** `ok`

This quarterly industry benchmark evaluates Reliance Jio, Bharti Airtel, Vodafone Idea in 2026-Q3 (Q2_FY27) under india_operator_reported. Across 3 covered operators under india_operator_reported in 2026-Q3 (Q2_FY27), combined operating revenue totaled INR 78,134.1 Cr (peer mean INR 26,044.7 Cr) and revenue-weighted EBITDA margin averaged 56.78%.


### Observed Financial Facts
- Across 3 covered operators under india_operator_reported in 2026-Q3 (Q2_FY27), combined operating revenue totaled INR 78,134.1 Cr (peer mean INR 26,044.7 Cr) and revenue-weighted EBITDA margin averaged 56.78%. *(Sources: airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3)*
- Reliance Jio (rjil_standalone) led operating revenue in 2026-Q3 at INR 35,307.0 Cr (#1 among 3 comparable peers). *(Sources: airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3)*
- Vodafone Idea (consolidated_india) Monthly ARPU shifted +10.00% (+18.00) YoY from 2025-Q3 (180.00) to 2026-Q3 (198.00). *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_qr_2025_q3)*
- Reliance Jio (rjil_standalone) EBITDA shifted +14.72% (+2631.00) YoY from 2025-Q3 (17874.00) to 2026-Q3 (20505.00). *(Sources: jio_presentation_2026_q3, jio_presentation_2026_q3, jio_presentation_2026_q3)*
- Reliance Jio (rjil_standalone) Operating Revenue shifted +10.83% (+3450.00) YoY from 2025-Q3 (31857.00) to 2026-Q3 (35307.00). *(Sources: jio_presentation_2026_q3, jio_presentation_2026_q3, jio_presentation_2026_q3)*
- Evidence base covers 186 valid, 10 quarantined, and 16 preserved NULL observations (212 total records through 2026-Q3); missing disclosures are never interpolated.


### Analytical Interpretation & Scope Notes
- VI grew India revenue +6.16% YoY in 2026-Q3 despite -1.17% YoY subscriber contraction.
- AIRTEL ARPU growth (+5.86% YoY) outpaced subscriber growth (+3.58% YoY) in 2026-Q3.


### Operator KPI Snapshot — 2026-Q3 (Q2_FY27)
*Primary perimeter: India Operator Reported (Ind AS 116); N/A marks unreported or isolated-scope metrics*

| Company | Reporting Scope | Revenue (INR_CRORE) | EBITDA (INR_CRORE) | EBITDA Margin (PERCENT) | CAPEX Intensity (PERCENT) | ARPU (INR_PER_USER_MONTH) | Subscribers (MILLION_SUBSCRIBERS) | 
| --- | --- | --- | --- | --- | --- | --- | --- | 
| Reliance Jio | rjil_standalone | ₹35,307.0 Cr | ₹20,505.0 Cr | 58.10% | N/A | N/A | N/A | 
| Bharti Airtel | india_mobile | ₹30,943.1 Cr | ₹18,873.5 Cr | 61.00% | 11.63% | ₹271.0 | 377.22M | 
| Vodafone Idea | consolidated_india | ₹11,884.0 Cr | ₹4,981.0 Cr | 41.90% | 33.20% | ₹198.0 | 194.40M | 
> Note: Jio ARPU and subscribers are reported at consolidated JPL level (digital_services_jpl) rather than rjil_standalone.
> Note: Vodafone Idea reported margins reflect Post-Ind AS 116 accounting; Pre-Ind AS 116 Cash EBITDA is reconciled separately.


**Limitations:**
- Short historical sample (6 quarters) precludes statistical hypothesis testing; insights are strictly descriptive.

---

## 02. Industry Overview

**Section Status:** `ok`

Overview of Indian telecommunications reporting perimeters (india_operator_reported primary) across 21 company-metric series.


### Observed Financial Facts
- Quantour's verified telecom store holds 212 audited observations (186 valid, 10 quarantined, 16 explicit NULLs) across 32 audit log entries.


### Entity Perimeter & Observation Coverage Audit
*Partition of valid, quarantined, and preserved NULL disclosures per operator and reporting perimeter*

| Company | Reporting Scope | Scope Group | Valid | Quarantined | NULL Gaps | Total | 
| --- | --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | consolidated_group | airtel_consolidated_group | 30 | 0 | 6 | 36 | 
| Bharti Airtel | india_mobile | india_operator_reported | 36 | 0 | 0 | 36 | 
| Bharti Airtel | trai_wireless_total | trai_regulatory_wireless | 8 | 4 | 0 | 12 | 
| Reliance Jio | digital_services_jpl | jpl_digital_consolidated | 30 | 0 | 6 | 36 | 
| Reliance Jio | rjil_standalone | india_operator_reported | 15 | 0 | 3 | 18 | 
| Reliance Jio | trai_wireless_total | trai_regulatory_wireless | 10 | 2 | 0 | 12 | 
| Vodafone Idea | cash_ebitda_pre_indas116 | pre_indas116_cash | 12 | 0 | 0 | 12 | 
| Vodafone Idea | consolidated_india | india_operator_reported | 35 | 2 | 1 | 38 | 
| Vodafone Idea | trai_wireless_total | trai_regulatory_wireless | 10 | 2 | 0 | 12 | 
> Note: Quantour never merges india_operator_reported, jpl_digital_consolidated, airtel_consolidated_group, pre_indas116_cash, and trai_regulatory_wireless.


**Limitations:**
- Quarantined and missing cells are surfaced explicitly and never imputed.

---

## 03. Revenue Performance

**Section Status:** `ok`

Quarterly revenue levels and sequential/annual expansion across 3 covered series in 2026-Q3. CAGR requires at least 8 periods and 2.00 years; observed 6 periods (1.25 years over 2025-Q2..2026-Q3).


### Observed Financial Facts
- Bharti Airtel (india_mobile) reported operating revenue of INR 30,943.1 Cr in 2026-Q3 (+3.39% QoQ, +10.05% YoY). *(Sources: airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3)*
- Reliance Jio (rjil_standalone) reported operating revenue of INR 35,307.0 Cr in 2026-Q3 (+3.20% QoQ, +10.83% YoY). *(Sources: jio_presentation_2026_q3, jio_presentation_2026_q3, jio_presentation_2026_q3)*
- Vodafone Idea (consolidated_india) reported operating revenue of INR 11,884.0 Cr in 2026-Q3 (+1.67% QoQ, +6.16% YoY). *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_qr_2025_q3)*


### Attributed Management & Regulatory Disclosures
- According to AIRTEL disclosures (2026-Q2, p.20) [DOC-1]: "Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider"
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."


### Analytical Interpretation & Scope Notes
- Isolated reference — Jio Platforms Consolidated (jpl_digital_consolidated) reported revenue of INR 40,475.0 Cr in 2026-Q3.
- Isolated reference — Bharti Airtel Global Consolidated (airtel_consolidated_group) reported revenue of INR 60,877.5 Cr in 2026-Q3.


### Operating Revenue & Growth Trajectory
*Comparable scope_group=india_operator_reported*

| Operator | Scope | Quarter | Revenue (INR_CRORE) | QoQ % (PERCENT) | YoY % (PERCENT) | 
| --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | india_mobile | 2025-Q2 | ₹27,396.6 Cr | N/A | N/A | 
| Bharti Airtel | india_mobile | 2025-Q3 | ₹28,116.7 Cr | 2.63% | N/A | 
| Bharti Airtel | india_mobile | 2025-Q4 | ₹28,651.6 Cr | 1.90% | N/A | 
| Bharti Airtel | india_mobile | 2026-Q1 | ₹28,830.5 Cr | 0.62% | N/A | 
| Bharti Airtel | india_mobile | 2026-Q2 | ₹29,928.9 Cr | 3.81% | 9.24% | 
| Bharti Airtel | india_mobile | 2026-Q3 | ₹30,943.1 Cr | 3.39% | 10.05% | 
| Reliance Jio | rjil_standalone | 2025-Q2 | ₹30,882.0 Cr | N/A | N/A | 
| Reliance Jio | rjil_standalone | 2025-Q3 | ₹31,857.0 Cr | 3.16% | N/A | 
| Reliance Jio | rjil_standalone | 2025-Q4 | ₹32,751.0 Cr | 2.81% | N/A | 
| Reliance Jio | rjil_standalone | 2026-Q1 | ₹33,381.0 Cr | 1.92% | N/A | 
| Reliance Jio | rjil_standalone | 2026-Q2 | ₹34,212.0 Cr | 2.49% | 10.78% | 
| Reliance Jio | rjil_standalone | 2026-Q3 | ₹35,307.0 Cr | 3.20% | 10.83% | 
| Vodafone Idea | consolidated_india | 2025-Q2 | ₹11,022.5 Cr | N/A | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q3 | ₹11,194.7 Cr | 1.56% | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q4 | ₹11,323.0 Cr | 1.15% | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q1 | ₹11,332.0 Cr | 0.08% | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q2 | ₹11,689.0 Cr | 3.15% | 6.05% | 
| Vodafone Idea | consolidated_india | 2026-Q3 | ₹11,884.0 Cr | 1.67% | 6.16% | 

**Formulas Applied:** `QoQ_pct = (Rev_t - Rev_{t-1}) / Rev_{t-1} * 100`; `YoY_pct = (Rev_t - Rev_{t-4}) / Rev_{t-4} * 100`

**Limitations:**
- CAGR is gated at min_periods=8 and min_years=2.00 by default to prevent short-horizon extrapolation unless explicitly overridden.

---

## 04. EBITDA & Profitability

**Section Status:** `ok`

Profitability and lease-accounting reconciliation across covered peers through 2026-Q3.


### Observed Financial Facts
- Bharti Airtel (india_mobile) achieved 61.00% EBITDA margin in 2026-Q3 (EBITDA INR 18,873.5 Cr), +0.20 pp QoQ. *(Sources: airtel_ir_pack_2025_q3, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3)*
- Reliance Jio (rjil_standalone) achieved 58.10% EBITDA margin in 2026-Q3 (EBITDA INR 20,505.0 Cr). *(Sources: jio_presentation_2026_q3, jio_presentation_2026_q3)*
- Vodafone Idea (consolidated_india) achieved 41.90% EBITDA margin in 2026-Q3 (EBITDA INR 4,981.0 Cr), -1.20 pp QoQ. *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_qr_2025_q3)*
- Reconciliation note (Cash EBITDA pre-Ind AS 116 vs. Post-Ind AS 116): Vodafone Idea's Ind AS 116 reported EBITDA margin (41.9%) exceeded Pre-Ind AS 116 Cash EBITDA margin (21.0%) by 20.90 pp in 2026-Q3. *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3)*


### Attributed Management & Regulatory Disclosures
- According to AIRTEL disclosures (2026-Q2, p.20) [DOC-1]: "Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider"
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."


### EBITDA & Margin Trajectory (Post-Ind AS 116)
*Scope Group: india_operator_reported; margin changes expressed in percentage points (pp)*

| Operator | Scope | Quarter | EBITDA (INR_CRORE) | Margin % (PERCENT) | QoQ (pp) (PERCENTAGE_POINTS) | YoY (pp) (PERCENTAGE_POINTS) | 
| --- | --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | india_mobile | 2025-Q2 | ₹16,274.3 Cr | 59.40% | N/A | N/A | 
| Bharti Airtel | india_mobile | 2025-Q3 | ₹16,951.5 Cr | 60.30% | +0.90 pp | N/A | 
| Bharti Airtel | india_mobile | 2025-Q4 | ₹17,329.8 Cr | 60.50% | +0.20 pp | N/A | 
| Bharti Airtel | india_mobile | 2026-Q1 | ₹17,479.0 Cr | 60.60% | +0.10 pp | N/A | 
| Bharti Airtel | india_mobile | 2026-Q2 | ₹18,187.1 Cr | 60.80% | +0.20 pp | +1.40 pp | 
| Bharti Airtel | india_mobile | 2026-Q3 | ₹18,873.5 Cr | 61.00% | +0.20 pp | +0.70 pp | 
| Reliance Jio | rjil_standalone | 2025-Q2 | ₹17,301.0 Cr | 56.00% | N/A | N/A | 
| Reliance Jio | rjil_standalone | 2025-Q3 | ₹17,874.0 Cr | 56.10% | +0.10 pp | N/A | 
| Reliance Jio | rjil_standalone | 2026-Q3 | ₹20,505.0 Cr | 58.10% | N/A | +2.00 pp | 
| Vodafone Idea | consolidated_india | 2025-Q2 | ₹4,612.1 Cr | 41.80% | N/A | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q3 | ₹4,685.1 Cr | 41.90% | +0.10 pp | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q4 | ₹4,818.0 Cr | 42.60% | +0.70 pp | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q1 | ₹4,889.0 Cr | 43.10% | +0.50 pp | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q2 | ₹5,034.0 Cr | 43.10% | +0.00 pp | +1.30 pp | 
| Vodafone Idea | consolidated_india | 2026-Q3 | ₹4,981.0 Cr | 41.90% | -1.20 pp | +0.00 pp | 

### Vodafone Idea: Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA Reconciliation
*Accounting basis wedge isolated from peer rankings (never mixed)*

| Quarter | Post-Ind AS 116 % (PERCENT) | Cash EBITDA % (PERCENT) | Wedge (pp) (PERCENTAGE_POINTS) | Implied Lease Adj (INR_CRORE) | 
| --- | --- | --- | --- | --- | 
| 2025-Q2 | 41.80% | 19.80% | +22.00 pp | ₹2,431.1 Cr | 
| 2025-Q3 | 41.90% | 20.10% | +21.80 pp | ₹2,439.2 Cr | 
| 2025-Q4 | 42.60% | 20.80% | +21.80 pp | ₹2,460.0 Cr | 
| 2026-Q1 | 43.10% | 21.50% | +21.60 pp | ₹2,457.0 Cr | 
| 2026-Q2 | 43.10% | 21.20% | +21.90 pp | ₹2,559.0 Cr | 
| 2026-Q3 | 41.90% | 21.00% | +20.90 pp | ₹2,483.0 Cr | 

**Formulas Applied:** `ebitda_margin_pct = ebitda / revenue * 100`; `wedge_pp = post_indas116_margin - pre_indas116_cash_margin`

**Limitations:**
- Post-Ind AS 116 and Pre-Ind AS 116 Cash EBITDA margins are strictly isolated by scope_group.

---

## 05. CAPEX & Investment Intensity

**Section Status:** `partial_data`

Capital intensity ratio (CAPEX / Operating Revenue * 100) across disclosed quarters through 2026-Q3.


### Observed Financial Facts
- Bharti Airtel (india_mobile) recorded CAPEX of INR 3,599.9 Cr in 2026-Q3, representing 11.63% of operating revenue (INR 30,943.1 Cr). *(Sources: airtel_ir_pack_2026_q3, airtel_ir_pack_2026_q3)*
- Vodafone Idea (consolidated_india) recorded CAPEX of INR 3,946.0 Cr in 2026-Q3, representing 33.20% of operating revenue (INR 11,884.0 Cr). *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3)*
- CAPEX intensity unavailable for jio.rjil_standalone in 2025-Q2: CAPEX or Revenue observation missing/not valid in matching reporting_scope.


### Attributed Management & Regulatory Disclosures
- According to AIRTEL disclosures (2026-Q2, p.20) [DOC-1]: "Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider"
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."


### Quarterly CAPEX & Investment Intensity
*Comparable scope_group=india_operator_reported*

| Operator | Scope | Quarter | CAPEX (INR_CRORE) | Revenue (INR_CRORE) | Intensity % (PERCENT) | 
| --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | india_mobile | 2025-Q2 | ₹2,958.8 Cr | ₹27,396.6 Cr | 10.80% | 
| Bharti Airtel | india_mobile | 2025-Q3 | ₹4,270.7 Cr | ₹28,116.7 Cr | 15.19% | 
| Bharti Airtel | india_mobile | 2025-Q4 | ₹4,404.5 Cr | ₹28,651.6 Cr | 15.37% | 
| Bharti Airtel | india_mobile | 2026-Q1 | ₹6,968.7 Cr | ₹28,830.5 Cr | 24.17% | 
| Bharti Airtel | india_mobile | 2026-Q2 | ₹4,576.4 Cr | ₹29,928.9 Cr | 15.29% | 
| Bharti Airtel | india_mobile | 2026-Q3 | ₹3,599.9 Cr | ₹30,943.1 Cr | 11.63% | 
| Vodafone Idea | consolidated_india | 2025-Q2 | ₹2,440.0 Cr | ₹11,022.5 Cr | 22.14% | 
| Vodafone Idea | consolidated_india | 2025-Q3 | ₹1,750.0 Cr | ₹11,194.7 Cr | 15.63% | 
| Vodafone Idea | consolidated_india | 2025-Q4 | ₹2,252.0 Cr | ₹11,323.0 Cr | 19.89% | 
| Vodafone Idea | consolidated_india | 2026-Q1 | ₹2,294.0 Cr | ₹11,332.0 Cr | 20.24% | 
| Vodafone Idea | consolidated_india | 2026-Q3 | ₹3,946.0 Cr | ₹11,884.0 Cr | 33.20% | 
> Note: CAPEX intensity unavailable for jio.rjil_standalone in 2025-Q2: CAPEX or Revenue observation missing/not valid in matching reporting_scope.
> Note: CAPEX intensity unavailable for jio.rjil_standalone in 2025-Q3: CAPEX or Revenue observation missing/not valid in matching reporting_scope.
> Note: CAPEX intensity unavailable for jio.rjil_standalone in 2025-Q4: CAPEX or Revenue observation missing/not valid in matching reporting_scope.


**Formulas Applied:** `capex_intensity_pct = (capex / revenue) * 100.0`

**Limitations:**
- Reliance Jio does not disclose quarterly RJIL/JPL CAPEX; Vi Q1 FY27 (2026-Q2) BSE Reg 33 filing omits CAPEX.

---

## 06. ARPU & Subscribers

**Section Status:** `ok`

Monthly ARPU monetization and subscriber progression through 2026-Q3.


### Observed Financial Facts
- Bharti Airtel (india_mobile) ranked #1 in 2026-Q3 ARPU at INR 271.0/month with 377.22M subscribers. *(Sources: airtel_ir_pack_2026_q3, vi_bse_qr_2026_q3)*
- Vodafone Idea (consolidated_india) ranked #2 in 2026-Q3 ARPU at INR 198.0/month with 194.40M subscribers. *(Sources: airtel_ir_pack_2026_q3, vi_bse_qr_2026_q3)*
- Subscriber-weighted comparable ARPU across 2 India peers in 2026-Q3 was INR 246.17/month (unweighted mean INR 234.50).
- Isolated reference (JPL Consolidated — not pooled with India Mobile): Jio Platforms reported ARPU of INR 218.8/month and 542.40M subscribers in 2026-Q3. *(Sources: ril_media_release_2026_q3, ril_media_release_2026_q3)*


### Attributed Management & Regulatory Disclosures
- According to AIRTEL disclosures (2026-Q2, p.20) [DOC-1]: "Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider"
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."


### Comparable ARPU & Subscriber Performance
*Comparable scope_group=india_operator_reported*

| Operator | Scope | Quarter | ARPU (INR_PER_USER_MONTH) | Subscribers (MILLION_SUBSCRIBERS) | Subs QoQ % (PERCENT) | Subs YoY % (PERCENT) | 
| --- | --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | india_mobile | 2025-Q2 | ₹250.0 | 362.80M | N/A | N/A | 
| Bharti Airtel | india_mobile | 2025-Q3 | ₹256.0 | 364.19M | 0.38% | N/A | 
| Bharti Airtel | india_mobile | 2025-Q4 | ₹259.0 | 368.54M | 1.19% | N/A | 
| Bharti Airtel | india_mobile | 2026-Q1 | ₹257.0 | 373.24M | 1.28% | N/A | 
| Bharti Airtel | india_mobile | 2026-Q2 | ₹264.0 | 376.51M | 0.87% | 3.78% | 
| Bharti Airtel | india_mobile | 2026-Q3 | ₹271.0 | 377.22M | 0.19% | 3.58% | 
| Vodafone Idea | consolidated_india | 2025-Q2 | ₹177.0 | 197.70M | N/A | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q3 | ₹180.0 | 196.70M | -0.51% | N/A | 
| Vodafone Idea | consolidated_india | 2025-Q4 | ₹186.0 | 192.90M | -1.93% | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q1 | ₹190.0 | 192.80M | -0.05% | N/A | 
| Vodafone Idea | consolidated_india | 2026-Q2 | ₹195.0 | 193.10M | 0.16% | -2.33% | 
| Vodafone Idea | consolidated_india | 2026-Q3 | ₹198.0 | 194.40M | 0.67% | -1.17% | 

**Formulas Applied:** `weighted_arpu = sum(Sub_i * ARPU_i) / sum(Sub_i)`

**Limitations:**
- Bharti Airtel global consolidated_group ARPU is structurally N/A (multi-currency); Reliance Jio discloses ARPU at Jio Platforms consolidated level (digital_services_jpl) rather than rjil_standalone.
- Subscriber definitions are strictly isolated by scope_group (operator reported vs. TRAI regulatory wireless vs. JPL consolidated).

---

## 07. Market Share & Concentration

**Section Status:** `partial_data`

TRAI regulatory wireless market share positioning and bounded HHI (4 clean quarters, 4 quarantined records).


### Observed Financial Facts
- In the latest clean TRAI quarter (2026-Q2), bounded HHI stood between 3,242.17 and 3,293.58 across 92.83% covered wireless share (Reliance Jio 39.81%, Bharti Airtel 37.73%, Vodafone Idea 15.29%; 7.17% uncovered residual). *(Sources: trai_qpir_2026_q2, trai_qpir_2026_q2, trai_qpir_2026_q2)*
- TRAI HHI concentration for 2026-Q3 is blocked (3 quarantined observations): Calculated market share pending Q2 FY27 QPIR.


### Attributed Management & Regulatory Disclosures
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."
- According to TRAI disclosures (2026-Q3, p.25) [DOC-7]: "Annexure-VI Fixed-Wireless (UBR) Subscribers Base UBR- Fixed Wireless Subscribers TSPs Name → ↓Telecom Service Area August-26 September-26 *Only Reliance Jio Infocomm Limited has reported the information on the number of UBR FWA subscribers."


### TRAI Wireless Market Shares & Coverage-Gated HHI Bounds
*trai_regulatory_wireless (full market denominator; never re-normalized)*

| Quarter | Gate Status | Jio % (PERCENT) | Airtel % (PERCENT) | Vi % (PERCENT) | Uncovered % (PERCENT) | HHI Lower (HHI_POINTS_0_10000) | HHI Upper (HHI_POINTS_0_10000) | 
| --- | --- | --- | --- | --- | --- | --- | --- | 
| 2025-Q2 | ok | 41.26% | 33.54% | 17.44% | 7.76% | 3,131.5 | 3,191.7 | 
| 2025-Q3 | ok | 41.64% | 33.39% | 17.15% | 7.82% | 3,142.9 | 3,204.1 | 
| 2025-Q4 | insufficient_data | 39.77% | N/A | 15.79% | 44.44% | N/A | N/A | 
| 2026-Q1 | ok | 39.71% | 37.55% | 15.48% | 7.26% | 3,226.5 | 3,279.2 | 
| 2026-Q2 | ok | 39.81% | 37.73% | 15.29% | 7.17% | 3,242.2 | 3,293.6 | 
| 2026-Q3 | insufficient_data | N/A | N/A | N/A | 100.00% | N/A | N/A | 

**Formulas Applied:** `HHI_lower = sum(share_i^2)`; `HHI_upper = HHI_lower + (100 - covered_share)^2`

**Limitations:**
- TRAI market shares use full-market wireless subscriber totals (top-3 covered ~92.2%–92.8%); never re-normalized to 100%.
- Dec-2025 (2025-Q4) Airtel +71.72M M2M consolidation is quarantined; post-2025-Q4 share levels and YoY shifts carry STRUCTURAL_BREAK_CAVEAT.
- 2026-Q3 provisional Press Release 140 shares remain quarantined pending Q2 FY27 QPIR publication.

---

## 08. Competitive Benchmarking

**Section Status:** `ok`

Peer rankings and spread against comparable group means in 2026-Q3 (india_operator_reported).


### Observed Financial Facts
- In 2026-Q3 (india_operator_reported), Reliance Jio led revenue at 35307.00 Cr versus Vodafone Idea at 11884.00 Cr. *(Sources: airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3)*
- In 2026-Q3 (india_operator_reported), Reliance Jio led ebitda at 20505.00 Cr versus Vodafone Idea at 4981.00 Cr. *(Sources: airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3)*
- In 2026-Q3 (india_operator_reported), Bharti Airtel led ebitda_margin at 61.00% versus Vodafone Idea at 41.90%. *(Sources: airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3)*
- In 2026-Q3 (india_operator_reported), Bharti Airtel led arpu at 271.00 versus Vodafone Idea at 198.00. *(Sources: airtel_ir_pack_2026_q3, vi_bse_qr_2026_q3)*
- In 2026-Q3 (india_operator_reported), Bharti Airtel led subscribers at 377.22M versus Vodafone Idea at 194.40M. *(Sources: airtel_ir_pack_2026_q3, vi_bse_qr_2026_q3)*
- Vodafone Idea moved from peer rank #2 (2026-Q2) to #3 (2026-Q3) on EBITDA Margin. *(Sources: airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3, jio_presentation_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3)*


### Competitive Peer Scorecard — 2026-Q3
*Strictly isolated within scope_group=india_operator_reported*

| Metric | Rank | Operator | Scope | Value | Unit | Peer Mean | vs Mean % (PERCENT) | 
| --- | --- | --- | --- | --- | --- | --- | --- | 
| revenue | 1 | Reliance Jio | rjil_standalone | 35,307.00 | INR_CRORE | 26,044.70 | 35.56% | 
| revenue | 2 | Bharti Airtel | india_mobile | 30,943.10 | INR_CRORE | 26,044.70 | 18.81% | 
| revenue | 3 | Vodafone Idea | consolidated_india | 11,884.00 | INR_CRORE | 26,044.70 | -54.37% | 
| ebitda | 1 | Reliance Jio | rjil_standalone | 20,505.00 | INR_CRORE | 14,786.50 | 38.67% | 
| ebitda | 2 | Bharti Airtel | india_mobile | 18,873.50 | INR_CRORE | 14,786.50 | 27.64% | 
| ebitda | 3 | Vodafone Idea | consolidated_india | 4,981.00 | INR_CRORE | 14,786.50 | -66.31% | 
| ebitda_margin | 1 | Bharti Airtel | india_mobile | 61.00 | PERCENT | 53.67 | 13.66% | 
| ebitda_margin | 2 | Reliance Jio | rjil_standalone | 58.10 | PERCENT | 53.67 | 8.26% | 
| ebitda_margin | 3 | Vodafone Idea | consolidated_india | 41.90 | PERCENT | 53.67 | -21.93% | 
| arpu | 1 | Bharti Airtel | india_mobile | 271.00 | INR_PER_USER_MONTH | 234.50 | 15.57% | 
| arpu | 2 | Vodafone Idea | consolidated_india | 198.00 | INR_PER_USER_MONTH | 234.50 | -15.57% | 
| subscribers | 1 | Bharti Airtel | india_mobile | 377.22 | MILLION_SUBSCRIBERS | 285.81 | 31.98% | 
| subscribers | 2 | Vodafone Idea | consolidated_india | 194.40 | MILLION_SUBSCRIBERS | 285.81 | -31.98% | 

**Formulas Applied:** `pct_vs_peer_mean = (value - peer_mean) / peer_mean * 100`

**Limitations:**
- Non-comparable consolidated perimeters (JPL consolidated, Airtel Global consolidated) are never pooled into India Mobile peer means.

---

## 09. Revenue Growth Decomposition

**Section Status:** `partial_data`

Laspeyres identity decomposition separating subscriber volume effect, ARPU pricing uplift, interaction, and non-subscriber residual.


### Observed Financial Facts
- Over 2026-Q2 to 2026-Q3, Bharti Airtel (india_mobile) recorded INR +1014.20 Cr reported revenue change: model subscriber effect INR +56.71 Cr, ARPU effect INR +790.67 Cr, interaction INR +1.50 Cr, and unexplained non-mobile/mix residual INR +165.32 Cr. *(Sources: airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q2, airtel_ir_pack_2026_q3, airtel_ir_pack_2026_q3, airtel_ir_pack_2026_q3)*
- Over 2025-Q2 to 2026-Q3, Bharti Airtel (india_mobile) recorded INR +3546.50 Cr reported revenue change: model subscriber effect INR +1082.10 Cr, ARPU effect INR +2285.61 Cr, interaction INR +90.90 Cr, and unexplained non-mobile/mix residual INR +87.89 Cr. *(Sources: airtel_ir_pack_2025_q2, airtel_ir_pack_2025_q2, airtel_ir_pack_2025_q2, airtel_ir_pack_2026_q3, airtel_ir_pack_2026_q3, airtel_ir_pack_2026_q3)*
- Over 2026-Q2 to 2026-Q3, Vodafone Idea (consolidated_india) recorded INR +195.00 Cr reported revenue change: model subscriber effect INR +76.05 Cr, ARPU effect INR +173.79 Cr, interaction INR +1.17 Cr, and unexplained non-mobile/mix residual INR -56.01 Cr. *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3)*
- Over 2025-Q2 to 2026-Q3, Vodafone Idea (consolidated_india) recorded INR +861.50 Cr reported revenue change: model subscriber effect INR -175.23 Cr, ARPU effect INR +1245.51 Cr, interaction INR -20.79 Cr, and unexplained non-mobile/mix residual INR -187.99 Cr. *(Sources: vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_bse_qr_2026_q3, vi_qr_2025_q2, vi_qr_2025_q2, vi_qr_2025_q2)*
- Reliance Jio (rjil_standalone) growth decomposition is blocked because rjil_standalone does not disclose ARPU or subscriber counts (isolated under digital_services_jpl).


### Subscriber vs. ARPU Revenue Growth Decomposition
*Model_Revenue = Subscribers_M * ARPU_INR * 0.3; strictly within single reporting_scope*

| Operator | Scope | Interval | Reported Delta (INR_CRORE) | Model Delta (INR_CRORE) | Sub Effect (INR_CRORE) | ARPU Effect (INR_CRORE) | Residual (INR_CRORE) | 
| --- | --- | --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | india_mobile | 2026-Q2->2026-Q3 | ₹1,014.2 Cr | ₹848.9 Cr | ₹56.7 Cr | ₹790.7 Cr | ₹165.3 Cr | 
| Bharti Airtel | india_mobile | 2025-Q2->2026-Q3 | ₹3,546.5 Cr | ₹3,458.6 Cr | ₹1,082.1 Cr | ₹2,285.6 Cr | ₹87.9 Cr | 
| Vodafone Idea | consolidated_india | 2026-Q2->2026-Q3 | ₹195.0 Cr | ₹251.0 Cr | ₹76.1 Cr | ₹173.8 Cr | ₹-56.0 Cr | 
| Vodafone Idea | consolidated_india | 2025-Q2->2026-Q3 | ₹861.5 Cr | ₹1,049.5 Cr | ₹-175.2 Cr | ₹1,245.5 Cr | ₹-188.0 Cr | 

**Formulas Applied:** `Sub_Effect = dSubs * ARPU_0 * 0.3`; `ARPU_Effect = Subs_0 * dARPU * 0.3`; `Interaction_Effect = dSubs * dARPU * 0.3`

**Limitations:**
- Model-estimated subscriber revenue uses EoP Subscribers * Reported ARPU * 3 / 10 (INR Cr) and is explicitly distinct from actual GAAP Operating Revenue.
- Unexplained residual captures enterprise/FTTH/DTH/interconnect/digital services revenue plus EoP vs. average-quarter subscriber timing.

---

## 10. Strategic Developments & Management Commentary

**Section Status:** `ok`

Extracted 8 attributable management and regulatory commentary passages via hybrid retrieval, each anchored to page numbers and SHA-256 verified filings.


### Attributed Management & Regulatory Disclosures
- According to AIRTEL disclosures (2026-Q2, p.20) [DOC-1]: "Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider"
- According to TRAI disclosures (2026-Q3, p.10) [DOC-2]: "(B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. • LSA wise information on the wireless (5G FWA) subscriber base is available at Annexure-V."
- According to VI disclosures (2026-Q1, p.14) [Forward-Looking] [DOC-3]: "Alongside 5G rollout, we continue to invest in expanding our high-speed broadband network by adding new 4G sites and upgrading our core and transmission network for high speed broadband network. We added over 17,300 new unique broadband towers during the year, our total unique broadband towers count now stands at over 202,000."
- According to VI disclosures (2026-Q2, p.13) [Forward-Looking] [DOC-4]: "This pace of network roll-out reinforces our focus towards superior customer experience through enhanced indoor coverage, in addition to adding more sites to expand our capacity."
- According to JIO disclosures (2026-Q3, p.6) [DOC-5]: "Quarterly Performance (2Q FY27 vs 2Q FY26) • Operating revenue increased 11.4% Y-o-Y driven by subscriber addition, higher ARPU and healthy growth in digital services. Particulars UoM 2Q FY27 1Q FY27 2Q % chg."
- According to JIO disclosures (2026-Q1, p.6) [DOC-6]: "Quarterly Performance (4Q FY26 vs 4Q FY25) • Operating revenue increased 12.6% Y-o-Y led by strong subscriber addition, higher ARPU and continued growth in digital services. • Per capita data consumption was 42.3 GB/ month with total data traffic growth of ~35% Y-o-Y during 4Q FY26."
- According to TRAI disclosures (2026-Q3, p.25) [DOC-7]: "Annexure-VI Fixed-Wireless (UBR) Subscribers Base UBR- Fixed Wireless Subscribers TSPs Name → ↓Telecom Service Area August-26 September-26 *Only Reliance Jio Infocomm Limited has reported the information on the number of UBR FWA subscribers."
- According to JIO disclosures (2026-Q2, p.5) [DOC-8]: "Quarterly Performance (1Q FY27 vs 1Q FY26) • Operating revenue increased 11.8% Y-o-Y driven by continued gains in subscriber market share, organic ARPU growth and scale up of digital services. Particulars UoM 1Q FY27 4Q 1Q % chg."


### Retrieved Filing & Regulatory Evidence Passages
*Untrusted PDF text sanitized against prompt injection; statements attributed exclusively to issuing filing*

| Ref | Entity | Quarter | Source ID | Pages | Forward-Looking | Verified Excerpt | 
| --- | --- | --- | --- | --- | --- | --- | 
| DOC-1 | Bharti Airtel | 2026-Q2 | airtel_ir_pack_2026_q2 | p.20 | No | Airtel brings faster speeds and wider 5G coverage to millions with 2900+ new sites We have successfully deployed over 2,900 new 5G sites across India’s Upper North region over the past 12 months, massively expanding our footprint across Punjab (1,066+ sites), Haryana (954+ sites), Jammu & Kashmir (619+ sites), and Himachal Pradesh (276+ sites) to deliver faster speeds, wider coverage, and a enhanced network experience for our… | 
| DOC-2 | INDUSTRY_REGULATOR | 2026-Q3 | trai_sub_pr_2026_q3 | p.10 | No | (B) Wireless (FWA) subscriber Base • At present, fixed wireless access (FWA) based services are being provided under two categories viz. a) 5G FWA i.e. FWA using 5G radio access technology; and b) UBR FWA i.e. FWA using Unlicensed Band Radio (UBR) technology. • The number of wireless (5G FWA) subscribers increased from 13.45 million at the end of August 2026 to 13.61 million at the end of September 2026 with subscriptions in urban and… | 
| DOC-3 | Vodafone Idea | 2026-Q1 | vi_qr_2026_q1 | p.14 | Yes | Alongside 5G rollout, we continue to invest in expanding our high-speed broadband network by adding new 4G sites and upgrading our core and transmission network for high speed broadband network. We added over 17,300 new unique broadband towers during the year, our total unique broadband towers count now stands at over 202,000. Our 4G population coverage increased to 86.3% as of March, 2026. We brought 48.2 million incremental… | 
| DOC-4 | Vodafone Idea | 2026-Q2 | vi_bse_fin_2026_q2 | p.13 | Yes | This pace of network roll-out reinforces our focus towards superior customer experience through enhanced indoor coverage, in addition to adding more sites to expand our capacity. With our planned investments, the 4G population coverage in the 17 circles is expected to increase to over 95%. The Customer ARPU increased to Rs. 195 in Q1FY27 from Rs. 177 in Q1FY26, a YoY increase of 10.2% - highest in the industry; primarily supported by… | 
| DOC-5 | Reliance Jio | 2026-Q3 | ril_media_release_2026_q3 | p.6 | No | Quarterly Performance (2Q FY27 vs 2Q FY26) • Operating revenue increased 11.4% Y-o-Y driven by subscriber addition, higher ARPU and healthy growth in digital services. • EBITDA increased by 16.6% Y-o-Y driven by revenue growth, operating leverage and margin expansion of 250 bps. • PAT increased 13.7% Y-o-Y with EBITDA growth offset by higher finance costs due to 5G asset capitalization in March 2026. B. OPERATIONAL UPDATE Sr. No.… | 
| DOC-6 | Reliance Jio | 2026-Q1 | ril_media_release_2026_q1 | p.6 | No | Annual Performance • Sustained double-digit revenue growth driven by organic ARPU growth with improving subscriber mix in mobility, scale up of home connects and growth in digital services. • Robust EBITDA growth on account of revenue increase and strong operating leverage driving 190 bps expansion in margins. • Depreciation increase led by higher network utilisation and addition to the gross block. • PAT growth driven by flow through… | 
| DOC-7 | INDUSTRY_REGULATOR | 2026-Q3 | trai_sub_pr_2026_q3 | p.25 | No | Annexure-VI Fixed-Wireless (UBR) Subscribers Base UBR- Fixed Wireless Subscribers TSPs Name → ↓Telecom Service Area August-26 September-26 *Only Reliance Jio Infocomm Limited has reported the information on the number of UBR FWA subscribers. | 
| DOC-8 | Reliance Jio | 2026-Q2 | ril_media_release_2026_q2 | p.5 | No | Quarterly Performance (1Q FY27 vs 1Q FY26) • Operating revenue increased 11.8% Y-o-Y driven by continued gains in subscriber market share, organic ARPU growth and scale up of digital services. • EBITDA increased by 15.1% Y-o-Y driven by strong double digit revenue growth and margin expansion of 150 bps. • PAT increased 9.2% Y-o-Y with EBITDA growth offset by higher finance costs and depreciation charge due to 5G asset capitalisation.… | 

**Limitations:**
- Forward-looking management statements reflect company disclosures rather than Quantour forecasts.
- TRAI 2026-Q3 QPIR remains unpublished (1/28 manifest sources inaccessible).

---

## 11. Risks, Uncertainties & Analytical Limitations

**Section Status:** `ok`

Comprehensive inventory of quarantined series, structural breaks, explicit NULL disclosures, and methodological constraints.


### Observed Financial Facts
- Within the audited history through 2026-Q3, 10 observations are quarantined and 16 cells remain explicit SQL NULLs across 32 validation log entries.
- Document corpus processed 28 manifest documents; 1 source(s) inaccessible (trai_qpir_2026_q3).


### Quarantined Observations & Preserved Disclosure Gaps
*Preserved cleanly in audit storage rather than overwritten or interpolated*

| Entity | Quarter | Metric | Scope | Audit Status | Audit Reason | 
| --- | --- | --- | --- | --- | --- | 
| Bharti Airtel | 2025-Q4 | market_share | trai_wireless_total | quarantined | Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation. | 
| Bharti Airtel | 2026-Q3 | market_share | trai_wireless_total | quarantined | Calculated market share pending Q2 FY27 QPIR. | 
| Bharti Airtel | 2025-Q4 | subscribers | trai_wireless_total | quarantined | Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation. | 
| Bharti Airtel | 2026-Q3 | subscribers | trai_wireless_total | quarantined | Annexure totals pending Q2 FY27 QPIR. | 
| Reliance Jio | 2026-Q3 | market_share | trai_wireless_total | quarantined | Calculated market share pending Q2 FY27 QPIR. | 
| Reliance Jio | 2026-Q3 | subscribers | trai_wireless_total | quarantined | Annexure totals pending Q2 FY27 QPIR. | 
| Vodafone Idea | 2025-Q4 | ebitda | consolidated_india | quarantined | Superseded by authoritative restatement in vi_bse_qr_2026_q3 (4816.0 -> 4818.0) | 
| Vodafone Idea | 2025-Q4 | ebitda_margin | consolidated_india | quarantined | Superseded by authoritative restatement in vi_bse_qr_2026_q3 (42.5 -> 42.6) | 
| Vodafone Idea | 2026-Q3 | market_share | trai_wireless_total | quarantined | Calculated market share pending Q2 FY27 QPIR. | 
| Vodafone Idea | 2026-Q3 | subscribers | trai_wireless_total | quarantined | Annexure totals pending Q2 FY27 QPIR. | 
| Bharti Airtel | 2025-Q2 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Bharti Airtel | 2025-Q3 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Bharti Airtel | 2025-Q4 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Bharti Airtel | 2026-Q1 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Bharti Airtel | 2026-Q2 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Bharti Airtel | 2026-Q3 | arpu | consolidated_group | missing (not_applicable) | Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets. | 
| Reliance Jio | 2025-Q2 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2025-Q3 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2025-Q4 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2026-Q1 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2026-Q2 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2026-Q3 | capex | digital_services_jpl | missing (unknown_not_disclosed) | Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported). | 
| Reliance Jio | 2025-Q4 | ebitda_margin | rjil_standalone | missing (unknown_not_disclosed) | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. | 
| Reliance Jio | 2026-Q1 | ebitda_margin | rjil_standalone | missing (unknown_not_disclosed) | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. | 
| Reliance Jio | 2026-Q2 | ebitda_margin | rjil_standalone | missing (unknown_not_disclosed) | Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation. | 
| Vodafone Idea | 2026-Q2 | capex | consolidated_india | missing (unknown_not_disclosed) | Primary BSE Reg 33 filing omits Capex; Q1 FY27 standalone Quarterly Report PDF is not statically exposed on portal. | 

**Limitations:**
- Short historical window (n=6 quarters): default CAGR requires 8 quarters and 2.0 years; no statistical significance testing is claimed.
- TRAI Dec-2025 (2025-Q4) Airtel +71.72M M2M wireless shift is quarantined; post-break TRAI shares carry structural break warnings.
- TRAI 2026-Q3 Press Release 140 provisional shares remain quarantined pending official Q2 FY27 QPIR publication.
- Jio does not report standalone quarterly CAPEX, and Jio ARPU/subscribers belong strictly to consolidated jpl_digital_consolidated.
- Vodafone Idea Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA (~20.9-22.0 pp wedge) must never be conflated.
- Document corpus processed 28 manifest documents; 1 source(s) inaccessible (trai_qpir_2026_q3).

---

## 12. Calculation Methodology

**Section Status:** `ok`

Exact financial formulas, additivity guards, scope isolation boundaries, and configured materiality thresholds used in quarterly_industry_benchmark.


### Observed Financial Facts
- Applied 16 documented business materiality rules across financial, operational, ranking, and data-integrity dimensions.


### Configured Materiality Thresholds
*Operational prioritization via configured business materiality thresholds, not a statistical hypothesis test (short horizon n<=6 quarters); co-movement does not imply causation.*

| Dimension | Basis | Medium Trigger | High Trigger | Analytical Rationale | 
| --- | --- | --- | --- | --- | 
| Operating Revenue | qoq_pct | 2.0 % | 5.0 % | Sequential quarterly revenue swing >=2.0% (5.0% high) highlights topline acceleration or contraction. | 
| Operating Revenue | yoy_pct | 5.0 % | 10.0 % | Year-over-year revenue shift >=5.0% (10.0% high) captures structural scale expansion above tariff inflation. | 
| EBITDA | qoq_pct | 3.0 % | 6.0 % | Sequential EBITDA change >=3.0% (6.0% high) flags operating leverage or cost-base inflection. | 
| EBITDA | yoy_pct | 6.0 % | 12.0 % | Annual EBITDA growth >=6.0% (12.0% high) captures sustained cash-earnings momentum. | 
| EBITDA Margin | qoq_pp | 0.5 pp | 1.5 pp | Sequential margin move >=0.50 pp (50 bps; 150 bps high) reflects meaningful profitability shift. | 
| EBITDA Margin | yoy_pp | 1.0 pp | 2.5 pp | Annual margin expansion/compression >=1.00 pp (250 bps high) tracks multi-quarter operating efficiency. | 
| CAPEX Intensity | qoq_pp | 2.0 pp | 5.0 pp | Quarterly capex-to-revenue swing >=2.00 pp (5.00 pp high) tracks 5G deployment phasing. | 
| CAPEX Intensity | yoy_pp | 3.0 pp | 6.0 pp | Year-over-year capex intensity move >=3.00 pp (6.00 pp high) signals investment cycle step-ups or moderation. | 
| Monthly ARPU | qoq_pct | 1.5 % | 4.0 % | Sequential ARPU move >=1.5% (4.0% high) isolates tariff pass-through and subscriber mix upgrades. | 
| Monthly ARPU | yoy_pct | 4.0 % | 8.0 % | Annual ARPU shift >=4.0% (8.0% high) measures monetization durability. | 
| Total Subscribers | qoq_pct | 1.0 % | 2.5 % | Sequential customer base change >=1.0% (2.5% high) highlights churn/acquisition shifts. | 
| Total Subscribers | yoy_pct | 2.5 % | 5.0 % | Annual subscriber swing >=2.5% (5.0% high) identifies persistent net additions or losses. | 
| TRAI Wireless Share | qoq_pp | 0.25 pp | 0.75 pp | Quarterly regulatory share shift >=0.25 pp (0.75 pp high) reflects meaningful subscriber reallocation. | 
| TRAI Wireless Share | yoy_pp | 0.5 pp | 1.5 pp | Annual regulatory share move >=0.50 pp (1.50 pp high) captures competitive share drift. | 
| Peer Rank Shift | rank_shift | 1.0 rank | 2.0 rank | Any change in ordinal competition rank within an identical scope_group. | 
| Data Integrity & Quarantine | data_quality | 1.0 event | 1.0 event | Quarantined observations, structural breaks, or newly unreported required disclosures in target period. | 

**Formulas Applied:** `QoQ_pct = (V_t - V_{t-1}) / V_{t-1} * 100`; `YoY_pct = (V_t - V_{t-4}) / V_{t-4} * 100`; `CAPEX_Intensity = (CAPEX / Revenue) * 100`; `HHI_lower = sum(share_i^2); HHI_upper = HHI_lower + (100 - sum_valid)^2`; `Model_Rev = Subs_M * ARPU_INR * 0.3`

**Limitations:**
- Operational prioritization via configured business materiality thresholds, not a statistical hypothesis test (short horizon n<=6 quarters); co-movement does not imply causation.

---

## 13. Source References

**Section Status:** `ok`

Registry of 27 primary investor filings, BSE disclosures, and TRAI regulatory documents cited across report claims.


### Observed Financial Facts
- All quantitative values and filing quotes trace directly to 27 verified official sources. *(Sources: airtel_ir_pack_2025_q2, airtel_ir_pack_2025_q3, airtel_ir_pack_2025_q4, airtel_ir_pack_2026_q1, airtel_ir_pack_2026_q2)*


### Primary Source & Verification Registry
*Official PDF checksums and URLs preserved verbatim from ingestion manifest*

| Source ID | Publisher | Document Title | Published | Pages | Status | SHA-256 | 
| --- | --- | --- | --- | --- | --- | --- | 
| airtel_ir_pack_2025_q2 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q1 FY26, Ended Jun 30, 2025) | 2025-08-05 | 4, 44, 46 | cached | dc2795230deb | 
| airtel_ir_pack_2025_q3 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q2 FY26, Ended Sep 30, 2025) | 2025-11-03 | 4, 44, 46 | cached | de8fca5264f5 | 
| airtel_ir_pack_2025_q4 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q3 FY26, Ended Dec 31, 2025) | 2026-02-05 | 4 | cached | 19d7f12e22d6 | 
| airtel_ir_pack_2026_q1 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q4 FY26, Ended Mar 31, 2026) | 2026-05-13 | 4, 46, 48 | cached | 2fd7deb77b26 | 
| airtel_ir_pack_2026_q2 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q1 FY27, Ended Jun 30, 2026) | 2026-07-31 | 4, 20, 42, 44 | cached | e7617c54d7c0 | 
| airtel_ir_pack_2026_q3 | Bharti Airtel Limited | Quarterly IR Pack - Bharti Airtel Consolidated (Q2 FY27, Ended Sep 30, 2026) | 2026-10-28 | 4, 44, 46 | cached | 1ed5b8c548c8 | 
| jio_analyst_pres_2025_q2 | Reliance Industries Limited | RIL Analyst Presentation - Q1 FY26 (Digital Services Section) | 2025-07-18 | 22 | cached | 5b19e1b8bb9d | 
| jio_presentation_2026_q3 | Jio Platforms Limited | Jio Platforms Limited Financial Presentation - Q2 FY27 (Ended Sep 30, 2026) | 2026-10-30 | 16, 17 | cached | b3414eaff4eb | 
| ril_media_release_2025_q2 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q1 FY26 Financial & Operational Performance (Jio Platforms) | 2025-07-18 | 4, 5 | cached | ce3f74a4a401 | 
| ril_media_release_2025_q3 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q2 FY26 Financial & Operational Performance (Jio Platforms) | 2025-10-17 | 4, 5 | cached | 1e6b5bc1d3f3 | 
| ril_media_release_2025_q4 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q3 FY26 Financial & Operational Performance (Jio Platforms) | 2026-01-16 | 4, 5 | cached | a42bd6658aaa | 
| ril_media_release_2026_q1 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q4 FY26 Financial & Operational Performance (Jio Platforms) | 2026-04-24 | 5, 6 | cached | 2c9080813978 | 
| ril_media_release_2026_q2 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q1 FY27 Financial & Operational Performance (Jio Platforms) | 2026-07-17 | 4, 5 | cached | cc99e455d250 | 
| ril_media_release_2026_q3 | Reliance Industries Limited / Jio Platforms Limited | RIL Media Release - Q2 FY27 Financial & Operational Performance (Jio Platforms) | 2026-10-30 | 5, 6 | cached | c737e8582683 | 
| trai_qpir_2025_q2 | Telecom Regulatory Authority of India (TRAI) | Indian Telecom Services Performance Indicators: April - June 2025 | 2025-09-03 | 31 | cached | 90555a3891bd | 
| trai_qpir_2025_q3 | Telecom Regulatory Authority of India (TRAI) | Indian Telecom Services Performance Indicators: July - September 2025 | 2025-12-03 | 33 | cached | 1213bf904b7b | 
| trai_qpir_2025_q4 | Telecom Regulatory Authority of India (TRAI) | Indian Telecom Services Performance Indicators: October - December 2025 | 2026-03-03 | 33 | cached | d1bb92546460 | 
| trai_qpir_2026_q1 | Telecom Regulatory Authority of India (TRAI) | Indian Telecom Services Performance Indicators: January - March 2026 | 2026-06-22 | 33, 47 | cached | 1d826e7397a3 | 
| trai_qpir_2026_q2 | Telecom Regulatory Authority of India (TRAI) | Indian Telecom Services Performance Indicators: April - June 2026 | 2026-10-12 | 35, 49 | cached | fefa37efa156 | 
| trai_sub_pr_2026_q3 | Telecom Regulatory Authority of India (TRAI) | TRAI Press Release No. 140/2026: Telecom Subscription Data as on September 30, 2026 | 2026-10-29 | 6, 10, 20, 25 | cached | c93754524a1f | 
| vi_bse_fin_2026_q2 | Vodafone Idea Limited (via BSE India) | Vodafone Idea Unaudited Consolidated Financial Results - Q1 FY27 (Ended Jun 30, 2026) | 2026-08-10 | 13 | cached | 28b60cca7fc5 | 
| vi_bse_qr_2026_q3 | Vodafone Idea Limited (via BSE India) | Vodafone Idea Quarterly Report - Q2 FY27 (Ended Sep 30, 2026) | 2026-11-12 | 4, 5, 7 | cached | c7e27520522b | 
| vi_pr_2026_q1 | Vodafone Idea Limited | Vodafone Idea Press Release - Q4 FY26 & Full Year FY26 Results (Capex Disclosure) | 2026-05-16 | 2 | cached | d0fc15fe8596 | 
| vi_qr_2025_q2 | Vodafone Idea Limited | Vodafone Idea Quarterly Report - Q1 FY26 (Ended Jun 30, 2025) | 2025-08-14 | 10, 12, 13 | cached | 52939f767b3f | 
| vi_qr_2025_q3 | Vodafone Idea Limited | Vodafone Idea Quarterly Report - Q2 FY26 (Ended Sep 30, 2025) | 2025-11-10 | 11, 13, 14 | cached | da0786cd41a7 | 
| vi_qr_2025_q4 | Vodafone Idea Limited | Vodafone Idea Quarterly Report - Q3 FY26 (Ended Dec 31, 2025) | 2026-01-27 | 10, 12, 13 | cached | 6ddb1df1e665 | 
| vi_qr_2026_q1 | Vodafone Idea Limited | Vodafone Idea Quarterly Report - Q4 FY26 (Ended Mar 31, 2026) | 2026-05-16 | 11, 13, 14 | cached | f90b60e36741 | 


---

## Methodology Appendix

| Topic | Formula | Unit | Scope Isolation Rule | Analytical Notes |
| --- | --- | --- | --- | --- |
| Scope Group Isolation | `Comparisons permitted strictly inside single scope_group + unit + currency` | Categorical boundary | Primary perimeter: india_operator_reported; isolated scopes labeled explicitly. | Prevents pooling Airtel Global Consolidated (~35% larger) or Jio Platforms Consolidated with India Mobile operations. |
| Sequential (QoQ) & Annual (YoY) Growth | `pct = (V_t - V_{t-k}) / V_{t-k} * 100; pp = V_t - V_{t-k} (for ratios/shares)` | PERCENT / PERCENTAGE_POINTS | Requires calendar-contiguous period_seq difference of exactly 1Q or 4Q. | Zero or negative denominators return explicit NULL pct_change with diagnostic warnings. |
| Revenue Growth Decomposition | `Sub_Effect = dSubs * ARPU_0 * 0.3; ARPU_Effect = Subs_0 * dARPU * 0.3; Interaction = dSubs * dARPU * 0.3` | INR_CRORE | Exact (company_id, reporting_scope) match across revenue, arpu, and subscribers. | Captures residual non-ARPU/enterprise/fixed revenue separately from consumer wireless identity. |
| Coverage-Gated TRAI HHI Concentration | `HHI_lower = sum(share_i^2); HHI_upper = HHI_lower + (100 - sum_valid)^2` | HHI_POINTS_0_10000 | trai_regulatory_wireless; gated on zero quarantined rows and >=80% market coverage. | Never re-normalizes covered top-3 operators to 100%. |
| EBITDA Lease Reconciliation | `Wedge_pp = Post_IndAS116_Margin - Pre_IndAS116_Cash_Margin` | PERCENTAGE_POINTS | reconciliation_only (Vodafone Idea india_operator_reported vs pre_indas116_cash). | Quantifies lease depreciation/interest capitalization without mixing Pre- and Post-Ind AS 116 scopes. |

---

## Automated Verification & Governance Audit

- **Claims Checked:** 63 / 63 verified
- **Numeric Checks Passed:** 184 / 184
- **Unit Checks Passed:** `True` | **Period Alignment:** `True` | **Scope Compatibility:** `True` | **Formulas:** `True`
- **Citations Valid:** 161 / 161 | **Unsupported Claims:** 0 | **Causal Violations:** 0
- **Review Governance:** `validated` *(Automated verification strictly precedes and never substitutes for human analyst review.)*
