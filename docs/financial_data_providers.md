# Phase 9.5 financial data providers

`quantour acquire` and the Python adapters in `quantour.providers` stage source data for review. An acquisition returns records, source URLs, SHA-256 checksums and snapshot timestamps. Acquisition has no DuckDB write path. Telecom and Banking continue to build verified observations through their existing ingestion pipelines.

## Quick start

Run from the repository root. Each command accepts `--cache-dir`, `--offline` or `--refresh`. Keep custom cache directories private and outside tracked or served paths.

```bash
# Use your own name or organization and contact email for live SEC requests.
export QUANTOUR_SEC_USER_AGENT='Quantour Research analyst@example.org'
quantour acquire edgar facts 320193 --taxonomy us-gaap --concept Assets
quantour acquire edgar submissions 320193
quantour acquire edgar facts 320193 --taxonomy us-gaap --concept Assets --offline

# Optional Yahoo provider. Use only where your access and retention are permitted.
uv pip install -e '.[market]'
quantour acquire yfinance prices MSFT --start 2025-10-01 --end 2025-10-08
quantour acquire yfinance intraday JPL.NS --interval 5m --refresh
quantour acquire yfinance income MSFT --frequency quarterly
quantour acquire yfinance quote MSFT

# Discover filings without supplying individual URLs.
quantour acquire nse hdfc --catalog data/raw/source_manifest.csv
quantour acquire nse hdfc --catalog data/raw/source_manifest.csv \
  --period-end 2026-09-30 --scope standalone \
  --xbrl data/raw/banking/xbrl/hdfc_2026-Q3_standalone.xml --concept InterestEarned
```

The default cache is `data/provider_cache/`, which Git ignores. Repeating a request reads the cached snapshot. `--offline` fails on a missing or invalid snapshot and makes no network requests. `--refresh` validates new content before advancing the cache pointer. Previous payloads remain available by SHA-256. A temporary network failure may return the last good snapshot with a visible `stale` status and warning. HTTP access denials stop immediately. HTTP downloads use timeouts, bounded retries, and `Retry-After` where supplied. Yahoo rate limits stop the current fetch.

For Python consumers, methods return an `Acquisition` with `records` and `artifacts`. The command prints counts and cache metadata. The adapters label records `needs_review`. A consumer still needs to align duration, accounting scope, currency, and units and review the provenance before admitting figures to any verified dataset.

## Coverage and access

| Provider | Coverage | Boundaries |
|---|---|---|
| SEC EDGAR | Company Facts by CIK and optional taxonomy/concept. Recent Submissions with SEC filing links. | Company Facts covers standard taxonomy facts for the entire filing entity. It retains reported dates, units, accessions, and restatements. It does not infer standalone scope or convert year-to-date values to quarters. Older Submissions shards are outside this adapter. |
| yfinance | Income statement, balance sheet, cash flow, daily OHLCV, 1- and 5-minute intraday OHLCV, quote snapshots, and a local streaming watchlist. | Statement currency comes from Yahoo's `financialCurrency`, separate from quote currency. Historical date ranges use an exclusive end date. Availability, corrections, and coverage depend on Yahoo. |
| NSE XBRL | Discover by symbol and period from a permitted Integrated Filing CSV, authorized HTTPS CSV delivery feed, or existing Quantour manifest. Import a matching local XML instance and retain context dates, raw units, dimensions, scope, and filing URL. | The CSV needs actual XBRL archive links. For manually prepared exports use columns `Symbol`, `Quarter End Date`, `XBRL`, and `Consolidated / Standalone`; broadcast and revision timestamps are optional. Use `--authorized-catalog-url` for a permitted HTTPS CSV delivery feed. Fetch or obtain XML through an authorized channel. The NSE public website is not crawled. |
| BSE | Manual filing lookup remains available. | The public financial-results route returned HTTP 403 during the check. There is no automated fallback. |
| Screener.in | No integration. | Its terms limit the website license to personal, noncommercial viewing and restrict public display, transfer, and mirroring. No scraping or redistribution was added. Seek a separate agreement for automated collection or reuse. |

