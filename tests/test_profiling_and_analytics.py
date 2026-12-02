"""Unit tests for Phase 2 profiling, EDA analytics, and lineage reproducibility."""

from __future__ import annotations

import pandas as pd
import pytest

from quantour.analytics.benchmarks import (
    compute_growth_rates,
    compute_safe_correlation,
    detect_iqr_outliers,
    verify_dataframe_single_scope,
)
from quantour.core.profiling import run_full_profile


def test_profiling_suite_preserves_scope_isolation_and_null_semantics() -> None:
    obs_df = pd.DataFrame(
        [
            {
                "observation_id": "o1",
                "company_id": "airtel",
                "period_id": "2025-Q2",
                "metric_id": "revenue",
                "reporting_scope": "india_mobile",
                "scope_group": "india_operator_reported",
                "canonical_unit": "INR_CRORE",
                "accounting_standard": "Ind AS 116",
                "canonical_value": 27396.6,
                "raw_value": "273,966",
                "source_id": "s1",
                "source_page_number": 44,
                "evidence_snippet": "Total revenues 273,966",
                "null_reason_type": None,
            },
            {
                "observation_id": "o2",
                "company_id": "airtel",
                "period_id": "2025-Q2",
                "metric_id": "revenue",
                "reporting_scope": "consolidated_group",
                "scope_group": "airtel_consolidated_group",
                "canonical_unit": "INR_CRORE",
                "accounting_standard": "Ind AS 116",
                "canonical_value": 49462.6,
                "raw_value": "494,626",
                "source_id": "s1",
                "source_page_number": 4,
                "evidence_snippet": "Consolidated Total revenues 494,626",
                "null_reason_type": None,
            },
            {
                "observation_id": "o3",
                "company_id": "jio",
                "period_id": "2025-Q2",
                "metric_id": "capex",
                "reporting_scope": "digital_services_jpl",
                "scope_group": "jpl_digital_consolidated",
                "canonical_unit": "INR_CRORE",
                "accounting_standard": "Not Disclosed",
                "canonical_value": None,
                "raw_value": None,
                "source_id": "s2",
                "source_page_number": None,
                "evidence_snippet": None,
                "null_reason_type": "unknown_not_disclosed",
            },
        ]
    )
    sources_df = pd.DataFrame(
        [
            {"source_id": "s1", "document_url": "https://assets.airtel.in/a.pdf", "sha256_checksum": "a" * 64},
            {"source_id": "s2", "document_url": "https://ril.com/b.pdf", "sha256_checksum": "b" * 64},
        ]
    )
    prof = run_full_profile(
        obs_df,
        sources_df,
        companies=["airtel", "jio"],
        periods=["2025-Q2"],
        metrics=["revenue", "capex"],
    )
    assert prof["overview"]["row_count"] == 3
    # Distributions must keep india_operator_reported and airtel_consolidated_group separate.
    assert len(prof["distributions"]) == 2
    prov_summary = prof["provenance"]["summary"].set_index("provenance_field")
    assert prov_summary.loc["has_source_url", "completeness_pct"] == 100.0
    state_map = prof["missing"]["value_state_breakdown"].set_index("value_state")["count"].to_dict()
    assert state_map["unknown_not_disclosed"] == 1
    assert state_map["non_zero_present"] == 2


def test_growth_rates_respect_missing_quarters_and_compute_qoq_yoy() -> None:
    periods = ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2"]
    df = pd.DataFrame(
        [
            # Deliberately omit 2025-Q4 to confirm QoQ lag does not cross gaps.
            {"company_id": "airtel", "reporting_scope": "india_mobile", "metric_id": "revenue", "period_id": "2025-Q2", "canonical_value": 100.0},
            {"company_id": "airtel", "reporting_scope": "india_mobile", "metric_id": "revenue", "period_id": "2025-Q3", "canonical_value": 110.0},
            {"company_id": "airtel", "reporting_scope": "india_mobile", "metric_id": "revenue", "period_id": "2026-Q1", "canonical_value": 120.0},
            {"company_id": "airtel", "reporting_scope": "india_mobile", "metric_id": "revenue", "period_id": "2026-Q2", "canonical_value": 125.0},
        ]
    )
    out = compute_growth_rates(df, period_order=periods).set_index("period_id")
    assert round(out.loc["2025-Q3", "qoq_pct"], 2) == 10.0
    assert pd.isna(out.loc["2026-Q1", "qoq_pct"])  # Preceding 2025-Q4 was missing
    assert round(out.loc["2026-Q2", "yoy_pct"], 2) == 25.0


def test_iqr_outliers_flag_without_deleting_and_correlation_warns_on_small_n() -> None:
    df = pd.DataFrame(
        [
            {"observation_id": f"c{i}", "company_id": "airtel", "reporting_scope": "india_mobile", "scope_group": "india_operator_reported", "metric_id": "capex", "period_id": p, "canonical_value": v}
            for i, (p, v) in enumerate([("2025-Q2", 3000.0), ("2025-Q3", 3100.0), ("2025-Q4", 3200.0), ("2026-Q1", 9500.0), ("2026-Q2", 3150.0)])
        ]
        + [
            {"observation_id": f"a{i}", "company_id": "airtel", "reporting_scope": "india_mobile", "scope_group": "india_operator_reported", "metric_id": "arpu", "period_id": p, "canonical_value": v}
            for i, (p, v) in enumerate([("2025-Q2", 250.0), ("2025-Q3", 255.0), ("2025-Q4", 260.0), ("2026-Q1", 265.0), ("2026-Q2", 270.0)])
        ]
        + [
            {"observation_id": f"m{i}", "company_id": "airtel", "reporting_scope": "india_mobile", "scope_group": "india_operator_reported", "metric_id": "ebitda_margin", "period_id": p, "canonical_value": v}
            for i, (p, v) in enumerate([("2025-Q2", 59.0), ("2025-Q3", 59.5), ("2025-Q4", 60.0), ("2026-Q1", 60.5), ("2026-Q2", 61.0)])
        ]
    )
    iqr_out = detect_iqr_outliers(df[df["metric_id"] == "capex"])
    assert len(iqr_out) == 5  # Preserves all rows
    flagged = iqr_out[iqr_out["is_iqr_outlier"]]
    assert list(flagged["period_id"]) == ["2026-Q1"]

    corr = compute_safe_correlation(df, metric_x="arpu", metric_y="ebitda_margin", scope_group="india_operator_reported")
    assert corr["n"] == 5
    assert corr["pearson_r"] == 1.0
    assert corr["spearman_rho"] == 1.0
    assert "Small sample" in corr["caveat"]

    with pytest.raises(ValueError, match="single comparable scope_group"):
        verify_dataframe_single_scope(
            pd.DataFrame([{"scope_group": "india_operator_reported"}, {"scope_group": "airtel_consolidated_group"}])
        )


@pytest.mark.parametrize("scope", ["jpl_digital_consolidated", "empty_scope"])
def test_missing_metric_produces_zero_correlation_pairs(scope: str) -> None:
    df = pd.DataFrame({
        "scope_group": ["jpl_digital_consolidated"] * 2,
        "company_id": ["jio"] * 2, "reporting_scope": ["digital_services_jpl"] * 2,
        "period_id": ["2025-Q2"] * 2, "metric_id": ["revenue", "capex"],
        "canonical_value": [100.0, None],
    })
    result = compute_safe_correlation(df, metric_x="capex", metric_y="revenue", scope_group=scope)
    assert result["n"] == 0
    assert result["pearson_r"] is None and result["spearman_rho"] is None
    assert "Insufficient paired observations" in result["caveat"]
