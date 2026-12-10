# Quantour CLI Reference

The `quantour` console script (plus dedicated `quantour-mcp`) provides local ingestion, reconciliation, continuous synchronization, health audits, MCP serving, and the Textual TUI.

```bash
.venv/bin/quantour --help
```

---

## 1. Part 4 Operations, Sync & Scheduler Commands

| Command | Subcommands / Flags | Purpose |
|---|---|---|
| `quantour init` | `[--data-dir PATH] [--demo] [--profile P] [--force]` | Create writable workspace directories, materialize `config/quantour.yaml`, initialize `quantour_ops.db`, and optionally seed synthetic demo datasets (`--demo`). |
| `quantour doctor` | `--api-url <url>`, `--format {table,json}` | Read-only audit across Python dependencies, SQLite/DuckDB stores, RAG manifests, `config/quantour.yaml`, provider health, scheduler status, and optional API probe. |
| `quantour providers` | `list`, `health`, `inspect <id>` | Inspect the unified `17`-provider registry, host allowlists, cooldowns, and recent errors. |
| `quantour sync` | `--all`, `--category {all,market,corporate,fundamentals,regulatory,documents}`, `--provider <id>`, `--company <id>`, `--profile <profile>`, `--dry-run`, `--format {table,json}` | Plan (`--dry-run`, leaving queue untouched) or run incremental synchronization across enabled providers cleanly. |
| `quantour backfill` | `--category {market,corporate,fundamentals,fx,telecom-subscribers,trai,banking,regulatory}`, `--years N`, `--months M`, `--dry-run`, `--format {table,json}` | Plan or run lower-priority resumable historical backfills with explicit lookback windows. |
| `quantour scheduler` | `run [--profile P] [--poll-seconds N] [--max-ticks N] [--dry-run] [--write-config]`, `status`, `stop`, `jobs` | Operate and inspect the independent local scheduler loop (`quantour_ops.db`). |
| `quantour jobs` | `list`, `inspect <job_id>`, `retry <job_id>`, `cancel <job_id>` | Manage persistent acquisition job queue state (`pending`, `running`, `completed`, `failed`, `cancelled`, `interrupted`, etc.). |
| `quantour data` | `status`, `freshness`, `coverage`, `validate`, `versions`, `pending-review`, `storage`, `approve [--staged-id ...] [--batch-id ID] [--promote] [--reason R]`, `reject ...`, `backup [--out-dir DIR]`, `restore-verify <backup_dir> [--restore-to DIR]`, `cleanup [--confirm] [--no-archive]` | Inspect freshness/versioning, adjudicate staged fundamental observations, verify backups, and run ZSTD Parquet-archival retention cleanup cleanly. |
| `quantour documents` | `status`, `process-pending`, `refresh-index` | Track and incrementally process pending downloaded/discovered documents and refresh BM25/RAG indexes. |
| `quantour briefing` | `list`, `generate <briefing_id> [--company ID] [--as-of YYYY-MM-DD] [--format {json,markdown,html}] [--out PATH]` | Generate deterministic cross-source briefings (Daily Intelligence, Weekly Banking/Telecom, Earnings, Macro, Company Research). |

---

## 2. Core Fundamentals Ingestion & Review

- `quantour ingest --industry {telecom,banking} [--offline] [--force-download] [--force-stage] [--verbose]`
- `quantour quality-report`, `quantour analyze`, `quantour insights`
- Staging & governance ledger workflow:
  - `quantour acquire`, `quantour stage-provider`, `quantour reconcile-staged`
  - `quantour pending-observations`, `quantour approve-observations`, `quantour reject-observations`, `quantour promote-observations`
  - `quantour ingestion-status`, `quantour recover-promotions`, `quantour audit-licensing`

---

## 3. Domain CLIs (Parts 1–3)

- **Part 1 (`quantour market ...`)**: Yahoo Finance Market Watch quotes, historical OHLCV backfill, technical indicators, WebSocket streaming control, and Parquet snapshots.
- **Part 2 (`quantour corporate ...`)**: NSE/IR/EDGAR disclosure sync, authorized manual BSE CSV/JSON import, corporate actions, earnings digests, and corporate RAG processing.
- **Part 3 (`quantour regulatory ...`)**: Official FX reference rates, RBI policy/liquidity/yields/banking/sectoral/macro sync, TRAI monthly & QPIR sync, manual FBIL/RBI import, and regulatory document processing.

---

## 4. Document RAG, Evaluation, Reports, MCP & Terminal

- **RAG & Evaluation**: `quantour build-rag-index`, `quantour rag-status`, `quantour rag-eval`, `quantour build-benchmark`, `quantour evaluate`, `quantour generate-report`, `quantour validate-report`.
- **Deployment Bundles**: `quantour build-public-snapshot`, `quantour build-public-bundle`.
- **MCP Server (`quantour-mcp` or `quantour mcp`)**:
  ```bash
  # Default read-only fundamentals + RAG MCP server (11 tools, 7 static + 3 templated resources)
  .venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only

  # Local workstation with Market + Corporate + Regulatory + Unified Ops (47 tools, 10 static + 3 templated resources)
  .venv/bin/quantour-mcp --transport stdio --rag-mode bm25_only --all --init-demo-if-missing
  ```
- **Terminal Workstation**: `.venv/bin/quantour terminal` (`F1–F11` views + `Ctrl+K` unified search).
