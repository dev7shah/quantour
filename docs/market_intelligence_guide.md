# Quantour Local Market Intelligence Engine (Part 1 Guide)

Quantour's **Local Market Intelligence Engine** (`quantour/market/`) extends local Market Watch into a multi-asset quote, multi-interval OHLCV, technical analytics, and cross-instrument monitoring platform backed strictly by **local loopback execution**, **`--local-market` stdio MCP**, and an **isolated DuckDB + Parquet store** (`data/provider_cache/market_intelligence.duckdb`).

> **Strict Separation Guarantee:** All market quotes, intraday/daily candles, market valuation metadata (`trailing_pe`, `market_cap`, `beta`, etc.), and technical indicators remain strictly isolated from Quantour's audited fundamental warehouse (`data/processed/quantour.duckdb`, 914 audited observations). Adding NSE or global banking peers such as `SBIN.NS` or `KOTAKBANK.NS` to the market registry never implies audited financial statement coverage.

---

## 1. Verified Instrument Universe (`41` Instruments)

Configured via [`quantour/market/instruments.yaml`](../quantour/market/instruments.yaml) and validated by [`quantour/market/registry.py`](../quantour/market/registry.py):

| Group | Instruments Covered | Fundamental Link |
|---|---|---|
| **Telecom & Parent Peers** | `JPL.NS` (Jio Platforms), `BHARTIARTL.NS` (Bharti Airtel), `IDEA.NS` (Vodafone Idea), `RELIANCE.NS` (Reliance Industries — separate market parent) | `JPL.NS` -> `jio`, `BHARTIARTL.NS` -> `airtel`, `IDEA.NS` -> `vi`; `RELIANCE.NS` = `null` |
| **Core Covered Banks** | `HDFCBANK.NS`, `ICICIBANK.NS`, `AXISBANK.NS` | `hdfc`, `icici`, `axis` |
| **Additional NSE Banking Peers** | `SBIN.NS`, `KOTAKBANK.NS`, `INDUSINDBK.NS`, `FEDERALBNK.NS`, `BANKBARODA.NS`, `PNB.NS`, `IDFCFIRSTB.NS`, `BANDHANBNK.NS`, `AUBANK.NS` | `null` (Market prices only) |
| **Indian Market Indices** | `^NSEI` (Nifty 50), `^NSEBANK` (Nifty Bank), `^BSESN` (Sensex), `NIFTY_FIN_SERVICE.NS` (Nifty Fin Service), `^CNXIT` (Nifty IT), `^NSMIDCP` (Nifty Next 50), `^NSEMDCP50` (Nifty Midcap 50), `^CNXINFRA` (Nifty Infra), `^CNX100`, `^CRSLDX` (Nifty 500), `^INDIAVIX` (India VIX) | `null` |
| **Global Benchmarks** | `^GSPC` (S&P 500), `^IXIC` (Nasdaq), `^DJI` (Dow Jones), `^FTSE` (FTSE 100), `^N225` (Nikkei 225), `^HSI` (Hang Seng) | `null` |
| **Currency Benchmarks** | `USDINR=X`, `EURINR=X`, `GBPINR=X`, `EURUSD=X` | `null` |
| **Commodity Benchmarks** | `GC=F` (Gold), `SI=F` (Silver), `BZ=F` (Brent Crude), `CL=F` (WTI Crude) | `null` |

---

## 2. Exchange Calendars, Session States & Freshness States

Implemented in [`quantour/market/calendar.py`](../quantour/market/calendar.py) and [`quantour/market/yahoo_client.py`](../quantour/market/yahoo_client.py):

- **Calendars**: `nse`/`bse` (`Asia/Kolkata`, `09:15–15:30 IST` + Indian holiday table), `us_equity` (`America/New_York`, `09:30–16:00 ET`), `lse`, `tse`, `hkex`, `fx_24x5`, `cme_futures`.
- **Freshness Labels**: `streaming`, `recently_updated`, `delayed`, `cached`, `historical`, `market_closed`, `unavailable`.
- **WebSocket Streaming Behavior**: `MarketStreamManager` handles dynamic multi-symbol subscriptions, closed-session suppression, jittered exponential backoff reconnects (`2s..60s`), bounded tick buffering (`maxlen=2000`), duplicate/out-of-order rejection, and provisional bar isolation (`is_provisional=True`). NSE equities require active `09:15–15:30 IST` hours for live exchange ticks and are explicitly marked unverified outside Indian trading hours.

---

## 3. Verified Yahoo Interval Lookbacks & Adjustment Policy

| Interval | Default Period | Verified Provider Window |
|---|---|---|
| `1m` | `7d` | ~7 calendar days |
| `2m` / `5m` / `15m` / `30m` | `60d` | ~60 calendar days |
| `1h` | `730d` | ~730 calendar days (~2 years) |
| `1d` / `1wk` / `1mo` | `5y` / `max` / `max` | 5y+ daily, full weekly/monthly history |

Candles preserve both raw `close` (`raw_unadjusted`) and `adj_close` plus `dividends` and `stock_splits`, enabling non-destructive toggling between `raw_unadjusted` and `dividend_split_adjusted`.

---

## 4. Analytical Engine (`quantour/market/analytics.py`)

- **Returns & Range**: `latest_bar`, `1d`, `1w`, `1m`, `3m`, `6m`, `ytd`, `1y` (only reported when calendar history spans the required horizon).
- **Trend & Momentum**: `SMA(20/50/200)`, `EMA(12/26/50)`, `MACD(12, 26, 9)`, Wilder `RSI(14)`, `ROC(10)`.
- **Volatility & Range**: Annualized `20d`/`60d` realized volatility (computed only on `1d`/`1wk`/`1mo`), `Bollinger Bands(20, 2)`, Wilder `ATR(14)`, intraday range %, peak-to-trough max drawdown.
- **Volume & Gaps**: `Volume SMA(20)`, relative volume ratio, opening gap %, and session `candle_vwap_approx` (OHLCV typical-price approximation, omitted on zero-volume indices/FX).
- **Cross-Instrument Comparison**: Exchange calendar-date alignment for daily/weekly/monthly (or exact UTC for intraday), base-100 rebased curves, excess returns, pairwise correlation matrix (guarded at `>= 10` non-zero-variance returns), and realized beta (`>= 20` returns), with explicit warnings on cross-currency baskets.

---

## 5. CLI, Web, Terminal F8, MCP & AI Analyst Usage

```bash
# CLI workflows (writes isolated data/provider_cache/market_intelligence.duckdb)
.venv/bin/quantour market instruments
.venv/bin/quantour market backfill --symbols all --intervals 1d 1h 5m --export-parquet
.venv/bin/quantour market overview --offline
.venv/bin/quantour market indicators --symbol BHARTIARTL.NS --interval 1d --offline
.venv/bin/quantour market compare --symbols BHARTIARTL.NS JPL.NS SBIN.NS --benchmark ^NSEI --offline
.venv/bin/quantour market status
.venv/bin/quantour market quality

# Web & API (Local loopback only)
QUANTOUR_LOCAL_MARKET_ENABLED=1 .venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1 --port 8000
cd web && npm run dev   # Open http://localhost:3000/markets

# Textual Terminal (F8 Watch workspace with filter, 9 intervals, indicators, compare, table)
QUANTOUR_LOCAL_MARKET_ENABLED=1 .venv/bin/quantour terminal

# Local MCP stdio server (--local-market registers 6 read-only market tools alongside 11 core tools)
.venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only --local-market
```
