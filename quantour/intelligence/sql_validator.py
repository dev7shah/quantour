"""SQLGlot AST security validator and semantic comparability guard for Text-to-SQL.

Security philosophy (defense in depth):
Never rely on regex keyword blacklists, LLM prompt instructions, or `read_only=True`
alone. Every generated or exploratory SQL query is parsed into a DuckDB AST via
`sqlglot`, inspected against a strict positive AST-node/table/column/function allowlist,
clamped to bounded row limits, checked for semantic comparability (scope_group, unit,
currency, metric aggregation rules), and paired with observation-level lineage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

import pandas as pd
import sqlglot
from sqlglot import exp

from quantour.analytics.guards import enforce_aggregation_rule, validate_comparability
from quantour.analytics.schemas import ComparabilityError, DiagnosticMessage
from quantour.core.database import QuantourDatabase, validate_readonly_sql
from quantour.core.sql_queries import execute_readonly_sql
from quantour.intelligence.semantic_catalog import APPROVED_VIEW_DEFINITIONS, SemanticCatalog

MAX_SQL_LENGTH = 4000
DEFAULT_MAX_SQL_ROWS = 200

ALLOWED_VIEW_NAMES: frozenset[str] = frozenset(APPROVED_VIEW_DEFINITIONS.keys())

ALLOWED_CAST_TYPES: frozenset[exp.DataType.Type] = frozenset(
    {
        exp.DataType.Type.DOUBLE,
        exp.DataType.Type.FLOAT,
        exp.DataType.Type.DECIMAL,
        exp.DataType.Type.INT,
        exp.DataType.Type.BIGINT,
        exp.DataType.Type.SMALLINT,
        exp.DataType.Type.VARCHAR,
        exp.DataType.Type.TEXT,
        exp.DataType.Type.DATE,
        exp.DataType.Type.BOOLEAN,
    }
)

# Strict positive allowlist of SQLGlot AST expression types.
# Crucially EXCLUDES `exp.Anonymous` (arbitrary UDFs/file readers like read_csv, glob,
# current_setting, http_get), `exp.Command`, `exp.Install`, `exp.Copy`, `exp.Attach`,
# `exp.Pragma`, `exp.Insert`, `exp.Update`, `exp.Delete`, `exp.Drop`, `exp.Create`,
# `exp.Set`, `exp.Into`, `exp.Subquery`? Wait: subqueries in CTEs use exp.CTE + exp.Select;
# scalar/derived subqueries use exp.Subquery (safe when children are strictly validated).
ALLOWED_AST_NODE_TYPES: tuple[type[exp.Expression], ...] = (
    # Query structure
    exp.Select,
    exp.With,
    exp.CTE,
    exp.From,
    exp.Join,
    exp.Subquery,
    exp.Where,
    exp.Group,
    exp.Having,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Offset,
    exp.Distinct,
    exp.Window,
    exp.WindowSpec,
    exp.Filter,
    # Identifiers, literals, types, aliases
    exp.Table,
    exp.TableAlias,
    exp.Column,
    exp.Identifier,
    exp.Alias,
    exp.Literal,
    exp.Boolean,
    exp.Null,
    exp.DataType,
    exp.Star,  # Restricted strictly to COUNT(*) in AST validator below
    exp.Paren,
    # Arithmetic & logic
    exp.Add,
    exp.Sub,
    exp.Mul,
    exp.Div,
    exp.Neg,
    exp.And,
    exp.Or,
    exp.Not,
    exp.EQ,
    exp.NEQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.Between,
    exp.In,
    exp.Is,
    exp.Like,
    exp.ILike,
    exp.Case,
    exp.If,
    # Safe scalar, aggregate, and window functions (all parsed as typed exp.* nodes)
    exp.Cast,
    exp.TryCast,
    exp.Coalesce,
    exp.Nullif,
    exp.Abs,
    exp.Round,
    exp.Lower,
    exp.Upper,
    exp.Trim,
    exp.Length,
    exp.Substring,
    exp.Concat,
    exp.Least,
    exp.Greatest,
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Median,
    exp.Stddev,
    exp.RowNumber,
    exp.Rank,
    exp.DenseRank,
    exp.Lag,
    exp.Lead,
    exp.FirstValue,
    exp.LastValue,
    exp.Extract,
    exp.DateTrunc,
    exp.Var,
)

# Forbidden system schema prefixes if explicitly qualified in table/column references
FORBIDDEN_SCHEMA_PREFIXES: frozenset[str] = frozenset(
    {
        "information_schema",
        "pg_catalog",
        "pg_temp",
        "system",
        "temp",
        "main_system",
        "duckdb_functions",
        "duckdb_tables",
        "duckdb_views",
        "duckdb_columns",
        "duckdb_secrets",
        "duckdb_settings",
        "duckdb_extensions",
    }
)


class SQLSecurityError(PermissionError):
    """Raised when generated or supplied SQL violates AST, view, or security rules."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "SQL_SECURITY_VIOLATION",
        diagnostics: list[DiagnosticMessage] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or [
            DiagnosticMessage(code=code, severity="ERROR", message=message)
        ]


