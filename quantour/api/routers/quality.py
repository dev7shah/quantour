"""Data quality, coverage gap matrix, quarantine audit, and limitation governance endpoint."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query

from quantour.analytics.engine import get_comparable_scopes, get_coverage_diagnostics
from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.converters import (
    comparable_series_from_df,
    coverage_cells_from_df,
    observation_evidence_from_frames,
)
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.public_bundle import read_public_json
from quantour.api.schemas import (
    CoverageCellModel,
    DataQualityOverviewResponse,
    LimitationItem,
    ObservationEvidenceModel,
    ProvenanceFieldSummaryItem,
    QualitySummaryCountsModel,
    ValidationIssueModel,
    ValueStateBreakdownItem,
)
from quantour.api.utils import (
    clean_float,
    clean_int,
    clean_iso_datetime,
    clean_req_str,
    sanitize_json_value,
)
from quantour.core.database import QuantourDatabase
from quantour.core.profiling import run_full_profile
from quantour.core.public_bundle import PUBLIC_OVERVIEWS
from quantour.core.sql_queries import (
    execute_readonly_sql,
    query_comparable_peer_groups,
    query_data_coverage_gaps,
    query_observation_audit,
    query_source_provenance,
)

router = APIRouter(tags=["Data Quality & Governance"])


def _build_unresolved_limitations(
    *,
    industry_id: str,
    coverage_matrix: list[CoverageCellModel],
    quarantined_records: list[ObservationEvidenceModel],
    missing_records: list[ObservationEvidenceModel],
    validation_issues: list[ValidationIssueModel],
    period_count: int,
    has_pre_indas116_scope: bool,
) -> list[LimitationItem]:
    limitations: list[LimitationItem] = []

    if industry_id == "banking":
        non_ann_q = [r for r in quarantined_records if r.scope_group == "hdfc_non_annualised_roa"]
        if non_ann_q:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_hdfc_non_annualised_roa",
                    category="annualisation_basis",
                    severity="WARNING",
                    title="HDFC Bank Quarterly ROA Uses a Separate Annualisation Basis",
                    description=(
                        "HDFC Bank reports quarterly ROA. ICICI Bank and Axis Bank report annualised ROA. "
                        "Historical rows under hdfc_non_annualised_roa are kept in the quarantine register, "
                        "outside the annualised peer rankings."
                    ),
                    affected_entities=sorted({r.company_id for r in non_ann_q}),
                    affected_periods=sorted({r.period_id for r in non_ann_q}),
                )
            )
        na_bank = [r for r in missing_records if r.null_reason_type == "not_applicable"]
        if na_bank:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_bank_consolidated_npa_na",
                    category="scope_boundary",
                    severity="INFO",
                    title="Consolidated NPA Placeholder Preserved as N/A",
                    description=(
                        "HDFC Bank consolidated SEBI Reg 33 XBRL uses 0.0 placeholder for consolidated NPA ratios across "
                        "bank and insurance/NBFC subsidiaries; preserved as SQL NULL (not_applicable)."
                    ),
                    affected_entities=sorted({r.company_id for r in na_bank}),
                    affected_periods=sorted({r.period_id for r in na_bank}),
                )
            )
        limitations.append(
            LimitationItem(
                limitation_id="lim_bank_casa_basis_meb_vs_qab",
                category="methodology_comparability",
                severity="INFO",
                title="CASA Methodology Divergence (MEB vs. QAB)",
                description=(
                    "HDFC Bank and Axis Bank headline Period-End (MEB) CASA ratios whereas ICICI Bank headlines "
                    "Quarterly Average Balance (QAB) CASA ratios; compare peer levels alongside basis notes."
                ),
                affected_entities=["hdfc", "icici", "axis"],
                affected_periods=[],
            )
        )
        limitations.append(
            LimitationItem(
                limitation_id="lim_bank_covered_peer_share",
                category="sector_coverage",
                severity="INFO",
                title="Covered 3-Bank Scope vs. RBI Scheduled Commercial Bank Totals",
                description=(
                    "HDFC Bank, ICICI Bank, and Axis Bank represent ~24-25% of RBI Scheduled Commercial Bank deposits; "
                    "covered 3-bank sums must never be interpreted as Indian banking-sector totals."
                ),
                affected_entities=["hdfc", "icici", "axis"],
                affected_periods=[],
            )
        )
        if period_count < 8:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_short_historical_horizon",
                    category="statistical_horizon",
                    severity="INFO",
                    title=f"Short Historical Sample Horizon (n={period_count} Quarters)",
                    description=(
                        f"Only {period_count} quarters exist in the current store; multi-year CAGR is gated at "
                        "min_periods=8 and min_years=2.0 by default, and findings are strictly descriptive."
                    ),
                    affected_entities=[],
                    affected_periods=[],
                )
            )
        if any(issue.severity == "ERROR" for issue in validation_issues):
            err_issues = [i for i in validation_issues if i.severity == "ERROR"]
            limitations.append(
                LimitationItem(
                    limitation_id="lim_validation_errors",
                    category="validation_error",
                    severity="ERROR",
                    title=f"Validation Errors Detected ({len(err_issues)})",
                    description="One or more ERROR-severity validation findings exist in validation_issues.",
                    affected_entities=sorted({i.entity_ref for i in err_issues}),
                    affected_periods=[],
                )
            )
        return limitations

    if quarantined_records:
        structural_q = [
            r
            for r in quarantined_records
            if r.review_reason and ("structural break" in r.review_reason.lower() or "m2m" in r.review_reason.lower())
        ]
        if structural_q:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_trai_m2m_structural_break",
                    category="structural_break",
                    severity="WARNING",
                    title="TRAI Dec-2025 (2025-Q4) M2M Structural Break",
                    description=(
                        "Bharti Airtel's Dec-2025 TRAI wireless subscriber base reflects M2M cellular connection "
                        "consolidation (+71.72M). Quarantined from default rankings/HHI; post-2025-Q4 TRAI YoY and "
                        "indexed trajectories carry STRUCTURAL_BREAK_CAVEAT warnings."
                    ),
                    affected_entities=sorted({r.company_id for r in structural_q}),
                    affected_periods=sorted({r.period_id for r in structural_q}),
                )
            )

        quarantined_cells = {
            (cell.company_id, cell.reporting_scope, cell.period_id, cell.metric_id)
            for cell in coverage_matrix
            if cell.coverage_status == "quarantined"
        }
        qpir_q = [
            r
            for r in quarantined_records
            if r.review_reason
            and "pending" in r.review_reason.lower()
            and "qpir" in r.review_reason.lower()
            and (r.company_id, r.reporting_scope, r.period_id, r.metric_id) in quarantined_cells
        ]
        if qpir_q:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_trai_pending_qpir",
                    category="provisional_regulatory_filing",
                    severity="WARNING",
                    title="TRAI Provisional Shares Pending Official QPIR",
                    description=(
                        "Provisional TRAI wireless press-release annexure shares/subscribers remain quarantined "
                        "until the authoritative Quarterly Performance Indicators Report (QPIR) is published."
                    ),
                    affected_entities=sorted({r.company_id for r in qpir_q}),
                    affected_periods=sorted({r.period_id for r in qpir_q}),
                )
            )

        restatement_q = [
            r
            for r in quarantined_records
            if r.review_reason and "superseded" in r.review_reason.lower()
        ]
        if restatement_q:
            limitations.append(
                LimitationItem(
                    limitation_id="lim_superseded_restatements",
                    category="duplicate_resolution",
                    severity="INFO",
                    title="Superseded Filing Versions Quarantined",
                    description=(
                        "Older filing figures superseded by later comparative BSE/IR restatements are preserved "
                        "in audit tables and excluded from active analytical views."
                    ),
                    affected_entities=sorted({r.company_id for r in restatement_q}),
                    affected_periods=sorted({r.period_id for r in restatement_q}),
                )
            )

    na_records = [r for r in missing_records if r.null_reason_type == "not_applicable"]
    if na_records:
        limitations.append(
            LimitationItem(
                limitation_id="lim_structurally_not_applicable_arpu",
                category="scope_boundary",
                severity="INFO",
                title="Global Consolidated Multi-Currency ARPU Structurally N/A",
                description=(
                    "Multi-geography consolidated scopes (e.g., Bharti Airtel global consolidated_group) "
                    "do not compute a single-currency ARPU; preserved as explicit SQL NULL (not_applicable)."
                ),
                affected_entities=sorted({r.company_id for r in na_records}),
                affected_periods=sorted({r.period_id for r in na_records}),
            )
        )

    unknown_records = [r for r in missing_records if r.null_reason_type == "unknown_not_disclosed"]
    if unknown_records:
        limitations.append(
            LimitationItem(
                limitation_id="lim_unreported_company_disclosures",
                category="disclosure_gap",
                severity="INFO",
                title="Unreported Quarterly Disclosures Preserved as NULL",
                description=(
                    "Unreported quarterly items (such as standalone Jio JPL CAPEX, Vi Q1 FY27 BSE Reg 33 CAPEX, "
                    "and intermediate RJIL slide EBITDA margins) are preserved as NULL rather than zero-filled or imputed."
                ),
                affected_entities=sorted({r.company_id for r in unknown_records}),
                affected_periods=sorted({r.period_id for r in unknown_records}),
            )
        )

    if has_pre_indas116_scope:
        limitations.append(
            LimitationItem(
                limitation_id="lim_indas116_accounting_basis",
                category="accounting_standard",
                severity="WARNING",
                title="Ind AS 116 vs. Pre-Ind AS 116 Lease Accounting Wedge",
                description=(
                    "Post-Ind AS 116 reported EBITDA capitalizes tower/lease obligations (~20.9-22.0 pp higher margin "
                    "for Vodafone Idea) and must never be pooled with Pre-Ind AS 116 Cash EBITDA."
                ),
                affected_entities=["vi"],
                affected_periods=[],
            )
        )

    if period_count < 8:
        limitations.append(
            LimitationItem(
                limitation_id="lim_short_historical_horizon",
                category="statistical_horizon",
                severity="INFO",
                title=f"Short Historical Sample Horizon (n={period_count} Quarters)",
                description=(
                    f"Only {period_count} quarters exist in the current store; multi-year CAGR is gated at "
                    "min_periods=8 and min_years=2.0 by default, and findings are strictly descriptive."
                ),
                affected_entities=[],
                affected_periods=[],
            )
        )

    if any(issue.severity == "ERROR" for issue in validation_issues):
        err_issues = [i for i in validation_issues if i.severity == "ERROR"]
        limitations.append(
            LimitationItem(
                limitation_id="lim_validation_errors",
                category="validation_error",
                severity="ERROR",
                title=f"Validation Errors Detected ({len(err_issues)})",
                description="One or more ERROR-severity validation findings exist in validation_issues.",
                affected_entities=sorted({i.entity_ref for i in err_issues}),
                affected_periods=[],
            )
        )

    return limitations


@router.get(
    "/quality/overview",
    response_model=DataQualityOverviewResponse,
    summary="Data quality profile, coverage matrix, quarantine log, and limitations",
)
def get_quality_overview(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    only_gaps: bool = Query(default=False, description="When True, filter coverage_matrix to non-valid gap cells only."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> DataQualityOverviewResponse:
    """Run Phase 2/3 profiling and coverage diagnostics over read-only DuckDB."""
    norm_industry = validate_supported_industry(industry_id)
    snapshot = read_public_json(settings, PUBLIC_OVERVIEWS) or {}
    saved = snapshot.get("quality_by_industry", {}).get(norm_industry)
    if saved is not None:
        report = DataQualityOverviewResponse.model_validate(saved)
        if only_gaps:
            report.only_gaps = True
            report.coverage_matrix = [cell for cell in report.coverage_matrix if cell.coverage_status != "valid"]
        return report

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="quality.overview",
        key=(norm_industry, bool(only_gaps), getattr(db, "allow_local_sources", True)),
        builder=lambda: _build_quality_overview_response(
            norm_industry=norm_industry,
            only_gaps=only_gaps,
            db=db,
        ),
    )


def _build_quality_overview_response(
    *,
    norm_industry: str,
    only_gaps: bool,
    db: QuantourDatabase,
) -> DataQualityOverviewResponse:

    obs_df = execute_readonly_sql(
        "SELECT * FROM observations WHERE industry_id = ? ORDER BY company_id, period_id, metric_id",
        [norm_industry],
        db=db,
    )
    sources_df = execute_readonly_sql(
        "SELECT * FROM sources WHERE industry_id = ? ORDER BY source_id",
        [norm_industry],
        db=db,
    )
    comp_df = execute_readonly_sql(
        "SELECT company_id FROM companies WHERE industry_id = ? ORDER BY company_id",
        [norm_industry],
        db=db,
    )
    period_df = execute_readonly_sql(
        "SELECT period_id FROM reporting_periods ORDER BY period_start_date ASC",
        db=db,
    )
    metric_df = execute_readonly_sql(
        "SELECT metric_id FROM metrics WHERE industry_id = ? ORDER BY metric_id",
        [norm_industry],
        db=db,
    )

    companies = [str(v) for v in comp_df["company_id"].tolist()] if not comp_df.empty else []
    periods = [str(v) for v in period_df["period_id"].tolist()] if not period_df.empty else []
    metrics = [str(v) for v in metric_df["metric_id"].tolist()] if not metric_df.empty else []

    profile = run_full_profile(
        obs_df,
        sources_df,
        companies=companies,
        periods=periods,
        metrics=metrics,
    )

    value_state_df = profile["missing"]["value_state_breakdown"]
    value_state_breakdown = [
        ValueStateBreakdownItem(
            value_state=clean_req_str(row.get("value_state")),
            count=clean_int(row.get("count")) or 0,
        )
        for _, row in value_state_df.iterrows()
    ] if value_state_df is not None and not value_state_df.empty else []

    prov_summary_df = profile["provenance"]["summary"]
    provenance_summary = [
        ProvenanceFieldSummaryItem(
            provenance_field=clean_req_str(row.get("provenance_field")),
            present_count=clean_int(row.get("present_count")) or 0,
            total_non_null=clean_int(row.get("total_non_null")) or 0,
            completeness_pct=clean_float(row.get("completeness_pct")) or 0.0,
        )
        for _, row in prov_summary_df.iterrows()
    ] if prov_summary_df is not None and not prov_summary_df.empty else []

    # Coverage diagnostics (both full summary counts and requested matrix rows)
    full_cov = get_coverage_diagnostics(industry_id=norm_industry, only_gaps=False, db=db)
    full_cov_counts = (
        full_cov.value.get("counts_by_status", {})
        if isinstance(full_cov.value, dict)
        else {}
    )
    gaps_df = query_data_coverage_gaps(db=db, industry_id=norm_industry, only_gaps=only_gaps)
    coverage_matrix = coverage_cells_from_df(gaps_df)

    prov_df = query_source_provenance(db=db, industry_id=norm_industry)
    quarantined_df = query_observation_audit(
        db=db, industry_id=norm_industry, validation_status="quarantined"
    )
    missing_df = query_observation_audit(
        db=db, industry_id=norm_industry, validation_status="missing"
    )
    quarantined_records = observation_evidence_from_frames(quarantined_df, prov_df)
    missing_records = observation_evidence_from_frames(missing_df, prov_df)

    issues_df = execute_readonly_sql(
        """
        SELECT issue_seq, run_timestamp, rule_id, severity, category, entity_ref, message, details_json
        FROM validation_issues
        WHERE industry_id = ?
        ORDER BY issue_seq ASC
        """,
        [norm_industry],
        db=db,
    )
    validation_issues: list[ValidationIssueModel] = []
    for _, row in issues_df.iterrows():
        raw_details = row.get("details_json")
        try:
            parsed_details = json.loads(str(raw_details)) if raw_details else {}
        except (TypeError, ValueError):
            parsed_details = {}
        sev = clean_req_str(row.get("severity"), "INFO")
        if sev not in {"INFO", "WARNING", "ERROR"}:
            sev = "INFO"
        validation_issues.append(
            ValidationIssueModel(
                issue_seq=clean_int(row.get("issue_seq")) or 0,
                run_timestamp=clean_iso_datetime(row.get("run_timestamp")),
                rule_id=clean_req_str(row.get("rule_id")),
                severity=sev,  # type: ignore[arg-type]
                category=clean_req_str(row.get("category")),
                entity_ref=clean_req_str(row.get("entity_ref")),
                message=clean_req_str(row.get("message")),
                details=sanitize_json_value(parsed_details) if isinstance(parsed_details, dict) else {},
            )
        )

    get_comparable_scopes(industry_id=norm_industry, db=db)
    comparable_df = query_comparable_peer_groups(db=db, industry_id=norm_industry)
    comparable_scopes = comparable_series_from_df(comparable_df)

    status_counts = obs_df["validation_status"].value_counts().to_dict() if not obs_df.empty else {}
    needs_review_cnt = int((obs_df["review_status"] == "needs_review").sum()) if not obs_df.empty else 0

    counts = QualitySummaryCountsModel(
        total_observations=int(len(obs_df)),
        valid_count=int(status_counts.get("valid", 0)),
        quarantined_count=int(status_counts.get("quarantined", 0)),
        missing_count=int(status_counts.get("missing", 0)),
        needs_review_count=needs_review_cnt,
        coverage_cells_total=int(full_cov.value.get("total_cells", 0)) if isinstance(full_cov.value, dict) else 0,
        coverage_valid_count=int(full_cov_counts.get("valid", 0)),
        coverage_quarantined_count=int(full_cov_counts.get("quarantined", 0)),
        coverage_missing_na_count=int(full_cov_counts.get("missing_not_applicable", 0)),
        coverage_missing_unknown_count=int(full_cov_counts.get("missing_unknown_not_disclosed", 0)),
        coverage_unrecorded_gap_count=int(full_cov_counts.get("unrecorded_gap", 0)),
        validation_errors=sum(1 for i in validation_issues if i.severity == "ERROR"),
        validation_warnings=sum(1 for i in validation_issues if i.severity == "WARNING"),
        validation_info=sum(1 for i in validation_issues if i.severity == "INFO"),
        source_provenance_count=int(len(prov_df)),
    )

    has_pre_indas116 = (
        not obs_df.empty and "pre_indas116_cash" in set(obs_df["scope_group"].dropna().astype(str))
    )
    unresolved_limitations = _build_unresolved_limitations(
        industry_id=norm_industry,
        coverage_matrix=coverage_matrix,
        quarantined_records=quarantined_records,
        missing_records=missing_records,
        validation_issues=validation_issues,
        period_count=len(periods),
        has_pre_indas116_scope=has_pre_indas116,
    )

    return DataQualityOverviewResponse(
        industry_id=norm_industry,
        only_gaps=only_gaps,
        counts=counts,
        value_state_breakdown=value_state_breakdown,
        provenance_summary=provenance_summary,
        coverage_matrix=coverage_matrix,
        quarantined_records=quarantined_records,
        missing_records=missing_records,
        validation_issues=validation_issues,
        comparable_scopes=comparable_scopes,
        unresolved_limitations=unresolved_limitations,
    )
