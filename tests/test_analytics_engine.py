"""Tests for Quantour Phase 3 generic industry-agnostic analytics engine & guards."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import typing

import numpy as np
import pandas as pd
import pytest

import quantour.analytics as analytics_pkg
from quantour.analytics import (
    AnomalyDetectionResult,
    ComparabilityError,
    DiagnosticMessage,
    HHIResult,
    TelecomDecompositionResult,
    check_period_adjacency,
    compare_entities,
    compare_historical_periods,
    compare_periods,
    compute_absolute_and_pp_change,
    compute_cagr,
    compute_change_metrics,
    compute_growth_rates,
    compute_growth_series,
    compute_indexed_trend,
    compute_moving_average,
    compute_peer_aggregate,
    compute_peer_aggregates,
    compute_peer_ranking,
    compute_period_change,
    compute_time_aggregate,
    detect_metric_anomalies,
    detect_significant_changes,
    enforce_aggregation_rule,
    extract_source_references,
    get_comparable_scopes,
    get_coverage_diagnostics,
    get_kpi_summary,
    get_peer_benchmark_summary,
    safe_pct_change,
    source_refs_from_df,
    validate_comparability,
)
from quantour.core.database import QuantourDatabase
from quantour.core.models import (
    CompanySpec,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)
from quantour.core.sql_queries import open_analytics_db

REPO_DB = Path(__file__).resolve().parents[1] / "data" / "processed" / "quantour.duckdb"


def _row(
    company_id: str,
    period_id: str,
    metric_id: str,
    value: float,
    *,
    unit: str = "INR_CRORE",
    currency: str = "INR",
    scope: str = "core_bank",
    scope_group: str = "bank_peer",
    agg: str = "flow_sum",
    source_id: str | None = None,
) -> dict[str, object]:
    return {
        "company_id": company_id,
        "company_name": company_id.upper(),
        "period_id": period_id,
        "metric_id": metric_id,
        "canonical_value": value,
        "canonical_unit": unit,
        "default_currency": currency,
        "reporting_scope": scope,
        "scope_group": scope_group,
        "aggregation_method": agg,
        "validation_status": "valid",
        "source_id": source_id or f"src_{company_id}_{period_id}",
        "source_title": f"{company_id} filing {period_id}",
        "publisher": company_id.upper(),
        "source_page_number": 4,
        "document_url": f"https://example.com/{company_id}_{period_id}.pdf",
        "sha256_checksum": "a" * 64,
        "evidence_snippet": f"{metric_id}={value}",
    }


def test_growth_rates_zero_denominator_negative_base_and_calendar_gaps() -> None:
    df = pd.DataFrame(
        [
            _row("firm_a", "2025-Q1", "ebit", 0.0),
            _row("firm_a", "2025-Q2", "ebit", -50.0),
            _row("firm_a", "2025-Q3", "ebit", 100.0),
            # Skip 2025-Q4 intentionally -> 2026-Q1 has no QoQ neighbor
            _row("firm_a", "2026-Q1", "ebit", 120.0),
        ]
    )
    rows = {r.period: r for r in compute_growth_rates(metric_id="ebit", observations_df=df)}

    assert rows["2025-Q2"].qoq_abs_change == pytest.approx(-50.0)
    assert rows["2025-Q2"].qoq_pct is None
    assert any(d.code == "ZERO_DENOMINATOR" for d in rows["2025-Q2"].diagnostics)

    assert rows["2025-Q3"].qoq_abs_change == pytest.approx(150.0)
    assert rows["2025-Q3"].qoq_pct is None
    assert any(d.code == "NEGATIVE_BASE" for d in rows["2025-Q3"].diagnostics)

    assert rows["2026-Q1"].qoq_abs_change is None
    assert rows["2026-Q1"].qoq_pct is None
    assert any(d.code == "NON_ADJACENT_PERIOD" for d in rows["2026-Q1"].diagnostics)
    assert rows["2026-Q1"].prev_4q_period == "2025-Q1"
    assert rows["2026-Q1"].yoy_abs_change == pytest.approx(120.0)
    assert any(d.code == "ZERO_DENOMINATOR" for d in rows["2026-Q1"].diagnostics)


def test_percentage_point_and_bps_changes() -> None:
    df = pd.DataFrame(
        [
            _row("bank_a", "2025-Q2", "nim", 3.5, unit="PERCENT", agg="ratio"),
            _row("bank_a", "2025-Q3", "nim", 3.85, unit="PERCENT", agg="ratio"),
        ]
    )
    comp = compute_absolute_and_pp_change(
        company_id="bank_a",
        metric_id="nim",
        start_period_id="2025-Q2",
        end_period_id="2025-Q3",
        observations_df=df,
    )
    assert comp.status == "ok"
    assert comp.abs_change == pytest.approx(0.35)
    assert comp.pp_change == pytest.approx(0.35)
    assert comp.bps_change == pytest.approx(35.0)
    assert comp.pct_change == pytest.approx(10.0)
    # JSON serializable check
    serialized = json.dumps(comp.to_dict())
    assert "bank_a" in serialized or "2025-Q3" in serialized


def test_cagr_sufficiency_gate_and_calculation() -> None:
    # 5 periods (1 year elapsed): blocked by default min_periods=8
    short_df = pd.DataFrame(
        [
            _row("retail_x", "2025-Q1", "sales", 100.0),
            _row("retail_x", "2025-Q2", "sales", 105.0),
            _row("retail_x", "2025-Q3", "sales", 110.0),
            _row("retail_x", "2025-Q4", "sales", 115.0),
            _row("retail_x", "2026-Q1", "sales", 121.0),
        ]
    )
    blocked = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=short_df)
    assert blocked.status == "insufficient_data"
    assert blocked.cagr_pct is None
    assert any(d.code == "INSUFFICIENT_CAGR_HISTORY" for d in blocked.diagnostics)

    # Full 9 periods (2.0 years elapsed: 2025-Q1 -> 2027-Q1, 100 -> 144 => exact +20.0% CAGR)
    long_df = pd.DataFrame(
        [
            _row("retail_x", pid, "sales", val)
            for pid, val in [
                ("2025-Q1", 100.0),
                ("2025-Q2", 105.0),
                ("2025-Q3", 110.0),
                ("2025-Q4", 115.0),
                ("2026-Q1", 120.0),
                ("2026-Q2", 125.0),
                ("2026-Q3", 130.0),
                ("2026-Q4", 137.0),
                ("2027-Q1", 144.0),
            ]
        ]
    )
    res = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=long_df)
    assert res.status == "ok"
    assert res.years_elapsed == pytest.approx(2.0)
    assert res.cagr_pct == pytest.approx(20.0, abs=1e-6)
    assert len(res.sources) == 9

    # Zero base blocked
    zero_df = long_df.copy()
    zero_df.loc[zero_df["period_id"] == "2025-Q1", "canonical_value"] = 0.0
    zero_cagr = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=zero_df)
    assert zero_cagr.status == "blocked"
    assert any(d.code == "ZERO_DENOMINATOR" for d in zero_cagr.diagnostics)


def test_moving_average_and_indexed_trend_handle_gaps_and_zero_base() -> None:
    df = pd.DataFrame(
        [
            _row("it_co", "2025-Q1", "revenue", 100.0),
            _row("it_co", "2025-Q2", "revenue", 110.0),
            # Missing 2025-Q3 breaks 4Q window at 2025-Q4 and 2026-Q1
            _row("it_co", "2025-Q4", "revenue", 120.0),
            _row("it_co", "2026-Q1", "revenue", 130.0),
            _row("it_co", "2026-Q2", "revenue", 140.0),
            _row("it_co", "2026-Q3", "revenue", 150.0),
            _row("it_co", "2026-Q4", "revenue", 160.0),
        ]
    )
    ma = {p.period: p for p in compute_moving_average(metric_id="revenue", window=4, observations_df=df)}
    assert ma["2025-Q4"].moving_average is None
    assert ma["2026-Q2"].moving_average is None
    assert ma["2026-Q3"].moving_average == pytest.approx((130.0 + 140.0 + 150.0 + 120.0) / 4.0)
    assert ma["2026-Q4"].moving_average == pytest.approx(145.0)

    idx = {p.period: p for p in compute_indexed_trend(metric_id="revenue", observations_df=df)}
    assert idx["2025-Q1"].indexed_value == pytest.approx(100.0)
    assert idx["2026-Q4"].indexed_value == pytest.approx(160.0)

    # Zero base index blocked cleanly
    df_zero = df.copy()
    df_zero.loc[df_zero["period_id"] == "2025-Q1", "canonical_value"] = 0.0
    idx_zero = compute_indexed_trend(metric_id="revenue", base_period_id="2025-Q1", observations_df=df_zero)
    assert all(p.status == "blocked" and p.indexed_value is None for p in idx_zero)


def test_peer_ranking_ties_and_weighted_vs_unweighted_aggregates() -> None:
    df = pd.DataFrame(
        [
            _row("co_a", "2026-Q1", "margin", 40.0, unit="PERCENT", agg="ratio"),
            _row("co_b", "2026-Q1", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("co_c", "2026-Q1", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("co_d", "2026-Q1", "margin", 20.0, unit="PERCENT", agg="ratio"),
            _row("co_a", "2026-Q1", "revenue", 1000.0, unit="INR_CRORE", agg="flow_sum"),
            _row("co_b", "2026-Q1", "revenue", 500.0, unit="INR_CRORE", agg="flow_sum"),
            _row("co_c", "2026-Q1", "revenue", 300.0, unit="INR_CRORE", agg="flow_sum"),
            _row("co_d", "2026-Q1", "revenue", 200.0, unit="INR_CRORE", agg="flow_sum"),
        ]
    )
    ranks = compute_peer_ranking(metric_id="margin", period_id="2026-Q1", observations_df=df)
    assert [(r.company_id, r.rank, r.dense_rank) for r in ranks] == [
        ("co_a", 1, 1),
        ("co_b", 2, 2),
        ("co_c", 2, 2),
        ("co_d", 4, 3),
    ]
    assert ranks[0].peer_mean == pytest.approx(30.0)

    agg = compute_peer_aggregate(
        metric_id="margin",
        period_id="2026-Q1",
        weight_metric_id="revenue",
        observations_df=df,
    )
    assert agg.unweighted_mean == pytest.approx(30.0)
    # Weighted mean: (40*1000 + 30*500 + 30*300 + 20*200) / 2000 = 68000 / 2000 = 34.0
    assert agg.weighted_mean == pytest.approx(34.0)
    assert agg.median == pytest.approx(30.0)

    # Comparing two entities in same scope preserves source lineage
    pair = compare_entities(
        company_a="co_b",
        company_b="co_a",
        metric_id="margin",
        period_id="2026-Q1",
        observations_df=df,
    )
    assert pair.pp_change == pytest.approx(10.0)
    assert {s.source_id for s in pair.sources} == {"src_co_a_2026-Q1", "src_co_b_2026-Q1"}


def test_incompatible_units_currencies_scopes_and_non_additive_rules_blocked() -> None:
    mixed_unit = pd.DataFrame(
        [
            _row("a", "2026-Q1", "rev", 100.0, unit="INR_CRORE"),
            _row("b", "2026-Q1", "rev", 1000.0, unit="INR_MILLION"),
        ]
    )
    with pytest.raises(ComparabilityError, match="INCOMPATIBLE_UNIT|canonical units"):
        compute_peer_ranking(metric_id="rev", period_id="2026-Q1", observations_df=mixed_unit)

    mixed_curr = pd.DataFrame(
        [
            _row("a", "2026-Q1", "rev", 100.0, currency="INR"),
            _row("b", "2026-Q1", "rev", 100.0, currency="USD"),
        ]
    )
    with pytest.raises(ComparabilityError, match="currencies"):
        compute_peer_aggregate(metric_id="rev", period_id="2026-Q1", observations_df=mixed_curr)

    mixed_scope = pd.DataFrame(
        [
            _row("a", "2026-Q1", "rev", 100.0, scope_group="india_only"),
            _row("b", "2026-Q1", "rev", 200.0, scope_group="global"),
        ]
    )
    with pytest.raises(ComparabilityError, match="scope_groups"):
        compute_peer_ranking(metric_id="rev", period_id="2026-Q1", observations_df=mixed_scope)

    # Non-additive rules: ratio & point_in_time ARPU cannot be summed over time or across peers
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("point_in_time", "time_sum", canonical_unit="MILLION_SUBSCRIBERS")
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("ratio", "peer_sum", canonical_unit="PERCENT")
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("point_in_time", "peer_sum", canonical_unit="INR_PER_USER_MONTH")

    # flow_sum IS time-summable; point_in_time count is NOT time-summable
    rev_df = pd.DataFrame(
        [_row("a", "2025-Q2", "revenue", 100.0), _row("a", "2025-Q3", "revenue", 110.0)]
    )
    rev_sum = compute_time_aggregate(company_id="a", metric_id="revenue", observations_df=rev_df)
    assert rev_sum.value == pytest.approx(210.0)

    arpu_df = pd.DataFrame(
        [
            _row("a", "2025-Q2", "arpu", 200.0, unit="INR_PER_USER_MONTH", agg="point_in_time"),
            _row("a", "2025-Q3", "arpu", 210.0, unit="INR_PER_USER_MONTH", agg="point_in_time"),
        ]
    )
    with pytest.raises(ComparabilityError):
        compute_time_aggregate(company_id="a", metric_id="arpu", observations_df=arpu_df)

    # Safe PCT utility edge check
    val, diag = safe_pct_change(10.0, -5.0)
    assert val is None and diag is not None and diag.code == "NEGATIVE_BASE"
    val_nan, diag_nan = safe_pct_change(math.nan, 10.0)
    assert val_nan is None and diag_nan is not None and diag_nan.code == "MISSING_PERIOD"


def test_real_db_anomaly_detection_and_readonly_safety() -> None:
    anomalies = detect_significant_changes(
        metric_id="capex",
        pct_threshold=35.0,
        db_path=REPO_DB,
        industry_id="telecom",
        scope_group="india_operator_reported",
    )
    assert len(anomalies) >= 2
    assert all(a.sources for a in anomalies)
    # Airtel Q4 FY26 (2026-Q1) +58.22% QoQ and 6968.7 high IQR outlier flagged, never dropped
    airtel_q1 = [a for a in anomalies if a.company_id == "airtel" and a.period == "2026-Q1"]
    assert len(airtel_q1) == 1
    assert airtel_q1[0].value == pytest.approx(6968.7)


def test_real_db_qoq_yoy_non_adjacent_missing_quarters() -> None:
    jio_rows = {
        r.period: r
        for r in compute_growth_series(
            metric_id="ebitda_margin",
            company_id="jio",
            reporting_scope="rjil_standalone",
            db_path=REPO_DB,
        )
    }
    assert list(jio_rows) == ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"]
    assert jio_rows["2025-Q3"].qoq_pct == pytest.approx((56.1 - 56.0) / 56.0 * 100.0)
    assert jio_rows["2025-Q3"].qoq_pp_change == pytest.approx(0.1)
    assert jio_rows["2025-Q3"].qoq_bps_change == pytest.approx(10.0)

    q3_26 = jio_rows["2026-Q3"]
    assert q3_26.prev_1q_period == "2026-Q2"
    assert q3_26.qoq_pct == pytest.approx((58.1 - 57.26) / 57.26 * 100.0)
    assert q3_26.qoq_abs_change == pytest.approx(0.84)
    assert q3_26.qoq_pp_change == pytest.approx(0.84)
    assert q3_26.qoq_bps_change == pytest.approx(84.0)
    assert q3_26.prev_4q_period == "2025-Q3"
    assert q3_26.yoy_pp_change == pytest.approx(2.0)
    assert q3_26.yoy_bps_change == pytest.approx(200.0)
    assert q3_26.yoy_pct == pytest.approx((58.1 - 56.1) / 56.1 * 100.0)

    vi_capex = {
        r.period: r
        for r in compute_growth_series(
            metric_id="capex",
            company_id="vi",
            reporting_scope="consolidated_india",
            db_path=REPO_DB,
        )
    }
    assert list(vi_capex) == ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"]
    assert vi_capex["2026-Q3"].prev_1q_period == "2026-Q2"
    assert vi_capex["2026-Q3"].qoq_pct == pytest.approx((3946.0 - 1930.0) / 1930.0 * 100.0)
    assert vi_capex["2026-Q3"].yoy_pct == pytest.approx((3946.0 - 1750.0) / 1750.0 * 100.0)
    assert vi_capex["2026-Q3"].qoq_pp_change is None
    assert vi_capex["2026-Q3"].yoy_pp_change is None

    airtel_share = {
        r.period: r
        for r in compute_growth_series(
            metric_id="market_share",
            company_id="airtel",
            reporting_scope="trai_wireless_total",
            db_path=REPO_DB,
        )
    }
    assert "2025-Q4" not in airtel_share  # TRAI's December Airtel observation remains quarantined.
    q1_26 = airtel_share["2026-Q1"]
    assert q1_26.prev_1q_period is None
    assert q1_26.qoq_pct is None
    assert q1_26.qoq_abs_change is None
    assert q1_26.qoq_pp_change is None
    assert any(d.code == "NON_ADJACENT_PERIOD" for d in q1_26.diagnostics)


def test_resolve_observations_preserves_calendar_gaps_even_with_period_start_date() -> None:
    df = pd.DataFrame(
        [
            {**_row("vi", "2026-Q1", "capex", 2294.0), "period_start_date": date(2026, 1, 1)},
            {**_row("vi", "2026-Q3", "capex", 3946.0), "period_start_date": date(2026, 7, 1)},
        ]
    )
    rows = {r.period: r for r in compute_growth_series(metric_id="capex", observations_df=df)}
    assert rows["2026-Q3"].qoq_pct is None
    assert rows["2026-Q3"].qoq_abs_change is None
    assert any(d.code == "NON_ADJACENT_PERIOD" for d in rows["2026-Q3"].diagnostics)


def test_duplicate_period_guard_blocks_silent_overwrite() -> None:
    dup_df = pd.DataFrame(
        [
            _row("firm_a", "2025-Q2", "revenue", 100.0, source_id="src_1"),
            _row("firm_a", "2025-Q2", "revenue", 105.0, source_id="src_2"),
            _row("firm_a", "2025-Q3", "revenue", 110.0, source_id="src_3"),
        ]
    )
    for call in (
        lambda: compute_growth_series(metric_id="revenue", observations_df=dup_df),
        lambda: compute_cagr(company_id="firm_a", metric_id="revenue", observations_df=dup_df),
        lambda: compute_moving_average(metric_id="revenue", window=2, observations_df=dup_df),
        lambda: compute_indexed_trend(metric_id="revenue", observations_df=dup_df),
        lambda: compute_period_change(
            company_id="firm_a",
            metric_id="revenue",
            start_period_id="2025-Q2",
            end_period_id="2025-Q3",
            observations_df=dup_df,
        ),
        lambda: compute_time_aggregate(company_id="firm_a", metric_id="revenue", observations_df=dup_df),
        lambda: detect_metric_anomalies(metric_id="revenue", observations_df=dup_df),
    ):
        with pytest.raises(ComparabilityError, match="DUPLICATE_PERIOD|Duplicate period"):
            call()

    # Duplicate weights in peer aggregate must also block
    peer_df = pd.DataFrame(
        [
            _row("firm_a", "2025-Q2", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("firm_b", "2025-Q2", "margin", 40.0, unit="PERCENT", agg="ratio"),
        ]
    )
    dup_weights = pd.DataFrame(
        [
            _row("firm_a", "2025-Q2", "revenue", 100.0, source_id="w1"),
            _row("firm_a", "2025-Q2", "revenue", 120.0, source_id="w2"),
            _row("firm_b", "2025-Q2", "revenue", 200.0, source_id="w3"),
        ]
    )
    with pytest.raises(ComparabilityError, match="DUPLICATE_PERIOD|Duplicate"):
        compute_peer_aggregates(
            metric_id="margin",
            period_id="2025-Q2",
            weight_metric_id="revenue",
            observations_df=peer_df,
            weights_df=dup_weights,
        )


def test_cagr_real_db_default_blocked_vs_explicit_1y_override() -> None:
    default_res = compute_cagr(
        company_id="airtel",
        metric_id="revenue",
        reporting_scope="india_mobile",
        db_path=REPO_DB,
    )
    assert default_res.status == "insufficient_data"
    assert default_res.cagr_pct is None
    assert default_res.periods_observed == 6
    assert default_res.quarters_elapsed == 5
    assert default_res.years_elapsed == pytest.approx(1.25)
    assert any(d.code == "INSUFFICIENT_CAGR_HISTORY" for d in default_res.diagnostics)
    assert len(default_res.sources) == 6

    override_res = compute_cagr(
        company_id="airtel",
        metric_id="revenue",
        reporting_scope="india_mobile",
        min_periods=4,
        min_years=1.0,
        db_path=REPO_DB,
    )
    assert override_res.status == "ok"
    assert override_res.years_elapsed == pytest.approx(1.25)
    assert override_res.cagr_pct == pytest.approx(((30943.1 / 27396.6) ** (4.0 / 5.0) - 1.0) * 100.0)
    assert len(override_res.sources) == 6
    assert any("Short horizon" in lim for lim in override_res.limitations)


def test_cagr_negative_endpoints_missing_bounds_and_min_years_2() -> None:
    eight_q = pd.DataFrame(
        [
            _row("retail_x", pid, "sales", 100.0 + i * 5.0)
            for i, pid in enumerate(
                ["2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3", "2026-Q4"]
            )
        ]
    )
    blocked_8q = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=eight_q)
    assert blocked_8q.status == "insufficient_data"
    assert blocked_8q.years_elapsed == pytest.approx(1.75)
    assert any(d.code == "INSUFFICIENT_CAGR_HISTORY" for d in blocked_8q.diagnostics)

    nine_q = pd.concat(
        [eight_q, pd.DataFrame([_row("retail_x", "2027-Q1", "sales", 144.0)])],
        ignore_index=True,
    )
    ok_9q = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=nine_q)
    assert ok_9q.status == "ok"
    assert ok_9q.years_elapsed == pytest.approx(2.0)

    # Inverted range check
    inv = compute_cagr(
        company_id="retail_x",
        metric_id="sales",
        start_period_id="2027-Q1",
        end_period_id="2025-Q1",
        observations_df=nine_q,
    )
    assert inv.status == "blocked"
    assert inv.cagr_pct is None
    assert any(d.code == "INVALID_PERIOD_RANGE" for d in inv.diagnostics)

    # Negative start & non-positive end
    neg_start = nine_q.copy()
    neg_start.loc[neg_start["period_id"] == "2025-Q1", "canonical_value"] = -50.0
    res_ns = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=neg_start)
    assert res_ns.status == "blocked"
    assert res_ns.cagr_pct is None
    assert any(d.code == "NEGATIVE_BASE" for d in res_ns.diagnostics)

    neg_end = nine_q.copy()
    neg_end.loc[neg_end["period_id"] == "2027-Q1", "canonical_value"] = -20.0
    res_ne = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=neg_end)
    assert res_ne.status == "blocked"
    assert any(d.code == "NEGATIVE_BASE" for d in res_ne.diagnostics)

    zero_end = nine_q.copy()
    zero_end.loc[zero_end["period_id"] == "2027-Q1", "canonical_value"] = 0.0
    res_ze = compute_cagr(company_id="retail_x", metric_id="sales", observations_df=zero_end)
    assert res_ze.status == "blocked"
    assert any(d.code == "NEGATIVE_BASE" for d in res_ze.diagnostics)

    # Missing explicit bounds & empty slice
    miss_start = compute_cagr(
        company_id="retail_x", metric_id="sales", start_period_id="2024-Q1", observations_df=nine_q
    )
    assert miss_start.status == "insufficient_data"
    assert any(d.code == "MISSING_PERIOD" for d in miss_start.diagnostics)

    empty_res = compute_cagr(company_id="unknown_co", metric_id="sales", observations_df=nine_q)
    assert empty_res.status == "insufficient_data"
    assert any(d.code == "INSUFFICIENT_CAGR_HISTORY" for d in empty_res.diagnostics)


def test_real_db_moving_average_and_indexed_trend() -> None:
    ma = {
        p.period: p
        for p in compute_moving_average(
            metric_id="capex",
            company_id="vi",
            reporting_scope="consolidated_india",
            window=4,
            db_path=REPO_DB,
        )
    }
    assert ma["2025-Q2"].status == "insufficient_data" and ma["2025-Q2"].moving_average is None
    assert ma["2026-Q1"].status == "ok" and ma["2026-Q1"].points_in_window == 4
    assert ma["2026-Q1"].moving_average == pytest.approx(2184.0)
    assert ma["2026-Q3"].status == "ok" and ma["2026-Q3"].points_in_window == 4
    assert ma["2026-Q3"].moving_average == pytest.approx((2252.0 + 2294.0 + 1930.0 + 3946.0) / 4)

    share_ma = {
        p.period: p
        for p in compute_moving_average(
            metric_id="market_share",
            company_id="airtel",
            reporting_scope="trai_wireless_total",
            window=4,
            db_path=REPO_DB,
        )
    }
    assert share_ma["2026-Q3"].status == "insufficient_data"
    assert share_ma["2026-Q3"].points_in_window == 3
    assert share_ma["2026-Q3"].moving_average is None
    assert any(d.code == "MISSING_PERIOD" for d in share_ma["2026-Q3"].diagnostics)

    idx = {
        p.period: p
        for p in compute_indexed_trend(
            metric_id="revenue",
            company_id="airtel",
            reporting_scope="india_mobile",
            db_path=REPO_DB,
        )
    }
    assert idx["2025-Q2"].indexed_value == pytest.approx(100.0)
    assert idx["2026-Q3"].indexed_value == pytest.approx(30943.1 / 27396.6 * 100.0)


def test_indexed_trend_negative_base_and_missing_base_period() -> None:
    df = pd.DataFrame(
        [
            _row("co", "2025-Q1", "ebit", -100.0),
            _row("co", "2025-Q2", "ebit", 50.0),
        ]
    )
    neg_idx = compute_indexed_trend(metric_id="ebit", base_period_id="2025-Q1", observations_df=df)
    assert all(p.status == "blocked" and p.indexed_value is None for p in neg_idx)
    assert any(d.code == "NEGATIVE_BASE" for d in neg_idx[0].diagnostics)

    miss_idx = compute_indexed_trend(metric_id="ebit", base_period_id="2024-Q4", observations_df=df)
    assert all(p.status == "insufficient_data" and p.indexed_value is None for p in miss_idx)
    assert any(d.code == "MISSING_PERIOD" for d in miss_idx[0].diagnostics)

    with pytest.raises(ValueError, match="window must be >= 1"):
        compute_moving_average(metric_id="ebit", window=0, observations_df=df)


def test_real_db_pp_bps_and_historical_comparisons() -> None:
    comp = compare_historical_periods(
        company_id="vi",
        metric_id="ebitda_margin",
        start_period_id="2026-Q2",
        end_period_id="2026-Q3",
        reporting_scope="consolidated_india",
        db_path=REPO_DB,
    )
    assert comp.status == "ok"
    assert comp.abs_change == pytest.approx(-1.2)
    assert comp.pp_change == pytest.approx(-1.2)
    assert comp.bps_change == pytest.approx(-120.0)
    assert comp.pct_change == pytest.approx((41.9 - 43.1) / 43.1 * 100.0)

    rev_comp = compute_period_change(
        company_id="airtel",
        metric_id="revenue",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        reporting_scope="india_mobile",
        db_path=REPO_DB,
    )
    assert rev_comp.pp_change is None and rev_comp.bps_change is None
    assert rev_comp.abs_change == pytest.approx(30943.1 - 27396.6)

    capex_comp = compare_periods(
        company_id="vi",
        metric_id="capex",
        start_period_id="2026-Q1",
        end_period_id="2026-Q2",
        reporting_scope="consolidated_india",
        db_path=REPO_DB,
    )
    assert capex_comp.status == "ok"
    assert capex_comp.value_b == pytest.approx(1930.0)
    assert capex_comp.abs_change == pytest.approx(1930.0 - 2294.0)
    assert any(s.source_id == "vi_bse_transcript_2026_q2" for s in capex_comp.sources)

    miss_ep = compare_periods(
        company_id="airtel",
        metric_id="market_share",
        start_period_id="2025-Q3",
        end_period_id="2025-Q4",
        reporting_scope="trai_wireless_total",
        db_path=REPO_DB,
    )
    assert miss_ep.status == "insufficient_data"
    assert miss_ep.value_b is None and miss_ep.abs_change is None
    assert any(d.code == "MISSING_PERIOD" for d in miss_ep.diagnostics)

    ent = compare_entities(
        company_a="airtel",
        company_b="jio",
        metric_id="ebitda_margin",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        db_path=REPO_DB,
    )
    assert ent.value_a == pytest.approx(61.0)
    assert ent.value_b == pytest.approx(58.1)
    assert ent.pp_change == pytest.approx(-2.9)
    assert ent.bps_change == pytest.approx(-290.0)
    assert len(ent.sources) >= 2


def test_real_db_peer_ranking_and_revenue_weighted_ebitda_margin() -> None:
    ranks = compute_peer_ranking(
        metric_id="ebitda_margin",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        db_path=REPO_DB,
    )
    assert [(r.company_id, r.rank, r.dense_rank, r.value) for r in ranks] == [
        ("airtel", 1, 1, 61.0),
        ("jio", 2, 2, 58.1),
        ("vi", 3, 3, 41.9),
    ]
    assert ranks[0].peer_count == 3
    assert ranks[0].peer_mean == pytest.approx((61.0 + 58.1 + 41.9) / 3.0)

    agg = compute_peer_aggregates(
        metric_id="ebitda_margin",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        weight_metric_id="revenue",
        db_path=REPO_DB,
    )
    assert agg.unweighted_mean == pytest.approx((61.0 + 58.1 + 41.9) / 3.0)
    assert agg.weighted_mean == pytest.approx(
        (61.0 * 30943.1 + 58.1 * 35307.0 + 41.9 * 11884.0) / (30943.1 + 35307.0 + 11884.0)
    )
    assert agg.weights_used == {"airtel": 30943.1, "jio": 35307.0, "vi": 11884.0}
    assert len(agg.sources) >= 4

    miss_w = compute_peer_aggregates(
        metric_id="ebitda_margin",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        weight_metric_id="capex",
        db_path=REPO_DB,
    )
    assert miss_w.status == "insufficient_data"
    assert miss_w.weighted_mean is None
    assert miss_w.unweighted_mean == pytest.approx((61.0 + 58.1 + 41.9) / 3.0)
    assert any(d.code == "MISSING_PERIOD" for d in miss_w.diagnostics)

    # Quarantined Airtel excluded in TRAI 2025-Q4
    trai_q4 = compute_peer_ranking(
        metric_id="market_share",
        period_id="2025-Q4",
        scope_group="trai_regulatory_wireless",
        db_path=REPO_DB,
    )
    assert [r.company_id for r in trai_q4] == ["jio", "vi"]
    assert trai_q4[0].peer_count == 2


def test_peer_ranking_tie_methods_and_weighted_edge_cases() -> None:
    df = pd.DataFrame(
        [
            _row("co_a", "2026-Q1", "margin", 40.0, unit="PERCENT", agg="ratio"),
            _row("co_b", "2026-Q1", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("co_c", "2026-Q1", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("co_d", "2026-Q1", "margin", 20.0, unit="PERCENT", agg="ratio"),
        ]
    )
    min_ranks = compute_peer_ranking(metric_id="margin", period_id="2026-Q1", tie_method="min", observations_df=df)
    assert [(r.company_id, r.rank, r.dense_rank, r.average_rank, r.tied_count) for r in min_ranks] == [
        ("co_a", 1, 1, 1.0, 1),
        ("co_b", 2, 2, 2.5, 2),
        ("co_c", 2, 2, 2.5, 2),
        ("co_d", 4, 3, 4.0, 1),
    ]
    assert any(d.code == "PEER_TIE_DETECTED" for d in min_ranks[1].diagnostics)

    avg_ranks = compute_peer_ranking(metric_id="margin", period_id="2026-Q1", tie_method="average", observations_df=df)
    assert [(r.company_id, r.rank) for r in avg_ranks] == [
        ("co_a", 1.0),
        ("co_b", 2.5),
        ("co_c", 2.5),
        ("co_d", 4.0),
    ]

    asc_ranks = compute_peer_ranking(
        metric_id="margin", period_id="2026-Q1", higher_is_better=False, observations_df=df
    )
    assert [(r.company_id, r.rank) for r in asc_ranks] == [
        ("co_d", 1),
        ("co_b", 2),
        ("co_c", 2),
        ("co_a", 4),
    ]

    zero_w = compute_peer_aggregates(
        metric_id="margin",
        period_id="2026-Q1",
        weights={"co_a": 0.0, "co_b": 0.0, "co_c": 0.0, "co_d": 0.0, "extra_co": 10.0},
        observations_df=df,
    )
    assert zero_w.status == "blocked"
    assert zero_w.weighted_mean is None
    assert any(d.code == "ZERO_DENOMINATOR" for d in zero_w.diagnostics)
    assert any(d.code == "WEIGHT_ALIGNMENT_INFO" for d in zero_w.diagnostics)

    neg_w = compute_peer_aggregates(
        metric_id="margin",
        period_id="2026-Q1",
        weights={"co_a": -10.0, "co_b": 100.0, "co_c": 50.0, "co_d": 50.0},
        observations_df=df,
    )
    assert neg_w.status == "blocked"
    assert neg_w.weighted_mean is None
    assert any(d.code == "NEGATIVE_BASE" for d in neg_w.diagnostics)

    # Duplicate company in same scope_group across scopes
    dup_co = pd.concat(
        [
            df,
            pd.DataFrame([_row("co_a", "2026-Q1", "margin", 41.0, unit="PERCENT", agg="ratio", scope="alt_scope")]),
        ],
        ignore_index=True,
    )
    with pytest.raises(ComparabilityError):
        compute_peer_aggregates(metric_id="margin", period_id="2026-Q1", observations_df=dup_co)
    with pytest.raises(ComparabilityError):
        compare_entities(
            company_a="co_a", company_b="co_b", metric_id="margin", period_id="2026-Q1", observations_df=dup_co
        )


def test_additive_vs_non_additive_rules_unit_and_real_db() -> None:
    rev_sum = compute_time_aggregate(
        company_id="airtel",
        metric_id="revenue",
        reporting_scope="india_mobile",
        db_path=REPO_DB,
    )
    assert rev_sum.status == "ok"
    assert rev_sum.value == pytest.approx(173867.4)

    rev_peer = compute_peer_aggregates(
        metric_id="revenue",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        include_sum=True,
        db_path=REPO_DB,
    )
    assert rev_peer.aggregate_sum == pytest.approx(35307.0 + 30943.1 + 11884.0)

    with pytest.raises(ComparabilityError, match="NON_ADDITIVE_AGGREGATION|cannot be summed"):
        compute_time_aggregate(company_id="airtel", metric_id="arpu", reporting_scope="india_mobile", db_path=REPO_DB)
    with pytest.raises(ComparabilityError):
        compute_peer_aggregates(
            metric_id="arpu", period_id="2026-Q3", scope_group="india_operator_reported", include_sum=True, db_path=REPO_DB
        )
    with pytest.raises(ComparabilityError):
        compute_time_aggregate(
            company_id="airtel", metric_id="subscribers", reporting_scope="india_mobile", db_path=REPO_DB
        )

    sub_peer = compute_peer_aggregates(
        metric_id="subscribers",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        include_sum=True,
        db_path=REPO_DB,
    )
    assert sub_peer.status == "ok"
    assert sub_peer.aggregate_sum == pytest.approx(377.224 + 194.4)

    share_peer = compute_peer_aggregates(
        metric_id="market_share",
        period_id="2025-Q2",
        scope_group="trai_regulatory_wireless",
        include_sum=True,
        db_path=REPO_DB,
    )
    assert share_peer.status == "ok"
    assert share_peer.aggregate_sum == pytest.approx(92.24)
    assert any(d.code == "PARTIAL_MARKET_COVERAGE" for d in share_peer.diagnostics)

    # Guard edge cases: unspecified, unit=None/rate on point_in_time, negative shares, ratio weights
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("unspecified", "time_sum", canonical_unit="INR_CRORE")
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("unspecified", "peer_sum", canonical_unit="INR_CRORE")
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("point_in_time", "peer_sum", canonical_unit=None)
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("point_in_time", "peer_sum", canonical_unit="USD_PER_USER_MONTH")
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule("share_percent", "peer_sum", canonical_unit="PERCENT", values=[110.0, -20.0])
    with pytest.raises(ComparabilityError):
        enforce_aggregation_rule(
            "ratio",
            "peer_weighted_mean",
            canonical_unit="PERCENT",
            weight_aggregation_method="ratio",
            weight_unit="PERCENT",
        )

    # RATIO unit pp/bps change
    abs_c, pct_c, pp_c, bps_c, _ = compute_change_metrics(0.45, 0.40, unit="RATIO", aggregation_method="ratio")
    assert abs_c == pytest.approx(0.05)
    assert pct_c == pytest.approx(12.5)
    assert pp_c == pytest.approx(5.0)
    assert bps_c == pytest.approx(500.0)


def test_comparability_blocks_all_five_incompatible_dimensions_and_structured_block() -> None:
    mixed_period = pd.DataFrame([_row("a", "2026-Q1", "rev", 100.0), _row("b", "2026-Q2", "rev", 200.0)])
    diags_p = validate_comparability(mixed_period, require_single_period=True, raise_on_incompatible=False)
    assert any(d.code == "INCOMPATIBLE_PERIOD" for d in diags_p)

    # Currency fallback via `currency` column and unit-prefix inference, plus NULL/blank rejection
    curr_df = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "currency": "INR", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "USD_MILLION", "currency": "USD", "scope_group": "g1"},
        ]
    )
    diags_c = validate_comparability(curr_df, raise_on_incompatible=False)
    assert any(d.code == "INCOMPATIBLE_CURRENCY" for d in diags_c)
    assert any(d.code == "INCOMPATIBLE_UNIT" for d in diags_c)

    inferred_df = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "USD_CRORE", "scope_group": "g1"},
        ]
    )
    diags_inf = validate_comparability(inferred_df, raise_on_incompatible=False)
    assert any(d.code == "INCOMPATIBLE_CURRENCY" for d in diags_inf)

    null_scope_df = pd.DataFrame(
        [
            _row("a", "2026-Q1", "rev", 100.0, scope_group="india_operator_reported"),
            {**_row("b", "2026-Q1", "rev", 200.0), "scope_group": None},
        ]
    )
    with pytest.raises(ComparabilityError, match="scope_groups") as exc_info:
        validate_comparability(null_scope_df)
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in exc_info.value.diagnostics)

    # allow_missing_columns=False & require_single_accounting_standard
    missing_meta_df = pd.DataFrame([{"metric_id": "rev", "canonical_unit": "COUNT"}])
    diags_meta = validate_comparability(
        missing_meta_df,
        require_single_accounting_standard=True,
        allow_missing_columns=False,
        raise_on_incompatible=False,
    )
    assert any(d.code == "MISSING_METADATA" for d in diags_meta)

    mixed_acct_df = pd.DataFrame(
        [
            {**_row("a", "2026-Q1", "rev", 100.0), "accounting_standard": "Ind AS"},
            {**_row("b", "2026-Q1", "rev", 100.0), "accounting_standard": "US GAAP"},
        ]
    )
    diags_acct = validate_comparability(
        mixed_acct_df, require_single_accounting_standard=True, raise_on_incompatible=False
    )
    assert any(d.code == "INCOMPATIBLE_ACCOUNTING_STANDARD" for d in diags_acct)

    # Real DB mixed reporting_scope & scope_group
    with pytest.raises(ComparabilityError, match="reporting_scope"):
        compute_cagr(company_id="airtel", metric_id="revenue", db_path=REPO_DB)
    with pytest.raises(ComparabilityError, match="scope_groups"):
        compute_peer_ranking(metric_id="revenue", period_id="2026-Q3", db_path=REPO_DB)

    # raise_on_incompatible=False returns structured blocked results
    blocked_cagr = compute_cagr(
        company_id="airtel", metric_id="revenue", db_path=REPO_DB, raise_on_incompatible=False
    )
    assert blocked_cagr.status == "blocked"
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in blocked_cagr.diagnostics)
    assert blocked_cagr.sources

    blocked_rank = compute_peer_ranking(
        metric_id="revenue", period_id="2026-Q3", db_path=REPO_DB, raise_on_incompatible=False
    )
    assert len(blocked_rank) == 1 and blocked_rank[0].status == "blocked"

    blocked_time = compute_time_aggregate(
        company_id="airtel",
        metric_id="arpu",
        reporting_scope="india_mobile",
        db_path=REPO_DB,
        raise_on_incompatible=False,
    )
    assert blocked_time.status == "blocked"
    assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in blocked_time.diagnostics)


def test_anomaly_detection_pp_threshold_short_series_zscore_and_zero_variance_guard() -> None:
    const_df = pd.DataFrame(
        [
            _row("co", pid, "rev", 100.0)
            for pid in ["2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1"]
        ]
    )
    assert detect_metric_anomalies(metric_id="rev", observations_df=const_df) == []

    # Constant baseline with single jump -> iqr==0.0 handled cleanly + ZERO_VARIANCE diagnostic
    jump_df = pd.DataFrame(
        [
            _row("co", "2025-Q1", "rev", 100.0),
            _row("co", "2025-Q2", "rev", 100.0),
            _row("co", "2025-Q3", "rev", 100.0),
            _row("co", "2025-Q4", "rev", 100.0),
            _row("co", "2026-Q1", "rev", 250.0),
        ]
    )
    jump_res = detect_metric_anomalies(
        metric_id="rev", pct_threshold=50.0, zscore_threshold=1.5, observations_df=jump_df
    )
    assert len(jump_res) == 1
    assert jump_res[0].iqr_lower_fence is None
    assert jump_res[0].z_score is not None and jump_res[0].z_score > 1.5
    assert any("zscore_outlier" in f for f in jump_res[0].reason_flags)
    assert any(d.code == "ZERO_VARIANCE" for d in jump_res[0].diagnostics)
    assert jump_res[0].sources == extract_source_references(jump_df)

    # Short series (<4) skips IQR fences
    short_df = pd.DataFrame(
        [
            _row("co", "2025-Q1", "rev", 100.0),
            _row("co", "2025-Q2", "rev", 102.0),
            _row("co", "2025-Q3", "rev", 150.0),
        ]
    )
    short_res = detect_metric_anomalies(metric_id="rev", pct_threshold=20.0, observations_df=short_df)
    assert len(short_res) == 1
    assert short_res[0].iqr_lower_fence is None and short_res[0].iqr_upper_fence is None

    # Real DB pp_threshold on vi/ebitda_margin
    vi_margin_anom = detect_metric_anomalies(
        metric_id="ebitda_margin",
        company_id="vi",
        pp_threshold=1.0,
        pct_threshold=99.0,
        zscore_threshold=None,
        scope_group="india_operator_reported",
        db_path=REPO_DB,
    )
    assert any(a.period == "2026-Q3" and any("qoq_pp_shift" in f for f in a.reason_flags) for a in vi_margin_anom)


def test_analytics_engine_enforces_readonly_db_and_preserves_db_integrity(tmp_path: Path) -> None:
    tmp_db = tmp_path / "rw_test.duckdb"
    with QuantourDatabase(tmp_db, read_only=False) as db_init:
        db_init.initialize_schema()

    with QuantourDatabase(tmp_db, read_only=False) as rw_db:
        for call in (
            lambda: compute_growth_series(metric_id="revenue", db=rw_db),
            lambda: compute_cagr(company_id="airtel", metric_id="revenue", db=rw_db),
            lambda: compute_moving_average(metric_id="revenue", db=rw_db),
            lambda: compute_indexed_trend(metric_id="revenue", db=rw_db),
            lambda: compute_period_change(
                company_id="airtel",
                metric_id="revenue",
                start_period_id="2025-Q2",
                end_period_id="2026-Q3",
                db=rw_db,
            ),
            lambda: compare_entities(
                company_a="airtel", company_b="jio", metric_id="revenue", period_id="2026-Q3", db=rw_db
            ),
            lambda: compute_peer_ranking(metric_id="revenue", period_id="2026-Q3", db=rw_db),
            lambda: compute_peer_aggregates(metric_id="revenue", period_id="2026-Q3", db=rw_db),
            lambda: compute_time_aggregate(company_id="airtel", metric_id="revenue", db=rw_db),
            lambda: detect_metric_anomalies(metric_id="revenue", db=rw_db),
            lambda: get_kpi_summary(company_id="airtel", metric_id="revenue", db=rw_db),
            lambda: get_peer_benchmark_summary(metric_id="revenue", period_id="2026-Q3", db=rw_db),
            lambda: get_comparable_scopes(db=rw_db),
            lambda: get_coverage_diagnostics(db=rw_db),
        ):
            with pytest.raises(PermissionError):
                call()

    with REPO_DB.open("rb") as handle:
        warehouse_hash = hashlib.file_digest(handle, "sha256").digest()

    with open_analytics_db(REPO_DB) as ro_db:
        coverage = ro_db.conn.execute(
            """
            SELECT industry_id, COUNT(*),
                   COUNT(canonical_value) FILTER (WHERE validation_status = 'valid')
            FROM observations
            WHERE industry_id IN ('telecom', 'banking')
            GROUP BY industry_id
            """
        ).fetchall()
        valid_view_counts = dict(ro_db.conn.execute(
            """
            SELECT industry_id, COUNT(*) FROM v_valid_observations
            WHERE industry_id IN ('telecom', 'banking')
            GROUP BY industry_id
            """
        ).fetchall())
        assert {industry for industry, _, _ in coverage} == {"telecom", "banking"}
        for industry, total, valid in coverage:
            assert 0 < valid < total
            assert valid_view_counts[industry] == valid
        assert compute_growth_series(
            metric_id="revenue", company_id="airtel", reporting_scope="india_mobile", db=ro_db
        )

    with REPO_DB.open("rb") as handle:
        assert hashlib.file_digest(handle, "sha256").digest() == warehouse_hash


def test_centralized_db_wrappers_type_hints_and_json_lineage_contracts() -> None:
    # 1. typing.get_type_hints works on ALL exported callables
    for name in analytics_pkg.__all__:
        obj = getattr(analytics_pkg, name)
        if callable(obj) and not isinstance(obj, type):
            hints = typing.get_type_hints(obj)
            assert isinstance(hints, dict)

    # 2. Centralized DB convenience wrappers
    kpi = get_kpi_summary(
        company_id="airtel",
        metric_id="revenue",
        reporting_scope="india_mobile",
        db_path=REPO_DB,
    )
    assert kpi.status == "ok"
    assert kpi.value["latest_period"] == "2026-Q3"
    assert kpi.value["latest_value"] == pytest.approx(30943.1)
    assert kpi.sources
    json.dumps(kpi.to_dict())

    missing_quarter = get_kpi_summary(
        company_id="airtel",
        metric_id="market_share",
        industry_id="telecom",
        scope_group="trai_regulatory_wireless",
        as_of_period_id="2025-Q4",
        db_path=REPO_DB,
    )
    assert missing_quarter.status == "insufficient_data"
    assert missing_quarter.period == "2025-Q4"
    assert missing_quarter.value is None

    kpi_blocked = get_kpi_summary(company_id="airtel", metric_id="revenue", db_path=REPO_DB)
    assert kpi_blocked.status == "blocked"
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in kpi_blocked.diagnostics)

    peer_sum = get_peer_benchmark_summary(
        metric_id="ebitda_margin",
        period_id="2026-Q3",
        scope_group="india_operator_reported",
        weight_metric_id="revenue",
        db_path=REPO_DB,
    )
    assert peer_sum.status == "ok"
    assert len(peer_sum.value["rankings"]) == 3
    json.dumps(peer_sum.to_dict())

    scopes = get_comparable_scopes(industry_id="telecom", db_path=REPO_DB)
    assert scopes.status == "ok"
    assert {"india_operator_reported", "trai_regulatory_wireless"} <= set(scopes.value["distinct_scope_groups"])
    json.dumps(scopes.to_dict())

    cov = get_coverage_diagnostics(industry_id="telecom", only_gaps=True, db_path=REPO_DB)
    assert cov.status == "ok"
    assert cov.sources
    json.dumps(cov.to_dict())

    with open_analytics_db(REPO_DB) as ro_db:
        (series_count,) = ro_db.conn.execute(
            "SELECT COUNT(*) FROM v_comparable_peer_groups WHERE industry_id = 'telecom'"
        ).fetchone()
        gap_counts = dict(ro_db.conn.execute(
            """
            SELECT coverage_status, COUNT(*) FROM v_data_coverage_gaps
            WHERE industry_id = 'telecom' AND coverage_status != 'valid'
            GROUP BY coverage_status
            """
        ).fetchall())
    assert scopes.value["total_series"] == len(scopes.value["groups"]) == series_count
    assert cov.value["total_cells"] == len(cov.value["gaps"]) == sum(gap_counts.values())
    assert cov.value["counts_by_status"] == gap_counts
    assert gap_counts["quarantined"] > 0

    # 3. extract_source_references + NumPy/Decimal/pd.NA/tiny float JSON serialization + properties
    refs = extract_source_references(
        [
            {"source_id": "s1", "title": "Doc 1", "source_page_number": None},
            {"source_id": "s1", "title": "Doc 1", "source_page_number": 2},
        ]
    )
    assert [r.page_number for r in refs] == [2, None]
    assert source_refs_from_df(None) == []

    diag = DiagnosticMessage(
        code="TEST",
        severity="INFO",
        message="edge",
        details={
            "np_i": np.int64(7),
            "np_f": np.float32(1.25),
            "np_b": np.bool_(True),
            "dec": Decimal("3.14"),
            "na": pd.NA,
            "nat": pd.NaT,
            "tiny": 1e-7,
            "nan_f": float("nan"),
            "path": Path("data/processed"),
        },
    )
    d_json = json.loads(json.dumps(diag.to_dict()))
    assert d_json["details"]["np_i"] == 7
    assert d_json["details"]["np_b"] is True
    assert d_json["details"]["na"] is None
    assert d_json["details"]["nat"] is None
    assert d_json["details"]["tiny"] == pytest.approx(1e-7)
    assert d_json["details"]["nan_f"] is None

    # 4. HHIResult.period_id & TelecomDecompositionResult.period_range & check_period_adjacency
    hhi = HHIResult(
        period="2026-Q2",
        reporting_scope="trai_wireless_total",
        scope_group="trai_regulatory_wireless",
        unit="HHI_POINTS_0_10000",
        currency="INR",
        hhi_lower_bound=3242.17,
        hhi_upper_bound=3300.0,
        covered_share_sum=92.0,
        uncovered_share=8.0,
        valid_operator_count=3,
        quarantined_operator_count=0,
        operator_shares={"jio": 40.0, "airtel": 35.0, "vi": 17.0},
        concentration_band="highly_concentrated",
        is_partial_market=True,
        formula="sum(s_i^2)",
        status="ok",
    )
    assert hhi.period_id == "2026-Q2"

    decomp = TelecomDecompositionResult(
        company_id="airtel",
        reporting_scope="india_mobile",
        scope_group="india_operator_reported",
        start_period="2025-Q2",
        end_period="2026-Q3",
        start_subscribers_m=360.0,
        end_subscribers_m=377.0,
        start_arpu_inr=250.0,
        end_arpu_inr=259.0,
        start_reported_revenue=27396.6,
        end_reported_revenue=30943.1,
        reported_revenue_change=3546.5,
        start_model_revenue=27000.0,
        end_model_revenue=29292.9,
        model_revenue_change=2292.9,
        subscriber_effect=1275.0,
        arpu_effect=972.0,
        interaction_effect=45.9,
        unexplained_residual=1253.6,
        model_to_reported_ratio_start=0.985,
        model_to_reported_ratio_end=0.946,
        unit="INR_CRORE",
        currency="INR",
        formula="S*A*3/10",
        status="ok",
    )
    assert decomp.period_range == "2025-Q2..2026-Q3"

    adj_ok = check_period_adjacency(8, 7, expected_lag=1, current_period="2026-Q4", prior_period="2026-Q3")
    assert adj_ok is None
    adj_gap = check_period_adjacency(8, 6, expected_lag=1, current_period="2026-Q4", prior_period="2026-Q2")
    assert adj_gap is not None and adj_gap.code == "NON_ADJACENT_PERIOD"
    adj_lead = check_period_adjacency(5, None, expected_lag=4, current_period="2026-Q1", has_earlier_observations=False)
    assert adj_lead is None
    adj_yoy_gap = check_period_adjacency(10, None, expected_lag=4, current_period="2027-Q2", has_earlier_observations=True)
    assert adj_yoy_gap is not None and adj_yoy_gap.code == "NON_ADJACENT_PERIOD"


def test_duckdb_dense_rank_calendar_gap_overridden_by_quarter_seq(tmp_path: Path) -> None:
    db_path = tmp_path / "dense_rank_gap.duckdb"
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([IndustrySpec("retail", "Retail", "desc", "INR")])
        db.upsert_companies(
            [CompanySpec("co_a", "retail", "Co A", "Co A", None, None, None, 4, "core_retail")]
        )
        # Omit 2026-Q2 so SQL DENSE_RANK() produces 1, 2, 3 across 2025-Q4, 2026-Q1, 2026-Q3
        db.upsert_periods(
            [
                PeriodSpec("2025-Q4", "Q3_FY26", "FY26", "Q3 FY26", date(2025, 10, 1), date(2025, 12, 31), 92),
                PeriodSpec("2026-Q1", "Q4_FY26", "FY26", "Q4 FY26", date(2026, 1, 1), date(2026, 3, 31), 90),
                PeriodSpec("2026-Q3", "Q2_FY27", "FY27", "Q2 FY27", date(2026, 7, 1), date(2026, 9, 30), 92),
            ]
        )
        db.upsert_metrics(
            [MetricSpec("revenue", "retail", "Revenue", "income_statement", "INR_CRORE", "flow_sum", "", 0, 100000)]
        )
        db.upsert_sources(
            [
                SourceSpec(
                    "s_gap",
                    "retail",
                    "co_a",
                    "2026-Q3",
                    "exchange_filing",
                    "BSE",
                    "Gap test",
                    "https://example.com/gap.pdf",
                    "https://example.com",
                    date(2026, 10, 20),
                    "retail/gap.pdf",
                )
            ]
        )
        db.upsert_observations(
            [
                ObservationRecord("o1", "retail", "co_a", "2025-Q4", "revenue", "s_gap", "100", "INR_CRORE", 100.0, "INR_CRORE", "core_retail", "retail_peer", "Ind AS", "automated_pdf_text", 1, "100", 1.0, "verified", validation_status="valid"),
                ObservationRecord("o2", "retail", "co_a", "2026-Q1", "revenue", "s_gap", "110", "INR_CRORE", 110.0, "INR_CRORE", "core_retail", "retail_peer", "Ind AS", "automated_pdf_text", 2, "110", 1.0, "verified", validation_status="valid"),
                ObservationRecord("o3", "retail", "co_a", "2026-Q3", "revenue", "s_gap", "130", "INR_CRORE", 130.0, "INR_CRORE", "core_retail", "retail_peer", "Ind AS", "automated_pdf_text", 3, "130", 1.0, "verified", validation_status="valid"),
            ]
        )

    growth = {
        r.period: r
        for r in compute_growth_series(
            metric_id="revenue",
            company_id="co_a",
            reporting_scope="core_retail",
            db_path=db_path,
        )
    }
    assert growth["2026-Q1"].qoq_pct == pytest.approx(10.0)
    assert growth["2026-Q3"].qoq_pct is None
    assert growth["2026-Q3"].qoq_abs_change is None
    assert any(d.code == "NON_ADJACENT_PERIOD" for d in growth["2026-Q3"].diagnostics)

    cagr = compute_cagr(
        company_id="co_a",
        metric_id="revenue",
        reporting_scope="core_retail",
        min_periods=3,
        min_years=0.5,
        db_path=db_path,
    )
    assert cagr.status == "ok"
    assert cagr.quarters_elapsed == 3
    assert cagr.years_elapsed == pytest.approx(0.75)

    ma = {
        p.period: p
        for p in compute_moving_average(
            metric_id="revenue",
            window=3,
            company_id="co_a",
            reporting_scope="core_retail",
            db_path=db_path,
        )
    }
    assert ma["2026-Q3"].moving_average is None
    assert any(d.code == "MISSING_PERIOD" for d in ma["2026-Q3"].diagnostics)


def test_currency_shadowing_unit_contradiction_and_null_metadata_guards() -> None:
    df_shadow_mix = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "currency": "INR", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "currency": "USD", "scope_group": "g1"},
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_CURRENCY"
        for d in validate_comparability(df_shadow_mix, raise_on_incompatible=False)
    )

    df_shadow_all = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "currency": "USD", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "currency": "USD", "scope_group": "g1"},
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_CURRENCY"
        for d in validate_comparability(df_shadow_all, raise_on_incompatible=False)
    )

    df_unit_contra = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "USD_CRORE", "default_currency": "INR", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "USD_CRORE", "default_currency": "INR", "scope_group": "g1"},
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_CURRENCY"
        for d in validate_comparability(df_unit_contra, raise_on_incompatible=False)
    )

    df_unit_mix = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "USD_CRORE", "default_currency": "INR", "scope_group": "g1"},
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_CURRENCY"
        for d in validate_comparability(df_unit_mix, require_single_unit=False, raise_on_incompatible=False)
    )

    df_unit_pct_ok = pd.DataFrame(
        [
            {"metric_id": "rev", "canonical_unit": "INR_CRORE", "default_currency": "INR", "scope_group": "g1"},
            {"metric_id": "rev", "canonical_unit": "PERCENT", "default_currency": "INR", "scope_group": "g1"},
        ]
    )
    assert validate_comparability(df_unit_pct_ok, require_single_unit=False, raise_on_incompatible=False) == []

    null_scope_df = pd.DataFrame(
        [
            {**_row("co_a", "2025-Q2", "rev", 100.0, scope="india_mobile"), "reporting_scope": None},
            _row("co_b", "2025-Q2", "rev", 120.0, scope="india_mobile"),
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_SCOPE"
        for d in validate_comparability(null_scope_df, require_single_reporting_scope=False, raise_on_incompatible=False)
    )
    rank_blocked = compute_peer_ranking(
        metric_id="rev", period_id="2025-Q2", observations_df=null_scope_df, raise_on_incompatible=False
    )
    assert len(rank_blocked) == 1 and rank_blocked[0].status == "blocked"
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in rank_blocked[0].diagnostics)

    growth_blocked = compute_growth_series(metric_id="rev", observations_df=null_scope_df, raise_on_incompatible=False)
    assert len(growth_blocked) == 1 and growth_blocked[0].status == "blocked"
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in growth_blocked[0].diagnostics)

    for bad_pid in (None, ""):
        bad_pid_df = pd.DataFrame(
            [
                {**_row("co_a", "2025-Q1", "rev", 100.0), "period_id": bad_pid},
                _row("co_a", "2025-Q2", "rev", 110.0),
            ]
        )
        with pytest.raises(ComparabilityError, match="period_id|INCOMPATIBLE_PERIOD"):
            compute_growth_series(metric_id="rev", observations_df=bad_pid_df, raise_on_incompatible=True)
        pid_res = compute_growth_series(metric_id="rev", observations_df=bad_pid_df, raise_on_incompatible=False)
        assert len(pid_res) == 1 and pid_res[0].status == "blocked"
        assert any(d.code == "INCOMPATIBLE_PERIOD" for d in pid_res[0].diagnostics)

    bad_cid_df = pd.DataFrame(
        [
            {**_row("co_a", "2025-Q2", "rev", 100.0), "company_id": ""},
            _row("co_b", "2025-Q2", "rev", 120.0),
        ]
    )
    cid_res = compute_peer_ranking(
        metric_id="rev", period_id="2025-Q2", observations_df=bad_cid_df, raise_on_incompatible=False
    )
    assert len(cid_res) == 1 and cid_res[0].status == "blocked"
    assert any(d.code == "MISSING_METADATA" for d in cid_res[0].diagnostics)


def test_aggregation_homogeneity_weight_bypasses_share_percent_and_time_gap_warnings() -> None:
    mixed_agg_time = pd.DataFrame(
        [
            _row("co_a", "2025-Q1", "rev", 100.0, agg="flow_sum"),
            _row("co_a", "2025-Q2", "rev", 110.0, agg="point_in_time"),
        ]
    )
    time_blk = compute_time_aggregate(
        company_id="co_a", metric_id="rev", observations_df=mixed_agg_time, raise_on_incompatible=False
    )
    assert time_blk.status == "blocked"
    assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in time_blk.diagnostics)

    mixed_agg_peer = pd.DataFrame(
        [
            _row("co_a", "2025-Q2", "rev", 100.0, agg="flow_sum"),
            _row("co_b", "2025-Q2", "rev", 110.0, agg="point_in_time"),
        ]
    )
    peer_blk = compute_peer_aggregates(
        metric_id="rev", period_id="2025-Q2", observations_df=mixed_agg_peer, raise_on_incompatible=False
    )
    assert peer_blk.status == "blocked"
    assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in peer_blk.diagnostics)

    bogus_agg_df = pd.DataFrame(
        [
            _row("co_a", "2025-Q2", "rev", 100.0, agg="bogus"),
            _row("co_b", "2025-Q2", "rev", 110.0, agg="bogus"),
        ]
    )
    with pytest.raises(ComparabilityError, match="NON_ADDITIVE_AGGREGATION|bogus"):
        compute_peer_aggregates(metric_id="rev", period_id="2025-Q2", include_sum=False, observations_df=bogus_agg_df)
    bogus_blk = compute_peer_aggregates(
        metric_id="rev",
        period_id="2025-Q2",
        include_sum=False,
        observations_df=bogus_agg_df,
        raise_on_incompatible=False,
    )
    assert bogus_blk.status == "blocked"
    assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in bogus_blk.diagnostics)

    ratio_peers = pd.DataFrame(
        [
            _row("co_a", "2025-Q2", "margin", 30.0, unit="PERCENT", agg="ratio"),
            _row("co_b", "2025-Q2", "margin", 40.0, unit="PERCENT", agg="ratio"),
        ]
    )
    for null_val in (None, pd.NA):
        null_w = compute_peer_aggregates(
            metric_id="margin",
            period_id="2025-Q2",
            weights={"co_a": null_val, "co_b": 100.0},
            observations_df=ratio_peers,
        )
        assert null_w.status == "insufficient_data"
        assert null_w.weighted_mean is None
        assert any(d.code == "MISSING_PERIOD" for d in null_w.diagnostics)

    for w_unit in ("USD_PER_USER_MONTH", "DAYS", "INDEX", "MULTIPLE", "INR_CRORE"):
        w_curr = "USD" if w_unit.startswith("USD") else "INR"
        w_df_no_agg = pd.DataFrame(
            [
                {k: v for k, v in _row("co_a", "2025-Q2", "w", 50.0, unit=w_unit, currency=w_curr).items() if k != "aggregation_method"},
                {k: v for k, v in _row("co_b", "2025-Q2", "w", 60.0, unit=w_unit, currency=w_curr).items() if k != "aggregation_method"},
            ]
        )
        with pytest.raises(ComparabilityError) as exc_info:
            compute_peer_aggregates(
                metric_id="margin",
                period_id="2025-Q2",
                weight_metric_id="w",
                observations_df=ratio_peers,
                weights_df=w_df_no_agg,
                raise_on_incompatible=True,
            )
        assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in exc_info.value.diagnostics)
        w_blk = compute_peer_aggregates(
            metric_id="margin",
            period_id="2025-Q2",
            weight_metric_id="w",
            observations_df=ratio_peers,
            weights_df=w_df_no_agg,
            raise_on_incompatible=False,
        )
        assert w_blk.status == "blocked"
        assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in w_blk.diagnostics)

    for bad_shares in ([110.0, -20.0], [60.0, 50.0]):
        bad_share_df = pd.DataFrame(
            [
                _row("co_a", "2025-Q2", "share", bad_shares[0], unit="PERCENT", agg="share_percent"),
                _row("co_b", "2025-Q2", "share", bad_shares[1], unit="PERCENT", agg="share_percent"),
            ]
        )
        share_blk = compute_peer_aggregates(
            metric_id="share",
            period_id="2025-Q2",
            include_sum=False,
            observations_df=bad_share_df,
            raise_on_incompatible=False,
        )
        assert share_blk.status == "blocked"
        assert any(d.code == "INVALID_SHARE_TOTAL" for d in share_blk.diagnostics)
        assert not any("<100%" in lim for lim in share_blk.limitations)

    partial_share_df = pd.DataFrame(
        [
            _row("co_a", "2025-Q2", "share", 40.0, unit="PERCENT", agg="share_percent"),
            _row("co_b", "2025-Q2", "share", 30.0, unit="PERCENT", agg="share_percent"),
        ]
    )
    partial_share_ok = compute_peer_aggregates(
        metric_id="share",
        period_id="2025-Q2",
        include_sum=False,
        observations_df=partial_share_df,
        raise_on_incompatible=False,
    )
    assert partial_share_ok.status == "ok"
    assert any(d.code == "PARTIAL_MARKET_COVERAGE" for d in partial_share_ok.diagnostics)

    for non_sum_unit in ("PCT", "BPS", "BASIS_POINTS", "PERCENTAGE", "SHARE_PERCENT", "INR/USER"):
        with pytest.raises(ComparabilityError) as exc_info:
            enforce_aggregation_rule("point_in_time", "peer_sum", canonical_unit=non_sum_unit)
        assert any(d.code == "NON_ADDITIVE_AGGREGATION" for d in exc_info.value.diagnostics)

    slash_curr_df = pd.DataFrame(
        [
            {"metric_id": "arpu", "canonical_unit": "INR/USER", "scope_group": "g1"},
            {"metric_id": "arpu", "canonical_unit": "USD/USER", "scope_group": "g1"},
        ]
    )
    assert any(
        d.code == "INCOMPATIBLE_CURRENCY"
        for d in validate_comparability(slash_curr_df, raise_on_incompatible=False)
    )

    gap_time_df = pd.DataFrame(
        [
            _row("co_a", "2025-Q1", "rev", 100.0, agg="flow_sum"),
            _row("co_a", "2025-Q3", "rev", 120.0, agg="flow_sum"),
        ]
    )
    gap_res = compute_time_aggregate(
        company_id="co_a",
        metric_id="rev",
        period_ids=None,
        observations_df=gap_time_df,
    )
    assert gap_res.status == "ok"
    assert gap_res.value == pytest.approx(220.0)
    assert any(d.code == "MISSING_PERIOD" and d.severity == "WARNING" for d in gap_res.diagnostics)
    assert gap_res.limitations

