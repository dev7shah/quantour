# Phase 9.6 financial ingestion and reconciliation

`Acquire → Stage → Normalise → Validate → Reconcile → Approve → Promote`

Phase 9.5 adapters cache source files. The Phase 9.6 commands stage and review their facts in local SQLite. Only explicit promotion writes approved, eligible observations to DuckDB.

| Component | What it does |
| --- | --- |
| [Company registry](../quantour/ingestion/config/company_registry.yaml) | Configures the entity, ticker, exchange, CIK, accounting standard, fiscal year and providers. Add another company using YAML when its financial concepts are already mapped. |
| [Metric mappings](../quantour/ingestion/config/metric_mappings.yaml) | Match a provider, taxonomy and concept to a Quantour metric. Rules define units, currency, reporting duration and tolerances. For example, a US-GAAP `Assets` fact in USD becomes `total_assets` in USD millions. An unknown taxonomy or unverified concept is held back. |
| [Staging and validation](../quantour/ingestion/staging.py) | Record file and fact checksums in SQLite. A refresh can bring in an amended filing while skipping unchanged facts. Widening `--since` picks up earlier facts from the same file. The ledger retains raw values, dates, scope, accession and evidence so a reviewer can trace each figure to its source. |
| [Reconciliation](../quantour/ingestion/reconciler.py) | Compare compatible scope, currency, units and exact reporting dates before applying tolerances and source precedence. Conflicting windows within one reporting slot are held for review. Legacy warehouse comparisons use the calendar dates already stored there. |
| [Approval and promotion](../quantour/ingestion/promotion.py) | Preview warehouse changes, require explicit approval, and commit observations, source context and audit data in one DuckDB transaction. Repeating a promotion inserts no duplicate observations. A restatement needs explicit approval against the existing observation and preserves revision history. |

## Reproduce the Apple workflow

Run from the repository root. First-time SEC access and later refreshes use `--refresh` in place of `--offline` and require `QUANTOUR_SEC_USER_AGENT` with your own contact details. See the [provider guide](financial_data_providers.md) for acquisition coverage.

```bash
run_dir=$(mktemp -d)
ledger="$run_dir/apple.sqlite"
warehouse="$run_dir/apple.duckdb"

quantour stage-provider --provider edgar --company aapl --offline \
  --since 2025-06-01 --ledger-db "$ledger"
quantour reconcile-staged --company aapl --ledger-db "$ledger"
quantour pending-observations --company aapl --ledger-db "$ledger"
quantour approve-observations --company aapl --approver analyst --ledger-db "$ledger"
quantour promote-observations --company aapl --target-db "$warehouse" --ledger-db "$ledger" --dry-run
quantour promote-observations --company aapl --target-db "$warehouse" --ledger-db "$ledger"
quantour audit-licensing

# Select and stage the local HDFC filing, then compare with the existing warehouse read-only.
quantour stage-provider --provider nse --company hdfc --period-end 2026-09-30 \
  --scope standalone --ledger-db "$run_dir/hdfc.sqlite"
quantour reconcile-staged --company hdfc --target-db data/processed/quantour.duckdb \
  --allow-internal-restricted --ledger-db "$run_dir/hdfc.sqlite"
```

For NSE, pass a permitted CSV with `--catalog` or an authorized HTTPS feed with `--authorized-catalog-url`. If a selected filing has no local path in the manifest, pass `--filing-xml` with a copy obtained through an authorized channel. Select a revision with `--filing-url` when more than one filing matches. `--refresh` checks for a new catalog snapshot.

## Verified results and limits

- Real cached Apple EDGAR data yielded **58 valid candidates and 36 approved observations**. The dry run left the isolated warehouse absent. Promotion inserted **36**, and a repeat inserted **0**. Widening the date filter added **13** valid older candidates. A separate promotion attempt into a copy of the Phase 9 warehouse blocked **36** conflicting writes and left its checksum unchanged.
- The HDFC filing yielded **10** valid matches against the verified Phase 9 warehouse. It yielded **0** approvals and **0** warehouse writes. NSE and Yahoo restricted records stay in staging. The internal reconciliation option permits comparison with a read-only warehouse baseline.
- The shared warehouse currently keys metric IDs and fiscal periods globally. A colliding definition is blocked, so the Apple example uses an isolated database. If an older Phase 9.6 ledger already contains pending candidates, replay them from cache and review them again under the stricter rules.
- The licensing audit flagged **36 tracked NSE XML files** with unresolved redistribution rights. It also identifies RBI workbooks and derived outputs for review. This inventory alone establishes neither row-level provenance nor permission to release existing artifacts.
