# Quantour Phase 6 — Document & Chunk Coverage Report

**Scope:** Indian Telecom Industry Vertical (`2025-Q2` to `2026-Q3`, 28 Official Manifest Sources)  
**Processor Version:** `docproc-v1` · **Schema Version:** `phase6-rag-v1`  
**Persisted Index Version:** `phase6-rag-v1-8b40f7b0-a21ce720` · **Dataset Version:** `8b40f7b0941d0636`

---

## 1. Corpus-Wide Extraction & Index Totals

| Metric | Measured Value | Notes |
|---|---|---|
| Official Manifest Sources (`source_manifest.csv`) | **28** | 6 Bharti Airtel, 8 Reliance Jio / RIL, 7 Vodafone Idea, 7 TRAI |
| Successfully Extracted Sources | **27** | 26 `extracted`, 1 `partial_quality_issues` (`vi_bse_fin_2026_q2`) |
| Inaccessible / Unpublished Sources | **1** | `trai_qpir_2026_q3` (`not_published` in manifest, 0 indexed chunks) |
| Duplicate Document Collisions | **0** | Verified via SHA-256 checksum & fuzzy text shingles |
| Total PDF Pages Processed | **1,725** | All page references stored 1-indexed (`page_numbers`, `page_start..page_end`) |
| Page Quality Breakdown | **1,657** `good` · **35** `low_text` · **7** `ocr_noisy` · **26** `empty` | Empty pages excluded from chunking (`include_empty_pages=False`) |
| Financial Tables Preserved | **590** extracted (`899` table chunks) | Header row, caption, currency/units, and period columns kept attached |
| Margin Boilerplate Lines Stripped | **5,674** | Top-12% and bottom-12% repeating lines removed while protecting table headers |
| Total Indexed Chunks | **3,080** | `2,131` `narrative` · `899` `table` · `50` `disclaimer_forward_looking` |
| Chunk Quality Distribution | **3,037** `good` · **31** `low_text` · **12** `ocr_noisy` | `ocr_noisy` chunks trigger explicit retrieval & UI caveats |
| Chunk Token Bounds (`BAAI/bge-small-en-v1.5`) | Mean **354.22** · Narrative Max **600** · Min **3** · Intact Wide Table Max **2,055** | Default config: `target_tokens=480`, `max_tokens=600`, `overlap_tokens=80` |
| On-Disk Footprint (`data/rag/`) | **27 MB** total (`15M` index · `6.9M` processed · `4.8M` `.npz` cache) | Zero `pickle`; SHA-256 verified at index load |

---

## 2. Per-Company & Per-Scope Chunk Distribution

### Chunks by Entity (`company_id`)

| Entity | Indexed Chunks | Primary Source Types |
|---|---:|---|
| TRAI (`industry_regulator`) | **1,349** | `regulator_report` (5 QPIR editions), `regulator_press_release` (`trai_sub_pr_2026_q3`) |
| Bharti Airtel (`airtel`) | **1,103** | `investor_presentation` (6 quarterly IR packs) |
| Reliance Jio / RIL (`jio`) | **458** | `media_release` (6 RIL releases), `investor_presentation` (2 Jio decks) |
| Vodafone Idea (`vi`) | **170** | `quarterly_report` (5 reports), `financial_results` (1 BSE scanned PDF), `media_release` (1) |

### Chunks by Reporting Scope (`reporting_scope`)

