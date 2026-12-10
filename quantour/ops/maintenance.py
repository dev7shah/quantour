"""Storage usage diagnostics, safe confirmation-gated retention, and consistent backup/restore."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any

import duckdb

from quantour.ops.concurrency import backup_sqlite_db, duckdb_connection
from quantour.ops.config import OpsProfileName, QuantourOpsConfig, load_ops_config, write_default_ops_config
from quantour.ops.jobs import OpsStore
from quantour.ops.paths import (
    default_backups_dir,
    default_corporate_db_path,
    default_corporate_docs_dir,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_logs_dir,
    default_market_db_path,
    default_market_parquet_dir,
    default_ops_config_path,
    default_ops_db_path,
    default_rag_index_dir,
    default_regulatory_cache_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    default_staging_ledger_path,
    resolve_data_root,
    resolve_repo_root,
)


def _dir_size_bytes(path: Path) -> tuple[int, int]:
    if not path.exists():
        return 0, 0
    if path.is_file():
        return int(path.stat().st_size), 1
    total = 0
    files = 0
    for p in path.rglob("*"):
        if p.is_file():
            total += int(p.stat().st_size)
            files += 1
    return total, files


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_storage_usage() -> dict[str, Any]:
    """Compute exact disk usage by dataset, cache, RAG index, log, and backup bucket."""
    buckets = {
        "fundamentals_warehouse": default_fundamentals_db_path(),
        "market_duckdb": default_market_db_path(),
        "market_parquet": default_market_parquet_dir(),
        "corporate_duckdb": default_corporate_db_path(),
        "corporate_docs": default_corporate_docs_dir(),
        "regulatory_duckdb": default_regulatory_db_path(),
        "regulatory_raw_cache": default_regulatory_cache_dir(),
        "staging_ledger": default_staging_ledger_path(),
        "ops_state_db": default_ops_db_path(),
        "rag_core": default_rag_index_dir(),
        "rag_corporate": default_corporate_index_dir(),
        "rag_regulatory": default_regulatory_index_dir(),
        "logs": default_logs_dir(),
        "backups": default_backups_dir(),
        "public_bundle": resolve_data_root() / "public_bundle",
    }
    rows: list[dict[str, Any]] = []
    total_bytes = 0
    for name, path in buckets.items():
        sz, cnt = _dir_size_bytes(path)
        total_bytes += sz
        rows.append(
            {
                "bucket": name,
                "exists": path.exists(),
                "path": path.as_posix(),
                "file_count": cnt,
                "size_bytes": sz,
                "size_mb": round(sz / (1024 * 1024), 3),
            }
        )
    return {
        "inspected_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 3),
        "buckets": rows,
        "preserved_audit_artifacts": [
            "fundamentals_warehouse (observations, observation_revisions, promotion_audit_log, sources)",
            "staging_ledger (promotion_intents, promotion_audit_log, staged_observations)",
            "regulatory_duckdb (regulatory_observations, regulatory_observation_revisions)",
            "corporate_duckdb (corporate_events, source_documents, corporate_actions)",
        ],
    }


def create_verified_backup(
    backup_dir: Path | None = None,
    *,
    fundamentals_db: Path | None = None,
    market_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    staging_ledger: Path | None = None,
    ops_db: Path | None = None,
) -> dict[str, Any]:
    """Create a consistent backup using online SQLite backup and locked DuckDB copies."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = (backup_dir or (default_backups_dir() / f"backup_{stamp}")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    artifacts: list[dict[str, Any]] = []

    def _copy_duckdb_safely(src: Path, rel: str) -> None:
        if not src.is_file():
            return
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Hold shared read lock while copying consistent DuckDB file
        with duckdb_connection(src, read_only=True):
            tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
        artifacts.append(
            {
                "artifact": rel,
                "kind": "duckdb",
                "regenerable": False,
                "size_bytes": dst.stat().st_size,
                "sha256": _sha256_file(dst),
            }
        )

    def _backup_sqlite(src: Path, rel: str) -> None:
        if not src.is_file():
            return
        dst = root / rel
        res = backup_sqlite_db(src, dst)
        artifacts.append(
            {
                "artifact": rel,
                "kind": "sqlite",
                "regenerable": False,
                "size_bytes": res.size_bytes,
                "sha256": _sha256_file(dst),
            }
        )

    _copy_duckdb_safely(fundamentals_db or default_fundamentals_db_path(), "processed/quantour.duckdb")
    _copy_duckdb_safely(market_db or default_market_db_path(), "provider_cache/market_intelligence.duckdb")
    _copy_duckdb_safely(corporate_db or default_corporate_db_path(), "provider_cache/corporate_intelligence.duckdb")
    _copy_duckdb_safely(regulatory_db or default_regulatory_db_path(), "provider_cache/regulatory_intelligence.duckdb")

    _backup_sqlite(staging_ledger or default_staging_ledger_path(), "provider_cache/staging/ingestion_ledger.db")
    _backup_sqlite(ops_db or default_ops_db_path(), "provider_cache/ops/quantour_ops.db")

    cfg_path = default_ops_config_path()
    if cfg_path.is_file():
        dst_cfg = root / "config/quantour.yaml"
        dst_cfg.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cfg_path, dst_cfg)
        artifacts.append(
            {
                "artifact": "config/quantour.yaml",
                "kind": "config",
                "regenerable": False,
                "size_bytes": dst_cfg.stat().st_size,
                "sha256": _sha256_file(dst_cfg),
            }
        )

    for rel_rag, src_rag in (
        ("rag/index", default_rag_index_dir()),
        ("rag/corporate_index", default_corporate_index_dir()),
        ("rag/regulatory_index", default_regulatory_index_dir()),
    ):
        if (src_rag / "manifest.json").is_file():
            for fname in ("manifest.json", "chunks.jsonl", "chunk_mapping.json"):
                sf = src_rag / fname
                if sf.is_file():
                    df = root / rel_rag / fname
                    df.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(sf, df)
                    artifacts.append(
                        {
                            "artifact": f"{rel_rag}/{fname}",
                            "kind": "rag_artifact",
                            "regenerable": True,
                            "size_bytes": df.stat().st_size,
                            "sha256": _sha256_file(df),
                        }
                    )

    manifest = {
        "schema_version": "quantour-backup-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "backup_dir": root.as_posix(),
        "artifacts": artifacts,
        "artifact_count": len(artifacts),
    }
    (root / "backup_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify_backup(backup_dir: Path, *, restore_target_dir: Path | None = None) -> dict[str, Any]:
    """Verify backup checksums, open DuckDB/SQLite integrity checks, and optionally test restore."""
    root = Path(backup_dir).expanduser().resolve()
    manifest_p = root / "backup_manifest.json"
    if not manifest_p.is_file():
        raise FileNotFoundError(f"Backup manifest missing at {manifest_p}")
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    failures: list[str] = []
    verified = 0

    for item in manifest.get("artifacts", []):
        rel = str(item["artifact"])
        fpath = root / rel
        if not fpath.is_file():
            failures.append(f"Missing artifact: {rel}")
            continue
        digest = _sha256_file(fpath)
        if digest != item.get("sha256"):
            failures.append(f"Checksum mismatch for {rel}")
            continue
        if item.get("kind") == "duckdb":
            try:
                con = duckdb.connect(str(fpath), read_only=True)
                try:
                    con.execute("SHOW TABLES").fetchall()
                finally:
                    con.close()
            except Exception as exc:
                failures.append(f"DuckDB open check failed for {rel}: {exc}")
                continue
        elif item.get("kind") == "sqlite":
            try:
                scon = sqlite3.connect(str(fpath))
                try:
                    chk = scon.execute("PRAGMA integrity_check").fetchone()
                    if not chk or chk[0] != "ok":
                        failures.append(f"SQLite integrity check failed for {rel}: {chk}")
                        continue
                finally:
                    scon.close()
            except Exception as exc:
                failures.append(f"SQLite open check failed for {rel}: {exc}")
                continue
        verified += 1

    restored_files = 0
    if restore_target_dir is not None and not failures:
        target = Path(restore_target_dir).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        for item in manifest.get("artifacts", []):
            rel = str(item["artifact"])
            src = root / rel
            dst = target / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored_files += 1

    return {
        "verified": not failures,
        "artifacts_checked": verified,
        "failures": failures,
        "restored_dir": restore_target_dir.as_posix() if (restore_target_dir and not failures) else None,
        "restored_files": restored_files,
    }


def _protected_evidence_paths(
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    fundamentals_db: Path | None = None,
    errors: list[str] | None = None,
) -> set[str]:
    """Collect absolute file paths currently referenced as authoritative corporate, regulatory, or fundamental evidence."""
    protected: set[str] = set()
    data_root = resolve_data_root()
    repo_root = resolve_repo_root()

    def _add_path(raw_path: Any) -> None:
        if not raw_path:
            return
        text = str(raw_path).strip()
        if not text:
            return
        p = Path(text).expanduser()
        if p.is_absolute():
            protected.add(p.resolve().as_posix())
            return
        protected.add((data_root / p).resolve().as_posix())
        if repo_root is not None:
            protected.add((repo_root / p).resolve().as_posix())

    queries: tuple[tuple[str, Path, str], ...] = (
        (
            "corporate_db",
            corporate_db or default_corporate_db_path(),
            "SELECT DISTINCT local_path FROM source_documents WHERE local_path IS NOT NULL",
        ),
        (
            "regulatory_db",
            regulatory_db or default_regulatory_db_path(),
            "SELECT DISTINCT local_path FROM regulatory_documents WHERE local_path IS NOT NULL",
        ),
        (
            "fundamentals_db",
            fundamentals_db or default_fundamentals_db_path(),
            "SELECT DISTINCT local_path FROM sources WHERE local_path IS NOT NULL",
        ),
    )

    for label, db_path, sql in queries:
        if not db_path.is_file():
            continue
        try:
            with duckdb_connection(db_path, read_only=True) as conn:
                for (lp,) in conn.execute(sql).fetchall():
                    _add_path(lp)
        except Exception as exc:
            if errors is not None:
                errors.append(f"{label}:{type(exc).__name__}")
    return protected


def run_retention_maintenance(
    *,
    config: QuantourOpsConfig | None = None,
    confirm: bool = False,
    archive_before_delete: bool = True,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Identify or clean expired ticks, candles, quotes, raw caches, and backups safely."""
    cfg = config or load_ops_config()
    now = now_utc or datetime.now(timezone.utc)
    candidates: list[dict[str, Any]] = []
    archive_paths: list[str] = []
    deleted_bytes = 0
    deleted_count = 0
    db_rows_deleted: dict[str, int] = {"raw_ticks": 0, "intraday_candles": 0, "daily_candles": 0, "cached_quotes": 0}
    categories_summary: dict[str, dict[str, int]] = {}
    skipped_due_to_active_jobs: list[str] = []

    def _record_cat(cat: str, bytes_val: int, rows_val: int = 1) -> None:
        cur = categories_summary.setdefault(cat, {"candidate_count": 0, "candidate_bytes": 0, "candidate_rows": 0})
        cur["candidate_count"] += 1
        cur["candidate_bytes"] += int(bytes_val)
        cur["candidate_rows"] += int(rows_val)

    ops_db = default_ops_db_path()
    active_jobs = OpsStore(ops_db).list_jobs(state="running", limit=100) if ops_db.is_file() else []
    active_job_ids = [j.job_id for j in active_jobs]
    market_writer_active = any(j.job_type.startswith("market_") or j.provider_id == "yahoo_finance_market" for j in active_jobs)
    doc_writer_active = any(
        j.job_type
        in {
            "financial_document_download",
            "financial_document_extraction",
            "document_chunking",
            "rag_index_refresh",
            "corporate_announcement_discovery",
            "earnings_release_discovery",
            "investor_relations_sync",
            "fundamentals_filing_sync",
        }
        for j in active_jobs
    )
    reg_writer_active = any(j.provider_id.startswith(("rbi_", "trai_")) for j in active_jobs)

    protected_db_errors: list[str] = []
    protected_paths = _protected_evidence_paths(errors=protected_db_errors)
    for err in protected_db_errors:
        skipped_due_to_active_jobs.append(f"evidence_protection_error:{err}")
    data_root = resolve_data_root()
    cache_root = data_root / "provider_cache"
    archive_root = default_market_parquet_dir() / "archive"

    # 1. Market DB retention (ticks, intraday candles, historical daily candles, cached quotes)
    ticks_cutoff = now - timedelta(days=cfg.retention.raw_ticks_days)
    intraday_cutoff = now - timedelta(days=cfg.retention.intraday_candles_days)
    daily_cutoff = now - timedelta(days=cfg.retention.daily_candles_days)
    quotes_cutoff = now - timedelta(days=cfg.retention.cached_quotes_days)

    intraday_ivs = ("1m", "2m", "5m", "15m", "30m", "1h")
    daily_ivs = ("1d", "1wk", "1mo")

    m_db = default_market_db_path()
    market_counts: dict[str, int] = {"raw_ticks": 0, "intraday_candles": 0, "daily_candles": 0, "cached_quotes": 0}
    if m_db.is_file():
        try:
            with duckdb_connection(m_db, read_only=True) as conn:
                market_counts["raw_ticks"] = int(
                    conn.execute("SELECT COUNT(*) FROM market_ticks WHERE timestamp_utc < ?", [ticks_cutoff]).fetchone()[0]
                )
                market_counts["intraday_candles"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM market_candles WHERE interval IN ('1m','2m','5m','15m','30m','1h') AND timestamp_utc < ?",
                        [intraday_cutoff],
                    ).fetchone()[0]
                )
                market_counts["daily_candles"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM market_candles WHERE interval IN ('1d','1wk','1mo') AND timestamp_utc < ?",
                        [daily_cutoff],
                    ).fetchone()[0]
                )
                market_counts["cached_quotes"] = int(
                    conn.execute("SELECT COUNT(*) FROM market_quotes WHERE acquired_at_utc < ?", [quotes_cutoff]).fetchone()[0]
                )
        except Exception:
            pass

        est_row_bytes = {"raw_ticks": 160, "intraday_candles": 200, "daily_candles": 200, "cached_quotes": 700}
        cutoff_map = {
            "raw_ticks": ticks_cutoff.isoformat(),
            "intraday_candles": intraday_cutoff.isoformat(),
            "daily_candles": daily_cutoff.isoformat(),
            "cached_quotes": quotes_cutoff.isoformat(),
        }
        for mcat, rcnt in market_counts.items():
            if rcnt > 0:
                eb = rcnt * est_row_bytes[mcat]
                candidates.append(
                    {
                        "path": f"{m_db.as_posix()}::{mcat}",
                        "category": mcat,
                        "size_bytes": eb,
                        "row_count": rcnt,
                        "cutoff_utc": cutoff_map[mcat],
                        "archivable": mcat in {"raw_ticks", "intraday_candles", "daily_candles"},
                    }
                )
                _record_cat(mcat, eb, rows_val=rcnt)

        if confirm and any(market_counts.values()):
            if market_writer_active:
                skipped_due_to_active_jobs.append("market_database_retention_active_market_job")
            else:
                stamp = now.strftime("%Y%m%d_%H%M%S")
                try:
                    with duckdb_connection(m_db, read_only=False) as conn:
                        if market_counts["raw_ticks"] > 0:
                            if archive_before_delete:
                                archive_root.mkdir(parents=True, exist_ok=True)
                                arc_ticks = archive_root / f"market_ticks_before_{ticks_cutoff.strftime('%Y%m%d')}_{stamp}.parquet"
                                arc_ticks_sql = arc_ticks.as_posix().replace("'", "''")
                                conn.execute(
                                    f"COPY (SELECT * FROM market_ticks WHERE timestamp_utc < TIMESTAMPTZ '{ticks_cutoff.isoformat()}') TO '{arc_ticks_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                                )
                                if arc_ticks.is_file():
                                    archive_paths.append(arc_ticks.as_posix())
                            conn.execute("DELETE FROM market_ticks WHERE timestamp_utc < ?", [ticks_cutoff])
                            db_rows_deleted["raw_ticks"] = market_counts["raw_ticks"]
                            deleted_count += 1
                            deleted_bytes += market_counts["raw_ticks"] * est_row_bytes["raw_ticks"]

                        if market_counts["intraday_candles"] > 0:
                            if archive_before_delete:
                                archive_root.mkdir(parents=True, exist_ok=True)
                                arc_intra = archive_root / f"intraday_candles_before_{intraday_cutoff.strftime('%Y%m%d')}_{stamp}.parquet"
                                arc_intra_sql = arc_intra.as_posix().replace("'", "''")
                                iv_sql = ",".join(f"'{iv}'" for iv in intraday_ivs)
                                conn.execute(
                                    f"COPY (SELECT * FROM market_candles WHERE interval IN ({iv_sql}) AND timestamp_utc < TIMESTAMPTZ '{intraday_cutoff.isoformat()}') TO '{arc_intra_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                                )
                                if arc_intra.is_file():
                                    archive_paths.append(arc_intra.as_posix())
                            conn.execute(
                                "DELETE FROM market_candles WHERE interval IN ('1m','2m','5m','15m','30m','1h') AND timestamp_utc < ?",
                                [intraday_cutoff],
                            )
                            db_rows_deleted["intraday_candles"] = market_counts["intraday_candles"]
                            deleted_count += 1
                            deleted_bytes += market_counts["intraday_candles"] * est_row_bytes["intraday_candles"]

                        if market_counts["daily_candles"] > 0:
                            if archive_before_delete:
                                archive_root.mkdir(parents=True, exist_ok=True)
                                arc_daily = archive_root / f"daily_candles_before_{daily_cutoff.strftime('%Y%m%d')}_{stamp}.parquet"
                                arc_daily_sql = arc_daily.as_posix().replace("'", "''")
                                iv_sql = ",".join(f"'{iv}'" for iv in daily_ivs)
                                conn.execute(
                                    f"COPY (SELECT * FROM market_candles WHERE interval IN ({iv_sql}) AND timestamp_utc < TIMESTAMPTZ '{daily_cutoff.isoformat()}') TO '{arc_daily_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                                )
                                if arc_daily.is_file():
                                    archive_paths.append(arc_daily.as_posix())
                            conn.execute(
                                "DELETE FROM market_candles WHERE interval IN ('1d','1wk','1mo') AND timestamp_utc < ?",
                                [daily_cutoff],
                            )
                            db_rows_deleted["daily_candles"] = market_counts["daily_candles"]
                            deleted_count += 1
                            deleted_bytes += market_counts["daily_candles"] * est_row_bytes["daily_candles"]

                        if market_counts["cached_quotes"] > 0:
                            conn.execute("DELETE FROM market_quotes WHERE acquired_at_utc < ?", [quotes_cutoff])
                            db_rows_deleted["cached_quotes"] = market_counts["cached_quotes"]
                            deleted_count += 1
                            deleted_bytes += market_counts["cached_quotes"] * est_row_bytes["cached_quotes"]
                        conn.execute("CHECKPOINT")
                except Exception as exc:
                    skipped_due_to_active_jobs.append(f"market_db_error:{type(exc).__name__}")

    # 2. Expired raw provider payloads (protecting DB-referenced documents & active writers)
    payload_cutoff = now - timedelta(days=cfg.retention.raw_provider_payloads_days)
    raw_dirs: list[tuple[Path, bool]] = [
        (cache_root / "yahoo", market_writer_active),
        (cache_root / "nse", doc_writer_active),
        (cache_root / "edgar", doc_writer_active),
        (cache_root / "regulatory", reg_writer_active),
        (cache_root / "corporate", doc_writer_active),
    ]
    if protected_db_errors:
        skipped_due_to_active_jobs.append("raw_payload_scan_skipped_evidence_protection_error")
    else:
        for rdir, writer_busy in raw_dirs:
            if not rdir.is_dir():
                continue
            if writer_busy:
                skipped_due_to_active_jobs.append(f"raw_payload_scan_skipped_busy:{rdir.name}")
                continue
            for fp in sorted(rdir.rglob("*")):
                if not fp.is_file() or ".tmp" in fp.name or fp.name.startswith("."):
                    continue
                resolved = fp.expanduser().resolve().as_posix()
                if resolved in protected_paths:
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
                if mtime < payload_cutoff:
                    candidates.append({"path": fp.as_posix(), "category": "expired_provider_payload", "size_bytes": st.st_size})
                    _record_cat("expired_provider_payload", st.st_size)

    # 3. Failed acquisition artifacts & stale temp files (protected when jobs are active)
    failed_cutoff = now - timedelta(days=cfg.retention.failed_artifacts_days)
    any_active_job = bool(active_jobs)
    for fp in sorted(data_root.rglob("*")):
        if not fp.is_file():
            continue
        is_tmp = ".tmp" in fp.name
        is_failed = (".failed" in fp.name or "failed" in fp.parts[:-1]) and not fp.name.endswith((".db", ".duckdb", ".json", ".lock"))
        if not (is_tmp or is_failed):
            continue
        resolved = fp.expanduser().resolve().as_posix()
        if resolved in protected_paths or "archive" in fp.parts:
            continue
        try:
            st = fp.stat()
        except OSError:
            continue
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        if is_tmp:
            if any_active_job:
                continue
            if (now - mtime).total_seconds() > 3600:
                candidates.append({"path": fp.as_posix(), "category": "stale_temp_file", "size_bytes": st.st_size})
                _record_cat("stale_temp_file", st.st_size)
        elif is_failed and not protected_db_errors and mtime < failed_cutoff:
            candidates.append({"path": fp.as_posix(), "category": "failed_acquisition_artifact", "size_bytes": st.st_size})
            _record_cat("failed_acquisition_artifact", st.st_size)

    # 4. Rotated logs beyond retention.logs_days
    log_cutoff = now - timedelta(days=cfg.retention.logs_days)
    logs_dir = default_logs_dir()
    if logs_dir.is_dir():
        for pat in ("*.log.*", "*.jsonl.*"):
            for lf in sorted(logs_dir.glob(pat)):
                if not lf.is_file():
                    continue
                try:
                    st = lf.stat()
                except OSError:
                    continue
                mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
                if mtime < log_cutoff:
                    candidates.append({"path": lf.as_posix(), "category": "rotated_log", "size_bytes": st.st_size})
                    _record_cat("rotated_log", st.st_size)

    # 5. Superseded RAG index artifacts beyond retention.superseded_indexes_keep
    if not doc_writer_active:
        for idx_dir in (default_rag_index_dir(), default_corporate_index_dir(), default_regulatory_index_dir()):
            if not idx_dir.is_dir():
                continue
            sup_dirs = [
                d
                for d in idx_dir.iterdir()
                if d.is_dir() and (d.name.startswith((".previous_version", ".superseded")) or ".bak" in d.name)
            ]
            sup_dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
            for old_idx in sup_dirs[cfg.retention.superseded_indexes_keep :]:
                sz, _ = _dir_size_bytes(old_idx)
                candidates.append({"path": old_idx.as_posix(), "category": "superseded_index", "size_bytes": sz})
                _record_cat("superseded_index", sz)
            for stg in idx_dir.iterdir():
                if stg.is_dir() and stg.name.startswith(".staging_"):
                    try:
                        age = (now - datetime.fromtimestamp(stg.stat().st_mtime, tz=timezone.utc)).total_seconds()
                    except OSError:
                        age = 0.0
                    if age > 3600:
                        sz, _ = _dir_size_bytes(stg)
                        candidates.append({"path": stg.as_posix(), "category": "stale_index_staging", "size_bytes": sz})
                        _record_cat("stale_index_staging", sz)

    # 6. Trim excess old backup directories & stamped old bundles beyond retention.bundles_keep
    b_dir = default_backups_dir()
    if b_dir.is_dir():
        backup_dirs = sorted([d for d in b_dir.iterdir() if d.is_dir()], key=lambda d: d.stat().st_mtime, reverse=True)
        for old_b in backup_dirs[cfg.retention.bundles_keep :]:
            sz, _ = _dir_size_bytes(old_b)
            candidates.append({"path": old_b.as_posix(), "category": "excess_backup", "size_bytes": sz})
            _record_cat("excess_backup", sz)

    bundles_dir = data_root / "bundles"
    old_bundle_candidates: list[Path] = []
    if bundles_dir.is_dir():
        old_bundle_candidates.extend(d for d in bundles_dir.iterdir() if d.is_dir())
    old_bundle_candidates.extend(
        d for d in data_root.iterdir() if d.is_dir() and d.name.startswith("public_bundle_")
    )
    old_bundle_candidates.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    for old_bdl in old_bundle_candidates[cfg.retention.bundles_keep :]:
        sz, _ = _dir_size_bytes(old_bdl)
        candidates.append({"path": old_bdl.as_posix(), "category": "old_deployment_bundle", "size_bytes": sz})
        _record_cat("old_deployment_bundle", sz)

    if confirm:
        for item in candidates:
            p = Path(item["path"])
            if "::" in item["path"] or item["category"] in {"raw_ticks", "intraday_candles", "daily_candles", "cached_quotes"}:
                continue
            if p.expanduser().resolve().as_posix() in protected_paths:
                continue
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.is_file():
                    p.unlink()
                else:
                    continue
                deleted_bytes += int(item["size_bytes"])
                deleted_count += 1
            except OSError:
                pass

    return {
        "confirmed": confirm,
        "dry_run": not confirm,
        "archive_before_delete": archive_before_delete,
        "archive_paths": archive_paths,
        "candidate_count": len(candidates),
        "candidate_bytes": sum(int(c["size_bytes"]) for c in candidates),
        "deleted_count": deleted_count,
        "deleted_bytes": deleted_bytes,
        "db_rows_deleted": db_rows_deleted,
        "categories_summary": categories_summary,
        "protected_files_count": len(protected_paths),
        "protected_db_errors": protected_db_errors,
        "active_running_jobs": active_job_ids,
        "skipped_due_to_active_jobs": skipped_due_to_active_jobs,
        "candidates": candidates[:50],
        "audit_protection": "Validated observations, revisions, promotion logs, referenced source evidence, and methodology records are never deleted.",
    }


def initialize_local_workspace(
    *,
    data_dir: Path | None = None,
    demo: bool = False,
    profile: OpsProfileName = "lightweight",
    force: bool = False,
) -> dict[str, Any]:
    """Initialize writable Quantour data directories, default YAML config, and optional synthetic demo datasets."""
    root = Path(data_dir).expanduser().resolve() if data_dir is not None else resolve_data_root()
    prev_env = os.environ.get("QUANTOUR_DATA_DIR")
    os.environ["QUANTOUR_DATA_DIR"] = root.as_posix()
    try:
        for sub in (
            root / "processed",
            root / "provider_cache" / "ops",
            root / "provider_cache" / "staging",
            root / "provider_cache" / "market_parquet",
            root / "provider_cache" / "corporate",
            root / "provider_cache" / "regulatory",
            root / "rag" / "index",
            root / "rag" / "corporate_index",
            root / "rag" / "regulatory_index",
            root / "rag" / "processed",
            root / "logs",
            root / "backups",
            root / "config",
        ):
            sub.mkdir(parents=True, exist_ok=True)

        cfg_target = root / "config" / "quantour.yaml"
        write_default_ops_config(cfg_target, profile=profile, overwrite=force)
        OpsStore(root / "provider_cache" / "ops" / "quantour_ops.db")

        demo_initialized = False
        fundamentals_p = root / "processed" / "quantour.duckdb"
        if demo and (force or not fundamentals_p.is_file()):
            import tempfile
            from quantour.ingestion.licensing import build_public_deployment_bundle

            with tempfile.TemporaryDirectory() as stage_td:
                stage_dir = Path(stage_td) / "demo_stage"
                build_public_deployment_bundle(
                    root / "processed" / "_empty_seed.duckdb",
                    stage_dir,
                    include_synthetic_demo_if_empty=True,
                    deployment_policy="strict_licensing",
                )
                for src, dst in (
                    (stage_dir / "quantour_public.duckdb", fundamentals_p),
                    (stage_dir / "regulatory_public.duckdb", root / "provider_cache" / "regulatory_intelligence.duckdb"),
                ):
                    if src.is_file():
                        shutil.copy2(src, dst)
                for src_d, dst_d in (
                    (stage_dir / "rag" / "index", root / "rag" / "index"),
                    (stage_dir / "rag" / "regulatory_index", root / "rag" / "regulatory_index"),
                ):
                    if src_d.is_dir():
                        shutil.copytree(src_d, dst_d, dirs_exist_ok=True)
            demo_initialized = fundamentals_p.is_file()

        return {
            "status": "initialized",
            "data_root": root.as_posix(),
            "config_path": cfg_target.as_posix(),
            "fundamentals_db_exists": fundamentals_p.is_file(),
            "demo_initialized": demo_initialized,
        }
    finally:
        if prev_env is None:
            os.environ.pop("QUANTOUR_DATA_DIR", None)
        else:
            os.environ["QUANTOUR_DATA_DIR"] = prev_env
