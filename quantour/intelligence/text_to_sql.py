"""Constrained Text-to-SQL generation and sandboxed DuckDB execution engine.

Executes ONLY queries validated by `sql_validator.validate_sql_ast` against a
dedicated read-only DuckDB connection configured with:
- `read_only=True`
- `SET memory_limit = ...`
- `SET threads = 1`
- `SET enable_external_access = false`
- `SET lock_configuration = true`
- Concurrency semaphore + hard timer interrupt (`conn.interrupt()`).

Also hydrates observation-level PDF provenance (`source_id`, `document_url`,
`source_page_number`, `observation_id`) even when an analytical query projects
aggregates cleanly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
from typing import Any

import duckdb
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quantour.analytics.schemas import DiagnosticMessage, SourceReference, merge_source_refs, source_refs_from_df
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH, DbHandleOrPath, execute_readonly_sql
from quantour.intelligence.llm import LLMProvider
from quantour.intelligence.semantic_catalog import (
    SemanticCatalog,
    extract_out_of_coverage_periods,
    infer_industry_from_catalog,
    resolve_companies_from_text,
    resolve_metrics_from_text,
    resolve_periods_from_text,
    resolve_scope_group_from_text,
)
from quantour.intelligence.sql_validator import (
    DEFAULT_MAX_SQL_ROWS,
    SQLSecurityError,
    SQLSemanticError,
    ValidatedSQLQuery,
    _extract_string_eq_or_in,
    validate_sql_ast,
    validate_sql_result_semantics,
)

_SQL_CONCURRENCY_SEMAPHORE_LOCK = threading.Lock()
_SQL_CONCURRENCY_SEMAPHORES: dict[int, threading.BoundedSemaphore] = {}


def _get_concurrency_semaphore(limit: int) -> threading.BoundedSemaphore:
    bounded = max(1, min(int(limit), 16))
    with _SQL_CONCURRENCY_SEMAPHORE_LOCK:
        sem = _SQL_CONCURRENCY_SEMAPHORES.get(bounded)
        if sem is None:
            sem = threading.BoundedSemaphore(bounded)
            _SQL_CONCURRENCY_SEMAPHORES[bounded] = sem
        return sem


class SQLTimeoutError(TimeoutError):
    """Raised when an isolated DuckDB query exceeds its wall-clock timeout."""

    def __init__(self, message: str, *, timeout_seconds: float) -> None:
        super().__init__(message)
        self.code = "SQL_EXECUTION_TIMEOUT"
        self.message = message
        self.timeout_seconds = timeout_seconds


class TextToSQLPlan(BaseModel):
    """Structured SQL generation payload produced by an LLM or deterministic compiler."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=15, max_length=3500)
    explanation: str = Field(min_length=5, max_length=400)
    target_view: str = Field(min_length=3, max_length=64)
    intended_scope_group: str | None = None
    intended_metrics: list[str] = Field(default_factory=list)
    safety_notes: list[str] = Field(default_factory=list)
    supports_question: bool = True
    abstention_reason: str | None = None


@dataclass
class SQLExecutionResult:
    """Verified, resource-bounded Text-to-SQL execution payload with lineage."""

    executed_sql: str
    validated_query: ValidatedSQLQuery
    rows: list[dict[str, Any]]
    columns: list[str]
    row_count: int
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    execution_ms: float = 0.0
    truncated: bool = False
    explanation: str = ""


def _resolve_target_db_path(db: DbHandleOrPath, db_path: str | Path) -> Path:
    if isinstance(db, QuantourDatabase):
        if not db.read_only:
            raise PermissionError(
                "Constrained Text-to-SQL requires a read_only=True QuantourDatabase."
            )
        return Path(db.db_path)
    if db is not None:
        return Path(db)
    return Path(db_path)


