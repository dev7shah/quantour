"""End-to-end Phase 3 cross-layer verification suite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantour.analytics import (
    ComparabilityError,
    compute_cagr,
    compute_growth_rates,
    compute_peer_ranking,
    compute_time_aggregate,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    execute_readonly_sql,
    open_analytics_db,
    query_kpi_timeseries,
    query_peer_benchmarks,
)
from quantour.industries.telecom.analytics import (
    compute_hhi_concentration,
    decompose_revenue_growth,
)
from quantour.intelligence import generate_telecom_insights

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


def test_e2e_sql_views_and_python_engine_agree_on_qoq_yoy_and_ranks() -> None:
    sql_ts = query_kpi_timeseries(
        db_path=REPO_DB,
        industry_id="telecom",
        company_id="vi",
        reporting_scope="consolidated_india",
        metric_id="capex",
    ).set_index("period_id")
    py_ts = {
        r.period: r
        for r in compute_growth_rates(
            metric_id="capex",
            db_path=REPO_DB,
            industry_id="telecom",
            company_id="vi",
            reporting_scope="consolidated_india",
        )
    }

    # Verify SQL and Python both suppress 2025-Q2 QoQ (no 2025-Q1 baseline) while agreeing on backfilled 2026-Q3 QoQ and YoY
    assert pd_isna(sql_ts.loc["2025-Q2", "qoq_pct"])
    assert py_ts["2025-Q2"].qoq_pct is None
    assert float(sql_ts.loc["2026-Q3", "qoq_pct"]) == pytest.approx(py_ts["2026-Q3"].qoq_pct, abs=1e-6)
    assert float(sql_ts.loc["2026-Q3", "qoq_pct"]) == pytest.approx(104.4559585492228, abs=1e-4)
    assert float(sql_ts.loc["2026-Q3", "yoy_pct"]) == pytest.approx(py_ts["2026-Q3"].yoy_pct, abs=1e-6)

    # Verify peer ranking agreement between v_peer_benchmarks SQL view and Python engine
    sql_rank = query_peer_benchmarks(
        db_path=REPO_DB,
        industry_id="telecom",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        metric_id="ebitda_margin",
    ).set_index("company_id")
    py_rank = {
        r.company_id: r
        for r in compute_peer_ranking(
            metric_id="ebitda_margin",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db_path=REPO_DB,
            industry_id="telecom",
        )
    }
    for comp in ("airtel", "jio", "vi"):
        assert int(sql_rank.loc[comp, "peer_rank"]) == py_rank[comp].rank
        assert float(sql_rank.loc[comp, "peer_mean"]) == pytest.approx(py_rank[comp].peer_mean, abs=1e-6)


def pd_isna(val: object) -> bool:
    import pandas as pd

    return bool(pd.isna(val))


def test_e2e_readonly_db_non_mutation_and_schema_isolation() -> None:
    before_bytes = REPO_DB.read_bytes()
    with open_analytics_db(REPO_DB) as ro_db:
        # Read-only queries succeed cleanly
        res = execute_readonly_sql(
            "SELECT COUNT(*) AS valid_n FROM v_analytics_observations WHERE industry_id = 'telecom'",
            db=ro_db,
        )
        assert int(res.iloc[0]["valid_n"]) == 281

        # Scope/additivity/CAGR/HHI/Decomposition invariants end-to-end
        with pytest.raises(ComparabilityError):
            compute_time_aggregate(company_id="airtel", metric_id="ebitda_margin", db=ro_db)
        assert compute_cagr(
            company_id="airtel", metric_id="revenue", reporting_scope="india_mobile", db=ro_db
        ).status == "insufficient_data"
        hhi_by_period = {h.period: h for h in compute_hhi_concentration(db=ro_db)}
        assert hhi_by_period["2025-Q4"].status == "insufficient_data"
        assert hhi_by_period["2026-Q3"].status == "ok"
        assert hhi_by_period["2026-Q3"].hhi_lower_bound == pytest.approx(3248.67, abs=1e-2)
        assert (
            decompose_revenue_growth(
                company_id="jio",
                reporting_scope="rjil_standalone",
                start_period_id="2025-Q2",
                end_period_id="2026-Q3",
                db=ro_db,
            ).status
            == "insufficient_data"
        )
        insights = generate_telecom_insights(db=ro_db)
        assert len(insights) >= 5
        json.dumps([i.to_dict() for i in insights])

    # Confirm DuckDB file bytes on disk remain bit-for-bit untouched by read-only operations
    after_bytes = REPO_DB.read_bytes()
    assert after_bytes == before_bytes
