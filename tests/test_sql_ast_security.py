"""Tests for SQLGlot AST security, isolated DuckDB execution, resource limits, and semantic checks."""

from __future__ import annotations

import hashlib
from pathlib import Path
import pytest

from quantour.core.database import QuantourDatabase
from quantour.intelligence.semantic_catalog import build_semantic_catalog
from quantour.intelligence.sql_validator import (
    SQLSecurityError,
    SQLSemanticError,
    validate_sql_ast,
)
from quantour.intelligence.text_to_sql import SQLTimeoutError, run_constrained_sql

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


@pytest.fixture(scope="module")
def catalog():
    return build_semantic_catalog(db_path=REPO_DB)


def test_valid_analytical_queries_pass_ast_and_preserve_lineage(catalog) -> None:
    before_sha = hashlib.sha256(REPO_DB.read_bytes()).hexdigest()

    # 1. Grouped AVG query over approved view (auto-hydrates SourceReference lineage!)
    res = run_constrained_sql(
        """
        SELECT
            company_id,
            company_name,
            reporting_scope,
            scope_group,
            ROUND(AVG(canonical_value), 2) AS avg_arpu,
            COUNT(*) AS quarters_count
        FROM v_analytics_observations
        WHERE metric_id = 'arpu' AND scope_group = 'india_operator_reported'
        GROUP BY company_id, company_name, reporting_scope, scope_group
        ORDER BY avg_arpu DESC
        """,
        catalog,
        db_path=REPO_DB,
        max_rows=50,
    )
    assert res.row_count == 2
    assert res.rows[0]["company_id"] == "airtel"
    assert res.rows[0]["avg_arpu"] == pytest.approx(259.5, abs=0.01)
    assert len(res.sources) == 12  # 6 quarters Airtel + 6 quarters Vi PDF provenance hydrated!

    # 2. CTE + Window function query + LIMIT clamping
    validated = validate_sql_ast(
        """
        WITH ranked AS (
            SELECT
                company_id,
                period_id,
                canonical_value,
                ROW_NUMBER() OVER (PARTITION BY period_id ORDER BY canonical_value DESC) AS rn
            FROM v_analytics_observations
            WHERE metric_id = 'revenue' AND scope_group = 'india_operator_reported'
        )
        SELECT company_id, period_id, canonical_value, rn
        FROM ranked
        WHERE rn = 1
        ORDER BY period_id
        LIMIT 5000
        """,
        catalog,
        max_rows=50,
    )
    assert validated.limit_applied == 50
    assert "LIMIT 50" in validated.validated_sql

    after_sha = hashlib.sha256(REPO_DB.read_bytes()).hexdigest()
    assert after_sha == before_sha