def _execute_isolated_duckdb_query(
    validated_sql: str,
    *,
    db_path: Path,
    timeout_seconds: float,
    memory_limit: str,
    max_concurrency: int,
) -> tuple[pd.DataFrame, float]:
    """Execute validated SQL on an isolated read-only locked-down DuckDB handle."""
    if not db_path.exists():
        raise FileNotFoundError(f"DuckDB database does not exist: {db_path}")

    sem = _get_concurrency_semaphore(max_concurrency)
    acquired = sem.acquire(timeout=max(0.5, timeout_seconds))
    if not acquired:
        raise SQLTimeoutError(
            "SQL concurrency budget exhausted while waiting for an isolated execution slot.",
            timeout_seconds=timeout_seconds,
        )

    started = time.perf_counter()
    timed_out = threading.Event()
    conn: duckdb.DuckDBPyConnection | None = None
    timer: threading.Timer | None = None
    try:
        conn = duckdb.connect(str(db_path), read_only=True)
        cfg_row = conn.execute(
            "SELECT current_setting('enable_external_access'), current_setting('lock_configuration')"
        ).fetchone()
        ext_access = bool(cfg_row[0]) if cfg_row else True
        is_locked = bool(cfg_row[1]) if cfg_row else False

        if not is_locked:
            # Validate memory limit format strictly (only numeric + KB/MB/GB) before SET
            clean_mem = memory_limit.strip().upper()
            if not clean_mem[:-2].isdigit() or clean_mem[-2:] not in {"KB", "MB", "GB"}:
                clean_mem = "128MB"
            conn.execute(f"SET memory_limit = '{clean_mem}'")
            conn.execute("SET threads = 1")
            conn.execute("SET enable_external_access = false")
            conn.execute("SET lock_configuration = true")
        elif ext_access:
            raise SQLSecurityError(
                "DuckDB instance configuration is locked with external access enabled.",
                code="DUCKDB_EXTERNAL_ACCESS_ENABLED",
            )

        def _interrupt() -> None:
            timed_out.set()
            if conn is not None:
                try:
                    conn.interrupt()
                except Exception:
                    pass

        timer = threading.Timer(max(0.05, float(timeout_seconds)), _interrupt)
        timer.daemon = True
        timer.start()

        try:
            df = conn.execute(validated_sql).fetchdf()
        except duckdb.InterruptException as exc:
            raise SQLTimeoutError(
                f"Constrained SQL execution exceeded {timeout_seconds:.1f}s timeout and was interrupted.",
                timeout_seconds=timeout_seconds,
            ) from exc
        except duckdb.PermissionException as exc:
            raise SQLSecurityError(
                f"DuckDB sandbox blocked unauthorized access: {exc}",
                code="DUCKDB_PERMISSION_DENIED",
            ) from exc
        except duckdb.Error as exc:
            if timed_out.is_set():
                raise SQLTimeoutError(
                    f"Constrained SQL execution exceeded {timeout_seconds:.1f}s timeout.",
                    timeout_seconds=timeout_seconds,
                ) from exc
            raise SQLSemanticError(
                f"SQL execution failed cleanly on DuckDB: {exc}",
                code="SQL_EXECUTION_ERROR",
            ) from exc

        if timed_out.is_set():
            raise SQLTimeoutError(
                f"Constrained SQL execution exceeded {timeout_seconds:.1f}s timeout.",
                timeout_seconds=timeout_seconds,
            )

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return df, elapsed_ms
    finally:
        if timer is not None:
            timer.cancel()
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        sem.release()


