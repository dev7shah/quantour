# Quantour Phase 9: Beginner's Guide to Indian Banking Intelligence & Multi-Industry Architecture

Welcome to **Phase 9 of Quantour**. Whether you are learning banking financial analysis or studying software architecture for multi-vertical data platforms, this guide explains both **how Indian banks make and protect money** and **how Quantour adds Banking without duplicating its core engine**.

---

## Part 1: Understanding How a Bank Works (Financial Statements & Metrics)

Unlike a telecom operator or SaaS company that sells monthly subscriptions and builds physical towers (`Revenue − Operating Costs = EBITDA`), a commercial bank is a **balance-sheet spread business**. It takes money from depositors (liabilities), lends it to households and corporations (assets), absorbs loan defaults cleanly via provisions, and holds equity capital buffers mandated by the **Reserve Bank of India (RBI)**.

### 1. The Balance Sheet: Stocks Measured at Quarter-End

A **stock metric** is a snapshot on one exact calendar day (e.g., September 30, 2026).  
> **Critical Rule:** Never sum stock metrics across quarters! Summing Q1 Deposits + Q2 Deposits + Q3 Deposits + Q4 Deposits double-counts the same rupee deposits four times.

Key balance-sheet metrics tracked in Quantour (`INR Crore`):

- **Total Deposits (Schedule 3)**: Money customers and corporations place with the bank (Savings Accounts, Current Accounts, and Term/Fixed Deposits). Deposits are the bank's primary funding source.
  - **CASA Ratio (%)**: `(Current Account + Savings Account Deposits) / Total Deposits × 100`. Because Current Accounts typically earn 0% and Savings Accounts earn low interest (~2.5%–3.5%), a **higher CASA ratio lowers funding costs**.
  - **Denominator Timing Caveat (QAB vs. MEB)**: ICICI Bank highlights Quarterly Average Balance (**QAB**) CASA (`35.80%` in 2026-Q3), whereas HDFC Bank (`31.60%`) and Axis Bank (`36.00%`) disclose Period-End / Month-End Balance (**MEB**) CASA. Quantour preserves exact methodological warnings alongside cross-bank CASA comparisons.
- **Net Advances (Schedule 9)**: Loans outstanding on the balance sheet **after** subtracting specific loan-loss provisions.
  - **Net vs. Gross Advances Trap**: SEBI Reg 33 XBRL balance sheets report *Net* Advances (Schedule 9). However, Asset Quality disclosures compute `Gross NPA Ratio (%) = Gross NPAs / Gross Advances`. Dividing Net Advances by Gross NPAs produces a distorted ratio; therefore Quantour stores **Schedule 9 Period-End Net Advances** as `advances` and ingests bank-reported `gross_npa_ratio` directly from investor disclosures.
- **Credit-to-Deposit (CD) Ratio (%)**: `(Net Advances / Total Deposits) × 100`. Measures how aggressively deposits are deployed into loans. When **loan growth outpaces deposit growth** over multiple quarters, CD ratios rise toward or above 90% (HDFC `96.04%`, Axis `94.60%`, ICICI `89.35%` in 2026-Q3 vs. Indian SCB system `80.84%`), signaling tighter incremental liquidity and competition for deposits.
- **Total Assets**: Total balance sheet size across cash, RBI balances, investments (SLR/G-Secs), Net Advances, and fixed/other assets.

---

### 2. The Income Statement: 3-Month Quarterly Flows & Spreads

A **flow metric** measures activity *over* a 3-month quarter (Apr–Jun, Jul–Sep, Oct–Dec, Jan–Mar).
- **SEBI Reg 33 Year-to-Date Trap**: In Q2 (Sep), Q3 (Dec), and Q4 (Mar), Indian exchange XBRL filings publish *both* standalone 3-month quarterly columns (`OneQuarter`) and cumulative YTD columns (`HalfYear` / `NineMonths` / `Year`). Quantour's extractor strictly filters **exact ~88–93 day 3-month XBRL contexts** so cumulative figures are never accidentally mixed with 3-month quarters.