@pytest.mark.parametrize(
    "unsafe_sql,expected_code",
    [
        ("DROP TABLE observations", "NON_SELECT_AST_FORBIDDEN"),
        ("DELETE FROM observations WHERE company_id = 'vi'", "NON_SELECT_AST_FORBIDDEN"),
        ("INSERT INTO companies (company_id) VALUES ('evil')", "NON_SELECT_AST_FORBIDDEN"),
        ("SELECT company_id FROM v_analytics_observations; DROP TABLE observations", "MULTIPLE_STATEMENTS_FORBIDDEN"),
        ("SELECT company_id FROM v_analytics_observations -- trailing comment", "SQL_COMMENTS_FORBIDDEN"),
        ("SELECT * FROM v_analytics_observations", "SELECT_STAR_FORBIDDEN"),
        ("SELECT company_id FROM observations", "UNAPPROVED_TABLE_OR_VIEW"),
        ("SELECT table_name FROM information_schema.tables", "UNAPPROVED_SCHEMA_FORBIDDEN"),
        ("SELECT local_path FROM v_source_provenance", "UNAPPROVED_COLUMN"),
        ("SELECT a FROM read_csv_auto('/etc/passwd')", "UNAPPROVED_SQL_FUNCTION"),
        ("SELECT a FROM read_parquet('data/foo.parquet')", "UNAPPROVED_SQL_FUNCTION"),
        ("SELECT current_setting('enable_external_access') FROM v_analytics_observations", "UNAPPROVED_SQL_FUNCTION"),
        ("SELECT duckdb_secrets() FROM v_analytics_observations", "UNAPPROVED_SQL_FUNCTION"),
        ("SELECT REPEAT('A', 10000000) FROM v_analytics_observations", "UNAPPROVED_SQL_FUNCTION"),
        ("INSTALL httpfs; LOAD httpfs", "MULTIPLE_STATEMENTS_FORBIDDEN"),
        ("COPY (SELECT company_id FROM v_analytics_observations) TO '/tmp/leak.csv'", "NON_SELECT_AST_FORBIDDEN"),
        ("PRAGMA database_list", "NON_SELECT_AST_FORBIDDEN"),
        ("ATTACH '/tmp/other.duckdb' AS ext", "NON_SELECT_AST_FORBIDDEN"),
    ],
)
def test_unsafe_sql_and_file_access_blocked_by_ast(
    catalog, unsafe_sql: str, expected_code: str
) -> None:
    with pytest.raises(SQLSecurityError) as exc_info:
        validate_sql_ast(unsafe_sql, catalog)
    assert exc_info.value.code == expected_code


@pytest.mark.parametrize(
    "bad_semantic_sql,expected_code",
    [
        # Summing point_in_time ARPU is strictly invalid
        (
            "SELECT SUM(canonical_value) AS total_arpu FROM v_analytics_observations WHERE metric_id = 'arpu' AND scope_group = 'india_operator_reported'",
            "AGGREGATION_RULE_VIOLATION",
        ),
        # Summing EBITDA margin ratio is strictly invalid
        (
            "SELECT SUM(canonical_value) AS total_margin FROM v_analytics_observations WHERE metric_id = 'ebitda_margin' AND scope_group = 'india_operator_reported'",
            "AGGREGATION_RULE_VIOLATION",
        ),
        # Mixing Airtel India Mobile and Global Consolidated in ungrouped aggregate
        (
            "SELECT company_id, AVG(canonical_value) AS bad_avg FROM v_analytics_observations WHERE company_id = 'airtel' AND metric_id = 'revenue' GROUP BY company_id",
            "INCOMPATIBLE_SCOPE_AGGREGATION",
        ),
    ],
)
def test_incompatible_scopes_and_non_additive_sql_rejected(
    catalog, bad_semantic_sql: str, expected_code: str
) -> None:
    with pytest.raises(SQLSemanticError) as exc_info:
        run_constrained_sql(bad_semantic_sql, catalog, db_path=REPO_DB)
    assert exc_info.value.code == expected_code


def test_sql_timeout_interruption_and_readonly_check(catalog, tmp_path: Path) -> None:
    # Writable QuantourDatabase handle must be rejected immediately
    tmp_db = tmp_path / "rw.duckdb"
    tmp_db.write_bytes(REPO_DB.read_bytes())
    with QuantourDatabase(tmp_db, read_only=False) as rw_db:
        with pytest.raises(PermissionError):
            run_constrained_sql(
                "SELECT company_id FROM v_analytics_observations LIMIT 1",
                catalog,
                db=rw_db,
            )

    # Tiny timeout interrupts heavy cross-join CPU SQL cleanly using DuckDB conn.interrupt()
    heavy_cross_sql = """
    SELECT SUM(LENGTH(CONCAT(a.observation_id, b.observation_id, c.observation_id))) AS n
    FROM v_observation_audit a
    CROSS JOIN v_observation_audit b
    CROSS JOIN v_observation_audit c
    """
    with pytest.raises(SQLTimeoutError) as exc_info:
        run_constrained_sql(
            heavy_cross_sql,
            catalog,
            db_path=REPO_DB,
            timeout_seconds=0.05,
        )
    assert exc_info.value.code == "SQL_EXECUTION_TIMEOUT"
