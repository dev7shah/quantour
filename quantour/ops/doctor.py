"""Read-only system health diagnostics for `quantour doctor`."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import shutil
import sys
from typing import Any

from quantour.ops.concurrency import duckdb_connection
from quantour.ops.config import load_ops_config
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_market_db_path,
    default_ops_config_path,
    default_ops_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    resolve_data_root,
    resolve_repo_root,
)
from quantour.ops.registry import build_provider_catalog
from quantour.ops.scheduler import read_scheduler_status
from quantour.ops.versioning import compute_dataset_versions


def _check_pkg(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def run_system_doctor(*, api_base_url: str | None = None) -> dict[str, Any]:
    """Perform a non-destructive read-only inspection of Quantour runtime, storage, config, and security."""
    checks: list[dict[str, Any]] = []

    def _add(name: str, status: str, detail: str, remediation: str | None = None) -> None:
        item: dict[str, Any] = {"check": name, "status": status, "detail": detail}
        if remediation:
            item["remediation"] = remediation
        checks.append(item)

    # 1. Python & dependencies
    py_ok = sys.version_info >= (3, 11)
    _add(
        "python_version",
        "pass" if py_ok else "fail",
        f"Python {sys.version.split()[0]}",
        None if py_ok else "Upgrade to Python >= 3.11.",
    )
    for mod in ("duckdb", "pandas", "fastapi", "pydantic", "sqlglot", "rank_bm25", "mcp", "yaml"):
        ok = _check_pkg(mod)
        _add(f"core_dep_{mod}", "pass" if ok else "fail", f"{mod} installed={ok}", None if ok else f"pip install {mod}")

    # Optional capabilities
    for label, mod, extra in (
        ("optional_market_yfinance", "yfinance", ".[market]"),
        ("optional_terminal_textual", "textual", ".[terminal]"),
        ("optional_rag_faiss", "faiss", ".[rag]"),
        ("optional_rag_sentence_transformers", "sentence_transformers", ".[rag]"),
    ):
        ok = _check_pkg(mod)
        _add(
            label,
            "pass" if ok else "warn",
            f"installed={ok}",
            None if ok else f"Install optional extra `{extra}` if this workflow is desired.",
        )

    # 2. Storage paths & DB integrity
    data_root = resolve_data_root()
    try:
        data_root.mkdir(parents=True, exist_ok=True)
        writable = os.access(data_root, os.W_OK)
        disk = shutil.disk_usage(data_root)
        free_gb = round(disk.free / (1024**3), 2)
        _add(
            "filesystem_permissions_and_disk",
            "pass" if writable and free_gb >= 1.0 else "warn",
            f"data_root={data_root.as_posix()} writable={writable} free_gb={free_gb}",
            None if writable and free_gb >= 1.0 else "Ensure write permissions and >= 1 GB free disk space.",
        )
    except Exception as exc:
        _add("filesystem_permissions_and_disk", "fail", str(exc), "Verify QUANTOUR_DATA_DIR path.")

    f_db = default_fundamentals_db_path()
    if f_db.is_file():
        try:
            with duckdb_connection(f_db, read_only=True) as con:
                obs_cnt = int(con.execute("SELECT COUNT(*) FROM observations").fetchone()[0])
            _add("fundamentals_warehouse", "pass", f"Readable ({obs_cnt} observations)")
        except Exception as exc:
            _add("fundamentals_warehouse", "fail", str(exc), "Check DuckDB file lock or restore from backup.")
    else:
        _add("fundamentals_warehouse", "warn", f"Not found at {f_db.as_posix()}", "Run `quantour ingest` or set QUANTOUR_DB_PATH.")

    for label, p, fix in (
        ("market_storage", default_market_db_path(), "Run `quantour backfill --category market` cleanly."),
        ("corporate_storage", default_corporate_db_path(), "Run `quantour sync --category corporate` cleanly."),
        ("regulatory_storage", default_regulatory_db_path(), "Run `quantour sync --category regulatory` cleanly."),
    ):
        if p.is_file():
            try:
                with duckdb_connection(p, read_only=True) as con:
                    tbls = len(con.execute("SHOW TABLES").fetchall())
                _add(label, "pass", f"Readable ({tbls} tables, {round(p.stat().st_size / (1024*1024), 2)} MB)")
            except Exception as exc:
                _add(label, "fail", str(exc), fix)
        else:
            _add(label, "warn", f"Optional store absent ({p.name})", fix)

    # 3. RAG manifests & dataset versions
    versions = compute_dataset_versions()
    for rag_key in ("rag_core", "rag_corporate", "rag_regulatory"):
        info = versions["components"].get(rag_key, {})
        if info.get("exists") and info.get("version") != "corrupt":
            _add(f"{rag_key}_manifest", "pass", f"version={info.get('version')} chunks={info.get('chunk_count')}")
        elif info.get("version") == "corrupt":
            _add(f"{rag_key}_manifest", "fail", "Corrupt manifest.json", "Run `quantour documents refresh-index`.")
        else:
            _add(f"{rag_key}_manifest", "warn", "Index not built yet", "Run `quantour build-rag-index` or `quantour documents process-pending`.")

    # 4. Configuration & Provider Catalog & Scheduler
    cfg = load_ops_config()
    cfg_path = default_ops_config_path()
    _add(
        "ops_configuration",
        "pass",
        f"profile={cfg.profile} config_exists={cfg_path.is_file()} concurrency={cfg.max_concurrent_jobs}",
    )
    catalog = build_provider_catalog(cfg)
    blocked = [k for k, v in catalog.items() if v.health_status == "blocked"]
    unconf = [k for k, v in catalog.items() if v.health_status == "unconfigured"]
    _add(
        "provider_catalog",
        "pass" if not unconf else "warn",
        f"{len(catalog)} providers registered (blocked={blocked}, unconfigured={unconf})",
        f"Set QUANTOUR_SEC_USER_AGENT for SEC EDGAR if needed." if unconf else None,
    )

    sched = read_scheduler_status(default_ops_db_path())
    _add(
        "scheduler_state",
        "pass",
        f"running={sched['scheduler'].get('running', False)} jobs_total={sched['jobs_summary']['jobs_total']}",
    )

    # 5. LLM & Secret-Free Reporting & Optional Local API check
    gem_set = bool(os.environ.get("QUANTOUR_GEMINI_API_KEY", "").strip())
    groq_set = bool(os.environ.get("QUANTOUR_GROQ_API_KEY", "").strip())
    ollama_url = os.environ.get("QUANTOUR_OLLAMA_BASE_URL", "").strip() or "http://127.0.0.1:11434"
    _add(
        "llm_provider_config",
        "pass",
        f"gemini_key_configured={gem_set} groq_key_configured={groq_set} ollama_url={ollama_url}",
    )

    if api_base_url:
        try:
            import httpx
            r = httpx.get(f"{api_base_url.rstrip('/')}/api/v1/ready", timeout=3.0)
            _add("local_api_ready", "pass" if r.status_code == 200 else "warn", f"HTTP {r.status_code}")
        except Exception as exc:
            _add("local_api_ready", "warn", f"API unreachable at {api_base_url}: {type(exc).__name__}")

    # 6. Public bundle / deployment check
    bundle_manifest = resolve_data_root() / "public_bundle" / "deployment_manifest.json"
    if bundle_manifest.is_file():
        _add("public_deployment_bundle", "pass", f"Bundle manifest present ({versions['components']['deployment_bundle'].get('version')})")
    else:
        _add("public_deployment_bundle", "warn", "No local build in data/public_bundle", "Run `quantour build-public-bundle` when packaging release.")

    passed = sum(1 for c in checks if c["status"] == "pass")
    warned = sum(1 for c in checks if c["status"] == "warn")
    failed = sum(1 for c in checks if c["status"] == "fail")
    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "repo_checkout": resolve_repo_root() is not None,
        "overall_status": "fail" if failed > 0 else ("warn" if warned > 0 else "healthy"),
        "counts": {"passed": passed, "warnings": warned, "failed": failed},
        "checks": checks,
    }
