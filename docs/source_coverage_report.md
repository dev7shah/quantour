# Quantour Phases 1–3 — Source Coverage Report & Unresolved Data Gaps

## December 2026 Source Backfill

The December 7 local refresh increased validated coverage from **747 to 857 observations** across the two industries. Existing validated observations retained their values, original source references, and ingestion history.

| Primary source | Coverage added |
| --- | --- |
| [TRAI July–September 2026 Performance Indicators Report](https://www.trai.gov.in/sites/default/files/2026-12/QPIR_01122026.pdf) and [earlier quarterly reports](https://www.trai.gov.in/release-publication/reports/performance-indicators-reports) | 91 valid observations. Table 1.11 adds six September national wireless observations. Tables 1.17 and 1.19 add 85 valid rows for the rural wireless and mobile-only series over six quarters. The earlier September release remains in the audit trail, and the December 2025 Airtel M2M structural break stays excluded from comparisons. |
| [BSE-filed Vodafone Idea August 2026 earnings call transcript](https://www.bseindia.com/xml-data/corpfiling/AttachLive/70ef6137-942c-4bf2-b275-5ecff44fe8c3.pdf) | The June 2026 quarter's reported network capex of ₹1,930 crore, PDF page 6. |
| [NSE June 2025](https://nsearchives.nseindia.com/corporate/ICICI2022_19072025145326_NSEBSE_19072025_.pdf#page=11), [December 2025](https://nsearchives.nseindia.com/corporate/ICICI2022_17012026151053_NSEBSE_17012026.pdf#page=11) and [June 2026](https://nsearchives.nseindia.com/corporate/ICICI2022_18072026144633_NSEBSE_18072026_.pdf#page=12) ICICI filings | Nine consolidated figures. Deposits and advances come from the reported period-end balance sheet, with the credit-to-deposit ratio derived from those two values. |
| NSE HDFC Bank standalone XBRL and the Reliance Jio September 2026 results presentation | Six explicitly non-annualised HDFC quarterly ROA observations and three RJIL EBITDA margins derived from same-quarter EBITDA and operating revenue on the same slide. |

The **TRAI mobile only** and **TRAI rural wireless** scopes and HDFC’s as-filed quarterly ROA are available in the terminal, web dashboard, and MCP. Use national TRAI wireless for market concentration. Banking-system aggregates provide macro context. Group balance-sheet gaps require the corresponding bank's consolidated disclosure. [MCP metric and scope IDs](mcp_server_guide.md#verified-telecom-and-banking-series), [RBI statistical releases](https://www.rbi.org.in/Scripts/Pr_DataRelease.aspx?SectionID=354)

---

## Part 2 Corporate Intelligence Live Coverage (`corporate_intelligence.duckdb`)

Live local Part 2 synchronization (`quantour corporate backfill --lookback-months 24`) populates `data/provider_cache/corporate_intelligence.duckdb` without mutating `data/processed/quantour.duckdb` (`914` audited observations across `133` sources) or `data/rag/index` (`5,925` chunks):

- **Aggregate Inventory (`8` Entities)**: `2,834` raw announcements, `2,455` deduplicated canonical events (preserving strict standalone vs. consolidated event isolation), `88` quarterly earnings releases (`39` `verified_in_warehouse`, `24` `extracted_needs_review`, `5` `staged_needs_review`, `17` `skipped_non_financial`, `3` `restatement_or_conflict_needs_review`; `0` pending), `544` earnings/board/AGM calendar entries, `106` validated/reconciled corporate actions, and `3,081` tracked document records (`794` indexed across PDF, XBRL, and iXBRL HTML totaling `46,057` chunks across `797` manifest sources in `data/rag/corporate_index/`, `2,149` explicitly skipped with recorded triage reasons, `108` duplicate, `20` quarantined, `10` failed, `0` unreviewed discovered backlog).
- **Per-Entity Live Counts**:

| Entity (`entity_id`) | Announcements | Events | Actions | Earnings Releases | Latest Disclosure (UTC) |
|---|---:|---:|---:|---:|---|
| `airtel` | 563 | 557 | 20 | 14 | `2026-12-09T10:37:07Z` |
| `axis` | 527 | 520 | 19 | 12 | `2026-12-08T13:34:28Z` |
| `hdfc` | 403 | 396 | 21 | 15 | `2026-12-07T17:52:07Z` |
| `icici` | 566 | 564 | 20 | 15 | `2026-12-08T05:31:37Z` |
| `jio` (`JPL`) | 27 | 27 | 0 | 2 | `2026-12-02T17:11:47Z` |
| `reliance` | 422 | 68 | 20 | 16 | `2026-12-01T10:53:50Z` |
| `rjil` | 13 | 13 | 0 | 0 | `2026-10-29T18:30:00Z` |
| `vi` | 313 | 310 | 6 | 14 | `2026-12-04T10:16:27Z` |

- **Transparent Provider Gaps & Honesty**:
  - **BSE Corporate API (`bse_corporate`)**: Direct requests to `api.bseindia.com` returned **`HTTP 403 Access Denied`** (`status="blocked_403"`). No WAF bypass or scraping workaround is used; authorized CSV/JSON exports are ingestible via `quantour corporate import-bse` or `POST /api/v1/local/corporate/import-bse`.
  - **SEC EDGAR (`sec_edgar`)**: Covers ADR filers with explicit CIKs (`hdfc`: `0001144967`, `icici`: `0001103838`); reports `unconfigured` unless `QUANTOUR_SEC_USER_AGENT` is set.
  - **Jio Platforms (`jio`) Corporate Actions**: `0` dividend/split actions recorded post Oct 2026 listing; yields remain `null`.

---

## Part 3 Regulatory & Macroeconomic Live Coverage (`regulatory_intelligence.duckdb`)

Live local Part 3 backfill populates `data/provider_cache/regulatory_intelligence.duckdb` and BM25 index `data/rag/regulatory_index/` completely separate from `data/processed/quantour.duckdb` (`914` observations across `133` sources) and `data/rag/index` (`5,925` chunks):

- **Aggregate Inventory (`113` Registered Series)**: **`15,242`** observations (`15,240` `valid`, **`2` `needs_review`** for the `Dec 2025` Airtel M2M consolidation break, **`0` `quarantined`**), **`65`** MPC/policy events, **`113`** registered official documents (`2,613` indexed narrative BM25 chunks across `110` extracted sources in `data/rag/regulatory_index/`), and **`85`** preserved observation revisions.
- **Category-Level Coverage (Directly Verified Live Cache)**:

| Category | Series | Observations | Earliest Date | Latest Date | Latest Pub Date | Notes |
|---|---:|---:|---|---|---| --- |
| `fx` | 5 | 4,720 | `2022-04-12` | `2026-12-09` | `2026-12-09` | Official FBIL/RBI reference rates (`USD`, `EUR`, `GBP`, `AED`, and `JPY` scaled per `1 JPY`). |
| `monetary_policy` | 7 | 1,251 | `2008-04-26` | `2026-11-27` | `2026-12-04` | Effective-date policy corridor (`Repo`, `SDF`, `MSF`, `Reverse Repo`, `Bank Rate`, `CRR`, `SLR`) + `65` MPC events. |
| `liquidity` | 10 | 871 | `2022-04-30` | `2026-12-08` | `2026-12-09` | Daily MMO & HBS (`Sec F` `-`=injection/`+`=absorption sign fidelity preserved). |
| `money_market` | 5 | 832 | `2023-12-08` | `2026-12-08` | `2026-12-09` | Daily `WACR`, `TREPS`, Market Repo rates & volumes vs Repo corridor. |
| `yields` | 10 | 1,134 | `2021-04-30` | `2026-11-27` | `2026-12-04` | SGL secondary G-Sec points (no curve interpolation) + FBIL `10Y` par + T-Bill auction cutoffs. |
| `banking_system` | 9 | 1,085 | `2022-01-31` | `2026-11-15` | `2026-11-27` | SCB deposits, credit, investments & CD ratio (`WSS` + `HBS`). |
| `monetary_aggregates` | 9 | 1,403 | `2022-04-30` | `2026-11-27` | `2026-12-04` | `M0`, `M3`, currency in circulation & FX reserves (`FCA`, `Gold`, `SDR`, `IMF RTP`). |
| `sectoral_credit` | 28 | 2,482 | `2019-01-18` | `2026-10-31` | `2026-10-31` | Hierarchical `L0`–`L2` (`SIBC` + `HBS 168/169`) non-food sectoral credit (`0` parent+child double counting). |
| `macro_context` | 6 | 206 | `2022-06-30` | `2026-06-30` | `2026-06-30` | `CPI` (2012 vs 2024 isolated), `WPI`, `IIP`, `GDP`, and Merchandise Trade (`HBS`). |
| `telecom_regulatory` | 24 | 1,258 | `2021-03-31` | `2026-10-31` | `2026-12-01` | **`42`** TRAI monthly releases (`2023-03`–`2026-10`) + **`23`** quarterly QPIRs (`2021-Q1`–`2026-Q3`, `77` GR/AGR/ARPU obs + Dec-25 break). |

- **Transparent Provider Gaps & Honesty**:
  - **Direct `fbil.org.in` Portal (`fbil_reference_rate`)**: Gated by Google reCAPTCHA (`status="blocked"`). Zero anti-bot bypass is attempted; RBI's official `ReferenceRateArchive.aspx` (`Apr 2022`–present) & `HBS Table 223` + `quantour regulatory import` supply verified coverage.
  - **TRAI Dec 2025 (`PR_No.19/2026`) & Feb 2026 (`PR_No.46/2026`)**: `PR_No.19/2026` was published as an image-only scan without selectable text (`text_lens == 0`), and `PR_No.46/2026` has severe OCR corruption on page headers; Dec 2025 operator wireless totals and the Airtel `+71.72M` M2M structural break (`466.46M`, `37.06%`) are recovered verbatim from TRAI's selectable-text `2025-Q4_TRAI_QPIR.pdf` Table 1.11 (`revision_status="methodology_break"`).

The original Phase 1–3 assessment follows for historical reference.

**Industry:** Indian Telecommunications (`telecom`)  
**Scope Window:** 6 Quarterly Reporting Periods (`2025-Q2` / `Q1_FY26` through `2026-Q3` / `Q2_FY27`, ended June 30, 2025 to September 30, 2026)  
**Assessment Date:** December 1, 2026  
**Database Snapshot:** `data/processed/quantour.duckdb` (`28` sources, `212` observations: `186` valid, `10` quarantined, `16` missing; `0` validation errors)

---

## 1. Executive Summary

- **Manifest & Acquisition:** Initially `27 / 28` Phase 2 telecom sources were downloaded (`1,725` pages), with `trai_qpir_2026_q3` (`QPIR_01122026.pdf`) pending release. Following TRAI's December 1, 2026 publication and the December 7 backfill, all `29 / 29` telecom sources are **`cached`** (`1,919` total PDF pages, including `vi_bse_transcript_2026_q2` and `trai_qpir_2026_q3`).
- **Observation Integrity:** `186` clean observations pass all validation rules (`v_valid_observations`), `10` observations are quarantined (`v_quarantined_observations`: `8` `needs_review` + `2` superseded Vi Q3 FY26 restatement figures), and `16` non-disclosed or N/A cells are preserved explicitly as SQL `NULL` (`10` `unknown_not_disclosed` + `6` structurally `not_applicable` global consolidated ARPU cells).
- **Validation Status:** `0` errors, `10` warnings (`8` `VAL_NEEDS_MANUAL_REVIEW` + `2` `VAL_CONFLICTING_SOURCES`), `22` informational audit notices (`16` `VAL_MISSING_DISCLOSURE`, `6` `VAL_MULTI_SCOPE_METRIC_GUARD`). See [data_quality_report.md](data_quality_report.md) for full Phase 2 profiling results.

---

## 2. Official Source Manifest Coverage

| Source ID | Entity | Period | Type | Pub. Date | Status | Pages | Bytes | SHA-256 (12 chars) |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `airtel_ir_pack_2025_q2` | Airtel | `2025-Q2` | Investor Presentation | 2025-08-05 | `cached` | 59 | 1,517,741 | `dc2795230deb` |
| `airtel_ir_pack_2025_q3` | Airtel | `2025-Q3` | Investor Presentation | 2025-11-03 | `cached` | 59 | 2,599,769 | `de8fca5264f5` |
| `airtel_ir_pack_2025_q4` | Airtel | `2025-Q4` | Investor Presentation | 2026-02-05 | `cached` | 60 | 5,949,617 | `19d7f12e22d6` |
| `airtel_ir_pack_2026_q1` | Airtel | `2026-Q1` | Investor Presentation | 2026-05-13 | `cached` | 61 | 2,029,169 | `2fd7deb77b26` |
| `airtel_ir_pack_2026_q2` | Airtel | `2026-Q2` | Investor Presentation | 2026-07-31 | `cached` | 57 | 3,076,644 | `e7617c54d7c0` |
| `airtel_ir_pack_2026_q3` | Airtel | `2026-Q3` | Investor Presentation | 2026-10-28 | `cached` | 59 | 2,956,650 | `1ed5b8c548c8` |
| `ril_media_release_2025_q2` | Jio | `2025-Q2` | Media Release | 2025-07-18 | `cached` | 34 | 719,459 | `ce3f74a4a401` |
| `jio_analyst_pres_2025_q2` | Jio | `2025-Q2` | Investor Presentation | 2025-07-18 | `cached` | 80 | 7,307,013 | `5b19e1b8bb9d` |
| `ril_media_release_2025_q3` | Jio | `2025-Q3` | Media Release | 2025-10-17 | `cached` | 40 | 995,466 | `1e6b5bc1d3f3` |
| `ril_media_release_2025_q4` | Jio | `2025-Q4` | Media Release | 2026-01-16 | `cached` | 36 | 766,847 | `a42bd6658aaa` |
| `ril_media_release_2026_q1` | Jio | `2026-Q1` | Media Release | 2026-04-24 | `cached` | 42 | 986,633 | `2c9080813978` |
| `ril_media_release_2026_q2` | Jio | `2026-Q2` | Media Release | 2026-07-17 | `cached` | 34 | 858,218 | `cc99e455d250` |
| `ril_media_release_2026_q3` | Jio | `2026-Q3` | Media Release | 2026-10-30 | `cached` | 42 | 2,008,247 | `c737e8582683` |
| `jio_presentation_2026_q3` | Jio | `2026-Q3` | Investor Presentation | 2026-10-30 | `cached` | 23 | 1,798,362 | `b3414eaff4eb` |
| `vi_qr_2025_q2` | Vi | `2025-Q2` | Quarterly Report | 2025-08-14 | `cached` | 18 | 583,494 | `52939f767b3f` |
| `vi_qr_2025_q3` | Vi | `2025-Q3` | Quarterly Report | 2025-11-10 | `cached` | 19 | 802,611 | `da0786cd41a7` |
| `vi_qr_2025_q4` | Vi | `2025-Q4` | Quarterly Report | 2026-01-27 | `cached` | 17 | 679,513 | `6ddb1df1e665` |
| `vi_qr_2026_q1` | Vi | `2026-Q1` | Quarterly Report | 2026-05-16 | `cached` | 19 | 706,430 | `f90b60e36741` |
| `vi_pr_2026_q1` | Vi | `2026-Q1` | Media Release | 2026-05-16 | `cached` | 3 | 295,221 | `d0fc15fe8596` |
| `vi_bse_fin_2026_q2` | Vi | `2026-Q2` | Financial Results (BSE) | 2026-08-10 | `cached` | 14 | 9,927,619 | `28b60cca7fc5` |
| `vi_bse_qr_2026_q3` | Vi | `2026-Q3` | Quarterly Report (BSE) | 2026-11-12 | `cached` | 19 | 1,415,571 | `c7e27520522b` |
| `trai_qpir_2025_q2` | TRAI | `2025-Q2` | Regulator Report (QPIR) | 2025-09-03 | `cached` | 206 | 5,840,525 | `90555a3891bd` |
| `trai_qpir_2025_q3` | TRAI | `2025-Q3` | Regulator Report (QPIR) | 2025-12-03 | `cached` | 178 | 2,496,308 | `1213bf904b7b` |
| `trai_qpir_2025_q4` | TRAI | `2025-Q4` | Regulator Report (QPIR) | 2026-03-03 | `cached` | 173 | 2,660,667 | `d1bb92546460` |
| `trai_qpir_2026_q1` | TRAI | `2026-Q1` | Regulator Report (QPIR) | 2026-06-22 | `cached` | 171 | 4,826,655 | `1d826e7397a3` |
| `trai_qpir_2026_q2` | TRAI | `2026-Q2` | Regulator Report (QPIR) | 2026-10-12 | `cached` | 177 | 4,811,275 | `fefa37efa156` |
| `trai_qpir_2026_q3` | TRAI | `2026-Q3` | Regulator Report (QPIR) | 2026-12-01 | `cached` | 180 | 2,623,328 | `1ebd9eca8522` |
| `trai_sub_pr_2026_q3` | TRAI | `2026-Q3` | Regulator Press Release | 2026-10-29 | `cached` | 25 | 2,662,994 | `c93754524a1f` |

---

## 3. Metric-by-Quarter Coverage Matrix

| Entity | Scope | Revenue | EBITDA | EBITDA Margin | CAPEX | ARPU | Subscribers | Market Share (TRAI) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Bharti Airtel** | `india_mobile` | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 (`trai_wireless_total`) |
| **Bharti Airtel** | `consolidated_group` | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | N/A (`6` NULL) | 6 / 6 | — |
| **Reliance Jio** | `digital_services_jpl` | 6 / 6 | 6 / 6 | 6 / 6 | **0 / 6 (NULL)** | 6 / 6 | 6 / 6 | 6 / 6 (`trai_wireless_total`) |
| **Reliance Jio** | `rjil_standalone` | 6 / 6 | 6 / 6 | **3 / 6** | — | — | — | — |
| **Vodafone Idea** | `consolidated_india` | 6 / 6 | 6 / 6 | 6 / 6 | **5 / 6** | 6 / 6 | 6 / 6 | 6 / 6 (`trai_wireless_total`) |
| **Vodafone Idea** | `cash_ebitda_pre_indas116` | — | 6 / 6 | 6 / 6 | — | — | — | — |

---

## 4. Documented Extraction Workarounds & Manual Verification Rationale

Automated extraction failed or carried unacceptable parsing risk on `26` verified observations stored in `data/staging/telecom_manual_verified.csv` (every cell retains page-level provenance):

1. **Bharti Airtel Q3 FY26 (`2025-Q4`) Image-Rendered Tables (`6` rows):**
   In `airtel_ir_pack_2025_q4.pdf`, Section `4.2` (p.18), Section `9.2` (p.45), and Section `9.4` (p.47) embed India Mobile tables as raster images (`0` extractable table text). All `6` metrics were recovered from the selectable-text `Dec-25` comparison column in `airtel_ir_pack_2026_q1.pdf` (pp. 46 & 48).
2. **Reliance Jio (`rjil_standalone`) Visual Slide Bar Charts (`15` rows):**
   Page 22 of the [June 2025 analyst presentation](../data/raw/telecom/jio/2025-Q2_RIL_Analyst_Presentation.pdf) reports RJIL operating revenue of ₹30,882 crore, EBITDA of ₹17,301 crore and an EBITDA margin of 56.0%. In `jio_presentation_2026_q3.pdf` Slide 16 (p.17), RJIL operating revenue (`Sep-25`..`Sep-26`), EBITDA (`Sep-25`..`Sep-26`), and EBITDA margins (`Sep-25`, `Sep-26`) are rendered inside chart labels rather than structured PDF tables.
3. **Vodafone Idea Narrative MD&A Capex & Unit Transition (`5` rows):**
   Vi reports quarterly Capex in MD&A prose rather than its P&L table, shifting units mid-year from `Rs. billion` (`2025-Q2`, `2025-Q3`) to `Rs. Cr` (`2025-Q4`, `2026-Q3`), and placing `2026-Q1` (`Q4 FY26`) Capex (`Rs. 2,294 Cr`) exclusively in its separate Press Release (`vi_pr_2026_q1.pdf` p.2).

---

## 5. Unresolved Data Gaps & Review Flags

### 5.1 Unresolved data gaps
1. **Reliance Jio (`digital_services_jpl`) Quarterly Standalone CAPEX (`2025-Q2`..`2026-Q3`):**
   RIL quarterly Media Releases report consolidated RIL Group Capex (`₹29,875 Cr` in Q1 FY26, etc.) and omit a standalone quarterly Jio Capex line item. Jio Platforms' Q2 FY27 presentation reports `EBITDA less Cash Capex` (p.15) for selected periods, but to avoid fabricating derived figures not explicitly published as quarterly Capex across all 6 quarters, `capex` remains `NULL` (`missing`).
2. **Reliance Jio (`rjil_standalone`) intermediate EBITDA margins**  
   The two presentations label margins for June 2025, September 2025 and September 2026. The three intervening quarters have revenue and EBITDA observations, but the chart omits their margin labels.
3. **Vodafone Idea Q1 FY27 (`2026-Q2`) CAPEX:**
   On `myvi.in`, Vi's investor portal transitioned to a client-rendered Next.js frontend and no standalone Q1 FY27 Quarterly Report or Press Release PDF was indexed on static paths or BSE. While P&L and KPI metrics for Q1 FY27 were cleanly recovered from the 5-quarter comparison table in Vi's BSE Q2 FY27 Quarterly Report (`vi_bse_qr_2026_q3.pdf` pp. 4–5), Q1 FY27 Capex is omitted from the scanned BSE Reg 33 filing (`vi_bse_fin_2026_q2.pdf`) and therefore remains `NULL` (`missing`).
4. **TRAI Q2 FY27 (`2026-Q3`) Performance Indicators Report (`trai_qpir_2026_q3` — Published Dec 1, 2026):**
   Initially pending at the time of the earlier Phase 2 capture, TRAI published the Jul–Sep 2026 QPIR (`QPIR_01122026.pdf`, `180` pages) on December 1, 2026. The December 7 warehouse backfill ingested Table 1.11 national wireless and sector-wide financial GR/AGR/ARPU observations from `trai_qpir_2026_q3` (alongside multi-quarter Tables 1.17/1.19), while keeping earlier September press release (`trai_sub_pr_2026_q3`) audit rows clearly separated in provenance.
5. **TRAI Operator-Wise Gross Revenue / Regulatory ARPU:**
   Empirical inspection of TRAI QPIR Chapter 3 confirms TRAI publishes GR, AGR, and wireless ARPU at the **sector and circle (LSA) aggregate level**, not disaggregated by Jio, Airtel, and Vi.

### 5.2 Observations Flagged `needs_review` (`8` Warnings)
1. **Airtel `2025-Q4` (`Dec-25`) TRAI Subscribers & Market Share (`2` rows):**
   TRAI Table 1.11 flags `*Bharti Airtel` jumping `+71.72M` (`394.73M / 33.39%` -> `466.46M / 37.06%`) due to consolidation of M2M cellular mobile connections into reported wireless subscribers. Analysts must account for this structural break before interpreting QoQ market share shifts.
2. **All Operators `2026-Q3` (`Sep-26`) Preliminary TRAI Press Release Rows (`6` legacy PR rows):**
   The preliminary press release subscriber rows sourced from `PR No. 140/2026` (`trai_sub_pr_2026_q3.pdf`, summing `Wireless Mobile` Annexure-II, `5G FWA` Annexure-V, and `UBR FWA` Annexure-VI) remain flagged `needs_review` in the audit trail alongside the finalized valid `trai_qpir_2026_q3` (`QPIR_01122026.pdf`) Table 1.11 national wireless observations added on December 7.
