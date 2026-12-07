"""Comprehensive tests for Milestone 1: read-only DuckDB layer, SQL queries, and Phase 3 views."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from quantour import cli
from quantour.analytics.quality_report import generate_data_quality_report
from quantour.core.database import QuantourDatabase, validate_readonly_sql
from quantour.core.models import (
    CompanySpec,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
    ValidationIssue,
)
from quantour.core.sql_queries import (
    DEFAULT_DB_PATH,
    execute_readonly_sql,
    open_analytics_db,
    query_comparable_peer_groups,
    query_data_coverage_gaps,
    query_kpi_timeseries,
    query_observation_audit,
    query_peer_benchmarks,
    query_source_provenance,
    query_valid_observations,
)
from quantour.industries.registry import get_adapter

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB_PATH = REPO_ROOT / "data" / "processed" / "quantour.duckdb"

PHASE2_VIEWS = (
    "v_observation_audit",
    "v_valid_observations",
    "v_quarantined_observations",
    "v_missing_observations",
    "v_source_coverage",
)
PHASE3_VIEWS = (
    "v_analytics_observations",
    "v_kpi_timeseries",
    "v_peer_benchmarks",
    "v_source_provenance",
    "v_comparable_peer_groups",
    "v_data_coverage_gaps",
)


def _six_periods() -> list[PeriodSpec]:
    return [
        PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91),
        PeriodSpec("2025-Q3", "Q2_FY26", "FY26", "Q2 FY26", date(2025, 7, 1), date(2025, 9, 30), 92),
        PeriodSpec("2025-Q4", "Q3_FY26", "FY26", "Q3 FY26", date(2025, 10, 1), date(2025, 12, 31), 92),
        PeriodSpec("2026-Q1", "Q4_FY26", "FY26", "Q4 FY26", date(2026, 1, 1), date(2026, 3, 31), 90),
        PeriodSpec("2026-Q2", "Q1_FY27", "FY27", "Q1 FY27", date(2026, 4, 1), date(2026, 6, 30), 91),
        PeriodSpec("2026-Q3", "Q2_FY27", "FY27", "Q2 FY27", date(2026, 7, 1), date(2026, 9, 30), 92),
    ]


def _seed_synthetic_db(
    db_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([sample_industry])
        db.upsert_companies([sample_company])
        db.upsert_periods([sample_period])
        db.upsert_metrics(sample_metrics)
        db.upsert_sources([sample_source])
        db.upsert_observations([obs_factory(validation_status="valid")])


def test_readonly_database_blocks_all_writes_and_missing_files(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    missing_dir = tmp_path / "nonexistent_parent"
    missing_db = missing_dir / "missing.duckdb"
    with pytest.raises(FileNotFoundError):
        QuantourDatabase(missing_db, read_only=True)
    assert not missing_dir.exists()
    assert not missing_db.exists()

    with pytest.raises(IsADirectoryError):
        QuantourDatabase(tmp_path, read_only=True)

    with pytest.raises(ValueError, match="in-memory"):
        QuantourDatabase(":memory:", read_only=True)

    db_path = tmp_path / "seeded.duckdb"
    _seed_synthetic_db(
        db_path,
        sample_industry,
        sample_company,
        sample_period,
        sample_metrics,
        sample_source,
        obs_factory,
    )

    with QuantourDatabase(db_path, read_only=True) as ro_db:
        assert ro_db.read_only is True
        df = ro_db.query_df("SELECT COUNT(*) AS n FROM observations")
        assert int(df.iloc[0]["n"]) == 1
        assert ro_db.execute("SELECT 1 AS ok").fetchone() == (1,)

        with pytest.raises(PermissionError):
            ro_db.initialize_schema()
        with pytest.raises(PermissionError):
            ro_db.upsert_industries([])
        with pytest.raises(PermissionError):
            ro_db.upsert_companies([])
        with pytest.raises(PermissionError):
            ro_db.upsert_periods([])
        with pytest.raises(PermissionError):
            ro_db.upsert_metrics([])
        with pytest.raises(PermissionError):
            ro_db.upsert_sources([])
        with pytest.raises(PermissionError):
            ro_db.upsert_observations([])
        with pytest.raises(PermissionError):
            ro_db.replace_industry_observations("telecom", [])
        with pytest.raises(PermissionError):
            ro_db.replace_validation_issues(
                [ValidationIssue("R1", "INFO", "test", "entity", "msg", {})]
            )

        # Even statements DuckDB's C++ read_only flag might permit (CREATE TEMP, COPY TO, PRAGMA)
        # must be blocked by validate_readonly_sql on query_df / execute.
        leak_csv = tmp_path / "leak.csv"
        for bad_sql in (
            "INSERT INTO industries VALUES ('x', 'X', NULL, 'USD', CURRENT_TIMESTAMP)",
            "CREATE TEMP TABLE temp_leak (x INT)",
            f"COPY (SELECT COUNT(*) FROM observations) TO '{leak_csv}'",
            "PRAGMA database_list",
            "SET threads = 1",
        ):
            with pytest.raises(PermissionError):
                ro_db.query_df(bad_sql)
            with pytest.raises(PermissionError):
                ro_db.execute(bad_sql)
        assert not leak_csv.exists()


def test_open_analytics_db_and_execute_readonly_sql_guards(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    db_path = tmp_path / "analytics.duckdb"
    _seed_synthetic_db(
        db_path,
        sample_industry,
        sample_company,
        sample_period,
        sample_metrics,
        sample_source,
        obs_factory,
    )

    with open_analytics_db(db_path) as db:
        assert isinstance(db, QuantourDatabase)
        assert db.read_only is True

        # Allowed read-only queries (including CTEs, params, created_at, REPLACE(), literal 'DROP')
        df_select = execute_readonly_sql(
            "SELECT observation_id, created_at FROM v_observation_audit "
            "JOIN industries USING (industry_id) WHERE company_id = ?",
            params=["airtel"],
            db=db,
        )
        assert len(df_select) == 1

        df_with = execute_readonly_sql(
            "WITH cte AS (SELECT company_id, REPLACE(company_name, 'Bharti ', '') AS short_name "
            "FROM companies) SELECT short_name, 'DROP' AS literal_word FROM cte",
            db=db,
        )
        assert df_with.iloc[0]["short_name"] == "Airtel"
        assert df_with.iloc[0]["literal_word"] == "DROP"

        df_commented = execute_readonly_sql(
            "/* leading /* nested */ comment */\nSELECT 1 AS n -- trailing DROP\n;",
            db=db,
        )
        assert int(df_commented.iloc[0]["n"]) == 1

        # Forbidden statements across cases, comments, CTE+DML, and multi-statement payloads
        forbidden_queries = [
            "DROP TABLE observations",
            "drop table observations",
            "DELETE FROM observations",
            "INSERT INTO industries VALUES ('t2', 'T2', NULL, 'INR', CURRENT_TIMESTAMP)",
            "CREATE TABLE x (a INT)",
            "ALTER TABLE observations ADD COLUMN bad INT",
            "UPDATE observations SET canonical_value = 0",
            "TRUNCATE TABLE observations",
            "REPLACE INTO industries VALUES ('t2', 'T2', NULL, 'INR', CURRENT_TIMESTAMP)",
            "ATTACH ':memory:' AS mem",
            "COPY observations TO 'out.csv'",
            "-- comment\nDROP TABLE observations",
            "/* c */ delete from observations",
            "WITH cte AS (SELECT 1) INSERT INTO industries SELECT 'x', 'X', NULL, 'INR', CURRENT_TIMESTAMP FROM cte",
            "SELECT 1; DROP TABLE observations",
            "SELECT 1; SELECT 2",
            r"SELECT E'escaped\''; DROP TABLE observations",
            "SELECT `id/*`; DROP TABLE observations; SELECT `*/` FROM observations",
        ]
        for sql in forbidden_queries:
            with pytest.raises(PermissionError):
                execute_readonly_sql(sql, db=db)

        df_escape_str = execute_readonly_sql(
            r"SELECT E'safe\'DROP\'' AS txt",
            db=db,
        )
        assert "DROP" in str(df_escape_str.iloc[0]["txt"])

        for empty_sql in ("", "   ", "-- only a comment\n/* block */"):
            with pytest.raises(ValueError):
                validate_readonly_sql(empty_sql)

    # Passing a writable QuantourDatabase handle to any sql_queries helper must raise PermissionError.
    with QuantourDatabase(db_path, read_only=False) as rw_db:
        with pytest.raises(PermissionError):
            execute_readonly_sql("SELECT 1", db=rw_db)
        with pytest.raises(PermissionError):
            query_valid_observations(db=rw_db)
        with pytest.raises(PermissionError):
            query_kpi_timeseries(db=rw_db)
        with pytest.raises(PermissionError):
            query_peer_benchmarks(db=rw_db)
        with pytest.raises(PermissionError):
            query_source_provenance(db=rw_db)
        with pytest.raises(PermissionError):
            query_comparable_peer_groups(db=rw_db)
        with pytest.raises(PermissionError):
            query_data_coverage_gaps(db=rw_db)
        with pytest.raises(PermissionError):
            query_observation_audit(db=rw_db)


def test_initialize_schema_idempotency_with_existing_data_and_views(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    db_path = tmp_path / "idempotent.duckdb"
    _seed_synthetic_db(
        db_path,
        sample_industry,
        sample_company,
        sample_period,
        sample_metrics,
        sample_source,
        obs_factory,
    )

    with QuantourDatabase(db_path) as db:
        before_counts = {
            view: int(db.query_df(f"SELECT COUNT(*) AS n FROM {view}").iloc[0]["n"])
            for view in (*PHASE2_VIEWS, *PHASE3_VIEWS)
        }
        # Re-run initialize_schema() on populated DB with all Phase 2 & 3 views present.
        db.initialize_schema()
        after_counts = {
            view: int(db.query_df(f"SELECT COUNT(*) AS n FROM {view}").iloc[0]["n"])
            for view in (*PHASE2_VIEWS, *PHASE3_VIEWS)
        }
        assert before_counts == after_counts
        assert int(db.query_df("SELECT COUNT(*) AS n FROM observations").iloc[0]["n"]) == 1

    # Also verify legacy Phase 1 observations schema (missing Phase 2 columns) upgrades cleanly.
    legacy_db_path = tmp_path / "legacy_phase1.duckdb"
    with QuantourDatabase(legacy_db_path) as db:
        db.conn.execute(
            """
            CREATE TABLE industries (
                industry_id VARCHAR PRIMARY KEY, industry_name VARCHAR NOT NULL,
                description VARCHAR, default_currency VARCHAR NOT NULL, created_at TIMESTAMP NOT NULL
            );
            CREATE TABLE companies (
                company_id VARCHAR PRIMARY KEY, industry_id VARCHAR NOT NULL,
                company_name VARCHAR NOT NULL, legal_entity_name VARCHAR NOT NULL,
                ticker VARCHAR, exchange VARCHAR, parent_company VARCHAR,
                reporting_fiscal_start_month INTEGER NOT NULL, default_reporting_scope VARCHAR NOT NULL
            );
            CREATE TABLE reporting_periods (
                period_id VARCHAR PRIMARY KEY, fiscal_period_code VARCHAR NOT NULL,
                fiscal_year VARCHAR NOT NULL, period_label VARCHAR NOT NULL,
                period_start_date DATE NOT NULL, period_end_date DATE NOT NULL, duration_days INTEGER NOT NULL
            );
            CREATE TABLE metrics (
                metric_id VARCHAR PRIMARY KEY, industry_id VARCHAR NOT NULL,
                metric_name VARCHAR NOT NULL, category VARCHAR NOT NULL,
                canonical_unit VARCHAR NOT NULL, aggregation_method VARCHAR NOT NULL,
                comparability_notes VARCHAR NOT NULL, expected_min DOUBLE, expected_max DOUBLE
            );
            CREATE TABLE sources (
                source_id VARCHAR PRIMARY KEY, industry_id VARCHAR NOT NULL,
                company_id VARCHAR, period_id VARCHAR NOT NULL, source_type VARCHAR NOT NULL,
                publisher VARCHAR NOT NULL, title VARCHAR NOT NULL, document_url VARCHAR,
                landing_page_url VARCHAR NOT NULL, publication_date DATE,
                expected_status VARCHAR NOT NULL, download_status VARCHAR NOT NULL,
                http_status INTEGER, local_path VARCHAR, sha256_checksum VARCHAR,
                file_size_bytes BIGINT, page_count INTEGER, downloaded_at TIMESTAMP, notes VARCHAR
            );
            CREATE TABLE observations (
                observation_id VARCHAR PRIMARY KEY, industry_id VARCHAR NOT NULL,
                company_id VARCHAR NOT NULL, period_id VARCHAR NOT NULL,
                metric_id VARCHAR NOT NULL, source_id VARCHAR NOT NULL,
                raw_value VARCHAR, raw_unit VARCHAR, canonical_value DOUBLE,
                canonical_unit VARCHAR NOT NULL, reporting_scope VARCHAR NOT NULL,
                scope_group VARCHAR NOT NULL, accounting_standard VARCHAR NOT NULL,
                extraction_method VARCHAR NOT NULL, source_page_number INTEGER,
                evidence_snippet VARCHAR, confidence_score DOUBLE NOT NULL,
                review_status VARCHAR NOT NULL, review_reason VARCHAR, ingested_at TIMESTAMP NOT NULL
            );
            """
        )
        db.initialize_schema()
        cols = {row[1] for row in db.conn.execute("PRAGMA table_info('observations')").fetchall()}
        assert {
            "null_reason_type",
            "transformation_factor",
            "transformation_note",
            "validation_status",
        }.issubset(cols)
        for view in (*PHASE2_VIEWS, *PHASE3_VIEWS):
            assert db.query_df(f"SELECT COUNT(*) AS n FROM {view}").iloc[0]["n"] == 0


def test_v_analytics_observations_enrichment_and_lineage() -> None:
    df = query_valid_observations(db_path=REPO_DB_PATH, industry_id="telecom")
    assert len(df) == 281
    assert set(df["validation_status"].unique()) == {"valid"}
    assert df["canonical_value"].isna().sum() == 0
    assert list(df["default_currency"].unique()) == ["INR"]

    period_seq_map = (
        df[["period_id", "period_seq"]]
        .drop_duplicates()
        .sort_values("period_seq")
        .set_index("period_id")["period_seq"]
        .to_dict()
    )
    assert period_seq_map == {
        "2025-Q2": 1,
        "2025-Q3": 2,
        "2025-Q4": 3,
        "2026-Q1": 4,
        "2026-Q2": 5,
        "2026-Q3": 6,
    }
    assert set(df["aggregation_method"].unique()) == {
        "flow_sum",
        "ratio",
        "point_in_time",
        "share_percent",
    }
    assert len(df["metric_id"].unique()) == 8
    assert df["sha256_checksum"].notna().all()
    for col in (
        "publication_date",
        "landing_page_url",
        "default_reporting_scope",
        "publisher",
        "metric_category",
        "duration_days",
        "fiscal_year",
    ):
        assert col in df.columns
        assert df[col].notna().all()


def test_v_kpi_timeseries_synthetic_gaps_zero_neg_and_rolling_4q(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    db_path = tmp_path / "timeseries_synth.duckdb"
    periods = _six_periods()
    extra_metric_zero = MetricSpec(
        "zero_metric", "telecom", "Zero Metric", "financial", "INR_CRORE", "flow_sum", "test", None, None
    )
    extra_metric_neg = MetricSpec(
        "neg_metric", "telecom", "Neg Metric", "financial", "INR_CRORE", "flow_sum", "test", None, None
    )
    gap_metric = MetricSpec(
        "gap_metric", "telecom", "Gap Metric", "financial", "INR_CRORE", "flow_sum", "test", None, None
    )
    metrics = [*sample_metrics, extra_metric_zero, extra_metric_neg, gap_metric]

    obs: list[ObservationRecord] = []
    # (a) Complete 6-quarter compounding series (+10% QoQ)
    complete_vals = [100.0, 110.0, 121.0, 133.1, 146.41, 161.051]
    for p, val in zip(periods, complete_vals):
        obs.append(
            obs_factory(
                observation_id=f"complete_{p.period_id}",
                period_id=p.period_id,
                metric_id="revenue",
                canonical_value=val,
                validation_status="valid",
            )
        )

    # (b) Gap series: present at Q2, Q3, 2026-Q1, 2026-Q3 (missing 2025-Q4 & 2026-Q2)
    for p, val in [
        (periods[0], 100.0),
        (periods[1], 120.0),
        (periods[3], 150.0),
        (periods[5], 180.0),
    ]:
        obs.append(
            obs_factory(
                observation_id=f"gap_{p.period_id}",
                period_id=p.period_id,
                metric_id="gap_metric",
                canonical_value=val,
                validation_status="valid",
            )
        )

    # (c) Zero base: 0.0 -> 50.0
    for p, val in [(periods[0], 0.0), (periods[1], 50.0)]:
        obs.append(
            obs_factory(
                observation_id=f"zero_{p.period_id}",
                period_id=p.period_id,
                metric_id="zero_metric",
                canonical_value=val,
                validation_status="valid",
            )
        )

    # (d) Negative base: -100.0 -> 50.0
    for p, val in [(periods[0], -100.0), (periods[1], 50.0)]:
        obs.append(
            obs_factory(
                observation_id=f"neg_{p.period_id}",
                period_id=p.period_id,
                metric_id="neg_metric",
                canonical_value=val,
                validation_status="valid",
            )
        )

    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([sample_industry])
        db.upsert_companies([sample_company])
        db.upsert_periods(periods)
        db.upsert_metrics(metrics)
        db.upsert_sources([sample_source])
        db.upsert_observations(obs)

    # (a) Complete series
    comp = query_kpi_timeseries(db_path=db_path, metric_id="revenue").set_index("period_id")
    assert len(comp) == 6
    assert bool(comp.loc["2025-Q2", "qoq_is_adjacent"]) is False
    assert pd.isna(comp.loc["2025-Q2", "qoq_pct"])
    for pid in ("2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"):
        assert bool(comp.loc[pid, "qoq_is_adjacent"]) is True
        assert comp.loc[pid, "qoq_pct"] == pytest.approx(10.0)
    assert comp.loc["2025-Q2", "rolling_4q_avg"] != comp.loc["2025-Q2", "rolling_4q_avg"]
    assert comp.loc["2025-Q4", "rolling_4q_avg"] != comp.loc["2025-Q4", "rolling_4q_avg"]
    assert comp.loc["2026-Q1", "rolling_4q_avg"] == pytest.approx((100.0 + 110.0 + 121.0 + 133.1) / 4.0)
    assert bool(comp.loc["2026-Q2", "yoy_is_adjacent"]) is True
    assert comp.loc["2026-Q2", "yoy_pct"] == pytest.approx(46.41)
    assert comp.loc["2025-Q2", "indexed_value"] == pytest.approx(100.0)
    assert comp.loc["2026-Q3", "indexed_value"] == pytest.approx(161.051)

    # (b) Gap series
    gap = query_kpi_timeseries(db_path=db_path, metric_id="gap_metric").set_index("period_id")
    assert bool(gap.loc["2026-Q1", "qoq_is_adjacent"]) is False
    assert pd.isna(gap.loc["2026-Q1", "qoq_pct"])
    assert pd.isna(gap.loc["2026-Q1", "rolling_4q_avg"])
    assert bool(gap.loc["2026-Q3", "qoq_is_adjacent"]) is False
    assert pd.isna(gap.loc["2026-Q3", "qoq_pct"])
    assert pd.isna(gap.loc["2026-Q3", "rolling_4q_avg"])
    assert bool(gap.loc["2026-Q3", "yoy_is_adjacent"]) is True
    assert gap.loc["2026-Q3", "prev_4q_period_id"] == "2025-Q3"
    assert gap.loc["2026-Q3", "prev_4q_value"] == pytest.approx(120.0)
    assert gap.loc["2026-Q3", "yoy_pct"] == pytest.approx(50.0)

    # (c) Zero base
    zero = query_kpi_timeseries(db_path=db_path, metric_id="zero_metric").set_index("period_id")
    assert bool(zero.loc["2025-Q3", "qoq_is_adjacent"]) is True
    assert zero.loc["2025-Q3", "qoq_diff"] == pytest.approx(50.0)
    assert pd.isna(zero.loc["2025-Q3", "qoq_pct"])
    assert pd.isna(zero.loc["2025-Q2", "indexed_value"])
    assert pd.isna(zero.loc["2025-Q3", "indexed_value"])

    # (d) Negative base
    neg = query_kpi_timeseries(db_path=db_path, metric_id="neg_metric").set_index("period_id")
    assert bool(neg.loc["2025-Q3", "qoq_is_adjacent"]) is True
    assert neg.loc["2025-Q3", "qoq_diff"] == pytest.approx(150.0)
    assert pd.isna(neg.loc["2025-Q3", "qoq_pct"])
    assert pd.isna(neg.loc["2025-Q2", "indexed_value"])
    assert pd.isna(neg.loc["2025-Q3", "indexed_value"])


def test_v_kpi_timeseries_backfilled_series() -> None:
    with open_analytics_db(REPO_DB_PATH) as db:
        jio_margin = query_kpi_timeseries(
            db=db,
            company_id="jio",
            reporting_scope="rjil_standalone",
            metric_id="ebitda_margin",
        ).set_index("period_id")
        assert list(jio_margin.index) == ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"]
        assert bool(jio_margin.loc["2026-Q3", "qoq_is_adjacent"]) is True
        assert jio_margin.loc["2026-Q3", "qoq_pct"] == pytest.approx((58.1 / 57.26 - 1) * 100)
        assert jio_margin.loc["2026-Q3", "rolling_4q_avg"] == pytest.approx((56.21 + 56.23 + 57.26 + 58.1) / 4)
        assert bool(jio_margin.loc["2026-Q3", "yoy_is_adjacent"]) is True
        assert jio_margin.loc["2026-Q3", "prev_4q_period_id"] == "2025-Q3"
        assert jio_margin.loc["2026-Q3", "prev_4q_value"] == pytest.approx(56.1)
        assert jio_margin.loc["2026-Q3", "yoy_pct"] == pytest.approx((58.1 - 56.1) / 56.1 * 100.0)

        vi_capex = query_kpi_timeseries(
            db=db,
            company_id="vi",
            reporting_scope="consolidated_india",
            metric_id="capex",
        ).set_index("period_id")
        assert len(vi_capex) == 6
        assert vi_capex.loc["2026-Q1", "rolling_4q_avg"] == pytest.approx(2184.0)
        assert bool(vi_capex.loc["2026-Q3", "qoq_is_adjacent"]) is True
        assert vi_capex.loc["2026-Q3", "qoq_pct"] == pytest.approx((3946 / 1930 - 1) * 100)
        assert vi_capex.loc["2026-Q3", "rolling_4q_avg"] == pytest.approx((2252 + 2294 + 1930 + 3946) / 4)
        assert bool(vi_capex.loc["2026-Q3", "yoy_is_adjacent"]) is True
        assert vi_capex.loc["2026-Q3", "prev_4q_period_id"] == "2025-Q3"
        assert vi_capex.loc["2026-Q3", "prev_4q_value"] == pytest.approx(1750.0)

        airtel_rev = query_kpi_timeseries(
            db=db,
            company_id="airtel",
            reporting_scope="india_mobile",
            metric_id="revenue",
        ).set_index("period_id")
        assert len(airtel_rev) == 6
        assert airtel_rev.loc["2026-Q2", "yoy_pct"] > 0
        assert airtel_rev.loc["2026-Q3", "yoy_pct"] > 0
        assert pd.isna(airtel_rev.loc["2025-Q4", "rolling_4q_avg"])
        assert airtel_rev.loc["2026-Q1", "rolling_4q_avg"] > 0
        assert airtel_rev.loc["2026-Q3", "rolling_4q_avg"] > 0
        assert airtel_rev.loc["2026-Q3", "indexed_value"] == pytest.approx(
            30943.1 / 27396.6 * 100.0
        )


def test_v_peer_benchmarks_ties_and_scope_unit_isolation(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    db_path = tmp_path / "peer_synth.duckdb"
    companies = [
        CompanySpec("c1", "telecom", "Co 1", "Co 1 Ltd", None, None, None, 4, "india_mobile"),
        CompanySpec("c2", "telecom", "Co 2", "Co 2 Ltd", None, None, None, 4, "rjil_standalone"),
        CompanySpec("c3", "telecom", "Co 3", "Co 3 Ltd", None, None, None, 4, "consolidated_india"),
        CompanySpec("c4", "telecom", "Co 4", "Co 4 Ltd", None, None, None, 4, "consolidated_group"),
    ]
    peer_source = SourceSpec(
        source_id=sample_source.source_id,
        industry_id=sample_source.industry_id,
        company_id="c1",
        period_id=sample_source.period_id,
        source_type=sample_source.source_type,
        publisher=sample_source.publisher,
        title=sample_source.title,
        document_url=sample_source.document_url,
        landing_page_url=sample_source.landing_page_url,
        publication_date=sample_source.publication_date,
        local_relative_path=sample_source.local_relative_path,
    )
    obs = [
        obs_factory(
            observation_id="o1",
            company_id="c1",
            reporting_scope="india_mobile",
            scope_group="india_operator_reported",
            canonical_value=200.0,
            validation_status="valid",
        ),
        obs_factory(
            observation_id="o2",
            company_id="c2",
            reporting_scope="rjil_standalone",
            scope_group="india_operator_reported",
            canonical_value=200.0,
            validation_status="valid",
        ),
        obs_factory(
            observation_id="o3",
            company_id="c3",
            reporting_scope="consolidated_india",
            scope_group="india_operator_reported",
            canonical_value=100.0,
            validation_status="valid",
        ),
        obs_factory(
            observation_id="o4_other_scope",
            company_id="c4",
            reporting_scope="consolidated_group",
            scope_group="airtel_consolidated_group",
            canonical_value=999.0,
            validation_status="valid",
        ),
    ]
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([sample_industry])
        db.upsert_companies(companies)
        db.upsert_periods([sample_period])
        db.upsert_metrics(sample_metrics)
        db.upsert_sources([peer_source])
        db.upsert_observations(obs)

    peers = query_peer_benchmarks(
        db_path=db_path, scope_group="india_operator_reported", metric_id="revenue"
    ).set_index("company_id")
    assert len(peers) == 3
    assert set(peers["peer_count"]) == {3}
    assert int(peers.loc["c1", "peer_rank"]) == 1
    assert int(peers.loc["c2", "peer_rank"]) == 1
    assert int(peers.loc["c3", "peer_rank"]) == 3
    assert int(peers.loc["c1", "peer_dense_rank"]) == 1
    assert int(peers.loc["c2", "peer_dense_rank"]) == 1
    assert int(peers.loc["c3", "peer_dense_rank"]) == 2
    assert peers.loc["c1", "peer_mean"] == pytest.approx(500.0 / 3.0)
    assert peers.loc["c1", "delta_vs_peer_mean"] == pytest.approx(100.0 / 3.0)
    assert peers.loc["c3", "delta_vs_peer_mean"] == pytest.approx(-200.0 / 3.0)

    # Real DB peer benchmarks
    with open_analytics_db(REPO_DB_PATH) as db:
        rev = query_peer_benchmarks(
            db=db,
            industry_id="telecom",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            metric_id="revenue",
        ).set_index("company_id")
        assert list(rev["peer_count"].unique()) == [3]
        assert int(rev.loc["jio", "peer_rank"]) == 1
        assert int(rev.loc["airtel", "peer_rank"]) == 2
        assert int(rev.loc["vi", "peer_rank"]) == 3
        assert rev.loc["jio", "peer_mean"] == pytest.approx((35307.0 + 30943.1 + 11884.0) / 3.0)

        arpu = query_peer_benchmarks(
            db=db,
            industry_id="telecom",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            metric_id="arpu",
        ).set_index("company_id")
        assert list(arpu["peer_count"].unique()) == [2]
        assert int(arpu.loc["airtel", "peer_rank"]) == 1
        assert int(arpu.loc["vi", "peer_rank"]) == 2
        assert arpu.loc["airtel", "peer_mean"] == pytest.approx(234.5)


def test_v_source_provenance_comparable_peer_groups_and_coverage_gaps() -> None:
    with open_analytics_db(REPO_DB_PATH) as db:
        prov = query_source_provenance(db=db, industry_id="telecom").set_index("source_id")
        assert len(prov) == 29
        assert int(prov["valid_count"].sum()) == 281
        assert int(prov["quarantined_count"].sum()) == 15
        assert int(prov["missing_count"].sum()) == 12
        assert (
            int(prov.loc["trai_qpir_2026_q3", "valid_count"]),
            int(prov.loc["trai_qpir_2026_q3", "quarantined_count"]),
            int(prov.loc["trai_qpir_2026_q3", "missing_count"]),
            prov.loc["trai_qpir_2026_q3", "download_status"],
        ) == (21, 0, 0, "cached")
        assert (
            int(prov.loc["trai_sub_pr_2026_q3", "valid_count"]),
            int(prov.loc["trai_sub_pr_2026_q3", "quarantined_count"]),
            int(prov.loc["trai_sub_pr_2026_q3", "missing_count"]),
        ) == (0, 6, 0)
        assert (
            int(prov.loc["vi_bse_fin_2026_q2", "valid_count"]),
            int(prov.loc["vi_bse_fin_2026_q2", "quarantined_count"]),
            int(prov.loc["vi_bse_fin_2026_q2", "missing_count"]),
        ) == (0, 0, 0)
        assert (
            int(prov.loc["vi_qr_2025_q4", "valid_count"]),
            int(prov.loc["vi_qr_2025_q4", "quarantined_count"]),
            int(prov.loc["vi_qr_2025_q4", "missing_count"]),
        ) == (5, 2, 0)

        cpg = query_comparable_peer_groups(db=db, industry_id="telecom")
        assert len(cpg) == 48
        distinct_groups = cpg[["scope_group", "metric_id", "canonical_unit"]].drop_duplicates()
        assert len(distinct_groups) == 25
        india_rep = cpg[cpg["scope_group"] == "india_operator_reported"].set_index(
            ["metric_id", "company_id"]
        )
        for m in ("revenue", "ebitda", "ebitda_margin"):
            assert int(india_rep.loc[(m, "airtel"), "peer_group_company_count"]) == 3
        for m in ("arpu", "subscribers", "capex"):
            assert int(india_rep.loc[(m, "airtel"), "peer_group_company_count"]) == 2
        for sg in ("airtel_consolidated_group", "jpl_digital_consolidated", "pre_indas116_cash"):
            assert set(cpg[cpg["scope_group"] == sg]["peer_group_company_count"]) == {1}

        multi_peer = query_comparable_peer_groups(
            db=db, industry_id="telecom", min_peer_companies=2, min_valid_periods=6
        )
        assert (multi_peer["peer_group_company_count"] >= 2).all()
        assert (multi_peer["valid_periods_count"] >= 6).all()

        gaps = query_data_coverage_gaps(db=db, industry_id="telecom")
        assert len(gaps) == 318
        key_cols = ["company_id", "reporting_scope", "scope_group", "period_id", "metric_id"]
        assert gaps.duplicated(subset=key_cols).sum() == 0
        assert gaps["coverage_status"].value_counts().to_dict() == {
            "valid": 281,
            "unrecorded_gap": 18,
            "missing_unknown_not_disclosed": 6,
            "quarantined": 7,
            "missing_not_applicable": 6,
        }

        idx = gaps.set_index(key_cols)
        for m in ("ebitda", "ebitda_margin"):
            row = idx.loc[("vi", "consolidated_india", "india_operator_reported", "2025-Q4", m)]
            assert row["coverage_status"] == "valid"
            assert int(row["quarantined_count"]) == 1
        assert (
            idx.loc[
                ("airtel", "consolidated_group", "airtel_consolidated_group", "2025-Q2", "arpu"),
                "coverage_status",
            ]
            == "missing_not_applicable"
        )
        assert (
            idx.loc[
                ("jio", "digital_services_jpl", "jpl_digital_consolidated", "2025-Q2", "capex"),
                "coverage_status",
            ]
            == "missing_unknown_not_disclosed"
        )
        assert (
            idx.loc[
                ("vi", "consolidated_india", "india_operator_reported", "2026-Q2", "capex"),
                "coverage_status",
            ]
            == "valid"
        )
        for q in ("2025-Q4", "2026-Q1", "2026-Q2"):
            assert (
                idx.loc[
                    ("jio", "rjil_standalone", "india_operator_reported", q, "ebitda_margin"),
                    "coverage_status",
                ]
                == "valid"
            )
        for q, status in (("2025-Q4", "quarantined"), ("2026-Q3", "valid")):
            assert (
                idx.loc[
                    ("airtel", "trai_wireless_total", "trai_regulatory_wireless", q, "market_share"),
                    "coverage_status",
                ]
                == status
            )

        only_gaps = query_data_coverage_gaps(db=db, industry_id="telecom", only_gaps=True)
        assert len(only_gaps) == 37
        assert "valid" not in set(only_gaps["coverage_status"])

        audit = query_observation_audit(
            db=db, industry_id="telecom", validation_status="quarantined"
        )
        assert len(audit) == 15


def test_generate_data_quality_report_runs_with_concurrent_readonly_connection(
    tmp_path: Path,
) -> None:
    adapter = get_adapter("telecom")
    report_path = tmp_path / "dq_report.md"

    with open_analytics_db(REPO_DB_PATH) as analytics_db:
        out = generate_data_quality_report(
            REPO_DB_PATH,
            report_path,
            companies=[c.company_id for c in adapter.get_companies()],
            periods=[p.period_id for p in adapter.get_periods()],
            metrics=[m.metric_id for m in adapter.get_metrics()],
        )
        assert out == report_path
        text = report_path.read_text(encoding="utf-8")
        assert "**Total Observations Stored** | 308" in text
        assert "**Valid Observations (`validation_status='valid'`)** | 281" in text
        assert "**Quarantined / Unresolved (`validation_status='quarantined'`)** | 15" in text
        assert "**Missing / N/A (`validation_status='missing'`)** | 12" in text

        # Existing read-only analytics handle must remain functional.
        assert len(query_valid_observations(db=analytics_db, industry_id="telecom")) == 281


def test_ingest_offline_cli_idempotency_preserves_counts_and_views(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_data = tmp_path / "data"
    tmp_docs = tmp_path / "docs"
    (tmp_data / "raw").mkdir(parents=True)
    (tmp_data / "raw" / "telecom").symlink_to(REPO_ROOT / "data" / "raw" / "telecom")

    staging_telecom = tmp_data / "staging" / "telecom"
    staging_telecom.mkdir(parents=True)
    for json_file in (REPO_ROOT / "data" / "staging" / "telecom").glob("*.json"):
        (staging_telecom / json_file.name).symlink_to(json_file)

    monkeypatch.chdir(REPO_ROOT)

    argv = [
        "ingest",
        "--industry",
        "telecom",
        "--offline",
        "--data-dir",
        str(tmp_data),
        "--docs-dir",
        str(tmp_docs),
    ]
    assert cli.main(argv) == 0

    tmp_db = tmp_data / "processed" / "quantour.duckdb"
    assert DEFAULT_DB_PATH.resolve() == REPO_DB_PATH.resolve()

    def _snapshot() -> tuple[dict[str, int], dict[str, str]]:
        with open_analytics_db(tmp_db) as db:
            counts = {
                "sources": int(db.query_df("SELECT COUNT(*) AS n FROM sources").iloc[0]["n"]),
                "observations": int(db.query_df("SELECT COUNT(*) AS n FROM observations").iloc[0]["n"]),
                "validation_issues": int(db.query_df("SELECT COUNT(*) AS n FROM validation_issues").iloc[0]["n"]),
                "error_issues": int(
                    db.query_df("SELECT COUNT(*) AS n FROM validation_issues WHERE severity = 'ERROR'").iloc[0]["n"]
                ),
            }
            for view in (*PHASE2_VIEWS, *PHASE3_VIEWS):
                counts[view] = int(db.query_df(f"SELECT COUNT(*) AS n FROM {view}").iloc[0]["n"])
            prov = query_source_provenance(db=db, industry_id="telecom")
            checksums = (
                prov[prov["download_status"] == "cached"]
                .set_index("source_id")["sha256_checksum"]
                .to_dict()
            )
            return counts, checksums

    run1_counts, run1_checksums = _snapshot()
    assert run1_counts == {
        "sources": 29,
        "observations": 308,
        "validation_issues": 28,
        "error_issues": 0,
        "v_observation_audit": 308,
        "v_valid_observations": 281,
        "v_quarantined_observations": 15,
        "v_missing_observations": 12,
        "v_source_coverage": 29,
        "v_analytics_observations": 281,
        "v_kpi_timeseries": 281,
        "v_peer_benchmarks": 281,
        "v_source_provenance": 29,
        "v_comparable_peer_groups": 48,
        "v_data_coverage_gaps": 318,
    }
    assert len(run1_checksums) == 29

    # Run a second time on the already-populated DB.
    assert cli.main(argv) == 0
    run2_counts, run2_checksums = _snapshot()
    assert run2_counts == run1_counts
    assert run2_checksums == run1_checksums

    with open_analytics_db(REPO_DB_PATH) as repo_db:
        repo_prov = query_source_provenance(db=repo_db, industry_id="telecom")
        repo_checksums = (
            repo_prov[repo_prov["download_status"] == "cached"]
            .set_index("source_id")["sha256_checksum"]
            .to_dict()
        )
    assert run2_checksums == repo_checksums


def test_validate_readonly_sql_blocks_escape_strings_backticks_and_parser_differentials(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    db_path = tmp_path / "hardened.duckdb"
    _seed_synthetic_db(
        db_path,
        sample_industry,
        sample_company,
        sample_period,
        sample_metrics,
        sample_source,
        obs_factory,
    )

    pwn_csv = tmp_path / "pwn_escape.csv"
    bt_csv = tmp_path / "pwn_backtick.csv"

    exploit_payloads = [
        # E'...' / e'...' escape string desynchronization payloads
        rf"SELECT E'\''; COPY (SELECT 'secret' AS k, 123 AS v) TO '{pwn_csv}'; -- '",
        rf"SELECT e'\''; COPY (SELECT 'secret' AS k, 123 AS v) TO '{pwn_csv}'; -- '",
        r"SELECT E'\''; CREATE TEMP TABLE evil_tbl(x INT); INSERT INTO evil_tbl VALUES (42); -- '",
        r"SELECT e'\''; CREATE TEMP TABLE evil_tbl(x INT); SELECT e'\''",
        r"SELECT E'\''; SET threads = 2; -- '",
        r"SELECT E'\''; PRAGMA database_list; -- '",
        r"SELECT E'\''; SELECT industry_id FROM industries; -- '",
        # Backtick-quoted identifier desynchronization payloads
        f"SELECT 1 AS `x'`; COPY (SELECT 42 AS pwned) TO '{bt_csv}'; -- '",
        "SELECT 1 AS `x'`; CREATE TEMP TABLE bt_evil(x INT); -- '",
        "SELECT 1 AS `x'`; PRAGMA database_list; -- '",
    ]

    with open_analytics_db(db_path) as ro_db:
        for payload in exploit_payloads:
            with pytest.raises(PermissionError):
                validate_readonly_sql(payload)
            with pytest.raises(PermissionError):
                execute_readonly_sql(payload, db=ro_db)
            with pytest.raises(PermissionError):
                ro_db.execute(payload)

        assert not pwn_csv.exists()
        assert not bt_csv.exists()
        with pytest.raises(duckdb.CatalogException):
            ro_db.execute("SELECT * FROM evil_tbl")
        with pytest.raises(duckdb.CatalogException):
            ro_db.execute("SELECT * FROM bt_evil")

        # Legitimate C-escape strings, typed literals ending in E, backtick identifiers, and dollar quotes
        assert execute_readonly_sql(r"SELECT E'it\'s fine' AS s", db=ro_db).iloc[0]["s"] == "it's fine"
        assert execute_readonly_sql(r"SELECT E'a\'; b' AS s", db=ro_db).iloc[0]["s"] == "a'; b"
        assert execute_readonly_sql(r"SELECT E'\\\'test' AS s", db=ro_db).iloc[0]["s"] == r"\'test"
        assert execute_readonly_sql("SELECT e'a''b' AS s", db=ro_db).iloc[0]["s"] == "a'b"
        assert str(execute_readonly_sql("SELECT DATE'2025-01-01' AS d", db=ro_db).iloc[0]["d"])[:10] == "2025-01-01"

        df_bt_semi = execute_readonly_sql("SELECT 1 AS `a;b`", db=ro_db)
        assert list(df_bt_semi.columns) == ["a;b"]
        assert int(df_bt_semi.iloc[0]["a;b"]) == 1

        df_bt_esc = execute_readonly_sql("SELECT 1 AS `a``b`", db=ro_db)
        assert list(df_bt_esc.columns) == ["a`b"]
        assert int(df_bt_esc.iloc[0]["a`b"]) == 1

        assert (
            execute_readonly_sql("SELECT $$a; DROP TABLE industries;$$ AS txt", db=ro_db).iloc[0]["txt"]
            == "a; DROP TABLE industries;"
        )
        assert (
            execute_readonly_sql("SELECT $tag$SELECT; INSERT; $$ $tag$ AS txt", db=ro_db).iloc[0]["txt"]
            == "SELECT; INSERT; $$ "
        )

        # Malformed literals/syntax must raise ValueError cleanly (including $1$ not treated as valid tag)
        for invalid_sql in (
            r"SELECT E'\\",
            r"SELECT E'\'",
            "SELECT E'\\'",
            "SELECT 1 AS `unterminated",
            "SELECT $1$hello$1$",
            "SELECT FROM",
        ):
            with pytest.raises(ValueError):
                validate_readonly_sql(invalid_sql)

        # Explicit trailing backslash at EOF inside E'...'
        with pytest.raises(ValueError):
            validate_readonly_sql("SELECT E'\\")


def test_v_data_coverage_gaps_deterministic_review_reasons_and_scope_group_isolation(
    tmp_path: Path,
    sample_industry: IndustrySpec,
    sample_company: CompanySpec,
    sample_period: PeriodSpec,
    sample_metrics: list[MetricSpec],
    sample_source: SourceSpec,
    obs_factory,
) -> None:
    # 1. Verify deterministic lexicographical review_reasons on real DB
    with open_analytics_db(REPO_DB_PATH) as db:
        gaps = query_data_coverage_gaps(
            db=db,
            industry_id="telecom",
            company_id="vi",
            period_id="2025-Q4",
        )
        rep = gaps[
            (gaps["reporting_scope"] == "consolidated_india")
            & (gaps["scope_group"] == "india_operator_reported")
            & (gaps["metric_id"].isin(["ebitda", "ebitda_margin"]))
        ].set_index("metric_id")
        for metric_id in ("ebitda", "ebitda_margin"):
            reasons_str = rep.loc[metric_id, "review_reasons"]
            assert isinstance(reasons_str, str)
            parts = reasons_str.split("; ")
            assert any(p.startswith("Comparative Q3FY26") for p in parts)
            assert any(p.startswith("Superseded by authoritative") for p in parts)
            # Both rows must start with Comparative... before Superseded...
            assert reasons_str.index("Comparative Q3FY26") < reasons_str.index("Superseded by authoritative")

    # 2. Verify synthetic multi-reason determinism and observed_series scope_group isolation
    db_path = tmp_path / "gaps_isolation.duckdb"
    obs = [
        obs_factory(
            observation_id="obs_z",
            reporting_scope="shared_scope",
            scope_group="group_a",
            metric_id="revenue",
            validation_status="quarantined",
            review_status="quarantined",
            review_reason="zeta_reason",
        ),
        obs_factory(
            observation_id="obs_a",
            reporting_scope="shared_scope",
            scope_group="group_a",
            metric_id="revenue",
            validation_status="valid",
            review_status="verified",
            review_reason="alpha_reason",
        ),
        obs_factory(
            observation_id="obs_z_dup",
            reporting_scope="shared_scope",
            scope_group="group_a",
            metric_id="revenue",
            validation_status="quarantined",
            review_status="quarantined",
            review_reason="zeta_reason",
        ),
        # Same reporting_scope name in a distinct scope_group, only observing ebitda_margin (not revenue)
        obs_factory(
            observation_id="obs_b_margin",
            reporting_scope="shared_scope",
            scope_group="group_b",
            metric_id="ebitda_margin",
            canonical_unit="PERCENT",
            raw_unit="PERCENT",
            canonical_value=50.0,
            validation_status="valid",
            review_status="verified",
            review_reason="",
        ),
        # Put revenue into scope_metrics for group_b via a separate scope so group_b x revenue exists in grid
        obs_factory(
            observation_id="obs_b_other_rev",
            reporting_scope="other_scope_in_b",
            scope_group="group_b",
            metric_id="revenue",
            validation_status="valid",
            review_status="verified",
            review_reason=None,
        ),
    ]
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([sample_industry])
        db.upsert_companies([sample_company])
        db.upsert_periods([sample_period])
        db.upsert_metrics(sample_metrics)
        db.upsert_sources([sample_source])
        db.upsert_observations(obs)

    synth_gaps = query_data_coverage_gaps(db_path=db_path).set_index(
        ["reporting_scope", "scope_group", "metric_id"]
    )
    row_a = synth_gaps.loc[("shared_scope", "group_a", "revenue")]
    assert row_a["review_reasons"] == "alpha_reason; zeta_reason"
    assert bool(row_a["is_series_observed"]) is True

    # Even though ("shared_scope", "revenue") was observed in group_a, group_b did NOT observe it!
    row_b = synth_gaps.loc[("shared_scope", "group_b", "revenue")]
    assert bool(row_b["is_series_observed"]) is False
    assert row_b["coverage_status"] == "unrecorded_gap"

