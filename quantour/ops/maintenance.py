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
from quantour.ops.config import QuantourOpsConfig, load_ops_config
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


def run_retention_maintenance(
    *,
    config: QuantourOpsConfig | None = None,
    confirm: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Identify or clean expired temporary/log/cache artifacts while preserving audit history."""
    cfg = config or load_ops_config()
    now = now_utc or datetime.now(timezone.utc)
    candidates: list[dict[str, Any]] = []
    deleted_bytes = 0
    deleted_count = 0

    log_cutoff = now - timedelta(days=cfg.retention.logs_days)
    logs_dir = default_logs_dir()
    if logs_dir.is_dir():
        for lf in sorted(logs_dir.glob("*.log.*")):
            mtime = datetime.fromtimestamp(lf.stat().st_mtime, tz=timezone.utc)
            if mtime < log_cutoff:
                candidates.append({"path": lf.as_posix(), "category": "rotated_log", "size_bytes": lf.stat().st_size})

    # Clean expired temp files left behind by crashed downloads/indexers
    data_root = resolve_data_root()
    for tmp in sorted(data_root.rglob("*.tmp*")):
        if tmp.is_file():
            mtime = datetime.fromtimestamp(tmp.stat().st_mtime, tz=timezone.utc)
            if (now - mtime).total_seconds() > 3600:
                candidates.append({"path": tmp.as_posix(), "category": "stale_temp_file", "size_bytes": tmp.stat().st_size})

    # Trim excess old backup directories beyond retention.bundles_keep
    b_dir = default_backups_dir()
    if b_dir.is_dir():
        backup_dirs = sorted([d for d in b_dir.iterdir() if d.is_dir()], key=lambda d: d.stat().st_mtime, reverse=True)
        for old_b in backup_dirs[cfg.retention.bundles_keep :]:
            sz, _ = _dir_size_bytes(old_b)
            candidates.append({"path": old_b.as_posix(), "category": "excess_backup", "size_bytes": sz})

    if confirm:
        for item in candidates:
            p = Path(item["path"])
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.is_file():
                    p.unlink()
                deleted_bytes += int(item["size_bytes"])
                deleted_count += 1
            except OSError:
                pass

    return {
        "confirmed": confirm,
        "dry_run": not confirm,
        "candidate_count": len(candidates),
        "candidate_bytes": sum(int(c["size_bytes"]) for c in candidates),
        "deleted_count": deleted_count,
        "deleted_bytes": deleted_bytes,
        "candidates": candidates[:50],
        "audit_protection": "Validated observations, revisions, promotion logs, and methodology records are never deleted.",
    }