Core banking profitability flows:

- **Interest Income**: Interest earned on loans, SLR bond portfolios, and interbank balances.
- **Interest Expense**: Interest paid to depositors and bondholders.
- **Net Interest Income (NII)**: `Interest Income − Interest Expense`. NII is a bank's core spread profit engine.
  - *Example (2026-Q3 Standalone)*: HDFC Bank NII `₹34,619.18 Cr`, ICICI Bank `₹25,338.69 Cr`, Axis Bank `₹15,371.42 Cr`.
- **Net Interest Margin (NIM, %)**: Annualised `NII / Average Interest-Earning Assets`.
  - *Why Quantour prefers bank-reported NIM*: Quarter-end Total Assets include non-earning fixed assets and end-of-quarter deposit spikes. Quantour therefore prioritizes bank-reported quarterly annualised NIM rather than approximating NIM using closing total assets.
  - **NII Up / NIM Down Divergence**: During repo-rate transitions or fierce deposit competition, a bank can grow loan volume enough for **NII (₹ Cr) to rise** QoQ/YoY even while **NIM (%) compresses** by several basis points (`bps`, where `1.00 pp = 100 bps`). Quantour detects this deterministically!
- **Operating Income (`NII + Other Income`)** & **Operating Profit (`PPOP`, Pre-Provision Operating Profit)**: Profit before deducting credit provisions (`Operating Income − Operating Expenses`).
- **Cost-to-Income Ratio (%)**: `Operating Expenses / Operating Income × 100`. Lower is better (more operating efficiency).
- **Profit After Tax (PAT)**: Bottom-line quarterly profit after credit provisions and corporate taxes.
- **Return on Assets (ROA, % Annualised)**: Measures profit generated per rupee of average assets (`PAT / Average Assets`, annualised ×4 for a quarter).
  - **Annualisation Quarantine Rule**: ICICI Bank (`2.26%` in 2026-Q3) and Axis Bank (`1.38%`) publish annualised quarterly ROA. HDFC Bank's SEBI Reg 33 XBRL publishes *non-annualised* single-quarter ROA (`0.45%–0.49%`). Directly comparing `0.45%` against `2.26%` without annualisation would falsely suggest HDFC is 5× less profitable. Quantour therefore **quarantines HDFC XBRL non-annualised ROA** under `hdfc_non_annualised_roa` and marks HDFC's annualised standalone `roa` explicitly as `unknown_not_disclosed`.

---

### 3. Asset Quality: Non-Performing Assets (NPA) & Coverage

Lending always carries borrower default risk. In India, RBI classifies a loan as a **Non-Performing Asset (NPA)** typically when principal or interest remains overdue beyond 90 days.

