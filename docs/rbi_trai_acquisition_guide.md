# RBI & TRAI Official Acquisition & Methodology Guide (Part 3)

This guide records the verified official public interfaces, parsing conventions, structural safeguards, and explicit access boundaries used by [`quantour/regulatory/providers/rbi.py`](../quantour/regulatory/providers/rbi.py) and [`quantour/regulatory/providers/trai.py`](../quantour/regulatory/providers/trai.py).

---

## 1. Verified Official Source Interfaces & Limitations

| Domain | Official Portal / Interface | Verified Acquisition Method | Known Constraint / Policy |
|---|---|---|---|
| **Official FX Reference Rates** | [RBI Reference Rate Archive](https://www.rbi.org.in/scripts/ReferenceRateArchive.aspx) + RBI HBS Table 223 | ASP.NET WebForms GET/POST (`txtFromDate`, `txtToDate`, `chkAll`, `chkUSD`, `chkGBP`, `chkEURO`, `chkYEN`, `chkAED`, `btnSubmit=" GO "`) returning HTML table (`Apr 2022`–present), supplemented by RBI HBS Table 223 `.XLSX`. | Note checkbox ID `chkEURO` (not `chkEUR`). Direct `fbil.org.in` portal uses Google reCAPTCHA and is **never scraped or bypassed** (`status="blocked"` reported transparently); manual FBIL CSV/JSON imports are supported via `quantour regulatory import`. |
| **FX Scaling & Quotes** | RBI / FBIL Convention | `USD`, `EUR`, `GBP`, `AED` quoted as `INR per 1 unit`; `JPY` published as `INR per 100 JPY` and explicitly normalized via `unit_scale=0.01` (`INR_PER_1_JPY`). | Never mixed with Part 1 Yahoo indicative quotes (`USDINR=X`). Increase in quoted `USD/INR` corresponds to INR depreciation vs USD. |
| **Monetary Policy & MPC** | RBI HBS Table 40 + WSS Table 5 + `Annualpolicy.aspx` | Structured `.XLSX` (`effective_date`-indexed corridor `Repo`, `SDF`, `MSF`, `Reverse Repo`, `Bank Rate`, `CRR`, `SLR`) + MPC Resolution, Governor Statement, and Minutes PDF/HTML links. | Preserves `announcement_date` distinctly from `effective_date`; bank NIM comparison notes scope differences cleanly. |
| **System Liquidity & Money Markets** | RBI Press Releases (`MMO`) + HBS `174`, `175`, `225` + WSS `4T`, `5T` | Daily Money Market Operations (`MMO`) HTML archive + historical `.XLSX`. | Strict sign fidelity: MMO **Section F** (`-` injection / `+` absorption, excluding nested layout table wrappers) vs **Section I** (`+` surplus / `-` deficit). `WACR`/`TREPS`/Market Repo spreads computed deterministically against effective Repo Rate. |
| **G-Sec & T-Bill Yields** | RBI HBS Table `178` + WSS Table `5` | HBS `178` Secondary SGL yields (`1Y`–`30Y`) + WSS `5T` FBIL `10Y` Par Yield and `91D`/`182D`/`364D` T-Bill primary auction cutoffs. | Distinguishes primary auction cutoff vs secondary SGL vs FBIL benchmark par yields; curve returns actual observed tenors only with **zero fabricated interpolation**. |
| **SCB Deposits, Credit & Reserves** | RBI WSS (`2T`, `4T`, `5T`, `6T`, `7T`) + HBS `165`, `167`, `215` | Fortnightly/weekly `.XLSX` series (preserving actual reporting frequency vs publication date). `HBS 167` covers `Jan 2022`–present (~4.8 years). | Stock balances (`Aggregate Deposits`, `Bank Credit`, `M3`, `FX Reserves`) disallow cross-period summation; 3-bank HDFC/ICICI/Axis shares explicitly disclose standalone vs system population caveats. |
| **Sectoral Credit Deployment** | RBI `SIBC` Monthly Releases + HBS `168`, `169` | Excel `.XLSX` workbooks filtered on valid non-empty sector labels and non-numeric date column headers across a rolling multi-year window anchored to the run date (`2019`–present). | Hierarchy levels `L0`–`L2` (`Non-Food Credit` -> `Agriculture`/`Industry`/`Services`/`Personal Loans` -> `Telecommunications`/`Housing`/`NBFC`) prevent parent+child double counting. Surveyed SCB sample is disclosed explicitly. |
| **TRAI Monthly Subscriptions** | [TRAI Telecom Subscription Reports](https://www.trai.gov.in/release-publication/reports/telecom-subscriptions-reports) | Paginated Drupal listings (`?page=0..1`, `Connection: close` HTTP header) + `PyMuPDF` prose & `find_tables()` over `Annexure I–III`. | Enforces strict scope segregation (`trai_wireless_subs` vs `trai_mobile_only_subs` vs `trai_fwa_5g_subs` vs `trai_ubr_fwa_subs` vs `trai_wireline_subs`) and marks structural breaks: `fwa_split_2025_v2` (`>= Apr 2025`) and `dec2025_airtel_m2m_v3` (`Dec 2025` Airtel `+71.72M` M2M SIM consolidation flagged `needs_review`). Supports documented TRAI in-roamer `active_vlr_pct` up to `250%`. |
| **TRAI Quarterly QPIR** | [TRAI Performance Indicators Reports](https://www.trai.gov.in/release-publication/reports/performance-indicators-reports) | Multi-page Drupal PDF discovery + cached raw QPIRs extracting Sector Gross Revenue (`GR`), Adjusted Gross Revenue (`AGR`), and Regulatory ARPU. | Preserves national sector aggregates strictly separate from company-reported standalone IR financial statements. |

---

## 2. Offline Authorized Import Fallback (`manual_import`)

For sources protected by client-side authentication/reCAPTCHA (such as direct `fbil.org.in` exports) or custom regulatory releases, import CSV or JSON directly on the loopback server or CLI:

```csv
series_id,observation_date,original_value,source_url,publication_date,table_reference
fx_eur_inr_ref,2026-12-08,109.85,https://www.fbil.org.in/,2026-12-08,FBIL Daily Reference Rate
```

```bash
.venv/bin/quantour regulatory import path/to/authorized_export.csv --provider fbil_manual
```