SEC's public APIs need no API key. Declare contact information in the User-Agent and stay within the SEC's aggregate fair-access limit of 10 requests per second across all clients. This adapter defaults to at most four requests per second per transport. [SEC API documentation](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) · [SEC fair-access policy](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)

Yahoo and NSE acquisitions are tagged restricted and stay in the local cache. Keep raw payloads and derivatives out of commits, uploaded artifacts, and public services. Review your permitted access and retention terms before use. [yfinance documentation](https://ranaroussi.github.io/yfinance/) · [Yahoo API terms](https://legal.yahoo.com/us/en/yahoo/terms/product-atos/apitnc/index.html) · [NSE Integrated Filings](https://www.nseindia.in/companies-listing/corporate-integrated-filing) · [NSE terms](https://betanseapi.nseindia.com/static/nse-terms-of-use) · [SEBI filing directory](https://www.sebi.gov.in/curation/corporate_filings.html) · [Screener.in terms](https://www.screener.in/guides/terms/)

## Local Market Watch

Install the optional market dependency from the repo root.

```bash
uv pip install -e '.[market,terminal]'
```

- **Terminal** — Run `QUANTOUR_LOCAL_MARKET_ENABLED=1 .venv/bin/quantour terminal` and press **F8** for **Watch** (supports all 41 symbols, all 9 intervals, technical indicators, cross-instrument comparison, and watchlist quick-filter).
- **Web** — Start the API with `QUANTOUR_LOCAL_MARKET_ENABLED=1 .venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1` and run `npm run dev` in `web/`. Open **Market Watch** (`/markets`) from the local sidebar.
- **MCP** — Add `--local-market` to a trusted local stdio client's `quantour mcp` arguments to expose `list_market_instruments`, `get_local_market_snapshot`, `get_market_history`, `get_market_indicators`, `compare_market_performance`, and `get_market_data_status`. All four market-query tools default to `offline=true` (local cache only, zero network calls unless `offline=false` is explicitly requested).

Quantour tracks 41 verified instruments across Jio Platforms (`JPL.NS`), separately listed Reliance Industries (`RELIANCE.NS`), Airtel, Vodafone Idea, 3 covered banks + 9 additional NSE banking peers (`SBIN.NS`, `KOTAKBANK.NS`, `INDUSINDBK.NS`, `FEDERALBNK.NS`, `BANKBARODA.NS`, `PNB.NS`, `IDFCFIRSTB.NS`, `BANDHANBNK.NS`, `AUBANK.NS`), Indian indices (`^NSEI`, `^NSEBANK`, `^BSESN`, `NIFTY_FIN_SERVICE.NS`, `^CNXIT`, `^NSMIDCP`, `^NSEMDCP50`, `^CNXINFRA`, `^CNX100`, `^CRSLDX`, `^INDIAVIX`), global indices (`^GSPC`, `^IXIC`, `^DJI`, `^FTSE`, `^N225`, `^HSI`), FX (`USDINR=X`, `EURINR=X`, `GBPINR=X`, `EURUSD=X`), and commodities (`GC=F`, `SI=F`, `BZ=F`, `CL=F`). All market snapshots sit inside isolated `data/provider_cache/market_intelligence.duckdb` (with native Parquet export), separate from `data/processed/quantour.duckdb`. Non-NSE WebSocket streaming was verified live (`EURUSD=X`), while NSE live-hours (`09:15–15:30 IST`) streaming remains unverified outside Indian exchange hours.

The API exposes Market Watch on loopback in local mode. The public app and MCP HTTP transport omit the market endpoint and tool. The Yahoo snapshots sit in `data/provider_cache/`. The audited filings warehouse and public bundle use their own ingestion and deployment paths. [NSE Jio Platforms listing](https://www.nseindia.in/get-quote/equity/JPL/Jio-Platforms-Ltd), [yfinance streaming docs](https://ranaroussi.github.io/yfinance/reference/api/yfinance.AsyncWebSocket.html), [NSE data sharing policy](https://betanseapi.nseindia.com/static/market-data/nse-data-policy)

## Local experiment, 3 December 2026

| Adapter | Acquisition result |
|---|---|
| EDGAR | Apple `Assets` returned **148** Company Facts records and Apple Submissions returned **1,000** recent filings. Both came from the live SEC APIs. |
| yfinance | One Microsoft ticker returned **5** daily bars, **1** quote snapshot, and **235 income**, **374 balance-sheet**, and **276 cash-flow** line-item/period records. Live data was staged locally with yfinance 1.8.0. |
| NSE | The existing Phase 9 catalog identified **12** HDFC XBRL filings. The September 2026 standalone instance produced **2** distinct `InterestEarned` facts with quarterly and half-year duration contexts. This experiment used the previously acquired official XML and verified its catalog checksum. |

Offline replay checks the same cache keys, checksums, and parsed records. To replay the NSE experiment use the same catalog path and selections with `--offline`. No experiment adds a new industry to Quantour.

## Part 2 Corporate Intelligence Providers (`quantour corporate`)

Part 2 extends provider ingestion in [`quantour/corporate/providers/`](../quantour/corporate/providers/) into isolated `data/provider_cache/corporate_intelligence.duckdb` and `data/provider_cache/corporate/` without altering `data/processed/quantour.duckdb`:

| Provider (`provider_id`) | Implementation | Scope & Honest Status |
|---|---|---|
| `nse_corporate` | [`nse.py`](../quantour/corporate/providers/nse.py) | NSE equity announcements, board-meeting event calendar, financial results/integrated XBRL filings, annual reports (`fromYr`/`toYr`), and corporate actions across listed NSE equities (`BHARTIARTL`, `RELIANCE`, `JPL`, `IDEA`, `HDFCBANK`, `ICICIBANK`, `AXISBANK`). Note: `/api/quote-equity` remains `HTTP 403` blocked cleanly while corporate disclosure APIs operate directly. |
| `bse_corporate` | [`bse.py`](../quantour/corporate/providers/bse.py) | Detects and reports BSE `api.bseindia.com` `HTTP 403 Access Denied` (`status="blocked_403"`) with zero WAF evasion; provides schema-validated authorized manual CSV/JSON import via `quantour corporate import-bse` or `POST /api/v1/local/corporate/import-bse`. |
| `official_ir` | [`ir.py`](../quantour/corporate/providers/ir.py) | Stdlib HTML anchor crawler restricted by `providers.yaml` hostname allowlists (`airtel.in`, `ril.com`, `jio.com`, `myvi.in`, `hdfc.bank.in`, `icici.bank.in`, `axis.bank.in`), URL-decodes filenames safely, clamps out-of-range dates, syncs `source_manifest.json`, and supports manual IR file registration (`quantour corporate register-ir`). |
| `sec_edgar` | [`edgar.py`](../quantour/corporate/providers/edgar.py) | Wraps Quantour's verified `EdgarProvider.submissions` for ADR/foreign private issuers carrying an explicit CIK (`hdfc`: `0001144967`, `icici`: `0001103838`); reports `status="unconfigured"` until `QUANTOUR_SEC_USER_AGENT` is declared. |
| `yahoo_actions` | [`yahoo_actions.py`](../quantour/corporate/providers/yahoo_actions.py) | Cross-checks dividend per-share amounts, stock splits, and tentative third-party earnings dates against `market_symbol` (`JPL.NS`, `RELIANCE.NS`, etc.), clearly subordinate to primary exchange circulars. |

For security, every URL download enforces hostname allowlists (`assert_allowed_url`, blocking SSRF/loopback hosts), every XML/XBRL file rejects DTD/ENTITY declarations (`validate_xml_no_dtd`), and `data/provider_cache/` remains excluded from Git tracking.

---

## Part 3 Regulatory & Macroeconomic Providers (`quantour regulatory`)

Part 3 extends acquisition into [`quantour/regulatory/providers/`](../quantour/regulatory/providers/) backed by [`regulatory_intelligence.duckdb`](data_dictionary.md#7-isolated-local-regulatory--macroeconomic-schema-dataprovider_cacheregulatory_intelligenceduckdb), strict host allowlists (`rbi.org.in`, `rbidocs.rbi.org.in`, `trai.gov.in`, `fbil.org.in` for validation only), and complete separation from `quantour.duckdb`:

| Provider (`provider_id`) | Module | Official Scope & Honest Limitations |
|---|---|---|
| `rbi_fx` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Official daily FBIL/RBI reference rates (`USD`, `EUR`, `GBP`, `JPY`, `AED`) from RBI `ReferenceRateArchive.aspx` (Apr 2022–present) plus RBI HBS Table 223 historical XLSX. Normalizes `INR per 100 JPY` to `INR per 1 JPY` (`unit_scale=0.01`). Distinct from Part 1 indicative Yahoo `USDINR=X`. |
| `fbil_reference_rate` | [`registry.py`](../quantour/regulatory/registry.py) | Reported honestly as `status="blocked"`: `fbil.org.in` is a client-rendered SPA gated by Google reCAPTCHA and is never scraped or bypassed. Official FBIL rates are sourced via RBI `ReferenceRateArchive.aspx`, `HBS Table 223`, `WSS Table 5`, or authorized CSV/JSON manual imports (`quantour regulatory import`). |
| `rbi_policy` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Effective-date policy corridor (`Policy Repo`, `SDF`, `MSF`, `Reverse Repo`, `Bank Rate`, `CRR`, `SLR`) from RBI HBS Table 40 + WSS Table 5, plus MPC resolutions, Governor statements, and MPC minutes from `Annualpolicy.aspx`. |
| `rbi_liquidity` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Daily Money Market Operations (`MMO`) press releases and HBS Tables `174`/`175`/`225` tracking LAF/SDF/MSF/VRR/VRRR, Net Liquidity (`Sec F` `-`=injection / `+`=absorption preserved faithfully alongside `Sec I` `+`=surplus), `WACR`, `TREPS`, Market Repo, and OMO transactions. |
| `rbi_yields` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | HBS Table 178 secondary-market SGL G-Sec yields (`1Y`–`30Y` observed points only, no fabricated curve interpolation), WSS Table 5 `FBIL 10Y Par Yield` and `91D`/`182D`/`364D` T-Bill cutoffs, and G-Sec/T-Bill auction releases. |
| `rbi_wss` / `rbi_banking` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Weekly Statistical Supplement (`WSS Tables 2T, 4T, 5T, 6T, 7T`) & HBS Tables `165`, `167`, `215` for Scheduled Commercial Bank (`SCB`) aggregate/demand/time deposits, food/non-food credit, investments, `M0`/`M3`, currency in circulation, and FX reserves (`Total`, `FCA`, `Gold`, `SDR`, `IMF RTP`). |
| `rbi_sectoral` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Monthly Sectoral Deployment of Bank Credit (`SIBC` XLSX releases) + HBS Tables `168`/`169` preserving parent-to-child hierarchy (`L0` Total Non-Food -> `L1` Broad Sectors -> `L2` Subsectors including Telecommunications & Housing Loans) with memo/percentage rows excluded. |
| `rbi_macro` | [`rbi.py`](../quantour/regulatory/providers/rbi.py) | Official MoSPI/DPIIT/DGCI&S secondary macro indicators republished via RBI HBS (`CPI` 2012 vs 2024 isolated, `WPI`, `IIP`, `GDP`, Merchandise Exports/Imports/Trade Balance). |
| `trai_monthly` | [`trai.py`](../quantour/regulatory/providers/trai.py) | Official TRAI monthly telecom subscription press releases via paginated Drupal listings (`Connection: close`), extracting National Wireless/Mobile-Only/Wireline/Broadband/5G FWA/UBR FWA/VLR/Teledensity + operator `Annexure I–III` via `PyMuPDF`, tagging `fwa_split_2025_v2` (`>= 2025-04`) and `dec2025_airtel_m2m_v3` (`>= 2025-12`). |
| `trai_qpir` | [`trai.py`](../quantour/regulatory/providers/trai.py) | TRAI Quarterly Performance Indicators Reports (`QPIR`) extracting national sector Gross Revenue (`GR`), Adjusted Gross Revenue (`AGR`), and regulatory blended ARPU cleanly separated from company-reported standalone IR metrics. |
