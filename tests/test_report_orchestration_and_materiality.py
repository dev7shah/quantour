"""Phase 8 report configuration, materiality detection, comparability, and orchestration tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import open_analytics_db
from quantour.reports import (
    DEFAULT_MATERIALITY_RULES,
    STATISTICAL_VS_MATERIALITY_NOTE,
    ReportConfig,
    detect_material_changes,
    generate_research_report,
    get_report_template,
    list_report_templates,
    resolve_materiality_rules,
    validate_report_config,
)
from quantour.reports.templates import SECTION_CATALOG

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
RAW_MANIFEST = REPO_ROOT / "data" / "raw" / "source_manifest.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_template_registry_sections_and_config_validation() -> None:
    templates = list_report_templates("telecom")
    assert [t.report_type for t in templates] == [
        "quarterly_industry_benchmark",
        "company_intelligence_briefing",
        "competitive_benchmarking_report",
        "data_integrity_coverage_report",
    ]
    banking_templates = list_report_templates("banking")
    assert [t.report_type for t in banking_templates] == ["quarterly_banking_benchmark"]
    assert len(SECTION_CATALOG) == 19

    with open_analytics_db(REPO_DB) as ro_db:
        valid_cfg = ReportConfig(
            report_type="company_intelligence_briefing",
            company_ids=["airtel"],
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            reporting_scope="india_operator_reported",
        )
        normalized, tmpl, period_order = validate_report_config(valid_cfg, db=ro_db)
        assert tmpl.report_type == "company_intelligence_briefing"
        assert normalized.company_ids == ["airtel"]
        assert period_order["2026-Q3"] > period_order["2026-Q2"]
        assert "executive_summary" in normalized.selected_sections
        assert "source_references" in normalized.selected_sections

        # Invalid industry
        with pytest.raises(ValueError, match="Unsupported industry_id"):
            validate_report_config(ReportConfig(industry_id="aviation"), db=ro_db)

        # Unknown company
        with pytest.raises(ValueError, match="Unknown company_id"):
            validate_report_config(ReportConfig(company_ids=["unknown_telco"]), db=ro_db)

        # Single-company template rejects 2 companies
        with pytest.raises(ValueError, match="allows at most 1"):
            validate_report_config(
                ReportConfig(
                    report_type="company_intelligence_briefing",
                    company_ids=["airtel", "jio"],
                ),
                db=ro_db,
            )

        # Competitive template requires >= 2 companies
        with pytest.raises(ValueError, match="requires at least 2"):
            validate_report_config(
                ReportConfig(
                    report_type="competitive_benchmarking_report",
                    company_ids=["jio"],
                ),
                db=ro_db,
            )

        # Unknown metric
        with pytest.raises(ValueError, match="Unknown metric"):
            validate_report_config(ReportConfig(metrics=["ebitda", "imaginary_kpi"]), db=ro_db)

        # Unsupported scope group
        with pytest.raises(ValueError, match="Unsupported reporting_scope"):
            validate_report_config(ReportConfig(reporting_scope="global_fictional"), db=ro_db)

        # Comparison period must precede reporting period
        with pytest.raises(ValueError, match="must precede reporting_period"):
            validate_report_config(
                ReportConfig(
                    reporting_period="2026-Q2",
                    comparison_period="2026-Q3",
                ),
                db=ro_db,
            )

    # Read-write database instance must be rejected
    rw_db = QuantourDatabase(REPO_DB, read_only=False)
    try:
        with pytest.raises(PermissionError, match="read_only=True"):
            validate_report_config(ReportConfig(), db=rw_db)
    finally:
        rw_db.close()


def test_materiality_rules_detection_and_threshold_overrides() -> None:
    assert len(DEFAULT_MATERIALITY_RULES) == 30
    assert "statistical" in STATISTICAL_VS_MATERIALITY_NOTE.lower()

    default_map = resolve_materiality_rules()
    assert ("revenue", "qoq_pct") in default_map
    assert ("ebitda_margin", "yoy_pp") in default_map

    overridden = resolve_materiality_rules({"revenue_qoq_pct": 12.0, "arpu_qoq_pct": 9.0})
    assert overridden[("revenue", "qoq_pct")].medium_threshold == pytest.approx(12.0)
    assert overridden[("arpu", "qoq_pct")].medium_threshold == pytest.approx(9.0)

    with open_analytics_db(REPO_DB) as ro_db:
        events_default = detect_material_changes(
            db=ro_db,
            industry_id="telecom",
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            company_ids=["jio", "airtel", "vi"],
            metrics=["revenue", "ebitda", "ebitda_margin", "arpu", "subscribers", "capex_intensity", "market_share"],
            scope_group="india_operator_reported",
        )
        events_strict = detect_material_changes(
            db=ro_db,
            industry_id="telecom",
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            company_ids=["jio", "airtel", "vi"],
            metrics=["revenue", "ebitda", "ebitda_margin", "arpu", "subscribers", "capex_intensity", "market_share"],
            scope_group="india_operator_reported",
            materiality_overrides={
                "revenue_qoq": 25.0,
                "revenue_yoy": 35.0,
                "ebitda_qoq": 25.0,
                "ebitda_yoy": 35.0,
                "ebitda_margin_qoq_pp": 8.0,
                "ebitda_margin_yoy_pp": 10.0,
                "arpu_qoq": 10.0,
                "arpu_yoy": 20.0,
                "subscribers_qoq": 10.0,
                "capex_intensity_qoq_pp": 15.0,
            },
        )

    assert len(events_default) > 0
    assert len(events_strict) < len(events_default)
    priorities = [e.priority_score for e in events_default]
    assert priorities == sorted(priorities, reverse=True)
    assert any(e.comparison_kind in {"data_quality", "structural"} for e in events_default)


def test_orchestrator_comparability_scope_isolation_and_missing_periods() -> None:
    # Isolated JPL Consolidated scope must not mix into peer india_operator_reported figures
    jpl_cfg = ReportConfig(
        report_type="company_intelligence_briefing",
        company_ids=["jio"],
        reporting_period="2026-Q3",
        comparison_period="2026-Q2",
        reporting_scope="jpl_digital_consolidated",
        research_depth="executive",
    )
    jpl_art = generate_research_report(jpl_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
    assert jpl_art.validation.validation_passed is True
    assert any(
        "ISOLATED" in d.code.upper() or "jpl_digital_consolidated" in d.message.lower()
        for d in [*jpl_art.diagnostics, *[ReportConfig]]
        if hasattr(d, "code")
    ) or any("jpl_digital_consolidated" in lim.lower() for lim in jpl_art.limitations)

    # Isolated Airtel Consolidated Group scope must not be confused with india_operator_reported
    airtel_cons_cfg = ReportConfig(
        report_type="company_intelligence_briefing",
        company_ids=["airtel"],
        reporting_period="2026-Q3",
        comparison_period="2026-Q2",
        reporting_scope="airtel_consolidated_group",
        research_depth="standard",
    )
    airtel_cons_art = generate_research_report(airtel_cons_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
    assert airtel_cons_art.validation.validation_passed is True
    assert len(airtel_cons_art.validation.insufficient_data_sections) >= 1
    assert any("consolidated_group" in lim.lower() for lim in airtel_cons_art.limitations)
    assert "Airtel Global Consolidated Group" in airtel_cons_art.subtitle

    # Vi at 2026-Q2 includes backfilled CAPEX (1,930 Cr / 16.51% intensity), while Jio lacks CAPEX altogether
    vi_q2_cfg = ReportConfig(
        report_type="company_intelligence_briefing",
        company_ids=["vi"],
        reporting_period="2026-Q2",
        comparison_period="2025-Q2",
        reporting_scope="india_operator_reported",
        metrics=["revenue", "capex"],
        research_depth="standard",
    )
    vi_q2_art = generate_research_report(vi_q2_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
    assert vi_q2_art.validation.validation_passed is True
    cap_sec = next(s for s in vi_q2_art.sections if s.section_key == "capex_intensity")
    assert any(
        f.claim_type == "observed_fact"
        and f.period_id == "2026-Q2"
        and f.verified is True
        and 1930.0 in f.numeric_tokens_checked
        and 16.51 in f.numeric_tokens_checked
        and "vi_bse_transcript_2026_q2" in f.cited_source_ids
        for f in cap_sec.observed_facts
    )

    jio_std_cfg = ReportConfig(
        report_type="company_intelligence_briefing",
        company_ids=["jio"],
        reporting_period="2026-Q3",
        comparison_period="2026-Q2",
        reporting_scope="jpl_digital_consolidated",
        research_depth="standard",
    )
    jio_std_art = generate_research_report(jio_std_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
    assert jio_std_art.validation.validation_passed is True
    assert "capex_intensity" in jio_std_art.validation.insufficient_data_sections


def test_orchestrator_all_templates_reproducibility_and_readonly_immutability() -> None:
    db_sha_before = _sha256(REPO_DB)
    manifest_sha_before = _sha256(RAW_MANIFEST)

    qib_cfg = ReportConfig(
        report_type="quarterly_industry_benchmark",
        company_ids=["jio", "airtel", "vi"],
        reporting_period="2026-Q3",
        comparison_period="2026-Q2",
        reporting_scope="india_operator_reported",
        synthesis_mode="deterministic",
    )
    run1 = generate_research_report(qib_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
    run2 = generate_research_report(qib_cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")

    assert run1.report_id == run2.report_id
    assert run1.content_sha256 == run2.content_sha256
    assert run1.generation_metadata.reproducible_deterministic_mode is True
    assert run1.validation.validation_passed is True
    assert run1.validation.review_state == "validated"
    assert run1.validation.human_review is None
    assert run1.validation.automated_validation_is_not_human_review is True
    assert len(run1.sections) == 13
    assert len(run1.source_references) > 0
    assert len(run1.calculated_metrics) > 0

    # Verify remaining 3 templates assemble cleanly with passing validation
    other_configs = [
        ReportConfig(
            report_type="company_intelligence_briefing",
            company_ids=["vi"],
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            reporting_scope="india_operator_reported",
            research_depth="standard",
        ),
        ReportConfig(
            report_type="competitive_benchmarking_report",
            company_ids=["jio", "airtel", "vi"],
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            reporting_scope="india_operator_reported",
            research_depth="executive",
        ),
        ReportConfig(
            report_type="data_integrity_coverage_report",
            company_ids=["jio", "airtel", "vi"],
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            reporting_scope="india_operator_reported",
            research_depth="executive",
        ),
    ]
    for cfg in other_configs:
        tmpl = get_report_template(cfg.report_type)
        art = generate_research_report(cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")
        assert art.report_type == cfg.report_type
        assert len(art.sections) == len(tmpl.default_sections_by_depth[cfg.research_depth])
        assert art.validation.validation_passed is True

    assert _sha256(REPO_DB) == db_sha_before
    assert _sha256(RAW_MANIFEST) == manifest_sha_before