def _hydrate_lineage_from_results(
    df: pd.DataFrame,
    *,
    validated_sql: str,
    question_context: dict[str, Any],
    db: QuantourDatabase,
) -> list[SourceReference]:
    """Attach verified PDF source references even when aggregate SQL omitted source columns."""
    refs: list[SourceReference] = []
    if df is not None and not df.empty:
        if "source_id" in df.columns:
            refs = source_refs_from_df(df)
        elif "observation_id" in df.columns:
            obs_ids = [str(v) for v in df["observation_id"].dropna().unique().tolist()[:100]]
            if obs_ids:
                ph = ", ".join("?" for _ in obs_ids)
                obs_df = execute_readonly_sql(
                    f"""
                    SELECT observation_id, source_id, source_title, document_url, source_page_number, evidence_snippet
                    FROM v_observation_audit
                    WHERE observation_id IN ({ph})
                    """,
                    obs_ids,
                    db=db,
                )
                refs = source_refs_from_df(obs_df)

    if refs:
        return refs

    # Companion lookup based on AST WHERE filters + question context + dimension columns returned in `df`
    companies = set(question_context.get("companies") or [])
    metrics = set(question_context.get("metrics") or [])
    periods = set(question_context.get("periods") or [])
    scope_group = question_context.get("scope_group")

    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(validated_sql, read="duckdb")
        if isinstance(tree, exp.Select):
            companies.update(_extract_string_eq_or_in(tree, {"company_id"}))
            metrics.update(_extract_string_eq_or_in(tree, {"metric_id"}))
            periods.update(_extract_string_eq_or_in(tree, {"period_id"}))
            sql_scopes = _extract_string_eq_or_in(tree, {"scope_group"})
            if len(sql_scopes) == 1:
                scope_group = next(iter(sql_scopes))
    except Exception:
        pass

    if df is not None and not df.empty:
        if "company_id" in df.columns:
            companies.update(str(x) for x in df["company_id"].dropna().unique().tolist())
        if "metric_id" in df.columns:
            metrics.update(str(x) for x in df["metric_id"].dropna().unique().tolist())
        if "period_id" in df.columns:
            periods.update(str(x) for x in df["period_id"].dropna().unique().tolist())
        if "scope_group" in df.columns and len(df["scope_group"].dropna().unique()) == 1:
            scope_group = str(df["scope_group"].dropna().iloc[0])

    clauses: list[str] = []
    params: list[Any] = []
    q_industries = question_context.get("industry_id")
    if isinstance(q_industries, str) and q_industries:
        clauses.append("industry_id = ?")
        params.append(q_industries)
    elif df is not None and not df.empty and "industry_id" in df.columns and len(df["industry_id"].dropna().unique()) == 1:
        clauses.append("industry_id = ?")
        params.append(str(df["industry_id"].dropna().iloc[0]))
    for col, vals in (
        ("company_id", sorted(companies)),
        ("metric_id", sorted(metrics)),
        ("period_id", sorted(periods)),
    ):
        if vals:
            ph = ", ".join("?" for _ in vals)
            clauses.append(f"{col} IN ({ph})")
            params.extend(vals)
    if scope_group:
        clauses.append("scope_group = ?")
        params.append(scope_group)

    if clauses:
        where_sql = " AND ".join(clauses)
        lin_df = execute_readonly_sql(
            f"""
            SELECT observation_id, source_id, source_title, document_url, source_page_number, evidence_snippet
            FROM v_observation_audit
            WHERE {where_sql} AND source_id IS NOT NULL
            ORDER BY observation_id
            LIMIT 40
            """,
            params,
            db=db,
        )
        refs = merge_source_refs(source_refs_from_df(lin_df))

    return refs


def _sanitize_dataframe_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        clean_row: dict[str, Any] = {}
        for col, val in row.items():
            if pd.isna(val):
                clean_row[str(col)] = None
            elif hasattr(val, "isoformat"):
                clean_row[str(col)] = val.isoformat()
            elif hasattr(val, "item"):
                clean_row[str(col)] = val.item()
            else:
                clean_row[str(col)] = val
        records.append(clean_row)
    return records


