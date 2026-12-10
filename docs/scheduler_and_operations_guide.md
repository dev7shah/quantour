# Quantour Scheduler & Unified Operations Guide (Part 4)

Quantour Part 4 unifies Market (Part 1), Corporate (Part 2), Regulatory & Macroeconomic (Part 3), and Fundamentals/RAG into a single operational control plane implemented in `quantour/ops/`.

---

## 1. Independent Local Scheduler Architecture

The local acquisition scheduler runs independently from Next.js, Textual, MCP, and FastAPI so background syncs continue cleanly when any UI window closes:

- **Persistent Ledger (`data/provider_cache/ops/quantour_ops.db`)**: SQLite in WAL mode storing `ops_jobs`, `ops_schedules`, `ops_provider_health`, `ops_dataset_manifests`, and `ops_audit_log`.
- **Single-Writer Lock, Single-Instance Guard & Lease Recovery**: Jobs use lease expiration and heartbeats (`recover_stale_jobs`), non-blocking single-instance process locking (`scheduler.lock`), and cross-thread shared-reader / exclusive-writer DuckDB locking (`_ProcessDuckDBCoordinator`).
- **Retention & Archival Maintenance (`quantour data cleanup`)**: Enforces all 9 configured retention policies (raw ticks, intraday candles, daily candles, cached quotes, provider payloads, failed artifacts, logs, old RAG indexes, and backups), exporting expired ticks/intraday candles to ZSTD Parquet (`market_parquet/archive/`) prior to deletion while blocking destructive cleanup during active acquisition runs and protecting authoritative document evidence.
- **No Unattended Fundamental Auto-Promotion**: `config/quantour.yaml` sets `auto_promote_fundamentals: false`, keeping staged financial observations behind explicit human review (`quantour data approve --promote`) while allowing deterministic market/regulatory/corporate syncs to update their isolated stores.

### Running the Scheduler

```bash
# Foreground loop (default lightweight profile, 30s tick)
.venv/bin/quantour scheduler run --profile lightweight --poll-seconds 30

# Check schedule watermarks or stop a running background scheduler
.venv/bin/quantour scheduler jobs
.venv/bin/quantour scheduler status --format json
.venv/bin/quantour scheduler stop
```

### OS Service Units & Docker Compose

Ready-to-use service definitions live under [`examples/services/`](../examples/services/):
- **Linux systemd user service**: [`examples/services/quantour-scheduler.service`](../examples/services/quantour-scheduler.service) (`systemctl --user enable --now quantour-scheduler`)
- **macOS launchd agent**: [`examples/services/com.quantour.scheduler.plist`](../examples/services/com.quantour.scheduler.plist)
- **Windows Task Scheduler**: [`examples/services/quantour-scheduler-windows.ps1`](../examples/services/quantour-scheduler-windows.ps1)
- **Local Docker Compose stack**: [`docker-compose.yml`](../docker-compose.yml) binds `api` (`127.0.0.1:8000`) and `web` (`127.0.0.1:3000`), plus the opt-in `--profile automation` `scheduler` container:
  ```bash
  docker compose --profile automation up -d
  ```

---

## 2. Configuration & Profiles (`config/quantour.yaml`)

User scheduling intervals, concurrency caps, and provider toggles live in [`config/quantour.yaml`](../config/quantour.yaml):

| Profile | Intended Hardware / Workflow | Key Settings |
|---|---|---|
| `lightweight` (default) | 16 GB developer laptop | `max_concurrent_jobs=2`, `per_provider_concurrency=1`, `duckdb_threads=2`, `duckdb_memory_limit=512MB`, `rag_refresh_mode=bm25_only` |
| `full` | Full multi-domain scheduled refresh | All enabled providers (`15` active, `2` explicit blocked/manual), full backfill windows |
| `market_only` | Exchange quotes & OHLCV sync only | Disables corporate/regulatory/document polling |
| `corporate_only` | Disclosures, earnings, actions, IR only | Focuses on NSE/IR/EDGAR/Yahoo actions + corporate RAG |
| `regulatory_only` | RBI & TRAI time series and releases | Daily FX/liquidity, weekly Banking WSS, monthly sectoral/TRAI |
| `offline` | Air-gapped inspection & local queries | Zero network calls |