| Reporting Scope | Chunks | Comparability / Hygiene Policy |
|---|---:|---|
| `unknown` | **1,290** | Explicitly isolated: **never** matches queries with an explicit `reporting_scopes` filter (`R3`/`R6`) |
| `trai_wireless_total` | **862** | Regulatory wireless (Mobile + FWA) & broadband statistics |
| `consolidated_group` | **189** | Bharti Airtel global consolidated disclosures |
| `consolidated_india` | **168** | Vi India operations & Airtel India SA consolidated tables |
| `airtel_africa` | **126** | Bharti Airtel Africa segment & Airtel Money disclosures |
| `india_mobile` | **111** | Bharti Airtel India mobile services |
| `digital_tv` | **87** | Bharti Airtel DTH disclosures |
| `trai_wireless_arpu` | **66** | TRAI sector ARPU & usage disclosures |
| `trai_access_gross_revenue` | **62** | TRAI GR, ApGR, AGR, License Fee disclosures |
| `homes_services` | **45** | Bharti Airtel Homes broadband segment |
| `digital_services_jpl` | **37** | Jio Platforms Limited (JPL) consolidated operational/financial scope |
| `airtel_business` | **24** | Bharti Airtel Enterprise B2B disclosures |
| `rjil_standalone` | **11** | Reliance Jio Infocomm Limited standalone disclosures |
| `cash_ebitda_pre_indas116` | **2** | Vi Cash EBITDA excluding Ind AS 116 lease accounting |

---

## 3. Source-by-Source Document & Chunk Inventory (All 28 Sources)

| `source_id` | Entity | Period | Status | Pages | Page Quality (`good`/`low`/`ocr`/`empty`) | Tables Ext. | Chunks (`table` / `narrative` / `disclaimer`) |
|---|---|---|---|---:|---|---:|---|
| `airtel_ir_pack_2025_q2` | `airtel` | `2025-Q2` | `extracted` | 59 | 58 good, 1 empty | 70 | **188** (`97` / `84` / `7`) |
| `airtel_ir_pack_2025_q3` | `airtel` | `2025-Q3` | `extracted` | 59 | 58 good, 1 empty | 74 | **233** (`142` / `85` / `6`) |
| `airtel_ir_pack_2025_q4` | `airtel` | `2025-Q4` | `extracted` | 60 | 55 good, 2 low, 3 empty | 18 | **121** (`35` / `80` / `6`) |
| `airtel_ir_pack_2026_q1` | `airtel` | `2026-Q1` | `extracted` | 61 | 60 good, 1 empty | 56 | **196** (`88` / `102` / `6`) |
| `airtel_ir_pack_2026_q2` | `airtel` | `2026-Q2` | `extracted` | 57 | 56 good, 1 empty | 57 | **179** (`86` / `87` / `6`) |
| `airtel_ir_pack_2026_q3` | `airtel` | `2026-Q3` | `extracted` | 59 | 58 good, 1 empty | 54 | **186** (`88` / `92` / `6`) |
| `ril_media_release_2025_q2` | `jio` | `2025-Q2` | `extracted` | 34 | 34 good | 10 | **54** (`13` / `41` / `0`) |
| `ril_media_release_2025_q3` | `jio` | `2025-Q3` | `extracted` | 40 | 40 good | 10 | **70** (`18` / `52` / `0`) |
| `ril_media_release_2025_q4` | `jio` | `2025-Q4` | `extracted` | 36 | 36 good | 10 | **58** (`17` / `41` / `0`) |
| `ril_media_release_2026_q1` | `jio` | `2026-Q1` | `extracted` | 42 | 42 good | 14 | **66** (`19` / `47` / `0`) |
| `ril_media_release_2026_q2` | `jio` | `2026-Q2` | `extracted` | 34 | 34 good | 10 | **52** (`13` / `39` / `0`) |
| `ril_media_release_2026_q3` | `jio` | `2026-Q3` | `extracted` | 42 | 42 good | 10 | **66** (`17` / `49` / `0`) |
| `jio_analyst_pres_2025_q2` | `jio` | `2025-Q2` | `extracted` | 80 | 66 good, 7 low, 7 empty | 11 | **74** (`11` / `61` / `2`) |
| `jio_presentation_2026_q3` | `jio` | `2026-Q3` | `extracted` | 23 | 21 good, 1 low, 1 empty | 4 | **18** (`4` / `13` / `1`) |
| `vi_qr_2025_q2` | `vi` | `2025-Q2` | `extracted` | 18 | 16 good, 1 low, 1 empty | 3 | **23** (`4` / `18` / `1`) |
| `vi_qr_2025_q3` | `vi` | `2025-Q3` | `extracted` | 19 | 17 good, 1 low, 1 empty | 3 | **34** (`12` / `21` / `1`) |
| `vi_qr_2025_q4` | `vi` | `2025-Q4` | `extracted` | 17 | 15 good, 1 low, 1 empty | 3 | **22** (`4` / `17` / `1`) |
| `vi_qr_2026_q1` | `vi` | `2026-Q1` | `extracted` | 19 | 17 good, 1 low, 1 empty | 3 | **34** (`12` / `21` / `1`) |
| `vi_pr_2026_q1` | `vi` | `2026-Q1` | `extracted` | 3 | 3 good | 1 | **6** (`1` / `5` / `0`) |
| `vi_bse_fin_2026_q2` | `vi` | `2026-Q2` | `partial_quality_issues` | 14 | 7 good, 7 ocr_noisy | 2 | **23** (`2` / `21` / `0`) |
| `vi_bse_qr_2026_q3` | `vi` | `2026-Q3` | `extracted` | 19 | 17 good, 1 low, 1 empty | 3 | **28** (`4` / `23` / `1`) |
| `trai_qpir_2025_q2` | `industry_regulator` | `2025-Q2` | `extracted` | 206 | 201 good, 4 low, 1 empty | 31 | **301** (`41` / `259` / `1`) |
| `trai_qpir_2025_q3` | `industry_regulator` | `2025-Q3` | `extracted` | 178 | 173 good, 4 low, 1 empty | 31 | **253** (`40` / `212` / `1`) |
| `trai_qpir_2025_q4` | `industry_regulator` | `2025-Q4` | `extracted` | 173 | 168 good, 4 low, 1 empty | 31 | **248** (`40` / `207` / `1`) |
| `trai_qpir_2026_q1` | `industry_regulator` | `2026-Q1` | `extracted` | 171 | 166 good, 4 low, 1 empty | 32 | **252** (`41` / `210` / `1`) |
| `trai_qpir_2026_q2` | `industry_regulator` | `2026-Q2` | `extracted` | 177 | 172 good, 4 low, 1 empty | 33 | **255** (`42` / `212` / `1`) |
| `trai_qpir_2026_q3` | `industry_regulator` | `2026-Q3` | `inaccessible` | 0 | `not_published` in manifest | 0 | **0** (`0` / `0` / `0`) |
| `trai_sub_pr_2026_q3` | `industry_regulator` | `2026-Q3` | `extracted` | 25 | 25 good | 6 | **40** (`8` / `32` / `0`) |