def compile_deterministic_exploratory_sql(
    question: str,
    catalog: SemanticCatalog,
    *,
    industry_id: str | None = None,
    preferred_scope_group: str | None = None,
    preferred_period_id: str | None = None,
) -> TextToSQLPlan | None:
    """Compile common flexible exploratory questions deterministically without an external LLM."""
    q_low = question.lower()
    eff_ind = infer_industry_from_catalog(question, catalog, preferred_industry_id=industry_id)
    companies = resolve_companies_from_text(question, catalog, industry_id=eff_ind)
    metrics = resolve_metrics_from_text(question, catalog, industry_id=eff_ind)
    periods = resolve_periods_from_text(question, catalog)
    out_of_range = extract_out_of_coverage_periods(question, catalog, include_month_year=True)
    if out_of_range:
        avail = f"{catalog.earliest_period_id() or '2025-Q2'} to {catalog.latest_period_id() or '2026-Q3'}"
        return TextToSQLPlan(
            sql="SELECT NULL AS observation_id WHERE 1 = 0",
            explanation="Abstained cleanly because the question asks about reporting period(s) outside the validated horizon.",
            target_view="v_analytics_observations",
            supports_question=False,
            abstention_reason=(
                f"Requested reporting period(s) {', '.join(out_of_range)} are outside Quantour's validated "
                f"coverage horizon ({avail}); refusing to substitute covered quarters."
            ),
        )
    explicit_scope = resolve_scope_group_from_text(question, catalog)
    scope_group = explicit_scope or preferred_scope_group
    if (
        not periods
        and preferred_period_id
        and not any(
            w in q_low
            for w in ("all", "6-quarter", "across", "average", "avg", "mean", "cumulative", "total", "minimum", "maximum")
        )
    ):
        periods = [preferred_period_id]

    # 1. Data quality / quarantined / missing observation exploration
    if any(k in q_low for k in ("quarantin", "supersed", "m2m", "structural break")):
        return TextToSQLPlan(
            sql=(
                "SELECT observation_id, company_id, company_name, period_id, metric_id, "
                "reporting_scope, scope_group, validation_status, review_reason, "
                "source_id, document_url, source_page_number "
                "FROM v_observation_audit "
                f"WHERE industry_id = '{eff_ind}' AND validation_status = 'quarantined' "
                "ORDER BY company_id, period_id, metric_id LIMIT 50"
            ),
            explanation="Retrieve all quarantined observations with review reasons and source citations from v_observation_audit.",
            target_view="v_observation_audit",
        )

    if any(k in q_low for k in ("missing", "coverage gap", "not disclosed", "unavailable observation")):
        where_parts = [f"industry_id = '{eff_ind}'", "coverage_status != 'valid'"]
        if companies:
            c_list = ", ".join(f"'{c}'" for c in companies)
            where_parts.append(f"company_id IN ({c_list})")
        if metrics:
            m_list = ", ".join(f"'{m}'" for m in metrics)
            where_parts.append(f"metric_id IN ({m_list})")
        where_sql = " AND ".join(where_parts)
        return TextToSQLPlan(
            sql=(
                "SELECT company_id, company_name, period_id, metric_id, reporting_scope, "
                "scope_group, coverage_status, null_reason_type, review_reasons "
                f"FROM v_data_coverage_gaps WHERE {where_sql} "
                "ORDER BY period_seq DESC, company_id, metric_id LIMIT 50"
            ),
            explanation="Query coverage gaps and structurally missing disclosures from v_data_coverage_gaps.",
            target_view="v_data_coverage_gaps",
        )

    # 2. Source coverage / document audit queries
    if any(k in q_low for k in ("source", "pdf", "qpir", "document", "checksum", "filing")):
        where_parts = [f"industry_id = '{eff_ind}'"]
        if companies:
            c_list = ", ".join(f"'{c}'" for c in companies)
            where_parts.append(f"company_id IN ({c_list})")
        if periods:
            p_list = ", ".join(f"'{p}'" for p in periods)
            where_parts.append(f"period_id IN ({p_list})")
        where_sql = " AND ".join(where_parts)
        return TextToSQLPlan(
            sql=(
                "SELECT source_id, entity_name, period_id, source_type, publisher, "
                "download_status, page_count, valid_count, quarantined_count, missing_count, "
                "document_url, sha256_checksum "
                f"FROM v_source_provenance WHERE {where_sql} "
                "ORDER BY period_end_date DESC, source_id LIMIT 50"
            ),
            explanation="Inspect audited source filings, download status, and observation counts via v_source_provenance.",
            target_view="v_source_provenance",
        )

    # 3. 6-quarter summary / average / min / max / cumulative exploratory SQL for a valid metric & scope
    if metrics:
        metric_id = metrics[0]
        m_meta = catalog.get_metric(metric_id)
        if not m_meta:
            return None

        eff_scope = scope_group
        if not eff_scope:
            if m_meta.industry_id == "banking":
                if "banking_standalone" in m_meta.observed_scope_groups:
                    eff_scope = "banking_standalone"
                elif m_meta.observed_scope_groups:
                    eff_scope = m_meta.observed_scope_groups[0]
            elif metric_id == "market_share":
                eff_scope = "trai_regulatory_wireless"
            elif companies == ["jio"] and metric_id in {"arpu", "subscribers"}:
                eff_scope = "jpl_digital_consolidated"
            elif companies == ["jio"] and "india_operator_reported" in m_meta.observed_scope_groups:
                eff_scope = "india_operator_reported"
            elif "india_operator_reported" in m_meta.observed_scope_groups:
                eff_scope = "india_operator_reported"
            elif m_meta.observed_scope_groups:
                eff_scope = m_meta.observed_scope_groups[0]

        where_parts = [f"industry_id = '{m_meta.industry_id}'", f"metric_id = '{metric_id}'"]
        if eff_scope:
            where_parts.append(f"scope_group = '{eff_scope}'")
        if companies:
            c_list = ", ".join(f"'{c}'" for c in companies)
            where_parts.append(f"company_id IN ({c_list})")
        if periods:
            p_list = ", ".join(f"'{p}'" for p in periods)
            where_parts.append(f"period_id IN ({p_list})")
        where_sql = " AND ".join(where_parts)

        is_agg = any(
            k in q_low
            for k in ("average", "avg", "mean", "total", "cumulative", "sum", "minimum", "min", "maximum", "max", "highest", "lowest")
        )
        wants_sum = any(k in q_low for k in ("total", "cumulative", "sum")) and m_meta.is_time_additive
        if is_agg and not periods:
            sum_col = (
                "ROUND(SUM(canonical_value), 2) AS cumulative_value, " if wants_sum else ""
            )
            return TextToSQLPlan(
                sql=(
                    "SELECT company_id, company_name, reporting_scope, scope_group, metric_id, "
                    "canonical_unit, default_currency, COUNT(*) AS quarters_observed, "
                    f"{sum_col}"
                    "ROUND(AVG(canonical_value), 2) AS avg_value, "
                    "ROUND(MIN(canonical_value), 2) AS min_value, "
                    "ROUND(MAX(canonical_value), 2) AS max_value "
                    f"FROM v_analytics_observations WHERE {where_sql} "
                    "GROUP BY company_id, company_name, reporting_scope, scope_group, metric_id, canonical_unit, default_currency "
                    "ORDER BY avg_value DESC LIMIT 20"
                ),
                explanation=(
                    f"Aggregate {m_meta.metric_name} across observed periods within scope_group='{eff_scope}'."
                ),
                target_view="v_analytics_observations",
                intended_scope_group=eff_scope,
                intended_metrics=[metric_id],
            )

        return TextToSQLPlan(
            sql=(
                "SELECT observation_id, company_id, company_name, period_id, fiscal_period_code, "
                "reporting_scope, scope_group, metric_id, canonical_value, canonical_unit, "
                "qoq_pct, yoy_pct, rolling_4q_avg, source_id, document_url, source_page_number "
                f"FROM v_kpi_timeseries WHERE {where_sql} "
                "ORDER BY period_seq ASC, company_id ASC LIMIT 100"
            ),
            explanation=(
                f"Retrieve validated observations and precomputed QoQ/YoY metrics for {m_meta.metric_name} from v_kpi_timeseries."
            ),
            target_view="v_kpi_timeseries",
            intended_scope_group=eff_scope,
            intended_metrics=[metric_id],
        )

    return None


