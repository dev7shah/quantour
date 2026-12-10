"""Tests for Phase 9 Banking adapter, ingestion/validation rules, analytics pillars, and insights."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantour.analytics.engine import compute_growth_series, compute_peer_ranking, compute_time_aggregate
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import open_analytics_db
from quantour.industries.banking import (
    BankingAdapter,
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
    get_banking_aliases,
    get_banking_sources,
    summarize_banking_overview,
)
from quantour.industries.banking.extractor import (
    _build_explicit_missing_observations,
    _extract_xbrl_filing,
    _make_obs,
)
from quantour.industries.banking.insights import (
    NON_CAUSAL_DISCLAIMER,
    BankingInsightThresholds,
    generate_banking_insights,
)
from quantour.industries.registry import get_adapter, list_supported_industries

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
RAW_DIR = REPO_ROOT / "data" / "raw"


def test_banking_adapter_registration_and_metadata_contract() -> None:
    supported = list_supported_industries()
    assert "telecom" in supported
    assert "banking" in supported

    adapter = get_adapter("banking")
    assert isinstance(adapter, BankingAdapter)
    assert adapter.industry_id == "banking"
    assert adapter.get_industry().default_currency == "INR"
    assert [c.company_id for c in adapter.get_companies()] == ["hdfc", "icici", "axis"]
    assert [p.period_id for p in adapter.get_periods()] == [
        "2025-Q2",
        "2025-Q3",
        "2025-Q4",
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
    ]
    metrics = adapter.get_metrics()
    metric_ids = {m.metric_id for m in metrics}
    for required in (
        "interest_income",
        "interest_expense",
        "net_interest_income",
        "net_interest_margin",
        "operating_profit",
        "profit_after_tax",
        "cost_to_income_ratio",
        "roa",
        "quarterly_roa",
        "gross_npa",
        "gross_npa_ratio",
        "net_npa_ratio",
        "provision_coverage_ratio",
        "deposits",
        "advances",
        "casa_ratio",
        "credit_to_deposit_ratio",
        "total_assets",
        "crar",
        "cet1_ratio",
    ):
        assert required in metric_ids

    scopes = adapter.get_scope_groups()
    assert set(scopes.keys()) == {
        "banking_standalone",
        "banking_consolidated",
        "hdfc_non_annualised_roa",
    }
    assert adapter.get_primary_analytical_scope_group() == "banking_standalone"

    aliases = get_banking_aliases()
    assert aliases["metrics"]["nii"] == "net_interest_income"
    assert aliases["metrics"]["gnpa ratio"] == "gross_npa_ratio"
    assert aliases["metrics"]["casa ratio"] == "casa_ratio"
    assert aliases["metrics"]["crar"] == "crar"


def test_banking_source_manifest_preserves_verified_urls_and_provenance() -> None:
    sources = get_banking_sources()
    assert len(sources) >= 70
    urls = [str(s.document_url or "") for s in sources]
    assert any("nsearchives.nseindia.in" in u for u in urls)
    assert any("hdfc.bank.in" in u for u in urls)
    assert any("icici.bank.in" in u for u in urls)
    assert any("axis.bank.in" in u for u in urls)
    assert any("rbi" in u.lower() for u in urls)
    assert all(s.industry_id == "banking" and s.title and s.publisher for s in sources)


def test_banking_unit_normalization_xbrl_and_explicit_null_taxonomy() -> None:
    # 1 INR_LAKH = 0.01 INR_CRORE; 1 INR_MILLION = 0.1 INR_CRORE
    obs_lakh = _make_obs(
        company_id="hdfc",
        period_id="2025-Q2",
        metric_id="net_interest_income",
        source_id="test_src",
        raw_value=3143797,
        raw_unit="INR_LAKH",
        canonical_unit="INR_CRORE",
        reporting_scope="hdfc_standalone",
        scope_group="banking_standalone",
        accounting_standard="RBI GAAP / AS",
        extraction_method="automated_nse_xbrl",
        source_page_number=1,
        evidence_snippet="NII check",
        confidence_score=0.99,
        review_status="verified",
    )
    assert obs_lakh.canonical_value == pytest.approx(31437.97)
    assert obs_lakh.validation_status == "valid"

    obs_mn = _make_obs(
        company_id="axis",
        period_id="2025-Q2",
        metric_id="deposits",
        source_id="test_src2",
        raw_value=11729520,
        raw_unit="INR_MILLION",
        canonical_unit="INR_CRORE",
        reporting_scope="axis_standalone",
        scope_group="banking_standalone",
        accounting_standard="RBI GAAP / AS",
        extraction_method="automated_pdf_text",
        source_page_number=1,
        evidence_snippet="Deposits check",
        confidence_score=0.99,
        review_status="verified",
    )
    assert obs_mn.canonical_value == pytest.approx(1172952.0)

    # Real SEBI Reg 33 XBRL XML extraction + quarantine isolation (only when gitignored local XBRL exists)
    adapter = BankingAdapter()
    metric_units = {m.metric_id: m.canonical_unit for m in adapter.get_metrics()}
    hdfc_src = next(s for s in adapter.get_sources() if s.source_id == "hdfc_xbrl_standalone_2025_q2")
    xbrl_path = RAW_DIR / "banking" / "xbrl" / "hdfc_2025-Q2_standalone.xml"
    if xbrl_path.is_file():
        extracted = _extract_xbrl_filing(hdfc_src, xbrl_path, metric_units)
        by_metric = {(o.metric_id, o.scope_group): o for o in extracted}

        assert by_metric[("net_interest_income", "banking_standalone")].canonical_value == pytest.approx(31437.97)
        assert by_metric[("profit_after_tax", "banking_standalone")].canonical_value == pytest.approx(18155.21)
        assert by_metric[("gross_npa_ratio", "banking_standalone")].canonical_value == pytest.approx(1.4)
        # Non-annualised XBRL ROA (~0.48%) is strictly quarantined
        assert by_metric[("roa", "hdfc_non_annualised_roa")].validation_status == "quarantined"
        assert by_metric[("roa", "hdfc_non_annualised_roa")].canonical_value == pytest.approx(0.48)

    # Explicit NULL classification in DuckDB: unknown_not_disclosed vs not_applicable vs quarantined
    missing = _build_explicit_missing_observations(metric_units)
    assert any(m.metric_id == "roa" and m.null_reason_type == "unknown_not_disclosed" for m in missing)
    assert any(
        m.metric_id == "gross_npa_ratio" and m.scope_group == "banking_consolidated" and m.null_reason_type == "not_applicable"
        for m in missing
    )


@pytest.mark.skipif(
    not REPO_DB.is_file(),
    reason="Requires local research warehouse at data/processed/quantour.duckdb",
)
def test_banking_duckdb_scope_isolation_stock_guards_and_analytics_pillars() -> None:
    with open_analytics_db(REPO_DB) as ro_db:
        # HDFC non-annualised ROA cannot leak into v_valid_observations
        quarantined_cnt = ro_db.query_df(
            """
            SELECT COUNT(*) AS cnt FROM observations
            WHERE industry_id = 'banking'
              AND scope_group = 'hdfc_non_annualised_roa'
              AND validation_status = 'quarantined'
            """
        ).iloc[0]["cnt"]
        assert int(quarantined_cnt) == 6

        hdfc_valid_roa = ro_db.query_df(
            """
            SELECT COUNT(*) AS cnt FROM v_valid_observations
            WHERE industry_id = 'banking' AND company_id = 'hdfc' AND metric_id = 'roa'
            """
        ).iloc[0]["cnt"]
        assert int(hdfc_valid_roa) == 0

        # Stock metric (deposits) must block time_sum while flow metric (net_interest_income) sums cleanly
        dep_sum = compute_time_aggregate(
            company_id="hdfc",
            metric_id="deposits",
            scope_group="banking_standalone",
            db=ro_db,
            industry_id="banking",
            raise_on_incompatible=False,
        )
        assert dep_sum.status == "blocked"

        nii_sum = compute_time_aggregate(
            company_id="hdfc",
            metric_id="net_interest_income",
            period_ids=["2025-Q2", "2025-Q3"],
            scope_group="banking_standalone",
            db=ro_db,
            industry_id="banking",
        )
        assert nii_sum.status == "ok"
        assert float(nii_sum.value) == pytest.approx(62989.47)

        # Inverse ranking for Gross NPA ratio (lowest = Rank #1)
        gnpa_ranks = compute_peer_ranking(
            metric_id="gross_npa_ratio",
            period_id="2026-Q3",
            scope_group="banking_standalone",
            higher_is_better=False,
            db=ro_db,
            industry_id="banking",
        )
        assert [(r.company_id, r.rank) for r in gnpa_ranks] == [
            ("hdfc", 1),
            ("axis", 2),
            ("icici", 3),
        ]

        # All 6 domain pillars + overview + RBI sector context execute over RO DuckDB
        nii_nim = analyze_nii_and_nim(period_id="2026-Q3", db=ro_db)
        dep_adv = analyze_deposits_and_advances(period_id="2026-Q3", db=ro_db)
        casa = analyze_funding_and_casa(period_id="2026-Q3", db=ro_db)
        aq = analyze_asset_quality_trend(period_id="2026-Q3", db=ro_db)
        prof = analyze_profitability_and_efficiency(period_id="2026-Q3", db=ro_db)
        cap = analyze_capital_adequacy(period_id="2026-Q3", db=ro_db)
        overview = summarize_banking_overview(period_id="2026-Q3", raw_dir=RAW_DIR, db=ro_db)
        sector = compute_banking_sector_context(period_id="2026-Q3", raw_dir=RAW_DIR, db=ro_db)

        for block in (nii_nim, dep_adv, casa, aq, prof, cap):
            assert block["status"] == "ok"
            assert len(block["sources"]) >= 1

        assert any("QAB" in lim and "MEB" in lim for lim in casa["limitations"])
        assert overview["industry_id"] == "banking"
        assert overview["focus_period"] == "2026-Q3"

        sc_rows = sector["sector_context"]
        assert len(sc_rows) == 1
        assert sc_rows[0]["period_id"] == "2026-Q3"
        assert sc_rows[0]["covered_share_of_scb_deposits_pct"] == pytest.approx(24.72)

        # Consolidated scope cannot be divided by standalone RBI SCB system totals
        blocked_sector = compute_banking_sector_context(
            period_id="2026-Q3",
            scope_group="banking_consolidated",
            raw_dir=RAW_DIR,
            db=ro_db,
        )
        assert blocked_sector["status"] == "blocked"
        assert blocked_sector["sector_context"] == []
        assert any(d.get("code") == "INCOMPATIBLE_SCOPE" for d in blocked_sector["diagnostics"])
        assert any("MUST NOT" in lim or "never" in lim.lower() or "~24" in lim for lim in sector["limitations"])

        # Growth trend for deposits returns QoQ/YoY deltas without summing stocks
        dep_growth = compute_growth_series(
            metric_id="deposits",
            company_id="icici",
            scope_group="banking_standalone",
            db=ro_db,
            industry_id="banking",
        )
        assert len(dep_growth) == 6
        assert dep_growth[-1].period == "2026-Q3"
        assert dep_growth[-1].qoq_pct is not None


def test_banking_deterministic_insights_lineage_thresholds_and_non_causal_guard(tmp_path: Path) -> None:
    rw_db = QuantourDatabase(tmp_path / "rw_guard.duckdb", read_only=False)
    try:
        with pytest.raises(PermissionError, match="read_only=True"):
            generate_banking_insights(db=rw_db, raw_dir=RAW_DIR)
    finally:
        rw_db.close()

    if not REPO_DB.is_file():
        pytest.skip("Requires local research warehouse at data/processed/quantour.duckdb")

    default_insights = generate_banking_insights(db_path=REPO_DB, raw_dir=RAW_DIR)
    assert len(default_insights) >= 12
    rule_ids = {ins.rule_id for ins in default_insights}
    for expected_rule in (
        "BANK_LOAN_EXCEEDS_DEPOSIT_GROWTH",
        "BANK_NII_GROWTH_WITH_NIM_COMPRESSION",
        "BANK_ASSET_QUALITY_SHIFT",
        "BANK_CASA_RATIO_SHIFT",
        "BANK_CAPITAL_ADEQUACY_BUFFER",
        "BANK_PEER_POSITION_SHIFT",
        "BANK_SECTOR_SCALE_AND_CD_DIVERGENCE",
    ):
        assert expected_rule in rule_ids

    for ins in default_insights:
        assert ins.headline
        assert ins.business_observation
        assert ins.calculation_methodology
        assert ins.formula
        assert ins.limitations
        assert NON_CAUSAL_DISCLAIMER[:25].lower() in ins.non_causal_note.lower()
        assert len(ins.sources) >= 1
        assert all(s.source_id and s.document_url for s in ins.sources)
        assert ins.rule_id in json.dumps(ins.to_dict())

    # Tight vs ultra-strict configurable materiality thresholds behave deterministically
    strict_insights = generate_banking_insights(
        db_path=REPO_DB,
        raw_dir=RAW_DIR,
        thresholds=BankingInsightThresholds(
            loan_deposit_growth_gap_pp=20.0,
            cd_ratio_elevated_pct=99.9,
            min_nim_window_shift_bps=200.0,
            min_gnpa_shift_bps=200.0,
            min_casa_shift_bps=800.0,
            min_cti_shift_bps=800.0,
            min_crar_shift_bps=500.0,
        ),
    )
    assert len(strict_insights) < len(default_insights)