- **Gross NPA (`gross_npa`) & Gross NPA Ratio (`%`)**: Total impaired loans before provisions, and as a percentage of Gross Advances. **Lower is better (#1 rank = lowest GNPA%)**. Across `2026-Q3`: HDFC `1.11%`, Axis `1.16%`, ICICI `1.20%`.
- **Net NPA Ratio (`net_npa_ratio`, %)**: Impaired loans remaining *after* subtracting loan-loss provisions, divided by Net Advances (`0.30%` ICICI, `0.35%` Axis, `0.37%` HDFC in `2026-Q3`).
- **Provision Coverage Ratio (`provision_coverage_ratio`, % Specific PCR)**: Share of Gross NPAs already buffered by specific provisions (`~67%–75%` excluding technical write-offs across the covered banks). Quantour explicitly tags Specific PCR (excluding technical write-offs) so headline comparisons remain consistent.

---

### 4. Capital Adequacy (Basel III & RBI Buffers)

Capital absorbs unexpected losses so depositors stay protected:

- **CRAR (Capital Adequacy Ratio, %)**: Total Regulatory Capital (Tier 1 + Tier 2) divided by Risk-Weighted Assets (**RWA**).
- **CET1 Ratio (%)**: Common Equity Tier 1 (purest equity buffer — share capital + retained earnings) divided by RWA.
- **RBI Baseline Minimums (incl. 2.50% CCB)**: Total CRAR **11.50%**, CET1 **8.00%** (plus Domestic Systemically Important Bank **D-SIB** surcharges for HDFC Bank and ICICI Bank).
- Across `2026-Q3` standalone disclosures, all three banks hold substantial regulatory headroom (`>470 bps` CRAR headroom above `11.50%`): HDFC `18.90% CRAR / 17.10% CET1`, ICICI `16.68% / 16.01%`, Axis `16.27% / 14.61%`.

---

### 5. Macro Boundary Rule: Covered Peers ≠ All-India Banking

HDFC Bank, ICICI Bank, and Axis Bank are India's three largest private-sector banks by market capitalization—yet **combined they represent ~24.72% of Indian Scheduled Commercial Bank (SCB) deposits** (`₹68.29 lakh Cr` out of `₹276.23 lakh Cr` per RBI Weekly Statistical Supplement Table 4 as on Sep 15, 2026). Public Sector Banks (SBI, Bank of Baroda, PNB, etc.), other private banks, and foreign/small finance banks hold the remaining ~75%.

Quantour **never** labels 3-bank peer aggregates as "Indian banking industry totals", and surfaces `is_full_market_total = False` across API responses, reports, and UI KPI cards.

---

## Part 2: Quantour Multi-Industry Architecture (Zero Duplication)

Phases 1–8 built a complete analytical engine, FastAPI backend, Next.js frontend, Text-to-SQL gateway, RAG pipeline, Research Studio, and Evaluation framework. Instead of cloning a second application for banking, **Phase 9 proved genuine extensibility** through the lightweight `IndustryAdapter` contract (`quantour/industries/base.py`):

```
quantour/
├── core/                  # Reused untouched: DuckDB schema, normalization, null vs zero taxonomy, validation
├── analytics/             # Reused untouched: growth, indexed 100, peer rankings, aggregates, coverage matrix
├── intelligence/          # Parameterized by industry_id: SemanticCatalog, AST SQL guard, AnalystOrchestrator
├── rag/                   # Combined multi-industry BM25 + FAISS index isolated by strict Metadata Filters
├── reports/               # Parameterized templates, verifier & exporters + Banking report builder hook
├── api/routers/           # Shared endpoints (?industry_id=) + domain pillar routes (/analytics/banking/*)
└── industries/
    ├── registry.py        # Central registry: ("telecom", "banking")
    ├── telecom/           # Adapter, config.yaml, TRAI/BSE PDF extractors, Telecom analytics/insights
    └── banking/           # BankingAdapter, config.yaml, XBRL/RBI XLSX/IR PDF extractor, Banking analytics/insights/report/eval
```

### How Isolation Works Across Every Layer
1. **No Cross-Industry Contamination**: DuckDB views store `industry_id`, FastAPI catalog validators verify metric/company/scope IDs per industry, RAG `RetrievalFilters(industry_id=...)` prevents bank transcripts from answering telecom questions (and vice versa), and AST SQL validation enforces `WHERE industry_id = '...'` isolation.
2. **Scoped Standalone vs. Consolidated Boundaries**: Just as Telecom separates `india_operator_reported` from `airtel_consolidated_group`, Banking strictly isolates `banking_standalone`, `banking_consolidated`, `hdfc_non_annualised_roa`, and `rbi_macro_system`.
3. **Structured-Data-First Acquisition**: Primary income statement and balance-sheet figures come directly from machine-readable NSE SEBI Reg 33 XBRL XML files and RBI WSS `.xlsx` tables, falling back to official bank IR PDFs/transcripts strictly for ratios unavailable in XBRL (`NIM`, `PCR`, `CASA`, `CRAR`, `CET1`).
