# Quantour Backup, Verification & Storage Maintenance Guide

Quantour separates authoritative DuckDB warehouses and SQLite audit ledgers from regenerable derived caches and logs so local maintenance never deletes provenance records.

---

## 1. Storage Buckets & Safety Classification

| Bucket | Default Location | Audit / Authoritative? | Deletion Policy |
|---|---|---|---|
| `fundamentals_warehouse` | `data/processed/quantour.duckdb` | **Yes** (audited financial observations + provenance) | Never auto-deleted |
| `market_storage` | `data/provider_cache/market_intelligence.duckdb` | **Local warehouse** (`market_candles`, `market_quotes`, `market_ticks`, `market_acquisition_runs`, `market_data_quality_events`) | Never auto-deleted |
| `corporate_storage` | `data/provider_cache/corporate_intelligence.duckdb` + `data/provider_cache/corporate/` | **Yes** (`corporate_events`, `source_documents`, `corporate_actions`, `disclosure_acquisition_runs`) | Never auto-deleted |
| `regulatory_storage` | `data/provider_cache/regulatory_intelligence.duckdb` + `data/provider_cache/regulatory/` | **Yes** (`regulatory_observations`, `regulatory_observation_revisions`, `regulatory_documents`, `regulatory_acquisition_runs`) | Never auto-deleted |
| `staging_ledger` | `data/provider_cache/staging/ingestion_ledger.db` (configured staging ledger) | **Yes** (`staged_observations`, `promotion_intents`, `promotion_audit_log`) | Never auto-deleted |
| `ops_ledger` | `data/provider_cache/ops/quantour_ops.db` | **Yes** (`ops_jobs`, `ops_schedules`, `ops_provider_health`, `ops_dataset_manifests`, `ops_audit_log`) | Never auto-deleted |
| `rag_indexes` | `data/rag/{index,corporate_index,regulatory_index}` | **Regenerable** (BM25 + FAISS artifacts from source files) | Preserved; rebuildable via `quantour build-rag-index` / `quantour documents refresh-index` |
| `temp_and_logs` | Temporary scratch/export artifacts & expired logs | **No** (non-audit artifacts) | Eligible for `quantour data cleanup --confirm` |

Inspect disk usage across buckets anytime via CLI or API (`GET /api/v1/operations/overview`):

```bash
.venv/bin/quantour data storage
```

---

## 2. Creating Consistent Verified Backups

`create_verified_backup()` acquires read locks across DuckDB databases and uses SQLite online backup API (`backup_sqlite_db`) alongside atomic `.tmp` replacement, writing a SHA-256 `backup_manifest.json`:

```bash
# Default timestamped folder under data/backups/backup_<UTC>/
.venv/bin/quantour data backup

# Custom backup destination
.venv/bin/quantour data backup --out-dir /path/to/quantour_backup_snapshot
```

> **Concurrency Rule**: Never copy active SQLite WAL/SHM or open DuckDB files using plain shell `cp` while the scheduler or API is running. Always use `quantour data backup`.

---

## 3. Verifying & Testing Restores

Verify SHA-256 checksums, SQLite `PRAGMA integrity_check`, and DuckDB table readability before trusting any backup — or perform an isolated sandbox restore test:

```bash
# Non-destructive verification of checksums & integrity inside backup_dir
.venv/bin/quantour data restore-verify data/backups/backup_20261209T120000Z

# Isolated restore test into a temporary verification directory (read-write check)
.venv/bin/quantour data restore-verify data/backups/backup_20261209T120000Z \
  --restore-to /tmp/quantour_restore_check
```

---

## 4. Retention Cleanup (`quantour data cleanup`)

Dry-run cleanup reports expired non-audit temporary/log candidates without deleting anything. Adding `--confirm` removes only eligible expired temporary files while leaving every database, staging ledger, and downloaded source filing intact:

```bash
# Dry-run inspection (safe, zero deletes)
.venv/bin/quantour data cleanup

# Delete only expired non-audit temporary artifacts
.venv/bin/quantour data cleanup --confirm
```
