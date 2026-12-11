"""FastAPI dependencies for read-only DuckDB access, industry checks, and dataset versioning."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
import hashlib
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any

from fastapi import Depends

from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.errors import ResourceNotFoundError, UnsupportedIndustryError
from quantour.api.utils import clean_iso_datetime
from quantour.api.public_bundle import is_synthetic_public_bundle
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql, open_analytics_db
from quantour.industries.registry import get_adapter, list_supported_industries

_PUBLIC_DB_SEMAPHORE = BoundedSemaphore(2)


class _LazyReadOnlyDatabase(QuantourDatabase):
    """Defer opening DuckDB until a cache miss actually runs SQL, capping concurrency in public mode."""

    def __init__(
        self,
        db_path: Path,
        *,
        allow_local_sources: bool = True,
        use_concurrency_limit: bool | None = None,
    ) -> None:
        resolved = Path(db_path)
        if not resolved.exists():
            raise FileNotFoundError(
                f"DuckDB database does not exist for read-only access: {resolved}"
            )
        if resolved.is_dir():
            raise IsADirectoryError(
                f"Expected a DuckDB database file, got directory: {resolved}"
            )
        self.db_path = resolved
        self.read_only = True
        self.allow_local_sources = allow_local_sources
        self.use_concurrency_limit = (
            (not allow_local_sources) if use_concurrency_limit is None else bool(use_concurrency_limit)
        )
        self._inner: QuantourDatabase | None = None
        self._sem_acquired = False

    def _ensure_open(self) -> QuantourDatabase:
        if self._inner is None:
            if self.use_concurrency_limit:
                _PUBLIC_DB_SEMAPHORE.acquire()
                self._sem_acquired = True
            try:
                self._inner = open_analytics_db(
                    self.db_path, allow_local_sources=self.allow_local_sources
                )
            except BaseException:
                if self._sem_acquired:
                    _PUBLIC_DB_SEMAPHORE.release()
                    self._sem_acquired = False
                raise
        return self._inner

    @property
    def conn(self) -> Any:
        return self._ensure_open().conn

    @conn.setter
    def conn(self, value: Any) -> None:
        pass

    def close(self) -> None:
        try:
            if self._inner is not None:
                self._inner.close()
                self._inner = None
        finally:
            if self._sem_acquired:
                _PUBLIC_DB_SEMAPHORE.release()
                self._sem_acquired = False

    def __enter__(self) -> _LazyReadOnlyDatabase:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def get_ro_db(
    settings: ApiSettings = Depends(get_settings),
) -> Iterator[QuantourDatabase]:
    """Open a lazy strictly read-only DuckDB handle and guarantee deterministic teardown."""
    is_public = settings.deployment_mode == "public"
    allow_local = (not is_public) or (
        settings.deployment_policy == "owner_full_data"
        and not is_synthetic_public_bundle(settings)
    )
    db: Any = _LazyReadOnlyDatabase(
        settings.db_path,
        allow_local_sources=allow_local,
        use_concurrency_limit=is_public,
    )
    try:
        yield db
    finally:
        db.close()


def validate_supported_industry(industry_id: str = "telecom") -> str:
    """Validate that `industry_id` is an implemented adapter vertical."""
    normalized = industry_id.strip().lower()
    supported = list_supported_industries()
    if normalized not in supported:
        raise UnsupportedIndustryError(industry_id=industry_id, supported_industries=supported)
    return normalized


def compute_dataset_version(db: QuantourDatabase, db_path: Path) -> str:
    """Compute deterministic content-based dataset fingerprint cached per DB file."""

    def _compute() -> str:
        obs_df = execute_readonly_sql(
            "SELECT COUNT(*) AS obs_count, "
            "MAX(ingested_at) AS latest_ingested_at, "
            "CAST(COALESCE(BIT_XOR(HASH("
            "observation_id, industry_id, company_id, period_id, metric_id, source_id, "
            "raw_value, raw_unit, canonical_value, canonical_unit, reporting_scope, scope_group, "
            "accounting_standard, extraction_method, review_status, validation_status, "
            "null_reason_type, transformation_factor, ingested_at"
            ")), 0) AS VARCHAR) AS obs_xor "
            "FROM observations",
            db=db,
        )
        src_df = execute_readonly_sql(
            "SELECT COUNT(*) AS src_count, "
            "CAST(COALESCE(BIT_XOR(HASH(source_id, document_url, publication_date, download_status, sha256_checksum)), 0) AS VARCHAR) AS src_xor "
            "FROM sources",
            db=db,
        )
        val_df = execute_readonly_sql(
            "SELECT COUNT(*) AS issue_count, MAX(run_timestamp) AS latest_validation_run, "
            "CAST(COALESCE(BIT_XOR(HASH(issue_seq, rule_id, severity, entity_ref)), 0) AS VARCHAR) AS issue_xor "
            "FROM validation_issues",
            db=db,
        )
        obs_count = int(obs_df["obs_count"].iloc[0]) if not obs_df.empty else 0
        latest_ingested = (
            clean_iso_datetime(obs_df["latest_ingested_at"].iloc[0]) if not obs_df.empty else None
        )
        obs_xor = str(obs_df["obs_xor"].iloc[0]) if not obs_df.empty else "0"
        src_count = int(src_df["src_count"].iloc[0]) if not src_df.empty else 0
        src_xor = str(src_df["src_xor"].iloc[0]) if not src_df.empty else "0"
        issue_count = int(val_df["issue_count"].iloc[0]) if not val_df.empty else 0
        latest_val = (
            clean_iso_datetime(val_df["latest_validation_run"].iloc[0]) if not val_df.empty else None
        )
        issue_xor = str(val_df["issue_xor"].iloc[0]) if not val_df.empty else "0"
        raw = "|".join(
            [
                str(obs_count),
                obs_xor,
                latest_ingested or "none",
                str(src_count),
                src_xor,
                str(issue_count),
                issue_xor,
                latest_val or "none",
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="dataset_version",
        key=str(Path(db_path).resolve()),
        builder=_compute,
    )


def validate_catalog_ids(
    db: QuantourDatabase,
    *,
    industry_id: str,
    metric_id: str | None = None,
    period_ids: Sequence[str] | None = None,
    company_ids: Sequence[str] | None = None,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
) -> None:
    """Validate requested metric, period, company, and scope IDs against DB/adapter catalogs."""

    def _load_sets() -> tuple[list[str], list[str], list[str], set[str], set[str]]:
        m_df = execute_readonly_sql(
            "SELECT metric_id FROM metrics WHERE industry_id = ?",
            [industry_id],
            db=db,
        )
        valid_metrics = sorted(str(v) for v in m_df["metric_id"].tolist()) if not m_df.empty else []

        p_df = execute_readonly_sql(
            "SELECT period_id FROM reporting_periods ORDER BY period_start_date",
            db=db,
        )
        valid_periods = [str(v) for v in p_df["period_id"].tolist()] if not p_df.empty else []

        c_df = execute_readonly_sql(
            "SELECT company_id FROM companies WHERE industry_id = ? ORDER BY company_id",
            [industry_id],
            db=db,
        )
        valid_companies = [str(v) for v in c_df["company_id"].tolist()] if not c_df.empty else []

        obs_scopes_df = execute_readonly_sql(
            "SELECT DISTINCT scope_group, reporting_scope FROM observations WHERE industry_id = ?",
            [industry_id],
            db=db,
        )
        valid_groups = (
            {str(v) for v in obs_scopes_df["scope_group"].dropna().tolist()}
            if not obs_scopes_df.empty
            else set()
        )
        valid_scopes = (
            {str(v) for v in obs_scopes_df["reporting_scope"].dropna().tolist()}
            if not obs_scopes_df.empty
            else set()
        )
        adapter = get_adapter(industry_id)
        if hasattr(adapter, "get_scope_groups"):
            cfg_groups = adapter.get_scope_groups()
            valid_groups.update(cfg_groups.keys())
            for scope_list in cfg_groups.values():
                valid_scopes.update(scope_list)
        return valid_metrics, valid_periods, valid_companies, valid_groups, valid_scopes

    valid_metrics, valid_periods, valid_companies, valid_groups, valid_scopes = (
        get_ro_cache().get_or_compute_for_db(
            db,
            namespace="catalog.validation",
            key=industry_id,
            builder=_load_sets,
        )
    )

    if metric_id is not None and metric_id not in valid_metrics:
        raise ResourceNotFoundError(
            f"Metric '{metric_id}' does not exist for industry '{industry_id}'.",
            code="UNKNOWN_METRIC",
            details={"industry_id": industry_id, "metric_id": metric_id, "available_metrics": valid_metrics},
        )

    if period_ids:
        for pid in period_ids:
            if pid not in valid_periods:
                raise ResourceNotFoundError(
                    f"Period '{pid}' does not exist in reporting_periods.",
                    code="UNKNOWN_PERIOD",
                    details={"industry_id": industry_id, "period_id": pid, "available_periods": valid_periods},
                )

    if company_ids:
        for cid in company_ids:
            if cid not in valid_companies:
                raise ResourceNotFoundError(
                    f"Company '{cid}' does not exist for industry '{industry_id}'.",
                    code="UNKNOWN_COMPANY",
                    details={"industry_id": industry_id, "company_id": cid, "available_companies": valid_companies},
                )

    if scope_group is not None and scope_group not in valid_groups:
        raise ResourceNotFoundError(
            f"Scope group '{scope_group}' does not exist for industry '{industry_id}'.",
            code="UNKNOWN_SCOPE_GROUP",
            details={
                "industry_id": industry_id,
                "scope_group": scope_group,
                "available_scope_groups": sorted(valid_groups),
            },
        )
    if reporting_scope is not None and reporting_scope not in valid_scopes:
        raise ResourceNotFoundError(
            f"Reporting scope '{reporting_scope}' does not exist for industry '{industry_id}'.",
            code="UNKNOWN_REPORTING_SCOPE",
            details={
                "industry_id": industry_id,
                "reporting_scope": reporting_scope,
                "available_reporting_scopes": sorted(valid_scopes),
            },
        )