def generate_sql_plan(
    question: str,
    catalog: SemanticCatalog,
    *,
    llm_provider: LLMProvider | None = None,
    industry_id: str | None = None,
) -> tuple[TextToSQLPlan | None, str, dict[str, Any]]:
    """Generate a candidate `TextToSQLPlan` via LLM (structured JSON) or deterministic fallback."""
    telemetry: dict[str, Any] = {"mode": "deterministic_sql", "provider": "none", "model": "template"}
    eff_ind = infer_industry_from_catalog(question, catalog, preferred_industry_id=industry_id)
    if llm_provider is not None and llm_provider.is_available():
        compact_schema = catalog.to_compact_prompt_context(industry_id=eff_ind)
        system_prompt = (
            "You are Quantour's DuckDB SQL planner. Output a JSON object matching TextToSQLPlan.\n"
            "STRICT RULES:\n"
            "1. Use ONLY single SELECT/WITH queries over approved views (v_analytics_observations, "
            "v_kpi_timeseries, v_peer_benchmarks, v_comparable_peer_groups, v_data_coverage_gaps, "
            "v_observation_audit, v_source_provenance).\n"
            "2. NEVER use SELECT *, local_path, system tables, comments, multiple statements, "
            "read_csv/read_parquet/glob, or DDL/DML.\n"
            f"3. Always scope queries to industry_id = '{eff_ind}'. NEVER mix scope_group values in aggregations. "
            "NEVER SUM point_in_time or ratio metrics (arpu, subscribers, ebitda_margin, market_share, "
            "deposits, advances, gross_npa, total_assets, net_interest_margin, casa_ratio, crar, cet1_ratio, roa, gross_npa_ratio).\n"
            "4. When querying observations, ALWAYS include observation_id, source_id, document_url, "
            "and source_page_number when ungrouped, and LIMIT <= 100.\n"
            "5. If data does not exist in schema, set supports_question=false and explain abstention_reason.\n\n"
            f"{compact_schema}"
        )
        llm_res = llm_provider.generate_structured(
            system_prompt=system_prompt,
            user_prompt=f"User financial research question: {question}",
            response_model=TextToSQLPlan,
        )
        telemetry = {
            "mode": "llm_text_to_sql",
            "provider": llm_res.provider,
            "model": llm_res.model,
            "latency_ms": llm_res.latency_ms,
            "retries": llm_res.retries,
            "usage": llm_res.usage.model_dump(),
        }
        return llm_res.parsed, telemetry["mode"], telemetry

    plan = compile_deterministic_exploratory_sql(question, catalog, industry_id=eff_ind)
    return plan, telemetry["mode"], telemetry


