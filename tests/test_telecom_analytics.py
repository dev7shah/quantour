"""Tests for Quantour Phase 3 telecom-specific financial models, HHI, and decomposition."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from quantour.analytics import ComparabilityError, compute_peer_ranking
from quantour.core.database import QuantourDatabase
from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
)
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_ebitda_margin,
    analyze_market_share,
    analyze_revenue_growth,
    analyze_subscriber_growth,
    benchmark_arpu,
    compare_indas116_vs_cash_ebitda,
    compute_hhi_concentration,
    decompose_revenue_growth,
)

REPO_DB = Path(__file__).resolve().parents[1] / "data" / "processed" / "quantour.duckdb"
REQUIRE_REPO_DB = pytest.mark.skipif(
    not REPO_DB.is_file(),
    reason="Requires local research warehouse at data/processed/quantour.duckdb",
)


@REQUIRE_REPO_DB
def test_telecom_arpu_and_margin_benchmarks_preserve_scope_isolation() -> None:
    arpu_res = benchmark_arpu(period_id="2026-Q3", db_path=REPO_DB)
    assert arpu_res["scope_group"] == "india_operator_reported"
    ranks = arpu_res["rankings"]
    assert [r["company_id"] for r in ranks] == ["airtel", "vi"]
    assert ranks[0]["value"] == pytest.approx(271.0)
    assert ranks[1]["value"] == pytest.approx(198.0)

    # Subscriber-weighted ARPU: (271*377.224 + 198*194.4) / (377.224 + 194.4)
    expected_w_arpu = (271.0 * 377.224 + 198.0 * 194.4) / (377.224 + 194.4)
    assert arpu_res["aggregate"]["weighted_mean"] == pytest.approx(expected_w_arpu, abs=1e-4)
    assert arpu_res["aggregate"]["unweighted_mean"] == pytest.approx(234.5)
    assert len(arpu_res["aggregate"]["sources"]) >= 4

    # Revenue-weighted EBITDA margin in india_operator_reported for 2026-Q3 equals sum(EBITDA)/sum(Rev) check
    ebitda_analysis = analyze_ebitda_margin(period_id="2026-Q3", db_path=REPO_DB)
    agg = ebitda_analysis["peer_aggregates_by_period"][0]
    expected_w_margin = (61.0 * 30943.1 + 58.1 * 35307.0 + 41.9 * 11884.0) / (
        30943.1 + 35307.0 + 11884.0
    )
    assert agg["weighted_mean"] == pytest.approx(expected_w_margin, abs=1e-4)

    # Ind AS 116 vs Pre-Ind AS 116 Cash EBITDA reconciliation for Vi (~21-22 pp wedge)
    wedges = compare_indas116_vs_cash_ebitda(company_id="vi", db_path=REPO_DB)
    assert len(wedges) == 6
    w_q3 = [w for w in wedges if w.period == "2026-Q3"][0]
    assert w_q3.value["accounting_margin_wedge_pp"] == pytest.approx(20.9)
    assert w_q3.value["implied_lease_adjustment_cr"] == pytest.approx(2483.0)

    # Cannot pool Pre-Ind AS 116 and Post-Ind AS 116 together cleanly
    with pytest.raises(ComparabilityError):
        compute_peer_ranking(metric_id="ebitda_margin", period_id="2026-Q3", db_path=REPO_DB)


@REQUIRE_REPO_DB
def test_telecom_revenue_sub_growth_and_capex_intensity_gaps() -> None:
    rev = analyze_revenue_growth(scope_group="india_operator_reported", db_path=REPO_DB)
    assert len(rev["growth_series"]) == 18
    # Default 8-period CAGR gate rejects 6-quarter series cleanly rather than extrapolating
    assert all(c["status"] == "insufficient_data" for c in rev["cagr"])

    subs = analyze_subscriber_growth(scope_group="india_operator_reported", db_path=REPO_DB)
    assert len(subs["growth_series"]) == 12

    # The exchange filing fills Vi Q1 FY27 CAPEX while JPL CAPEX remains unreported.
    vi_cap = {c.period: c for c in analyze_capex_intensity(company_id="vi", db_path=REPO_DB)}
    assert vi_cap["2026-Q2"].status == "ok"
    assert vi_cap["2026-Q2"].value["capex_intensity_pct"] == pytest.approx(1930.0 / 11689.0 * 100.0, abs=1e-3)
    assert vi_cap["2026-Q3"].status == "ok"
    assert vi_cap["2026-Q3"].value["capex_intensity_pct"] == pytest.approx(3946.0 / 11884.0 * 100.0, abs=1e-3)

    jio_jpl_cap = analyze_capex_intensity(
        company_id="jio", scope_group="jpl_digital_consolidated", db_path=REPO_DB
    )
    assert len(jio_jpl_cap) == 6
    assert all(c.status == "insufficient_data" and c.value is None for c in jio_jpl_cap)


@REQUIRE_REPO_DB
def test_telecom_hhi_gates_quarantined_quarters_and_preserves_full_market_denominator() -> None:
    hhis = {h.period: h for h in compute_hhi_concentration(db_path=REPO_DB)}

    # The Dec 2025 structural break remains blocked. The published Sep 2026 report supersedes PR 140.
    assert hhis["2025-Q4"].status == "insufficient_data"
    assert hhis["2025-Q4"].hhi_lower_bound is None
    assert any(d.code == "QUARANTINED_DATA_EXCLUDED" for d in hhis["2025-Q4"].diagnostics)

    assert hhis["2026-Q3"].status == "ok"
    assert hhis["2026-Q3"].covered_share_sum == pytest.approx(92.84)

    # Clean quarters 2025-Q2, 2025-Q3, 2026-Q1, 2026-Q2 compute bounded HHI without renormalizing to 100%
    q2_2025 = hhis["2025-Q2"]
    assert q2_2025.status == "ok"
    assert q2_2025.covered_share_sum == pytest.approx(41.26 + 33.54 + 17.44)
    assert q2_2025.is_partial_market is True
    expected_lower = 41.26**2 + 33.54**2 + 17.44**2
    expected_upper = expected_lower + (100.0 - 92.24) ** 2
    assert q2_2025.hhi_lower_bound == pytest.approx(expected_lower, abs=0.05)
    assert q2_2025.hhi_upper_bound == pytest.approx(expected_upper, abs=0.05)

    ms_summary = analyze_market_share(db_path=REPO_DB)
    assert len(ms_summary["quarantined_records"]) == 4  # Dec 2025 Airtel + Sep 2026 top-3


def test_hhi_blocks_fabricated_share_sum_above_100(tmp_path: Path) -> None:
    db_path = tmp_path / "bad_share.duckdb"
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([IndustrySpec("telecom", "Telecom", "desc", "INR")])
        db.upsert_companies(
            [
                CompanySpec("op1", "telecom", "Op1", "Op1", None, None, None, 4, "trai_wireless_total"),
                CompanySpec("op2", "telecom", "Op2", "Op2", None, None, None, 4, "trai_wireless_total"),
            ]
        )
        db.upsert_periods(
            [PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91)]
        )
        db.upsert_metrics(
            [MetricSpec("market_share", "telecom", "Market Share", "regulatory_market", "PERCENT", "share_percent", "", 0, 100)]
        )
        db.upsert_sources(
            [
                SourceSpec(
                    "s1",
                    "telecom",
                    None,
                    "2025-Q2",
                    "regulator_report",
                    "TRAI",
                    "Test",
                    "https://example.com/t.pdf",
                    "https://example.com",
                    date(2025, 8, 1),
                    "telecom/trai/test.pdf",
                )
            ]
        )
        db.upsert_observations(
            [
                ObservationRecord("o1", "telecom", "op1", "2025-Q2", "market_share", "s1", "60", "PERCENT", 60.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "automated_pdf_text", 1, "60", 1.0, "verified", validation_status="valid"),
                ObservationRecord("o2", "telecom", "op2", "2025-Q2", "market_share", "s1", "55", "PERCENT", 55.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "automated_pdf_text", 1, "55", 1.0, "verified", validation_status="valid"),
            ]
        )

    res = compute_hhi_concentration(db_path=db_path)
    assert len(res) == 1
    assert res[0].status == "insufficient_data"
    assert any(d.code == "INVALID_SHARE_TOTAL" for d in res[0].diagnostics)


@REQUIRE_REPO_DB
def test_telecom_revenue_growth_decomposition_exact_identity_and_scope_gates() -> None:
    # 1. Airtel India Mobile (2025-Q2 -> 2026-Q3)
    d_airtel = decompose_revenue_growth(
        company_id="airtel",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )
    assert d_airtel.status == "ok"
    assert (
        d_airtel.subscriber_effect + d_airtel.arpu_effect + d_airtel.interaction_effect
    ) == pytest.approx(d_airtel.model_revenue_change, abs=1e-6)
    assert (d_airtel.reported_revenue_change - d_airtel.model_revenue_change) == pytest.approx(
        d_airtel.unexplained_residual, abs=1e-6
    )
    # Model subscriber revenue (~99% of mobile reported revenue) distinct from reported revenue
    assert d_airtel.start_model_revenue != d_airtel.start_reported_revenue
    assert len(d_airtel.sources) >= 4

    # 2. Vi Consolidated India: ARPU gain offsets subscriber contraction
    d_vi = decompose_revenue_growth(
        company_id="vi",
        reporting_scope="consolidated_india",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )
    assert d_vi.status == "ok"
    assert d_vi.subscriber_effect < 0
    assert d_vi.arpu_effect > abs(d_vi.subscriber_effect)
    assert d_vi.model_revenue_change > 0
    assert d_vi.reported_revenue_change == pytest.approx(11884.0 - 11022.5)

    # 3. Blocked / insufficient-coverage cases: NEVER mix rjil_standalone revenue with JPL ARPU/subs
    d_rjil = decompose_revenue_growth(
        company_id="jio",
        reporting_scope="rjil_standalone",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )
    assert d_rjil.status == "insufficient_data"
    assert d_rjil.model_revenue_change is None
    assert any(d.code == "INSUFFICIENT_COVERAGE" for d in d_rjil.diagnostics)

    # Airtel consolidated_group has structurally N/A ARPU
    d_airtel_global = decompose_revenue_growth(
        company_id="airtel",
        reporting_scope="consolidated_group",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )
    assert d_airtel_global.status == "blocked"
    assert any(d.code == "INCOMPATIBLE_SCOPE" for d in d_airtel_global.diagnostics)


def _seed_synthetic_db(
    db_path: Path,
    *,
    companies: list[CompanySpec],
    periods: list[PeriodSpec],
    metrics: list[MetricSpec],
    sources: list[SourceSpec],
    observations: list[ObservationRecord],
    currency: str = "INR",
) -> Path:
    dl_records = {
        s.source_id: DownloadRecord(
            source_id=s.source_id,
            download_status="cached",
            sha256_checksum=f"{idx:064d}",
        )
        for idx, s in enumerate(sources, start=1)
    }
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([IndustrySpec("telecom", "Telecom", "Synthetic test industry", currency)])
        db.upsert_companies(companies)
        db.upsert_periods(periods)
        db.upsert_metrics(metrics)
        db.upsert_sources(sources, dl_records)
        db.upsert_observations(observations)
    return db_path


@REQUIRE_REPO_DB
def test_arpu_jpl_isolation_airtel_na_and_cross_scope_blocking() -> None:
    # 1. Jio Platforms consolidated ARPU is isolated and subscriber-weighted
    jpl = benchmark_arpu(
        period_id="2026-Q3",
        scope_group="jpl_digital_consolidated",
        db_path=REPO_DB,
    )
    assert jpl["status"] == "ok"
    assert jpl["unit"] == "INR_PER_USER_MONTH"
    assert jpl["currency"] == "INR"
    assert [r["company_id"] for r in jpl["rankings"]] == ["jio"]
    assert jpl["rankings"][0]["value"] == pytest.approx(218.8)
    assert jpl["aggregate"]["weighted_mean"] == pytest.approx(218.8)
    assert jpl["aggregate"]["unweighted_mean"] == pytest.approx(218.8)

    # 2. Airtel consolidated_group ARPU surfaces explicit not_applicable diagnostic
    airtel_na = benchmark_arpu(
        period_id="2026-Q3",
        scope_group="airtel_consolidated_group",
        db_path=REPO_DB,
    )
    assert airtel_na["status"] == "insufficient_data"
    assert airtel_na["rankings"] == []
    assert any(
        d.get("details", {}).get("null_reason_type") == "not_applicable"
        or "not_applicable" in d.get("message", "")
        for d in airtel_na["diagnostics"]
    )
    assert len(airtel_na["sources"]) >= 1

    # 3. Cross-scope pooling (scope_group=None) raises ComparabilityError by default
    with pytest.raises(ComparabilityError):
        benchmark_arpu(period_id="2026-Q3", scope_group=None, db_path=REPO_DB)

    # And structured block when raise_on_incompatible=False
    blocked = benchmark_arpu(
        period_id="2026-Q3",
        scope_group=None,
        raise_on_incompatible=False,
        db_path=REPO_DB,
    )
    assert blocked["status"] == "blocked"
    assert any(d["code"] == "INCOMPATIBLE_SCOPE" for d in blocked["diagnostics"])


@REQUIRE_REPO_DB
def test_revenue_cagr_override_and_ebitda_margin_missing_quarters_and_cash_scope(
    tmp_path: Path,
) -> None:
    # 1. Explicit short-horizon CAGR override (min_cagr_periods=4, min_cagr_years=1.0)
    rev_cagr = analyze_revenue_growth(
        scope_group="india_operator_reported",
        min_cagr_periods=4,
        min_cagr_years=1.0,
        db_path=REPO_DB,
    )
    cagr_map = {c["company_id"]: c for c in rev_cagr["cagr"]}
    assert all(c["status"] == "ok" for c in cagr_map.values())
    assert cagr_map["airtel"]["cagr_pct"] == pytest.approx(10.23, abs=0.05)
    assert cagr_map["jio"]["cagr_pct"] == pytest.approx(11.31, abs=0.05)
    assert cagr_map["vi"]["cagr_pct"] == pytest.approx(6.21, abs=0.05)
    assert any("1.25 years" in lim for c in cagr_map.values() for lim in c["limitations"])

    # 2. RJIL margins derived from the missing quarters restore QoQ comparison.
    jio_margin = analyze_ebitda_margin(
        company_id="jio",
        scope_group="india_operator_reported",
        db_path=REPO_DB,
    )
    jio_q3 = [g for g in jio_margin["growth_series"] if g["period"] == "2026-Q3"][0]
    assert jio_q3["qoq_pp_change"] == pytest.approx(58.1 - 57.26)
    assert not any(d["code"] == "NON_ADJACENT_PERIOD" for d in jio_q3["diagnostics"])
    assert jio_q3["prev_4q_period"] == "2025-Q3"
    assert jio_q3["yoy_pp_change"] == pytest.approx(2.0)
    assert jio_q3["yoy_bps_change"] == pytest.approx(200.0)

    # 3. Pre-Ind AS 116 cash EBITDA margin succeeds cleanly without revenue weighting
    cash_margin = analyze_ebitda_margin(
        scope_group="pre_indas116_cash",
        db_path=REPO_DB,
    )
    assert len(cash_margin["peer_aggregates_by_period"]) == 6
    assert all(a["status"] == "ok" and a["weighted_mean"] is None for a in cash_margin["peer_aggregates_by_period"])

    # 4. Vi Ind AS 116 vs Cash EBITDA uses restated 2025-Q4 (4818 Cr / 42.6%) and dynamic scopes
    vi_wedges = {w.period: w for w in compare_indas116_vs_cash_ebitda(company_id="vi", db_path=REPO_DB)}
    assert vi_wedges["2025-Q4"].value["post_indas116_ebitda_cr"] == pytest.approx(4818.0)
    assert vi_wedges["2025-Q4"].value["post_indas116_margin_pct"] == pytest.approx(42.6)
    assert vi_wedges["2025-Q4"].value["accounting_margin_wedge_pp"] == pytest.approx(21.8)
    assert vi_wedges["2025-Q4"].value["implied_lease_adjustment_cr"] == pytest.approx(2460.0)
    assert vi_wedges["2025-Q4"].reporting_scope == "consolidated_india vs cash_ebitda_pre_indas116"

    airtel_wedges = compare_indas116_vs_cash_ebitda(company_id="airtel", db_path=REPO_DB)
    assert len(airtel_wedges) == 1
    assert airtel_wedges[0].status == "insufficient_data"
    assert airtel_wedges[0].reporting_scope == "india_mobile vs cash_ebitda_pre_indas116"

    # 5. Synthetic incomplete 4-metric overlap returns structured insufficient_data (not [])
    incomplete_db = _seed_synthetic_db(
        tmp_path / "incomplete_wedge.duckdb",
        companies=[CompanySpec("vi", "telecom", "Vi", "Vi", None, None, None, 1, "consolidated_india")],
        periods=[PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91)],
        metrics=[
            MetricSpec("ebitda", "telecom", "EBITDA", "profitability", "INR_CRORE", "flow_sum", "", None, None),
            MetricSpec("ebitda_margin", "telecom", "Margin", "profitability", "PERCENT", "ratio", "", 0, 100),
        ],
        sources=[
            SourceSpec("s1", "telecom", "vi", "2025-Q2", "exchange_filing", "Vi", "Q1", "https://example.com/1.pdf", "https://example.com", date(2025, 8, 1), "vi/1.pdf")
        ],
        observations=[
            ObservationRecord("o1", "telecom", "vi", "2025-Q2", "ebitda", "s1", "4612", "INR_CRORE", 4612.0, "INR_CRORE", "consolidated_india", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "4612", 1.0, "verified", validation_status="valid"),
            ObservationRecord("o2", "telecom", "vi", "2025-Q2", "ebitda_margin", "s1", "41.8", "PERCENT", 41.8, "PERCENT", "consolidated_india", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "41.8", 1.0, "verified", validation_status="valid"),
            ObservationRecord("o3", "telecom", "vi", "2025-Q2", "ebitda", "s1", "2180", "INR_CRORE", 2180.0, "INR_CRORE", "cash_ebitda_pre_indas116", "pre_indas116_cash", "Pre-Ind AS 116", "manual_verified", 1, "2180", 1.0, "verified", validation_status="valid"),
        ],
    )
    incomplete_res = compare_indas116_vs_cash_ebitda(company_id="vi", db_path=incomplete_db)
    assert len(incomplete_res) == 1
    assert incomplete_res[0].status == "insufficient_data"
    assert incomplete_res[0].reporting_scope == "consolidated_india vs cash_ebitda_pre_indas116"


def test_capex_intensity_zero_negative_revenue_and_unit_mismatch_guards(tmp_path: Path) -> None:
    db_path = _seed_synthetic_db(
        tmp_path / "capex_guards.duckdb",
        companies=[CompanySpec("op1", "telecom", "Op1", "Op1", None, None, None, 1, "india_mobile")],
        periods=[
            PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91),
            PeriodSpec("2025-Q3", "Q2_FY26", "FY26", "Q2 FY26", date(2025, 7, 1), date(2025, 9, 30), 92),
            PeriodSpec("2025-Q4", "Q3_FY26", "FY26", "Q3 FY26", date(2025, 10, 1), date(2025, 12, 31), 92),
            PeriodSpec("2026-Q1", "Q4_FY26", "FY26", "Q4 FY26", date(2026, 1, 1), date(2026, 3, 31), 90),
            PeriodSpec("2026-Q2", "Q1_FY27", "FY27", "Q1 FY27", date(2026, 4, 1), date(2026, 6, 30), 91),
            PeriodSpec("2026-Q3", "Q2_FY27", "FY27", "Q2 FY27", date(2026, 7, 1), date(2026, 9, 30), 92),
        ],
        metrics=[
            MetricSpec("capex", "telecom", "CAPEX", "capital_allocation", "INR_CRORE", "flow_sum", "", 0, None),
            MetricSpec("revenue", "telecom", "Revenue", "financial_scale", "INR_CRORE", "flow_sum", "", 0, None),
        ],
        sources=[
            SourceSpec("s_cap", "telecom", "op1", "2025-Q2", "exchange_filing", "Op1 Pub", "Capex Filing", "https://example.com/c.pdf", "https://example.com/cap", date(2025, 8, 1), "op1/c.pdf"),
            SourceSpec("s_rev", "telecom", "op1", "2025-Q2", "exchange_filing", "Op1 Pub", "Rev Filing", "https://example.com/r.pdf", "https://example.com/rev", date(2025, 8, 2), "op1/r.pdf"),
        ],
        observations=[
            # 2025-Q2: zero revenue -> ZERO_DENOMINATOR
            ObservationRecord("c1", "telecom", "op1", "2025-Q2", "capex", "s_cap", "500", "INR_CRORE", 500.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "500", 1.0, "verified", validation_status="valid"),
            ObservationRecord("r1", "telecom", "op1", "2025-Q2", "revenue", "s_rev", "0", "INR_CRORE", 0.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "0", 1.0, "verified", validation_status="valid"),
            # 2025-Q3: negative revenue -> NEGATIVE_BASE
            ObservationRecord("c2", "telecom", "op1", "2025-Q3", "capex", "s_cap", "500", "INR_CRORE", 500.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "500", 1.0, "verified", validation_status="valid"),
            ObservationRecord("r2", "telecom", "op1", "2025-Q3", "revenue", "s_rev", "-100", "INR_CRORE", -100.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "-100", 1.0, "verified", validation_status="valid"),
            # 2025-Q4: quarantined capex -> QUARANTINED_DATA_EXCLUDED + preserved sources
            ObservationRecord("c3", "telecom", "op1", "2025-Q4", "capex", "s_cap", "500", "INR_CRORE", 500.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "500", 1.0, "flagged", validation_status="quarantined", review_reason="Unverified capex spike"),
            ObservationRecord("r3", "telecom", "op1", "2025-Q4", "revenue", "s_rev", "1000", "INR_CRORE", 1000.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "1000", 1.0, "verified", validation_status="valid"),
            # 2026-Q1: missing revenue while capex is valid -> MISSING_PERIOD + rev reason + both sources
            ObservationRecord("c4", "telecom", "op1", "2026-Q1", "capex", "s_cap", "500", "INR_CRORE", 500.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "500", 1.0, "verified", validation_status="valid"),
            ObservationRecord("r4", "telecom", "op1", "2026-Q1", "revenue", "s_rev", None, "INR_CRORE", None, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, None, 1.0, "verified", validation_status="missing", null_reason_type="unknown_not_disclosed", review_reason="Revenue restated pending audit"),
            # 2026-Q2: unit mismatch (INR_MILLION vs INR_CRORE) -> INCOMPATIBLE_UNIT
            ObservationRecord("c5", "telecom", "op1", "2026-Q2", "capex", "s_cap", "500", "INR_MILLION", 500.0, "INR_MILLION", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "500", 1.0, "verified", validation_status="valid"),
            ObservationRecord("r5", "telecom", "op1", "2026-Q2", "revenue", "s_rev", "1000", "INR_CRORE", 1000.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "1000", 1.0, "verified", validation_status="valid"),
            # 2026-Q3: currency mismatch (USD_CRORE vs INR_CRORE) -> INCOMPATIBLE_CURRENCY
            ObservationRecord("c6", "telecom", "op1", "2026-Q3", "capex", "s_cap", "50", "USD_CRORE", 50.0, "USD_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "50", 1.0, "verified", validation_status="valid"),
            ObservationRecord("r6", "telecom", "op1", "2026-Q3", "revenue", "s_rev", "1000", "INR_CRORE", 1000.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "1000", 1.0, "verified", validation_status="valid"),
        ],
    )

    by_period = {r.period: r for r in analyze_capex_intensity(db_path=db_path)}
    assert list(by_period.keys()) == ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"]

    assert by_period["2025-Q2"].status == "blocked"
    assert any(d.code == "ZERO_DENOMINATOR" for d in by_period["2025-Q2"].diagnostics)

    assert by_period["2025-Q3"].status == "blocked"
    assert any(d.code == "NEGATIVE_BASE" for d in by_period["2025-Q3"].diagnostics)

    assert by_period["2025-Q4"].status == "insufficient_data"
    assert any(d.code == "QUARANTINED_DATA_EXCLUDED" for d in by_period["2025-Q4"].diagnostics)
    assert {s.source_id for s in by_period["2025-Q4"].sources} == {"s_cap", "s_rev"}

    assert by_period["2026-Q1"].status == "insufficient_data"
    assert any(d.code == "MISSING_PERIOD" and "Revenue restated pending audit" in d.message for d in by_period["2026-Q1"].diagnostics)
    assert {s.source_id for s in by_period["2026-Q1"].sources} == {"s_cap", "s_rev"}

    assert by_period["2026-Q2"].status == "blocked"
    assert any(d.code == "INCOMPATIBLE_UNIT" for d in by_period["2026-Q2"].diagnostics)

    assert by_period["2026-Q3"].status == "blocked"
    assert any(d.code == "INCOMPATIBLE_CURRENCY" for d in by_period["2026-Q3"].diagnostics)


@REQUIRE_REPO_DB
def test_hhi_all_clean_quarters_coverage_gate_negative_share_and_m2m_break(
    tmp_path: Path,
) -> None:
    # 1. Real DB: five clean quarters and one blocked quarter after the published September report.
    hhis = {h.period: h for h in compute_hhi_concentration(db_path=REPO_DB)}
    assert hhis["2025-Q2"].status == "ok" and hhis["2025-Q2"].hhi_lower_bound == pytest.approx(3131.47, abs=0.05)
    assert hhis["2025-Q3"].status == "ok" and hhis["2025-Q3"].hhi_lower_bound == pytest.approx(3142.90, abs=0.05)
    assert hhis["2026-Q1"].status == "ok" and hhis["2026-Q1"].hhi_lower_bound == pytest.approx(3226.52, abs=0.05)
    assert hhis["2026-Q2"].status == "ok" and hhis["2026-Q2"].hhi_lower_bound == pytest.approx(3242.17, abs=0.05)
    assert hhis["2025-Q4"].status == "insufficient_data" and hhis["2025-Q4"].covered_share_sum == pytest.approx(55.56, abs=0.05)
    assert hhis["2026-Q3"].status == "ok" and hhis["2026-Q3"].covered_share_sum == pytest.approx(92.84)

    assert not any(d.code == "STRUCTURAL_BREAK_CAVEAT" for d in hhis["2025-Q2"].diagnostics)
    assert any(d.code == "STRUCTURAL_BREAK_CAVEAT" for d in hhis["2026-Q1"].diagnostics)
    assert any(d.code == "STRUCTURAL_BREAK_CAVEAT" for d in hhis["2026-Q2"].diagnostics)

    # 2. Filtered market share & TRAI subscriber growth propagate STRUCTURAL_BREAK_CAVEAT for Airtel
    ms_q2 = analyze_market_share(period_id="2026-Q2", db_path=REPO_DB)
    airtel_ms = [g for g in ms_q2["growth_series"] if g["company_id"] == "airtel"][0]
    assert any(d["code"] == "STRUCTURAL_BREAK_CAVEAT" for d in airtel_ms["diagnostics"])
    assert any("M2M" in lim for lim in ms_q2["limitations"])

    sub_trai = analyze_subscriber_growth(scope_group="trai_regulatory_wireless", db_path=REPO_DB)
    airtel_sub_q1 = [g for g in sub_trai["growth_series"] if g["company_id"] == "airtel" and g["period"] == "2026-Q1"][0]
    assert airtel_sub_q1["qoq_pct"] is None
    assert any(d["code"] == "NON_ADJACENT_PERIOD" for d in airtel_sub_q1["diagnostics"])
    assert any(d["code"] == "STRUCTURAL_BREAK_CAVEAT" for d in airtel_sub_q1["diagnostics"])

    airtel_sub_q2 = [g for g in sub_trai["growth_series"] if g["company_id"] == "airtel" and g["period"] == "2026-Q2"][0]
    assert any(d["code"] == "STRUCTURAL_BREAK_CAVEAT" for d in airtel_sub_q2["diagnostics"])
    airtel_idx_q2 = [i for i in sub_trai["indexed_series"] if i["company_id"] == "airtel" and i["period"] == "2026-Q2"][0]
    assert any(d["code"] == "STRUCTURAL_BREAK_CAVEAT" for d in airtel_idx_q2["diagnostics"])

    # 3. Synthetic DB: <80% coverage (0 quarantined), negative share ([90, -5]), duplicate valid row
    syn_db = _seed_synthetic_db(
        tmp_path / "hhi_edges.duckdb",
        companies=[
            CompanySpec("op1", "telecom", "Op1", "Op1", None, None, None, 4, "trai_wireless_total"),
            CompanySpec("op2", "telecom", "Op2", "Op2", None, None, None, 4, "trai_wireless_total"),
        ],
        periods=[
            PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91),
            PeriodSpec("2025-Q3", "Q2_FY26", "FY26", "Q2 FY26", date(2025, 7, 1), date(2025, 9, 30), 92),
            PeriodSpec("2025-Q4", "Q3_FY26", "FY26", "Q3 FY26", date(2025, 10, 1), date(2025, 12, 31), 92),
        ],
        metrics=[MetricSpec("market_share", "telecom", "Market Share", "regulatory_market", "PERCENT", "share_percent", "", 0, 100)],
        sources=[SourceSpec("s1", "telecom", None, "2025-Q2", "regulator_report", "TRAI", "Test", "https://example.com/t.pdf", "https://example.com", date(2025, 8, 1), "trai/t.pdf")],
        observations=[
            # 2025-Q2: <80% valid coverage, 0 quarantined
            ObservationRecord("h1", "telecom", "op1", "2025-Q2", "market_share", "s1", "40", "PERCENT", 40.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "40", 1.0, "verified", validation_status="valid"),
            ObservationRecord("h2", "telecom", "op2", "2025-Q2", "market_share", "s1", "30", "PERCENT", 30.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "30", 1.0, "verified", validation_status="valid"),
            # 2025-Q3: negative share ([90, -5], sum=85 within [80, 100]) -> MUST STILL BLOCK
            ObservationRecord("h3", "telecom", "op1", "2025-Q3", "market_share", "s1", "90", "PERCENT", 90.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "90", 1.0, "verified", validation_status="valid"),
            ObservationRecord("h4", "telecom", "op2", "2025-Q3", "market_share", "s1", "-5", "PERCENT", -5.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "-5", 1.0, "verified", validation_status="valid"),
            # 2025-Q4: duplicate valid row for op1 -> DUPLICATE_PERIOD block
            ObservationRecord("h5", "telecom", "op1", "2025-Q4", "market_share", "s1", "50", "PERCENT", 50.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "50", 1.0, "verified", validation_status="valid"),
            ObservationRecord("h6", "telecom", "op1", "2025-Q4", "market_share", "s1", "50", "PERCENT", 50.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "50", 1.0, "verified", validation_status="valid"),
            ObservationRecord("h7", "telecom", "op2", "2025-Q4", "market_share", "s1", "40", "PERCENT", 40.0, "PERCENT", "trai_wireless_total", "trai_regulatory_wireless", "TRAI", "manual_verified", 1, "40", 1.0, "verified", validation_status="valid"),
        ],
    )
    syn_hhi = {h.period: h for h in compute_hhi_concentration(db_path=syn_db)}
    assert syn_hhi["2025-Q2"].status == "insufficient_data"
    assert any(d.code == "INSUFFICIENT_COVERAGE" for d in syn_hhi["2025-Q2"].diagnostics)
    assert syn_hhi["2025-Q3"].status == "insufficient_data"
    assert syn_hhi["2025-Q3"].hhi_lower_bound is None
    assert any(d.code == "INVALID_SHARE_TOTAL" for d in syn_hhi["2025-Q3"].diagnostics)
    assert syn_hhi["2025-Q4"].status == "insufficient_data"
    assert any(d.code == "DUPLICATE_PERIOD" for d in syn_hhi["2025-Q4"].diagnostics)


@REQUIRE_REPO_DB
def test_decomposition_jio_jpl_invalid_range_and_zero_revenue_guards(tmp_path: Path) -> None:
    # 1. Jio JPL same-scope decomposition
    d_jpl = decompose_revenue_growth(
        company_id="jio",
        reporting_scope="digital_services_jpl",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )
    assert d_jpl.status == "ok"
    assert (d_jpl.subscriber_effect + d_jpl.arpu_effect + d_jpl.interaction_effect) == pytest.approx(
        d_jpl.model_revenue_change, abs=1e-6
    )
    assert (d_jpl.reported_revenue_change - d_jpl.model_revenue_change) == pytest.approx(
        d_jpl.unexplained_residual, abs=1e-6
    )
    assert d_jpl.model_to_reported_ratio_start == pytest.approx(89.06, abs=0.1)
    assert d_jpl.model_to_reported_ratio_end == pytest.approx(87.96, abs=0.1)
    assert any("Jio Platforms Limited" in lim for lim in d_jpl.limitations)

    # 2. Reversed and equal period ranges return blocked INVALID_PERIOD_RANGE
    d_rev = decompose_revenue_growth(
        company_id="airtel",
        reporting_scope="india_mobile",
        start_period_id="2026-Q3",
        end_period_id="2025-Q2",
        db_path=REPO_DB,
    )
    assert d_rev.status == "blocked"
    assert any(d.code == "INVALID_PERIOD_RANGE" for d in d_rev.diagnostics)

    d_eq = decompose_revenue_growth(
        company_id="airtel",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2025-Q2",
        db_path=REPO_DB,
    )
    assert d_eq.status == "blocked"
    assert any(d.code == "INVALID_PERIOD_RANGE" for d in d_eq.diagnostics)

    # 3. Synthetic DB: zero/negative reported revenue, quarantined cell, unit mismatch, duplicate valid row
    syn_db = _seed_synthetic_db(
        tmp_path / "decomp_edges.duckdb",
        companies=[
            CompanySpec("op1", "telecom", "Op1", "Op1", None, None, None, 1, "india_mobile"),
            CompanySpec("op2", "telecom", "Op2", "Op2", None, None, None, 1, "india_mobile"),
            CompanySpec("op3", "telecom", "Op3", "Op3", None, None, None, 1, "india_mobile"),
            CompanySpec("op4", "telecom", "Op4", "Op4", None, None, None, 1, "india_mobile"),
        ],
        periods=[
            PeriodSpec("2025-Q2", "Q1_FY26", "FY26", "Q1 FY26", date(2025, 4, 1), date(2025, 6, 30), 91),
            PeriodSpec("2025-Q3", "Q2_FY26", "FY26", "Q2 FY26", date(2025, 7, 1), date(2025, 9, 30), 92),
        ],
        metrics=[
            MetricSpec("revenue", "telecom", "Revenue", "financial_scale", "INR_CRORE", "flow_sum", "", None, None),
            MetricSpec("arpu", "telecom", "ARPU", "operational", "INR_PER_USER_MONTH", "point_in_time", "", 0, None),
            MetricSpec("subscribers", "telecom", "Subscribers", "operational", "MILLION_SUBSCRIBERS", "point_in_time", "", 0, None),
        ],
        sources=[SourceSpec("s1", "telecom", "op1", "2025-Q2", "exchange_filing", "Op1 Pub", "Filing", "https://example.com/1.pdf", "https://example.com", date(2025, 8, 1), "op1/1.pdf")],
        observations=[
            # op1: zero start revenue and negative end revenue -> preserves model decomposition math + ZERO_DENOMINATOR & NEGATIVE_BASE
            ObservationRecord("d1", "telecom", "op1", "2025-Q2", "subscribers", "s1", "100", "MILLION_SUBSCRIBERS", 100.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "100", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d2", "telecom", "op1", "2025-Q2", "arpu", "s1", "200", "INR_PER_USER_MONTH", 200.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "200", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d3", "telecom", "op1", "2025-Q2", "revenue", "s1", "0", "INR_CRORE", 0.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "0", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d4", "telecom", "op1", "2025-Q3", "subscribers", "s1", "110", "MILLION_SUBSCRIBERS", 110.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "110", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d5", "telecom", "op1", "2025-Q3", "arpu", "s1", "220", "INR_PER_USER_MONTH", 220.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "220", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d6", "telecom", "op1", "2025-Q3", "revenue", "s1", "-50", "INR_CRORE", -50.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "-50", 1.0, "verified", validation_status="valid"),
            # op2: quarantined cell
            ObservationRecord("d7", "telecom", "op2", "2025-Q2", "subscribers", "s1", "100", "MILLION_SUBSCRIBERS", 100.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "100", 1.0, "flagged", validation_status="quarantined", review_reason="Unresolved break"),
            # op3: unit mismatch (subscribers in THOUSAND instead of MILLION_SUBSCRIBERS)
            ObservationRecord("d8", "telecom", "op3", "2025-Q2", "subscribers", "s1", "100", "THOUSAND_SUBSCRIBERS", 100.0, "THOUSAND_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "100", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d9", "telecom", "op3", "2025-Q2", "arpu", "s1", "200", "INR_PER_USER_MONTH", 200.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "200", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d10", "telecom", "op3", "2025-Q2", "revenue", "s1", "6000", "INR_CRORE", 6000.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "6000", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d11", "telecom", "op3", "2025-Q3", "subscribers", "s1", "110", "MILLION_SUBSCRIBERS", 110.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "110", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d12", "telecom", "op3", "2025-Q3", "arpu", "s1", "220", "INR_PER_USER_MONTH", 220.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "220", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d13", "telecom", "op3", "2025-Q3", "revenue", "s1", "7260", "INR_CRORE", 7260.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "7260", 1.0, "verified", validation_status="valid"),
            # op4: duplicate valid revenue row -> DUPLICATE_PERIOD block
            ObservationRecord("d14", "telecom", "op4", "2025-Q2", "subscribers", "s1", "100", "MILLION_SUBSCRIBERS", 100.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "100", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d15", "telecom", "op4", "2025-Q2", "arpu", "s1", "200", "INR_PER_USER_MONTH", 200.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "200", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d16", "telecom", "op4", "2025-Q2", "revenue", "s1", "6000", "INR_CRORE", 6000.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "6000", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d17", "telecom", "op4", "2025-Q2", "revenue", "s1", "6050", "INR_CRORE", 6050.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "6050", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d18", "telecom", "op4", "2025-Q3", "subscribers", "s1", "110", "MILLION_SUBSCRIBERS", 110.0, "MILLION_SUBSCRIBERS", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "110", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d19", "telecom", "op4", "2025-Q3", "arpu", "s1", "220", "INR_PER_USER_MONTH", 220.0, "INR_PER_USER_MONTH", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "220", 1.0, "verified", validation_status="valid"),
            ObservationRecord("d20", "telecom", "op4", "2025-Q3", "revenue", "s1", "7260", "INR_CRORE", 7260.0, "INR_CRORE", "india_mobile", "india_operator_reported", "Ind AS 116", "manual_verified", 1, "7260", 1.0, "verified", validation_status="valid"),
        ],
    )
    d_zero = decompose_revenue_growth(
        company_id="op1",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2025-Q3",
        db_path=syn_db,
    )
    assert d_zero.status == "ok"
    assert d_zero.model_to_reported_ratio_start is None
    assert d_zero.model_to_reported_ratio_end is None
    assert d_zero.model_revenue_change == pytest.approx(110 * 220 * 0.3 - 100 * 200 * 0.3)
    assert (d_zero.subscriber_effect + d_zero.arpu_effect + d_zero.interaction_effect) == pytest.approx(
        d_zero.model_revenue_change
    )
    assert any(d.code == "ZERO_DENOMINATOR" for d in d_zero.diagnostics)
    assert any(d.code == "NEGATIVE_BASE" for d in d_zero.diagnostics)

    d_q = decompose_revenue_growth(
        company_id="op2",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2025-Q3",
        db_path=syn_db,
    )
    assert d_q.status == "insufficient_data"
    assert any(d.code == "QUARANTINED_DATA_EXCLUDED" for d in d_q.diagnostics)
    assert len(d_q.sources) == 1 and d_q.sources[0].publisher == "Op1 Pub"

    d_unit = decompose_revenue_growth(
        company_id="op3",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2025-Q3",
        db_path=syn_db,
    )
    assert d_unit.status == "blocked"
    assert any(d.code == "INCOMPATIBLE_UNIT" for d in d_unit.diagnostics)

    d_dup = decompose_revenue_growth(
        company_id="op4",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2025-Q3",
        db_path=syn_db,
    )
    assert d_dup.status == "blocked"
    assert any(d.code == "DUPLICATE_PERIOD" for d in d_dup.diagnostics)


def test_telecom_readonly_db_enforcement_source_lineage_and_json_roundtrip(tmp_path: Path) -> None:
    import json
    import shutil

    # 1. Writable QuantourDatabase(read_only=False) must be rejected by ALL 9 functions
    tmp_db = tmp_path / "rw_check.duckdb"
    if REPO_DB.is_file():
        shutil.copy2(REPO_DB, tmp_db)
    else:
        from quantour.ingestion.licensing import _build_explicit_synthetic_demo_db

        _build_explicit_synthetic_demo_db(tmp_db)
    with QuantourDatabase(tmp_db, read_only=False) as rw_db:
        calls = [
            lambda: benchmark_arpu(period_id="2026-Q3", db=rw_db),
            lambda: analyze_subscriber_growth(db=rw_db),
            lambda: analyze_revenue_growth(db=rw_db),
            lambda: analyze_ebitda_margin(db=rw_db),
            lambda: compare_indas116_vs_cash_ebitda(company_id="vi", db=rw_db),
            lambda: analyze_capex_intensity(db=rw_db),
            lambda: compute_hhi_concentration(db=rw_db),
            lambda: analyze_market_share(db=rw_db),
            lambda: decompose_revenue_growth(
                company_id="airtel",
                reporting_scope="india_mobile",
                start_period_id="2025-Q2",
                end_period_id="2026-Q3",
                db=rw_db,
            ),
        ]
        for fn in calls:
            with pytest.raises(PermissionError, match="read_only=True"):
                fn()

    if not REPO_DB.is_file():
        pytest.skip("Requires local research warehouse at data/processed/quantour.duckdb for full source lineage check")

    # 2. Running all 9 functions on REPO_DB preserves exact bytes & full SourceReference metadata
    before_bytes = REPO_DB.read_bytes()

    arpu_res = benchmark_arpu(period_id="2026-Q3", db_path=REPO_DB)
    sub_res = analyze_subscriber_growth(scope_group="trai_regulatory_wireless", db_path=REPO_DB)
    rev_res = analyze_revenue_growth(db_path=REPO_DB)
    eb_res = analyze_ebitda_margin(period_id="2026-Q3", db_path=REPO_DB)
    wedge_res = compare_indas116_vs_cash_ebitda(company_id="vi", db_path=REPO_DB)
    cap_res = analyze_capex_intensity(company_id="vi", db_path=REPO_DB)
    hhi_res = compute_hhi_concentration(db_path=REPO_DB)
    ms_res = analyze_market_share(db_path=REPO_DB)
    decomp_res = decompose_revenue_growth(
        company_id="airtel",
        reporting_scope="india_mobile",
        start_period_id="2025-Q2",
        end_period_id="2026-Q3",
        db_path=REPO_DB,
    )

    after_bytes = REPO_DB.read_bytes()
    assert after_bytes == before_bytes

    def _assert_full_sources(src_dicts_or_objs: list[object]) -> None:
        assert len(src_dicts_or_objs) >= 1
        for src in src_dicts_or_objs:
            data = src if isinstance(src, dict) else src.to_dict()  # type: ignore[union-attr]
            assert data["source_id"]
            assert data["title"]
            assert data["publisher"]
            assert data["publication_date"]
            assert data["document_url"]
            assert data["landing_page_url"]
            assert data["sha256_checksum"]

    _assert_full_sources(arpu_res["sources"])
    for item in wedge_res:
        _assert_full_sources(item.sources)
    for item in cap_res:
        _assert_full_sources(item.sources)
    for item in hhi_res:
        _assert_full_sources(item.sources)
    _assert_full_sources(decomp_res.sources)

    # 3. Strict JSON serialization with allow_nan=False across all 9 outputs
    payloads = [
        arpu_res,
        sub_res,
        rev_res,
        eb_res,
        [w.to_dict() for w in wedge_res],
        [c.to_dict() for c in cap_res],
        [h.to_dict() for h in hhi_res],
        ms_res,
        decomp_res.to_dict(),
    ]
    for p in payloads:
        dumped = json.dumps(p, allow_nan=False)
        assert len(dumped) > 2


def test_indas116_cross_slice_unit_mismatch_and_equal_non_quarter_decomp_blocked(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "m3_edge_hardening.duckdb"
    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([IndustrySpec("telecom", "Telecom", "desc", "INR")])
        db.upsert_companies(
            [CompanySpec("op_test", "telecom", "Op Test", "Op Test Ltd", None, None, None, 4, "consolidated_india")]
        )
        db.upsert_periods(
            [PeriodSpec("FY26_CUSTOM", "CUSTOM", "FY26", "Custom Period", date(2025, 4, 1), date(2025, 6, 30), 91)]
        )
        db.upsert_metrics(
            [
                MetricSpec("ebitda", "telecom", "EBITDA", "financial", "INR_CRORE", "flow_sum", "", -50000, 100000),
                MetricSpec("ebitda_margin", "telecom", "Margin", "financial", "PERCENT", "ratio", "", 0, 100),
                MetricSpec("revenue", "telecom", "Revenue", "financial", "INR_CRORE", "flow_sum", "", 0, 200000),
                MetricSpec("arpu", "telecom", "ARPU", "operational", "INR_PER_USER_MONTH", "point_in_time", "", 0, 1000),
                MetricSpec("subscribers", "telecom", "Subscribers", "operational", "MILLION_SUBSCRIBERS", "point_in_time", "", 0, 1500),
            ]
        )
        db.upsert_sources(
            [
                SourceSpec(
                    "s_edge",
                    "telecom",
                    "op_test",
                    "FY26_CUSTOM",
                    "quarterly_report",
                    "Op Test",
                    "Edge Filing",
                    "https://example.com/edge.pdf",
                    "https://example.com",
                    date(2025, 8, 1),
                    "telecom/edge.pdf",
                )
            ]
        )
        db.upsert_observations(
            [
                ObservationRecord("e_ind", "telecom", "op_test", "FY26_CUSTOM", "ebitda", "s_edge", "4000", "INR_CRORE", 4000.0, "INR_CRORE", "consolidated_india", "india_operator_reported", "Ind AS 116", "manual_verified_from_pdf", 1, "4000", 1.0, "verified", validation_status="valid"),
                ObservationRecord("m_ind", "telecom", "op_test", "FY26_CUSTOM", "ebitda_margin", "s_edge", "40", "PERCENT", 40.0, "PERCENT", "consolidated_india", "india_operator_reported", "Ind AS 116", "manual_verified_from_pdf", 1, "40%", 1.0, "verified", validation_status="valid"),
                # Cash EBITDA in INR_MILLION while reported is INR_CRORE (same currency INR!)
                ObservationRecord("e_cash", "telecom", "op_test", "FY26_CUSTOM", "ebitda", "s_edge", "20000", "INR_MILLION", 20000.0, "INR_MILLION", "cash_ebitda_pre_indas116", "pre_indas116_cash", "Pre-Ind AS 116", "manual_verified_from_pdf", 1, "20000", 1.0, "verified", validation_status="valid"),
                ObservationRecord("m_cash", "telecom", "op_test", "FY26_CUSTOM", "ebitda_margin", "s_edge", "20", "PERCENT", 20.0, "PERCENT", "cash_ebitda_pre_indas116", "pre_indas116_cash", "Pre-Ind AS 116", "manual_verified_from_pdf", 1, "20%", 1.0, "verified", validation_status="valid"),
                ObservationRecord("rev_c", "telecom", "op_test", "FY26_CUSTOM", "revenue", "s_edge", "10000", "INR_CRORE", 10000.0, "INR_CRORE", "consolidated_india", "india_operator_reported", "Ind AS 116", "manual_verified_from_pdf", 1, "10000", 1.0, "verified", validation_status="valid"),
                ObservationRecord("arpu_c", "telecom", "op_test", "FY26_CUSTOM", "arpu", "s_edge", "200", "INR_PER_USER_MONTH", 200.0, "INR_PER_USER_MONTH", "consolidated_india", "india_operator_reported", "Operational KPI", "manual_verified_from_pdf", 1, "200", 1.0, "verified", validation_status="valid"),
                ObservationRecord("sub_c", "telecom", "op_test", "FY26_CUSTOM", "subscribers", "s_edge", "100", "MILLION_SUBSCRIBERS", 100.0, "MILLION_SUBSCRIBERS", "consolidated_india", "india_operator_reported", "Operational KPI", "manual_verified_from_pdf", 1, "100", 1.0, "verified", validation_status="valid"),
            ]
        )

    wedge_blocked = compare_indas116_vs_cash_ebitda(company_id="op_test", db_path=db_path)
    assert len(wedge_blocked) == 1
    assert wedge_blocked[0].status == "blocked"
    assert any(d.code == "INCOMPATIBLE_UNIT" for d in wedge_blocked[0].diagnostics)

    decomp_blocked = decompose_revenue_growth(
        company_id="op_test",
        reporting_scope="consolidated_india",
        start_period_id="FY26_CUSTOM",
        end_period_id="FY26_CUSTOM",
        db_path=db_path,
    )
    assert decomp_blocked.status == "blocked"
    assert any(d.code == "INVALID_PERIOD_RANGE" for d in decomp_blocked.diagnostics)