---

## 4. Documented Extraction Caveats & Engineering Mitigations

1. **`vi_bse_fin_2026_q2` Scanned OCR Noise (Pages 2–5, 8–10):** BSE scanned statutory filing contains OCR character defects (`re ult`, broken spacing). Flagged at page & chunk level (`extraction_quality_status='ocr_noisy'`, 12 chunks), triggering explicit `extraction_quality_caveat` warnings during retrieval and UI display rather than unflagged citation.
2. **`jio_analyst_pres_2025_q2` & Slide Decks (`low_text` slides):** Vector-graphic slides with embedded chart bitmaps produce `< 80` extracted characters (`31` chunks scored `low_text`), surfaced with partial-visual-context notices.
3. **`trai_qpir_2026_q3` Unpublished Official Gap:** Genuinely unpublished (`not_published`) at corpus freeze. Explicitly tracked in `manifest.json` (`inaccessible_sources`) so regulatory queries for 2026-Q3 QPIR abstain cleanly rather than falling back to stale prior quarters.
4. **TRAI Regulatory Annexures (`> 60` pages):** Verified staging tables are reused and deep PyMuPDF `find_tables()` skips unrendered dense annexures after page 40, keeping full 27-PDF offline reprocessing around ~7–9s cold (`~0.11s` cached).
