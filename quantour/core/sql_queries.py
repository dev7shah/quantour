"""Read-only parameterized SQL query helpers for Quantour Phase 3 analytics.

All queries in this module operate strictly over `QuantourDatabase(..., read_only=True)`
and validate raw SQL via `validate_readonly_sql` before execution.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from quantour.core.database import QuantourDatabase, validate_readonly_sql

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH: Path = (
    (_REPO_ROOT / "data" / "processed" / "quantour.duckdb")
    if (_REPO_ROOT / "pyproject.toml").exists()
    else (Path("data") / "processed" / "quantour.duckdb")
)

FilterValue = str | Sequence[str] | None
DbHandleOrPath = QuantourDatabase | str | Path | None

__all__ = [
    "DEFAULT_DB_PATH",
    "validate_readonly_sql",
    "open_analytics_db",
    "execute_readonly_sql",
    "query_valid_observations",
    "query_kpi_timeseries",
    "query_peer_benchmarks",
    "query_source_provenance",
    "query_comparable_peer_groups",
    "query_data_coverage_gaps",
    "query_observation_audit",
]


def open_analytics_db(
    db_path: str | Path = DEFAULT_DB_PATH, *, allow_local_sources: bool = True
) -> QuantourDatabase:
    """Open the Quantour DuckDB store strictly in read-only mode."""
    return QuantourDatabase(db_path, read_only=True, allow_local_sources=allow_local_sources)


def _run_readonly(
    db: DbHandleOrPath,
    db_path: str | Path,
    fn: Callable[[QuantourDatabase], pd.DataFrame],
) -> pd.DataFrame:
    if isinstance(db, QuantourDatabase):
        if not db.read_only:
            raise PermissionError(
                "Read-only SQL helpers require a QuantourDatabase opened with read_only=True."
            )
        return fn(db)
    target_path = db if db is not None else db_path
    with open_analytics_db(target_path) as ro_db:
        return fn(ro_db)


def _append_filter(
    clauses: list[str],
    params: list[Any],
    column: str,
    value: FilterValue,
) -> None:
    if value is None:
        return
    if isinstance(value, str):
        clauses.append(f"{column} = ?")
        params.append(value)
        return
    items = list(value)
    if not items:
        clauses.append("1 = 0")
        return
    placeholders = ", ".join("?" for _ in items)
    clauses.append(f"{column} IN ({placeholders})")
    params.extend(items)


def _build_select_query(
    view_name: str,
    clauses: list[str],
    order_by: str,
) -> str:
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return f"SELECT * FROM {view_name}{where_sql} ORDER BY {order_by}"


def execute_readonly_sql(
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> pd.DataFrame:
    """Validate and execute an arbitrary read-only SELECT/WITH SQL query."""
    clean_sql = validate_readonly_sql(sql)
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(clean_sql, params))


def query_valid_observations(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    metric_category: FilterValue = None,
) -> pd.DataFrame:
    """Query enriched valid observations from `v_analytics_observations`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "metric_id", metric_id)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    _append_filter(clauses, params, "scope_group", scope_group)
    _append_filter(clauses, params, "metric_category", metric_category)
    sql = _build_select_query(
        "v_analytics_observations",
        clauses,
        "industry_id, company_id, reporting_scope, metric_id, period_start_date, period_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_kpi_timeseries(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
) -> pd.DataFrame:
    """Query calendar-aligned QoQ, YoY, rolling 4Q, and indexed series from `v_kpi_timeseries`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "metric_id", metric_id)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    _append_filter(clauses, params, "scope_group", scope_group)
    sql = _build_select_query(
        "v_kpi_timeseries",
        clauses,
        "industry_id, company_id, reporting_scope, metric_id, period_seq, period_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_peer_benchmarks(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    period_id: FilterValue = None,
    scope_group: FilterValue = None,
    metric_id: FilterValue = None,
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    min_peers: int | None = None,
) -> pd.DataFrame:
    """Query scope-isolated peer ranks and means from `v_peer_benchmarks`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "scope_group", scope_group)
    _append_filter(clauses, params, "metric_id", metric_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    if min_peers is not None:
        clauses.append("peer_count >= ?")
        params.append(int(min_peers))
    sql = _build_select_query(
        "v_peer_benchmarks",
        clauses,
        "industry_id, period_id, scope_group, metric_id, peer_rank, company_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_source_provenance(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    source_id: FilterValue = None,
    source_type: FilterValue = None,
    download_status: FilterValue = None,
) -> pd.DataFrame:
    """Query source metadata and observation status counts from `v_source_provenance`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "source_id", source_id)
    _append_filter(clauses, params, "source_type", source_type)
    _append_filter(clauses, params, "download_status", download_status)
    sql = _build_select_query(
        "v_source_provenance",
        clauses,
        "industry_id, period_id, company_id NULLS LAST, source_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_comparable_peer_groups(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    scope_group: FilterValue = None,
    reporting_scope: FilterValue = None,
    company_id: FilterValue = None,
    metric_id: FilterValue = None,
    min_valid_periods: int | None = None,
    min_peer_companies: int | None = None,
) -> pd.DataFrame:
    """Query comparable peer groups and period coverage from `v_comparable_peer_groups`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "scope_group", scope_group)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "metric_id", metric_id)
    if min_valid_periods is not None:
        clauses.append("valid_periods_count >= ?")
        params.append(int(min_valid_periods))
    if min_peer_companies is not None:
        clauses.append("peer_group_company_count >= ?")
        params.append(int(min_peer_companies))
    sql = _build_select_query(
        "v_comparable_peer_groups",
        clauses,
        "industry_id, scope_group, metric_id, company_id, reporting_scope",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_data_coverage_gaps(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    coverage_status: FilterValue = None,
    only_gaps: bool = False,
) -> pd.DataFrame:
    """Query period coverage and missing/quarantined/unrecorded cells from `v_data_coverage_gaps`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "metric_id", metric_id)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    _append_filter(clauses, params, "scope_group", scope_group)
    _append_filter(clauses, params, "coverage_status", coverage_status)
    if only_gaps:
        clauses.append("coverage_status != 'valid'")
    sql = _build_select_query(
        "v_data_coverage_gaps",
        clauses,
        "industry_id, company_id, reporting_scope, metric_id, period_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))


def query_observation_audit(
    db: DbHandleOrPath = None,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    validation_status: FilterValue = None,
) -> pd.DataFrame:
    """Query all audited observations (valid, quarantined, missing) from `v_observation_audit`."""
    clauses: list[str] = []
    params: list[Any] = []
    _append_filter(clauses, params, "industry_id", industry_id)
    _append_filter(clauses, params, "company_id", company_id)
    _append_filter(clauses, params, "period_id", period_id)
    _append_filter(clauses, params, "metric_id", metric_id)
    _append_filter(clauses, params, "reporting_scope", reporting_scope)
    _append_filter(clauses, params, "scope_group", scope_group)
    _append_filter(clauses, params, "validation_status", validation_status)
    sql = _build_select_query(
        "v_observation_audit",
        clauses,
        "industry_id, company_id, reporting_scope, metric_id, period_id, observation_id",
    )
    return _run_readonly(db, db_path, lambda ro_db: ro_db.query_df(sql, params))
