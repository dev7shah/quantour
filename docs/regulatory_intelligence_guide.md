# Quantour Regulatory & Macroeconomic Intelligence Guide (Part 3)

Quantour Part 3 (`quantour/regulatory/`) builds an isolated official Indian macroeconomic and telecommunications regulatory intelligence layer covering **Reserve Bank of India (`RBI` / `FBIL`)** and **Telecom Regulatory Authority of India (`TRAI`)** datasets while keeping Quantour's verified fundamental warehouse (`data/processed/quantour.duckdb`, `914` observations across `133` sources), Part 1 market cache (`market_intelligence.duckdb`), and Part 2 corporate store (`corporate_intelligence.duckdb`) completely isolated.

---

## 1. Architecture & Storage Isolation

```mermaid
flowchart LR
    RBI["RBI Reference Archive, WSS, HBS, SIBC, MMO, MPC PDFs"] --> VAL["Validators & Temporal Guards<br/>validators.py / temporal.py"]
    TRAI["TRAI Monthly Releases & Quarterly QPIR PDFs"] --> VAL
    MAN["Authorized CSV/JSON Manual Import<br/>(e.g. FBIL reCAPTCHA fallback)"] --> VAL
    VAL --> DUCK["Isolated DuckDB<br/>data/provider_cache/regulatory_intelligence.duckdb"]
    DUCK --> DOC["BM25 Document Manager<br/>data/rag/regulatory_index"]
    DUCK --> ANA["Deterministic Analytics & Cross-Source Engine<br/>analytics.py / service.py"]
    FUND["quantour.duckdb (read-only)<br/>HDFC/ICICI/Axis & Jio/Airtel/Vi"] --> ANA
    ANA --> SURFACES["FastAPI · Web /macro & /regulatory · CLI · Terminal F10 · MCP --regulatory · AI Analyst"]
```

- **Unified Configuration Registry (`113` Series)**: Defined in [`quantour/regulatory/series_registry.yaml`](../quantour/regulatory/series_registry.yaml) and loaded by [`quantour/regulatory/registry.py`](../quantour/regulatory/registry.py). Distinguishes `observation_frequency` (`daily`, `weekly`, `fortnightly`, `monthly`, `quarterly`, `annual`, `event_driven`) from `expected_publication_frequency`.
- **Temporal & Point-in-Time Discipline**: [`quantour/regulatory/temporal.py`](../quantour/regulatory/temporal.py) enforces `as_of_date` (`publication_date <= as_of_date`) lookahead protection and disallows summing point-in-time balance-sheet or subscriber stocks (`aggregate_deposits`, `bank_credit`, `m3`, `trai_wireless_subs`).

---

## 2. Analytical Domains (`quantour/regulatory/analytics.py`)

1. **Official FX Reference Rates**: `USD/INR`, `EUR/INR`, `GBP/INR`, `JPY/INR` (`unit_scale=0.01`, normalized per `1 JPY`), and `AED/INR` — period changes (`1D`/`1W`/`1M`/`3M`/`YTD`), realized volatility, normalized comparison curves, correlation vs `^NSEI`, and MPC window moves.
2. **RBI Monetary Policy & MPC Events**: Effective-date corridor (`Repo`, `SDF`, `MSF`, `Reverse Repo`, `Bank Rate`, `CRR`, `SLR`), corridor width in `bps`, cumulative rate cycles, MPC resolutions/minutes, and descriptive standalone HDFC/ICICI/Axis NIM context.
3. **Banking System Liquidity & Money Markets**: Preserves RBI MMO **Section F** (`-` injection / `+` absorption) alongside **Section I** (`+` surplus / `-` deficit), regime streaks, VRR/VRRR/SDF/MSF components, OMO, and `WACR`/`TREPS`/Market Repo spreads vs Repo.
4. **Government Securities & T-Bill Yields**: Secondary SGL curve points (`1Y`–`30Y`) plotted **only for observed maturities** (zero fabricated interpolation), FBIL `10Y` Par Yield, `10Y–91D` steepness, and T-Bill primary auction cutoffs (`91D`/`182D`/`364D`).
5. **SCB Banking System & Covered Peer Comparison**: Scheduled Commercial Bank aggregate/demand/time deposits, food/non-food credit, investments, CD ratio, and comparative standalone HDFC/ICICI/Axis ratios with explicit sample-vs-sector warnings.
6. **Sectoral Credit Deployment (`SIBC` & `HBS 168/169`)**: Hierarchical `L0`–`L2` breakdown (`Non-Food Credit` -> `Agriculture`/`Industry`/`Services`/`Personal` -> `Telecommunications`/`Housing`/`NBFC`) strictly preventing parent+child summation.
7. **Monetary Aggregates & FX Reserves**: `M0`, `M3`, currency in circulation, and FX reserve components (`FCA`, `Gold`, `SDR`, `IMF RTP`).
8. **Secondary Macroeconomic Context**: Official `CPI` (2012 vs 2024 isolated), `WPI`, `IIP`, `GDP`, and Merchandise Trade republished via RBI HBS.
9. **TRAI Monthly (`>= 36m`) & Quarterly `QPIR` (`>= 5y`)**: Strictly segregates `trai_wireless_subs` vs `trai_mobile_only_subs` vs `trai_fwa_5g_subs` vs `trai_ubr_fwa_subs` vs `trai_wireline_subs`, flags `2025-04 FWA split` and `Dec 2025 Airtel +71.72M M2M` structural breaks, gates HHI to full-market annexures, and separates sector `GR`/`AGR`/`ARPU` from company IR financials.

---

## 3. Access Interfaces & Surfaces

- **Web Research Workspaces**:
  - [`/macro`](../web/src/app/macro/page.tsx): Official FX Reference Rates, Policy Corridor & MPC Timeline, Banking Liquidity & Overnight Spreads, G-Sec Yield Curve & T-Bills, and Reserves/Macro Context.
  - [`/regulatory`](../web/src/app/regulatory/page.tsx): SCB Banking System vs Peer Banks, Hierarchical Sectoral Credit, TRAI Telecom (with methodology-break callouts & FWA/VLR/QPIR cards), Regulatory BM25 Document Search, Cadence Freshness / `fbil.org.in` reCAPTCHA honesty matrix, and 6-report viewer.
- **Textual Terminal (`F10`)**: Open `quantour terminal` and press **`F10`** for **Macro & Reg** across `FX`, `Policy`, `Liquidity`, `Yields`, `Banking`, `Sectoral`, `Telecom`, `Documents`, and `Freshness`.
- **CLI (`quantour regulatory ...`)**: `sync`, `backfill`, `status`, `fx`, `policy`, `liquidity`, `yields`, `banking`, `sectoral`, `telecom`, `search-docs`, `import`, and `report` (`6` deterministic presets).
- **AI Analyst & Opt-In Read-Only MCP (`--regulatory`)**:
  - [`quantour/intelligence/regulatory_analyst.py`](../quantour/intelligence/regulatory_analyst.py) deterministically routes FX, policy/liquidity, yields, banking, sectoral, TRAI, and NIM-vs-Repo questions while keeping buy/sell advice abstentions intact.
  - `quantour-mcp --regulatory` registers 10 read-only regulatory MCP tools cleanly alongside the 11 baseline tools (`get_regulatory_overview`, `query_regulatory_series`, `get_fx_reference_rates`, `get_monetary_policy_and_liquidity`, `get_gsec_yield_curve`, `get_banking_system_health`, `get_sectoral_credit_breakdown`, `get_telecom_regulatory_summary`, `search_regulatory_documents`, `generate_regulatory_report_tool`).
