"""Canonical workspace and installed-package data path resolution."""

from __future__ import annotations

import os
from pathlib import Path


def resolve_repo_root() -> Path | None:
    """Return the repository root when running from a source checkout, else None."""
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pyproject.toml").is_file():
        return candidate
    return None


def resolve_data_root() -> Path:
    """Resolve Quantour's writable data directory across source checkouts and wheel installs."""
    env_dir = os.environ.get("QUANTOUR_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    repo = resolve_repo_root()
    if repo is not None:
        return (repo / "data").resolve()
    return (Path.cwd() / "data").resolve()


def default_fundamentals_db_path() -> Path:
    """Default path for the core fundamental financial DuckDB warehouse."""
    return resolve_data_root() / "processed" / "quantour.duckdb"


def default_market_db_path() -> Path:
    """Default path for the Part 1 market intelligence DuckDB store."""
    return resolve_data_root() / "provider_cache" / "market_intelligence.duckdb"


def default_market_parquet_dir() -> Path:
    """Default directory for Part 1 Parquet candle and tick archives."""
    return resolve_data_root() / "provider_cache" / "market_parquet"


def default_corporate_db_path() -> Path:
    """Default path for the Part 2 corporate intelligence DuckDB store."""
    return resolve_data_root() / "provider_cache" / "corporate_intelligence.duckdb"


def default_corporate_docs_dir() -> Path:
    """Default directory for downloaded corporate disclosure attachments."""
    cache_root = resolve_data_root() / "provider_cache"
    primary = cache_root / "corporate" / "docs"
    legacy = cache_root / "corporate_docs"
    if not primary.exists() and legacy.exists():
        return legacy
    return primary


def default_corporate_index_dir() -> Path:
    """Default directory for the Part 2 corporate RAG index."""
    return resolve_data_root() / "rag" / "corporate_index"


def default_regulatory_db_path() -> Path:
    """Default path for the Part 3 regulatory and macroeconomic DuckDB store."""
    return resolve_data_root() / "provider_cache" / "regulatory_intelligence.duckdb"


def default_regulatory_cache_dir() -> Path:
    """Default root directory for downloaded official RBI and TRAI files."""
    return resolve_data_root() / "provider_cache" / "regulatory"


def default_regulatory_index_dir() -> Path:
    """Default directory for the Part 3 regulatory RAG index."""
    return resolve_data_root() / "rag" / "regulatory_index"


def default_rag_index_dir() -> Path:
    """Default directory for the core fundamental RAG index."""
    return resolve_data_root() / "rag" / "index"


def default_rag_processed_dir() -> Path:
    """Default directory for extracted core PDF intermediate JSON artifacts."""
    return resolve_data_root() / "rag" / "processed"


def default_staging_ledger_path() -> Path:
    """Default path for the SQLite universal ingestion staging ledger."""
    return resolve_data_root() / "provider_cache" / "staging" / "ingestion_ledger.db"


def default_ops_db_path() -> Path:
    """Default path for the Part 4 durable operational state and job queue SQLite DB."""
    env_db = os.environ.get("QUANTOUR_OPS_DB_PATH", "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    return resolve_data_root() / "provider_cache" / "ops" / "quantour_ops.db"


def default_writable_ops_config_path() -> Path:
    """Resolve user-writable configuration destination across source checkouts and wheel installs."""
    env_cfg = os.environ.get("QUANTOUR_OPS_CONFIG_PATH", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().resolve()
    repo = resolve_repo_root()
    if repo is not None:
        return (repo / "config" / "quantour.yaml").resolve()
    return (resolve_data_root() / "config" / "quantour.yaml").resolve()


def default_ops_config_path() -> Path:
    """Resolve active YAML configuration checking env, repo, CWD, data_root, and packaged defaults."""
    env_cfg = os.environ.get("QUANTOUR_OPS_CONFIG_PATH", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().resolve()
    repo = resolve_repo_root()
    if repo is not None:
        return (repo / "config" / "quantour.yaml").resolve()
    for cand in (
        (Path.cwd() / "config" / "quantour.yaml").resolve(),
        (resolve_data_root() / "config" / "quantour.yaml").resolve(),
        (Path(__file__).resolve().parent / "default_quantour.yaml").resolve(),
    ):
        if cand.is_file():
            return cand
    return (resolve_data_root() / "config" / "quantour.yaml").resolve()


def default_logs_dir() -> Path:
    """Default directory for rotating operational log files."""
    return resolve_data_root() / "logs"


def default_backups_dir() -> Path:
    """Default directory for verified local warehouse/state backups."""
    return resolve_data_root() / "backups"