### Source-Aware Default Cadences (`Asia/Kolkata` + Per-Exchange Calendars)
- **Exchange-aware market schedules (`16`-symbol default watchlist incl. `JPL.NS` & separate `RELIANCE.NS`)**: Instruments are grouped by calendar (`nse`, `bse`, `us_equity`, `lse`, `tse` incl. 11:30–12:30 JST lunch break, `hkex`, `fx_24x5`, `cme_futures`); active sessions poll at `market_quote_open_seconds: 45` / `market_candle_open_seconds: 300`, shifting to `market_eod_close_seconds: 3600` outside each market's hours.
- **Corporate discovery**: `corporate_open_seconds: 900` during market hours, `earnings_window_seconds: 300`, `corporate_offhours_seconds: 14400`, `corporate_actions_seconds: 21600`.
- **Regulatory schedules**: `regulatory_fx_seconds: 3600`, `regulatory_liquidity_seconds: 7200`, `regulatory_weekly_seconds: 21600`, `regulatory_monthly_seconds: 43200`.
- **Documents & Fundamentals**: `documents_processing_seconds: 1800` (`doc_processing_batch_limit: 8`), `freshness_audit_seconds: 900`, plus scheduled `fundamentals_filing_sync` jobs staging NSE XBRL and SEC EDGAR disclosures into `IngestionLedger` (`requires_review` until approved).

---

## 3. Centralized Provider Registry (`17` Providers)

`quantour/ops/registry.py` unifies provider metadata, host allowlists, rate limits, health state, and redistribution policies across all four phases:
- **15 enabled by default**: `yahoo_finance_market`, `nse_corporate`, `official_ir`, `sec_edgar`, `yahoo_actions`, `rbi_fx`, `rbi_policy`, `rbi_liquidity`, `rbi_yields`, `rbi_banking`, `rbi_sectoral`, `rbi_macro`, `trai_monthly`, `trai_qpir`, `manual_regulatory_import` (`nse_corporate` XBRL and `sec_edgar` also power unattended fundamentals filing discovery/staging; `bse_corporate` and `fbil_reference_rate` are explicitly tracked as `disabled` / `blocked` manual-import-only due to documented automated HTTP blocks).
- Inspect status via CLI (`quantour providers list`, `quantour providers health`, `quantour providers inspect <provider_id>`), Web (`/operations`), Terminal (`F11`), or MCP (`quantour://providers/catalog`).

---

## 4. Loopback BYOK LLM Settings, Docker Compose Bridge & Public Guarantees

- **Public Deployments (`QUANTOUR_DEPLOYMENT_MODE=public`)**: Forced `llm_provider="disabled"`, `local_ops_enabled=false`, `local_market_enabled=false`, `byok_supported=false`, `allow_docker_bridge_loopback=false`. Requests to `/api/v1/local/operations/*` return HTTP `404`, and BYOK headers on `/api/v1/analyst/ask` are rejected with HTTP `403`.
- **Local Docker Compose Bridge (`docker-compose.yml`)**: Explicitly enables `QUANTOUR_PIP_EXTRAS=market` (`yfinance` installed in local Compose containers while excluded from slim public Render builds) and `QUANTOUR_ALLOW_DOCKER_BRIDGE_LOOPBACK=true` alongside host-loopback binding `127.0.0.1:8000:8000`, keeping `Host`/`Origin` loopback and zero-proxy-header enforcement intact.
- **Local Loopback BYOK (`/analyst`)**: On localhost / `127.0.0.1` (`deployment_mode=local`), API keys for Gemini, Groq, or local Ollama models can be entered into ephemeral in-memory React state only (never saved to `localStorage`, session storage, disk, or logs) and sent via request headers (`X-Quantour-LLM-Provider`, `X-Quantour-LLM-Key`, `X-Quantour-LLM-Model`, `X-Quantour-Ollama-Url`).