class SQLSemanticError(ValueError):
    """Raised when syntactically valid SQL violates Quantour financial comparability semantics."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "SQL_SEMANTIC_VIOLATION",
        diagnostics: list[DiagnosticMessage] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or [
            DiagnosticMessage(code=code, severity="ERROR", message=message)
        ]


@dataclass(frozen=True)
class ValidatedSQLQuery:
    """Result of successful SQLGlot AST parsing, allowlist checks, and limit rewriting."""

    original_sql: str
    validated_sql: str
    referenced_views: tuple[str, ...]
    cte_names: tuple[str, ...]
    projected_columns: tuple[str, ...]
    uses_aggregates: bool
    has_sum_aggregate: bool
    limit_applied: int
    diagnostics: tuple[DiagnosticMessage, ...] = field(default_factory=tuple)


def _strip_sql_fences(sql: str) -> str:
    text = (sql or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text.rstrip(";").strip()


def _extract_string_eq_or_in(tree: exp.Select, col_names: set[str]) -> set[str]:
    """Collect literal string filters targeting any column in `col_names` across WHERE nodes."""
    found: set[str] = set()
    for eq in tree.find_all(exp.EQ):
        left, right = eq.left, eq.right
        if isinstance(left, exp.Column) and left.name.lower() in col_names:
            if isinstance(right, exp.Literal) and right.is_string:
                found.add(str(right.this))
        elif isinstance(right, exp.Column) and right.name.lower() in col_names:
            if isinstance(left, exp.Literal) and left.is_string:
                found.add(str(left.this))

    for in_node in tree.find_all(exp.In):
        col = in_node.this
        if isinstance(col, exp.Column) and col.name.lower() in col_names:
            for expr_item in in_node.expressions:
                if isinstance(expr_item, exp.Literal) and expr_item.is_string:
                    found.add(str(expr_item.this))
    return found


def _collect_group_by_columns(select_node: exp.Select) -> set[str]:
    group = select_node.args.get("group")
    if not isinstance(group, exp.Group):
        return set()
    cols: set[str] = set()
    for item in group.expressions:
        for col in item.find_all(exp.Column):
            cols.add(col.name.lower())
    return cols


def validate_sql_ast(
    sql: str,
    catalog: SemanticCatalog,
    *,
    max_rows: int = DEFAULT_MAX_SQL_ROWS,
) -> ValidatedSQLQuery:
    """Parse SQL with SQLGlot and enforce strict AST, schema, function, and limit controls."""
    cleaned = _strip_sql_fences(sql)
    if not cleaned:
        raise SQLSecurityError("SQL query is empty.", code="EMPTY_SQL")
    if len(cleaned) > MAX_SQL_LENGTH:
        raise SQLSecurityError(
            f"SQL query exceeds maximum allowed length ({len(cleaned)} > {MAX_SQL_LENGTH} chars).",
            code="SQL_TOO_LONG",
        )

    # Disallow SQL comments where possible edge parsers could diverge
    if "--" in cleaned or "/*" in cleaned or "*/" in cleaned:
        raise SQLSecurityError(
            "SQL comments (-- or /* */) are prohibited in constrained analyst SQL.",
            code="SQL_COMMENTS_FORBIDDEN",
        )

    try:
        parsed_list = sqlglot.parse(cleaned, read="duckdb")
    except sqlglot.errors.ParseError as exc:
        raise SQLSecurityError(
            f"Invalid DuckDB SQL syntax: {exc}",
            code="SQL_PARSE_ERROR",
        ) from exc

    if len(parsed_list) != 1 or parsed_list[0] is None:
        raise SQLSecurityError(
            f"Constrained Text-to-SQL requires exactly 1 SQL statement, got {len(parsed_list)}.",
            code="MULTIPLE_STATEMENTS_FORBIDDEN",
        )

    root = parsed_list[0]
    if not isinstance(root, exp.Select):
        raise SQLSecurityError(
            f"Only single read-only SELECT queries are permitted, got AST root '{type(root).__name__}'.",
            code="NON_SELECT_AST_FORBIDDEN",
        )

    allowed_type_tuple = ALLOWED_AST_NODE_TYPES
    cte_names: set[str] = set()
    cte_projected_cols: dict[str, set[str]] = {}
    for cte in root.find_all(exp.CTE):
        alias_name = cte.alias_or_name
        if alias_name:
            cname = alias_name.lower()
            cte_names.add(cname)
            inner = cte.this
            if isinstance(inner, exp.Select):
                cte_cols: set[str] = set()
                for sel_expr in inner.expressions:
                    if sel_expr.alias_or_name:
                        cte_cols.add(sel_expr.alias_or_name.lower())
                    elif isinstance(sel_expr, exp.Column):
                        cte_cols.add(sel_expr.name.lower())
                cte_projected_cols[cname] = cte_cols

    # 1. Inspect every AST node against strict positive allowlist
    for node in root.walk():
        if isinstance(node, exp.Anonymous):
            fn_name = str(node.name or "anonymous")
            raise SQLSecurityError(
                f"Function '{fn_name}' is not in the approved SQL AST function allowlist.",
                code="UNAPPROVED_SQL_FUNCTION",
            )
        if not isinstance(node, allowed_type_tuple):
            if isinstance(node, exp.Func):
                fn_name = getattr(node, "sql_name", lambda: type(node).__name__)()
                raise SQLSecurityError(
                    f"Function '{fn_name}' ({type(node).__name__}) is not in the approved SQL AST function allowlist.",
                    code="UNAPPROVED_SQL_FUNCTION",
                )
            raise SQLSecurityError(
                f"SQL construct '{type(node).__name__}' is blocked by the AST allowlist.",
                code="UNAPPROVED_AST_CONSTRUCT",
            )
        if isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
            raise SQLSecurityError(
                "Wildcard projection (`SELECT *`) is prohibited; project explicit columns instead.",
                code="SELECT_STAR_FORBIDDEN",
            )
        if isinstance(node, (exp.Cast, exp.TryCast)):
            dtype = node.to
            if isinstance(dtype, exp.DataType) and dtype.this not in ALLOWED_CAST_TYPES:
                raise SQLSecurityError(
                    f"CAST target type '{dtype.this}' is not permitted.",
                    code="UNAPPROVED_CAST_TYPE",
                )
        if isinstance(node, exp.Repeat):
            raise SQLSecurityError("REPEAT() is blocked.", code="UNAPPROVED_SQL_FUNCTION")

    # 2. Validate every table reference against APPROVED_VIEWS and CTEs
    view_cols_map = catalog.view_columns_map()
    referenced_views: list[str] = []
    alias_to_source: dict[str, str] = {}

    for tbl in root.find_all(exp.Table):
        schema_prefix = (tbl.db or "").strip().lower()
        catalog_prefix = (tbl.catalog or "").strip().lower()
        tname = (tbl.name or "").strip().lower()

        if catalog_prefix:
            raise SQLSecurityError(
                f"External catalog prefix '{catalog_prefix}' is prohibited.",
                code="EXTERNAL_CATALOG_FORBIDDEN",
            )
        if schema_prefix in FORBIDDEN_SCHEMA_PREFIXES or (
            schema_prefix and schema_prefix != "main"
        ):
            raise SQLSecurityError(
                f"Schema prefix '{schema_prefix}' is prohibited in analyst queries.",
                code="UNAPPROVED_SCHEMA_FORBIDDEN",
            )
        if not tname:
            raise SQLSecurityError(
                "Table-valued function calls or anonymous tables are prohibited.",
                code="TABLE_FUNCTION_FORBIDDEN",
            )
        if tname in cte_names:
            tbl_alias = (tbl.alias or tname).lower()
            alias_to_source[tbl_alias] = tname
            continue
        if tname not in ALLOWED_VIEW_NAMES:
            raise SQLSecurityError(
                f"Relation '{tname}' is not an approved analytical view. Approved views: {sorted(ALLOWED_VIEW_NAMES)}.",
                code="UNAPPROVED_TABLE_OR_VIEW",
            )
        if tname not in referenced_views:
            referenced_views.append(tname)
        tbl_alias = (tbl.alias or tname).lower()
        alias_to_source[tbl_alias] = tname

    if not referenced_views:
        raise SQLSecurityError(
            "Query must reference at least one approved Quantour analytical view.",
            code="NO_APPROVED_VIEW_REFERENCED",
        )

    # 3. Validate all referenced columns exist on referenced views/CTEs/select aliases
    select_aliases: set[str] = {
        alias.alias.lower()
        for alias in root.find_all(exp.Alias)
        if alias.alias
    }
    valid_unqualified_cols: set[str] = set(select_aliases)
    for vname in referenced_views:
        valid_unqualified_cols.update(view_cols_map.get(vname, set()))
    for cname in cte_names:
        valid_unqualified_cols.update(cte_projected_cols.get(cname, set()))

    # Exclude local string literals or EXTRACT parts (`exp.Var` inside Extract/DateTrunc)
    extract_part_vars = {
        id(expr.args.get("unit"))
        for expr in root.find_all(exp.Extract, exp.DateTrunc)
        if expr.args.get("unit") is not None
    }
    for col in root.find_all(exp.Column):
        if id(col) in extract_part_vars:
            continue
        col_name = col.name.lower()
        tbl_qual = (col.table or "").strip().lower()
        if col.db:
            raise SQLSecurityError(
                f"Schema-qualified column '{col.sql(dialect='duckdb')}' is prohibited.",
                code="UNAPPROVED_SCHEMA_FORBIDDEN",
            )
        if tbl_qual:
            src = alias_to_source.get(tbl_qual)
            if src is None:
                raise SQLSecurityError(
                    f"Unknown table/alias qualifier '{tbl_qual}' in column '{col_name}'.",
                    code="UNKNOWN_COLUMN_QUALIFIER",
                )
            allowed_src_cols = (
                cte_projected_cols.get(src, set())
                if src in cte_names
                else view_cols_map.get(src, set())
            )
            if col_name not in allowed_src_cols:
                raise SQLSecurityError(
                    f"Column '{col_name}' is not permitted on '{src}'.",
                    code="UNAPPROVED_COLUMN",
                )
        else:
            if col_name not in valid_unqualified_cols:
                raise SQLSecurityError(
                    f"Column '{col_name}' is not present in the approved views for this query.",
                    code="UNAPPROVED_COLUMN",
                )

    # 4. Enforce result LIMIT ceiling directly on AST
    eff_max_rows = max(1, min(int(max_rows), 1000))
    limit_node = root.args.get("limit")
    if isinstance(limit_node, exp.Limit) and isinstance(limit_node.expression, exp.Literal):
        try:
            requested_limit = int(str(limit_node.expression.this))
        except ValueError as exc:
            raise SQLSecurityError(
                "LIMIT clause must use a literal integer.",
                code="INVALID_LIMIT_CLAUSE",
            ) from exc
        if requested_limit <= 0:
            raise SQLSecurityError(
                "LIMIT must be a positive integer.",
                code="INVALID_LIMIT_CLAUSE",
            )
        applied_limit = min(requested_limit, eff_max_rows)
        if requested_limit > eff_max_rows:
            root.set("limit", exp.Limit(expression=exp.Literal.number(applied_limit)))
    else:
        applied_limit = eff_max_rows
        root.set("limit", exp.Limit(expression=exp.Literal.number(applied_limit)))

    # 5. Semantic comparability & additivity AST checks
    diagnostics: list[DiagnosticMessage] = []
    agg_nodes = list(root.find_all(exp.Sum, exp.Avg, exp.Median, exp.Stddev, exp.Min, exp.Max))
    sum_nodes = list(root.find_all(exp.Sum))
    uses_aggregates = len(agg_nodes) > 0
    has_sum_aggregate = len(sum_nodes) > 0

    filtered_metrics = {m.lower() for m in _extract_string_eq_or_in(root, {"metric_id"})}
    filtered_scopes = _extract_string_eq_or_in(root, {"scope_group"})
    group_cols = _collect_group_by_columns(root)

    # Inspect SUM arguments — forbid SUM(canonical_value) on non-flow_sum metrics
    if has_sum_aggregate:
        for s_node in sum_nodes:
            col_names_in_sum = {c.name.lower() for c in s_node.find_all(exp.Column)}
            if "canonical_value" in col_names_in_sum:
                if not filtered_metrics and "metric_id" not in group_cols:
                    raise SQLSemanticError(
                        "Cannot compute SUM(canonical_value) across multiple or unspecified metrics.",
                        code="AGGREGATION_RULE_VIOLATION",
                    )
                for mid in filtered_metrics:
                    meta = catalog.get_metric(mid)
                    if meta is not None:
                        diags = enforce_aggregation_rule(
                            meta.aggregation_method,
                            "peer_sum",
                            canonical_unit=meta.canonical_unit,
                            raise_on_violation=False,
                        )
                        if any(d.severity == "ERROR" for d in diags):
                            raise SQLSemanticError(
                                f"SUM(canonical_value) is forbidden for '{mid}' (aggregation_method='{meta.aggregation_method}', unit='{meta.canonical_unit}'). Use AVG or point-in-time lookup instead.",
                                code="AGGREGATION_RULE_VIOLATION",
                                diagnostics=diags,
                            )

    # Check if aggregate over canonical_value mixes metrics/scopes without GROUP BY
    numeric_agg_over_val = [
        n
        for n in root.find_all(exp.Sum, exp.Avg, exp.Median, exp.Stddev)
        if any(c.name.lower() == "canonical_value" for c in n.find_all(exp.Column))
    ]
    if numeric_agg_over_val:
        if len(filtered_metrics) > 1 and "metric_id" not in group_cols:
            raise SQLSemanticError(
                f"Cannot aggregate canonical_value across multiple metrics ({sorted(filtered_metrics)}) without GROUP BY metric_id.",
                code="INCOMPATIBLE_METRIC_AGGREGATION",
            )
        if len(filtered_scopes) > 1 and "scope_group" not in group_cols:
            raise SQLSemanticError(
                f"Cannot aggregate across multiple reporting scope groups ({sorted(filtered_scopes)}) without GROUP BY scope_group.",
                code="INCOMPATIBLE_SCOPE_AGGREGATION",
            )

    # Emit non-fatal diagnostic if a non-CTE observation query mixes scopes in WHERE without scope_group filter
    obs_views = {"v_analytics_observations", "v_kpi_timeseries", "v_peer_benchmarks"}
    if obs_views.intersection(referenced_views) and not filtered_scopes and "scope_group" not in group_cols:
        diagnostics.append(
            DiagnosticMessage(
                code="SQL_SCOPE_UNFILTERED_NOTE",
                severity="INFO",
                message="Query did not filter `scope_group` explicitly; post-execution scope comparability check will inspect returned/underlying scopes.",
            )
        )

    rewritten_sql = root.sql(dialect="duckdb")
    # Also pass through Phase 1/3 core validator as an independent second layer
    validate_readonly_sql(rewritten_sql)

    projected = tuple(
        expr.alias_or_name
        for expr in root.expressions
        if expr.alias_or_name
    )

    return ValidatedSQLQuery(
        original_sql=sql,
        validated_sql=rewritten_sql,
        referenced_views=tuple(referenced_views),
        cte_names=tuple(sorted(cte_names)),
        projected_columns=projected,
        uses_aggregates=uses_aggregates,
        has_sum_aggregate=has_sum_aggregate,
        limit_applied=applied_limit,
        diagnostics=tuple(diagnostics),
    )


def validate_sql_result_semantics(
    df: pd.DataFrame,
    validated: ValidatedSQLQuery,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> list[DiagnosticMessage]:
    """Verify scope, unit, currency, and metric compatibility across SQL output or aggregated slice."""
    diagnostics = list(validated.diagnostics)
    if df is None or df.empty:
        return diagnostics

    # If the returned columns contain dimension columns and NO GROUP BY collapsed them,
    # inspect compatibility directly using Phase 3 guards cleanly when ungrouped single aggregates exist.
    metric_views = {"v_analytics_observations", "v_kpi_timeseries", "v_peer_benchmarks"}
    uses_metric_view = bool(metric_views.intersection(validated.referenced_views))

    # Extract literals cleanly from AST for pre-check when aggregate collapsed dimensions
    tree = sqlglot.parse_one(validated.validated_sql, read="duckdb")
    group_cols = _collect_group_by_columns(tree)
    filtered_metrics = _extract_string_eq_or_in(tree, {"metric_id"})
    filtered_scopes = _extract_string_eq_or_in(tree, {"scope_group"})
    filtered_companies = _extract_string_eq_or_in(tree, {"company_id"})
    filtered_periods = _extract_string_eq_or_in(tree, {"period_id"})

    numeric_agg_over_val = [
        n
        for n in tree.find_all(exp.Sum, exp.Avg, exp.Median, exp.Stddev)
        if any(c.name.lower() == "canonical_value" for c in n.find_all(exp.Column))
    ]
    filtered_industries = _extract_string_eq_or_in(tree, {"industry_id"})
    if uses_metric_view and numeric_agg_over_val:
        # Check distinct scope_groups/units/metrics/industries in the underlying slice
        clauses: list[str] = []
        params: list[Any] = []
        for col, vals in (
            ("industry_id", sorted(filtered_industries)),
            ("metric_id", sorted(filtered_metrics)),
            ("scope_group", sorted(filtered_scopes)),
            ("company_id", sorted(filtered_companies)),
            ("period_id", sorted(filtered_periods)),
        ):
            if vals:
                ph = ", ".join("?" for _ in vals)
                clauses.append(f"{col} IN ({ph})")
                params.extend(vals)
        where_sql = " AND ".join(clauses) if clauses else "1=1"
        slice_df = execute_readonly_sql(
            f"""
            SELECT DISTINCT industry_id, metric_id, scope_group, canonical_unit, default_currency, aggregation_method
            FROM v_analytics_observations
            WHERE {where_sql}
            """,
            params,
            db=db,
        )
        if not slice_df.empty:
            if "industry_id" not in group_cols and len(slice_df["industry_id"].dropna().unique()) > 1:
                raise SQLSemanticError(
                    "Aggregate query mixes observations across multiple industries without grouping or filtering by `industry_id`.",
                    code="INCOMPATIBLE_INDUSTRY_AGGREGATION",
                )
            if "metric_id" not in group_cols and len(slice_df["metric_id"].dropna().unique()) > 1:
                raise SQLSemanticError(
                    "Aggregate query spans multiple metrics without grouping by `metric_id`.",
                    code="INCOMPATIBLE_METRIC_AGGREGATION",
                )
            if "scope_group" not in group_cols and len(slice_df["scope_group"].dropna().unique()) > 1:
                scopes_found = sorted(str(x) for x in slice_df["scope_group"].dropna().unique())
                raise SQLSemanticError(
                    f"Aggregate query mixes incompatible scope groups {scopes_found}. Filter explicitly to one scope_group or group by scope_group.",
                    code="INCOMPATIBLE_SCOPE_AGGREGATION",
                )
            try:
                validate_comparability(
                    slice_df,
                    require_single_metric="metric_id" not in group_cols,
                    require_single_unit="canonical_unit" not in group_cols and "metric_id" not in group_cols,
                    require_single_currency="default_currency" not in group_cols,
                    require_single_scope_group="scope_group" not in group_cols,
                    require_single_aggregation_method="metric_id" not in group_cols,
                    raise_on_incompatible=True,
                )
            except ComparabilityError as exc:
                raise SQLSemanticError(
                    str(exc),
                    code="INCOMPATIBLE_SLICE",
                    diagnostics=exc.diagnostics,
                ) from exc

            if validated.has_sum_aggregate:
                for _, row in slice_df.iterrows():
                    mid = str(row["metric_id"])
                    agg_method = str(row["aggregation_method"])
                    unit = str(row["canonical_unit"])
                    diags = enforce_aggregation_rule(
                        agg_method,
                        "peer_sum",
                        canonical_unit=unit,
                        raise_on_violation=False,
                    )
                    if any(d.severity == "ERROR" for d in diags):
                        raise SQLSemanticError(
                            f"SUM(canonical_value) is semantically invalid for metric '{mid}' (aggregation_method='{agg_method}').",
                            code="AGGREGATION_RULE_VIOLATION",
                            diagnostics=diags,
                        )

    return diagnostics


__all__ = [
    "ALLOWED_AST_NODE_TYPES",
    "ALLOWED_VIEW_NAMES",
    "DEFAULT_MAX_SQL_ROWS",
    "SQLSemanticError",
    "SQLSecurityError",
    "ValidatedSQLQuery",
    "validate_sql_ast",
    "validate_sql_result_semantics",
]