def run_constrained_sql(
    sql: str,
    catalog: SemanticCatalog,
    *,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    max_rows: int = DEFAULT_MAX_SQL_ROWS,
    timeout_seconds: float = 5.0,
    memory_limit: str = "128MB",
    max_concurrency: int = 4,
    question_context: dict[str, Any] | None = None,
    explanation: str = "",
) -> SQLExecutionResult:
    """Validate SQL AST, verify semantic comparability, execute in isolated DuckDB, hydrate provenance."""
    target_path = _resolve_target_db_path(db, db_path)
    validated = validate_sql_ast(sql, catalog, max_rows=max_rows)

    df, elapsed_ms = _execute_isolated_duckdb_query(
        validated.validated_sql,
        db_path=target_path,
        timeout_seconds=timeout_seconds,
        memory_limit=memory_limit,
        max_concurrency=max_concurrency,
    )

    with QuantourDatabase(target_path, read_only=True) as ro_db:
        sem_diags = validate_sql_result_semantics(df, validated, catalog, db=ro_db)
        sources = _hydrate_lineage_from_results(
            df,
            validated_sql=validated.validated_sql,
            question_context=question_context or {},
            db=ro_db,
        )

    rows = _sanitize_dataframe_rows(df)
    columns = [str(c) for c in df.columns]
    truncated = len(rows) >= validated.limit_applied and validated.limit_applied >= max_rows
    if truncated:
        sem_diags.append(
            DiagnosticMessage(
                code="SQL_RESULT_LIMIT_APPLIED",
                severity="INFO",
                message=f"Results capped at configured row ceiling ({validated.limit_applied} rows).",
            )
        )

    return SQLExecutionResult(
        executed_sql=validated.validated_sql,
        validated_query=validated,
        rows=rows,
        columns=columns,
        row_count=len(rows),
        sources=sources,
        diagnostics=sem_diags,
        execution_ms=elapsed_ms,
        truncated=truncated,
        explanation=explanation,
    )


__all__ = [
    "SQLExecutionResult",
    "SQLTimeoutError",
    "TextToSQLPlan",
    "compile_deterministic_exploratory_sql",
    "generate_sql_plan",
    "run_constrained_sql",
]
