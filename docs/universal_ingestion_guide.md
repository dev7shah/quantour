# Phase 9.6 financial ingestion and reconciliation

`Acquire → Stage → Normalise → Validate → Reconcile → Approve → Promote`

Phase 9.5 adapters cache source files. The Phase 9.6 commands stage and review their facts in local SQLite. Only explicit promotion writes approved, eligible observations to DuckDB.

| Component | What it does |
| --- | --- |
| [Company registry](../quantour/ingestion/config/company_registry.yaml) | Configures the entity, ticker, exchange, CIK, accounting standard, fiscal year and providers. Add another company using YAML when its financial concepts are already mapped. |
| [Metric mappings](../quantour/ingestion/config/metric_mappings.yaml) | Match a provider, taxonomy and concept to a Quantour metric. Rules define units, currency, reporting duration and tolerances. For example, a US-GAAP `Assets` fact in USD becomes `total_assets` in USD millions. An unknown taxonomy or unverified concept is held back. |
| [Staging and validation](../quantour/ingestion/staging.py) | Record file and fact checksums in SQLite. A refresh can bring in an amended filing while skipping unchanged facts. Widening `--since` picks up earlier facts from the same file. The ledger retains raw values, dates, scope, accession and evidence so a reviewer can trace each figure to its source. |
| [Reconciliation](../quantour/ingestion/reconciler.py) | Compare compatible scope, currency, units and exact reporting dates before applying tolerances and source precedence. Conflicting windows within one reporting slot are held for review. Legacy warehouse comparisons use the calendar dates already stored there. |
| [Approval, recovery, and promotion](../quantour/ingestion/promotion.py) | Preview changes, require explicit approval, commit observations/context/entity fiscal periods atomically in DuckDB, recover interrupted commits idempotently via `promotion_intents`, and preserve restatement revision history in `observation_revisions`. |
| [Licensing and public snapshot](../quantour/ingestion/licensing.py) | Fail-closed row-level eligibility check (`build_public_snapshot`), repository artifact & history exposure inventory (`audit_repository_licensing`), never treating public downloadability as redistribution permission. |

## Reproduce the shared-warehouse & public-snapshot workflow

Run from the repository root against an isolated **copy** of the shared warehouse (leaving `data/processed/quantour.duckdb` untouched). First-time SEC access and later refreshes use `--refresh` in place of `--offline` and require `QUANTOUR_SEC_USER_AGENT` with your own contact details. See the [provider guide](financial_data_providers.md) for acquisition coverage.

```bash
run_dir=$(mktemp -d)
ledger="$run_dir/hardening.sqlite"
shared_copy="$run_dir/shared_copy.duckdb"
public_snap="$run_dir/public_snapshot.duckdb"
cp data/processed/quantour.duckdb "$shared_copy"

quantour stage-provider --provider edgar --company aapl --offline \
  --since 2025-06-01 --ledger-db "$ledger"
quantour reconcile-staged --company aapl --target-db "$shared_copy" --ledger-db "$ledger"
quantour approve-observations --company aapl --approver analyst --ledger-db "$ledger"
quantour promote-observations --company aapl --target-db "$shared_copy" --ledger-db "$ledger" --dry-run
quantour promote-observations --company aapl --target-db "$shared_copy" --ledger-db "$ledger"
quantour recover-promotions --target-db "$shared_copy" --ledger-db "$ledger"
quantour build-public-snapshot --source-db "$shared_copy" --output-db "$public_snap" --fail-if-empty
quantour audit-licensing

# Select and stage the local HDFC filing, then compare with the existing warehouse read-only.
quantour stage-provider --provider nse --company hdfc --period-end 2026-09-30 \
  --scope standalone --ledger-db "$run_dir/hdfc.sqlite"
quantour reconcile-staged --company hdfc --target-db data/processed/quantour.duckdb \
  --allow-internal-restricted --ledger-db "$run_dir/hdfc.sqlite"
```

For NSE, pass a permitted CSV with `--catalog` or an authorized HTTPS feed with `--authorized-catalog-url`. If a selected filing has no local path in the manifest, pass `--filing-xml` with a copy obtained through an authorized channel. Select a revision with `--filing-url` when more than one filing matches. `--refresh` checks for a new catalog snapshot.

Use distinct paths for the research database, public database, and optional `--manifest` file. The snapshot command rejects paths that share a file through a symbolic link or hard link.

## Hardening behavior & remaining limits

- **Shared warehouse compatibility**: `metrics` uses composite primary key `(industry_id, metric_id)` so `global_technology.total_assets` (`USD_MILLION`) coexists cleanly alongside `banking.total_assets` (`INR_CRORE`). Calendar quarters stay stable in `reporting_periods` while `entity_fiscal_periods` records entity-specific fiscal codes (`aapl` `Q1_FY26..Q4_FY26`) without mutating Indian Telecom/Banking labels (`Q1_FY27`). Existing copied DuckDB files upgrade losslessly in-place via `migrate_shared_warehouse_dimensions()`.
- **Accurate provenance**: Structured API/XBRL facts record `source_page_number = NULL`, `page_count = NULL`, and `confidence_score = NULL` instead of synthetic defaults, preserving filing `accession`, `taxonomy`, `concept`, exact `source_period_start`/`source_period_end`, `source_currency`, `document_url`, and 64-char SHA-256 checksum in `sources` and `ingestion_observation_context`.
- **Promotion recovery**: Durable SQLite `promotion_intents` rows and DuckDB audit entries let `recover-promotions` finish a committed batch without inserting duplicate observations. Promotion and recovery share a ledger write lock so recovery checks the warehouse after an active promotion finishes. If the ledger is still busy when the command times out, retry after the other operation finishes.
- **Public deployment & unresolved rights**: `data/raw/banking/xbrl/*.xml` (36 NSE XML files) are untracked from `HEAD` and ignored in `.gitignore` while preserved locally for research, though prior Git commits still contain them (not rewritten without explicit history-rewrite authorization). Tracked `data/raw/banking/rbi/*.xlsx` and derived files in `data/processed/` + `data/reports/` retain unresolved redistribution rights; `build-public-snapshot` fails closed and excludes every non-verified row (leaving only verified public-domain SEC EDGAR rows when present).
