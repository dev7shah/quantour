"""Report templates, section catalog, and strict configuration validation (R2, R3)."""

from __future__ import annotations

from collections.abc import Sequence

from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql
from quantour.industries.registry import get_adapter, list_supported_industries
from quantour.reports.schemas import (
    ReportConfig,
    ReportTemplateMetadata,
    ReportType,
    ResearchDepth,
    SectionKey,
)

TEMPLATE_VERSION = "phase8-template-v1"

SECTION_CATALOG: dict[SectionKey, tuple[int, str, str]] = {
    "executive_summary": (
        1,
        "Executive Summary",
        "Decision-ready takeaways, headline benchmark summary, and prioritized material changes.",
    ),
    "industry_overview": (
        2,
        "Industry Overview",
        "Sector coverage perimeter, reporting entities, accounting standards, and timeline context.",
    ),
    "revenue_performance": (
        3,
        "Revenue Performance",
        "Operating revenue trajectories, QoQ/YoY expansion, and comparability boundaries.",
    ),
    "ebitda_profitability": (
        4,
        "EBITDA & Profitability",
        "EBITDA margins, bps/pp expansion or contraction, and Post- vs. Pre-Ind AS 116 reconciliation.",
    ),
    "capex_intensity": (
        5,
        "CAPEX & Investment Intensity",
        "Capital investment ratio (CAPEX / Revenue) preserving disclosure gaps without zero-filling.",
    ),
    "arpu_subscribers": (
        6,
        "ARPU & Subscribers",
        "Monthly ARPU monetization, subscriber trajectories, and operator scope boundaries.",
    ),
    "market_share_hhi": (
        7,
        "Market Share & Concentration",
        "TRAI regulatory wireless market shares, structural breaks, and coverage-gated HHI bounds.",
    ),
    "deposit_loan_growth": (
        3,
        "Deposit & Loan Growth",
        "Total deposits, net advances, QoQ/YoY balance sheet momentum, and RBI SCB macro comparison.",
    ),
    "funding_composition": (
        4,
        "Funding Composition & CASA",
        "CASA funding mix (MEB vs QAB methodology notes) and Credit-to-Deposit ratio shifts.",
    ),
    "nii_net_interest_margin": (
        5,
        "Net Interest Income & Margins",
        "Interest income/expense spread, NII trajectory, and bank-reported annualised NIM trends.",
    ),
    "banking_profitability": (
        6,
        "Profitability & Operating Efficiency",
        "Operating income, PPOP, PAT, Cost-to-Income efficiency, and annualised ROA (excluding non-annualised XBRL cells).",
    ),
    "asset_quality": (
        7,
        "Asset Quality (GNPA, NNPA & PCR)",
        "Gross NPA quantum, GNPA% and NNPA% credit cycle shifts, and Specific Provision Coverage Ratio.",
    ),
    "capital_adequacy": (
        8,
        "Capital Adequacy (CRAR & CET1)",
        "Basel III Total CRAR and CET1 buffers relative to RBI regulatory minimums including D-SIB context.",
    ),
    "competitive_benchmarking": (
        9,
        "Competitive Benchmarking",
        "Cross-peer rankings, peer means/medians, and variance against comparable peers.",
    ),
    "revenue_growth_decomposition": (
        10,
        "Revenue Growth Decomposition",
        "Discrete subscriber volume, ARPU pricing, and interaction decomposition over valid intervals.",
    ),
    "strategic_commentary": (
        11,
        "Strategic Developments & Management Commentary",
        "Grounded qualitative disclosures and management statements extracted with [DOC-k] provenance.",
    ),
    "risks_limitations": (
        12,
        "Risks, Uncertainties & Analytical Limitations",
        "Quarantined series, unresolved data quality gaps, small-sample constraints, and scope caveats.",
    ),
    "calculation_methodology": (
        13,
        "Calculation Methodology",
        "Exact mathematical definitions, additivity rules, materiality thresholds, and scope guards.",
    ),
    "source_references": (
        14,
        "Source References",
        "Verified primary investor releases, exchange filings, and regulatory document registry.",
    ),
}

REPORT_TEMPLATES: dict[ReportType, ReportTemplateMetadata] = {
    "quarterly_industry_benchmark": ReportTemplateMetadata(
        report_type="quarterly_industry_benchmark",
        title="Quarterly Industry Performance Benchmark",
        description=(
            "Flagship comprehensive sector briefing combining scope-isolated financial benchmarking, "
            "material change detection, revenue decomposition, TRAI concentration bounds, and grounded filing commentary."
        ),
        template_version=TEMPLATE_VERSION,
        is_flagship=True,
        min_companies=2,
        max_companies=10,
        default_companies=["jio", "airtel", "vi"],
        default_scope_group="india_operator_reported",
        supported_sections=[
            "executive_summary",
            "industry_overview",
            "revenue_performance",
            "ebitda_profitability",
            "capex_intensity",
            "arpu_subscribers",
            "market_share_hhi",
            "competitive_benchmarking",
            "revenue_growth_decomposition",
            "strategic_commentary",
            "risks_limitations",
            "calculation_methodology",
            "source_references",
        ],
        default_sections_by_depth={
            "executive": [
                "executive_summary",
                "competitive_benchmarking",
                "revenue_performance",
                "ebitda_profitability",
                "market_share_hhi",
                "risks_limitations",
                "source_references",
            ],
            "standard": [
                "executive_summary",
                "industry_overview",
                "revenue_performance",
                "ebitda_profitability",
                "capex_intensity",
                "arpu_subscribers",
                "market_share_hhi",
                "competitive_benchmarking",
                "revenue_growth_decomposition",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
            "deep_dive": [
                "executive_summary",
                "industry_overview",
                "revenue_performance",
                "ebitda_profitability",
                "capex_intensity",
                "arpu_subscribers",
                "market_share_hhi",
                "competitive_benchmarking",
                "revenue_growth_decomposition",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
        },
        default_metrics=[
            "revenue",
            "ebitda",
            "ebitda_margin",
            "capex",
            "arpu",
            "subscribers",
            "market_share",
        ],
        notes=[
            "Isolates India Operator Reported, JPL Consolidated, Airtel Global Consolidated, Pre-Ind AS 116 Cash EBITDA, and TRAI Wireless scopes.",
            "Uses quarterly TRAI reports for authoritative market shares and retains provisional estimates for audit.",
        ],
    ),
    "company_intelligence_briefing": ReportTemplateMetadata(
        report_type="company_intelligence_briefing",
        title="Company Intelligence Briefing",
        description=(
            "Single-operator deep dive uniting historical KPI trajectories, period-over-period materiality alerts, "
            "growth decomposition, disclosure commentary, and entity-specific reporting caveats."
        ),
        template_version=TEMPLATE_VERSION,
        is_flagship=False,
        min_companies=1,
        max_companies=1,
        default_companies=["airtel"],
        default_scope_group="india_operator_reported",
        supported_sections=[
            "executive_summary",
            "industry_overview",
            "revenue_performance",
            "ebitda_profitability",
            "capex_intensity",
            "arpu_subscribers",
            "revenue_growth_decomposition",
            "strategic_commentary",
            "risks_limitations",
            "calculation_methodology",
            "source_references",
        ],
        default_sections_by_depth={
            "executive": [
                "executive_summary",
                "revenue_performance",
                "ebitda_profitability",
                "arpu_subscribers",
                "risks_limitations",
                "source_references",
            ],
            "standard": [
                "executive_summary",
                "revenue_performance",
                "ebitda_profitability",
                "capex_intensity",
                "arpu_subscribers",
                "revenue_growth_decomposition",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
            "deep_dive": [
                "executive_summary",
                "industry_overview",
                "revenue_performance",
                "ebitda_profitability",
                "capex_intensity",
                "arpu_subscribers",
                "revenue_growth_decomposition",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
        },
        default_metrics=["revenue", "ebitda", "ebitda_margin", "capex", "arpu", "subscribers"],
        notes=[
            "Requires exactly one target company_id.",
            "Respects per-entity scope boundaries (e.g., Airtel India Mobile vs. Consolidated Group; Jio RJIL vs. JPL Consolidated).",
        ],
    ),
    "competitive_benchmarking_report": ReportTemplateMetadata(
        report_type="competitive_benchmarking_report",
        title="Competitive Benchmarking Report",
        description=(
            "Cross-company peer scorecard ranking operators within a single comparable scope group, "
            "analyzing spread vs. peer mean, ranking shifts, and TRAI market share positioning."
        ),
        template_version=TEMPLATE_VERSION,
        is_flagship=False,
        min_companies=2,
        max_companies=10,
        default_companies=["jio", "airtel", "vi"],
        default_scope_group="india_operator_reported",
        supported_sections=[
            "executive_summary",
            "competitive_benchmarking",
            "revenue_performance",
            "ebitda_profitability",
            "arpu_subscribers",
            "capex_intensity",
            "market_share_hhi",
            "revenue_growth_decomposition",
            "risks_limitations",
            "calculation_methodology",
            "source_references",
        ],
        default_sections_by_depth={
            "executive": [
                "executive_summary",
                "competitive_benchmarking",
                "market_share_hhi",
                "risks_limitations",
                "source_references",
            ],
            "standard": [
                "executive_summary",
                "competitive_benchmarking",
                "revenue_performance",
                "ebitda_profitability",
                "arpu_subscribers",
                "capex_intensity",
                "market_share_hhi",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
            "deep_dive": [
                "executive_summary",
                "competitive_benchmarking",
                "revenue_performance",
                "ebitda_profitability",
                "arpu_subscribers",
                "capex_intensity",
                "market_share_hhi",
                "revenue_growth_decomposition",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
        },
        default_metrics=[
            "revenue",
            "ebitda",
            "ebitda_margin",
            "capex",
            "arpu",
            "subscribers",
            "market_share",
        ],
        notes=[
            "Requires two or more companies and enforces single-scope comparability in every ranking table.",
        ],
    ),
    "data_integrity_coverage_report": ReportTemplateMetadata(
        report_type="data_integrity_coverage_report",
        title="Data Integrity & Coverage Report",
        description=(
            "Auditable governance briefing detailing observation validity vs. quarantine partitions, "
            "structural breaks, explicit NULL classifications, RAG document coverage, and unresolved limitations."
        ),
        template_version=TEMPLATE_VERSION,
        is_flagship=False,
        min_companies=1,
        max_companies=10,
        default_companies=["jio", "airtel", "vi"],
        default_scope_group="india_operator_reported",
        supported_sections=[
            "executive_summary",
            "industry_overview",
            "market_share_hhi",
            "risks_limitations",
            "calculation_methodology",
            "source_references",
        ],
        default_sections_by_depth={
            "executive": [
                "executive_summary",
                "risks_limitations",
                "source_references",
            ],
            "standard": [
                "executive_summary",
                "industry_overview",
                "market_share_hhi",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
            "deep_dive": [
                "executive_summary",
                "industry_overview",
                "market_share_hhi",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
        },
        default_metrics=[
            "revenue",
            "ebitda",
            "ebitda_margin",
            "capex",
            "arpu",
            "subscribers",
            "market_share",
        ],
        notes=[
            "Never interpolates missing disclosures or overrides quarantined regulatory records.",
        ],
    ),
    "quarterly_banking_benchmark": ReportTemplateMetadata(
        report_type="quarterly_banking_benchmark",
        template_version=TEMPLATE_VERSION,
        title="Quarterly Banking Performance Benchmark",
        description=(
            "Executive banking intelligence report covering deposit and net advances momentum, CASA funding mix, "
            "NII and reported NIM, operating efficiency, annualised ROA (isolating non-annualised XBRL quirks), "
            "GNPA/NNPA/Specific PCR asset quality, Basel III CRAR & CET1 capital buffers, peer rankings, and "
            "management/RBI commentary."
        ),
        is_flagship=True,
        min_companies=1,
        max_companies=3,
        default_companies=["hdfc", "icici", "axis"],
        default_scope_group="banking_standalone",
        supported_sections=[
            "executive_summary",
            "deposit_loan_growth",
            "funding_composition",
            "nii_net_interest_margin",
            "banking_profitability",
            "asset_quality",
            "capital_adequacy",
            "competitive_benchmarking",
            "strategic_commentary",
            "risks_limitations",
            "calculation_methodology",
            "source_references",
        ],
        default_sections_by_depth={
            "executive": [
                "executive_summary",
                "deposit_loan_growth",
                "nii_net_interest_margin",
                "asset_quality",
                "risks_limitations",
            ],
            "standard": [
                "executive_summary",
                "deposit_loan_growth",
                "funding_composition",
                "nii_net_interest_margin",
                "banking_profitability",
                "asset_quality",
                "capital_adequacy",
                "competitive_benchmarking",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
            "deep_dive": [
                "executive_summary",
                "deposit_loan_growth",
                "funding_composition",
                "nii_net_interest_margin",
                "banking_profitability",
                "asset_quality",
                "capital_adequacy",
                "competitive_benchmarking",
                "strategic_commentary",
                "risks_limitations",
                "calculation_methodology",
                "source_references",
            ],
        },
        default_metrics=[
            "deposits",
            "advances",
            "credit_to_deposit_ratio",
            "casa_ratio",
            "net_interest_income",
            "net_interest_margin",
            "operating_profit",
            "profit_after_tax",
            "cost_to_income_ratio",
            "roa",
            "gross_npa_ratio",
            "net_npa_ratio",
            "provision_coverage_ratio",
            "crar",
            "cet1_ratio",
        ],
        notes=[
            "Standalone banking perimeter is strictly separated from Consolidated filings and HDFC non-annualised XBRL ROA.",
            "Covered 3-bank totals (~24-25% of Indian SCB deposits) are never presented as Indian banking-sector totals.",
        ],
    ),
}


def list_report_templates(industry_id: str | None = None) -> list[ReportTemplateMetadata]:
    """Return ordered supported report templates filtered cleanly by optional `industry_id`."""
    if industry_id == "banking":
        return [
            REPORT_TEMPLATES["quarterly_banking_benchmark"],
        ]
    if industry_id == "telecom":
        return [
            REPORT_TEMPLATES["quarterly_industry_benchmark"],
            REPORT_TEMPLATES["company_intelligence_briefing"],
            REPORT_TEMPLATES["competitive_benchmarking_report"],
            REPORT_TEMPLATES["data_integrity_coverage_report"],
        ]
    return [
        REPORT_TEMPLATES["quarterly_industry_benchmark"],
        REPORT_TEMPLATES["quarterly_banking_benchmark"],
        REPORT_TEMPLATES["company_intelligence_briefing"],
        REPORT_TEMPLATES["competitive_benchmarking_report"],
        REPORT_TEMPLATES["data_integrity_coverage_report"],
    ]


def get_report_template(report_type: ReportType) -> ReportTemplateMetadata:
    """Return metadata for a supported report template."""
    if report_type not in REPORT_TEMPLATES:
        raise ValueError(
            f"Unsupported report_type '{report_type}'. Supported types: {sorted(REPORT_TEMPLATES)}."
        )
    return REPORT_TEMPLATES[report_type]


def resolve_sections_for_config(
    template: ReportTemplateMetadata,
    requested_sections: Sequence[SectionKey],
    depth: ResearchDepth,
) -> list[SectionKey]:
    """Resolve and order sections while rejecting sections unsupported by the chosen template."""
    supported_set = set(template.supported_sections)
    if requested_sections:
        invalid = [s for s in requested_sections if s not in supported_set]
        if invalid:
            raise ValueError(
                f"Section(s) {invalid} are not supported by template '{template.report_type}'. "
                f"Supported sections: {template.supported_sections}."
            )
        chosen = list(dict.fromkeys(requested_sections))
    else:
        chosen = list(template.default_sections_by_depth[depth])

    chosen.sort(key=lambda key: SECTION_CATALOG[key][0])
    return chosen


def validate_report_config(
    config: ReportConfig,
    *,
    db: QuantourDatabase,
) -> tuple[ReportConfig, ReportTemplateMetadata, dict[str, int]]:
    """Validate `ReportConfig` against live catalog dimensions, scope rules, and template constraints.

    Returns `(normalized_config, template, period_order_map)`.
    Raises `ValueError` on any invalid industry, company, period, metric, scope, or template constraint.
    """
    if not db.read_only:
        raise PermissionError(
            "Report validation and generation require QuantourDatabase(..., read_only=True)."
        )

    supported_industries = list_supported_industries()
    if config.industry_id not in supported_industries:
        raise ValueError(
            f"Unsupported industry_id '{config.industry_id}'. Supported industries: {supported_industries}."
        )

    template = get_report_template(config.report_type)
    if config.report_type == "quarterly_banking_benchmark" and config.industry_id != "banking":
        raise ValueError(
            "Report template 'quarterly_banking_benchmark' is only valid for industry_id='banking'."
        )
    if config.report_type == "quarterly_industry_benchmark" and config.industry_id != "telecom":
        raise ValueError(
            "Report template 'quarterly_industry_benchmark' is only valid for industry_id='telecom'; use 'quarterly_banking_benchmark' for banking."
        )
    adapter = get_adapter(config.industry_id)

    comp_df = execute_readonly_sql(
        "SELECT company_id FROM companies WHERE industry_id = ? ORDER BY company_id",
        [config.industry_id],
        db=db,
    )
    valid_companies = [str(v) for v in comp_df["company_id"].tolist()] if not comp_df.empty else []

    resolved_companies = config.company_ids or list(template.default_companies)
    unknown_companies = [c for c in resolved_companies if c not in valid_companies]
    if unknown_companies:
        raise ValueError(
            f"Unknown company_id(s) {unknown_companies} for industry '{config.industry_id}'. "
            f"Valid companies: {valid_companies}."
        )
    if len(resolved_companies) < template.min_companies:
        raise ValueError(
            f"Template '{template.report_type}' requires at least {template.min_companies} company_id(s); "
            f"received {len(resolved_companies)} ({resolved_companies})."
        )
    if len(resolved_companies) > template.max_companies:
        raise ValueError(
            f"Template '{template.report_type}' allows at most {template.max_companies} company_id(s); "
            f"received {len(resolved_companies)} ({resolved_companies})."
        )

    period_df = execute_readonly_sql(
        "SELECT period_id FROM reporting_periods ORDER BY period_start_date ASC",
        db=db,
    )
    ordered_periods = [str(v) for v in period_df["period_id"].tolist()] if not period_df.empty else []
    period_order = {pid: idx for idx, pid in enumerate(ordered_periods)}

    if config.reporting_period not in period_order:
        raise ValueError(
            f"Unknown reporting_period '{config.reporting_period}'. Available periods: {ordered_periods}."
        )

    resolved_comparison = config.comparison_period
    if resolved_comparison is None:
        curr_idx = period_order[config.reporting_period]
        resolved_comparison = ordered_periods[curr_idx - 1] if curr_idx > 0 else None
    elif resolved_comparison not in period_order:
        raise ValueError(
            f"Unknown comparison_period '{resolved_comparison}'. Available periods: {ordered_periods}."
        )
    elif period_order[resolved_comparison] >= period_order[config.reporting_period]:
        raise ValueError(
            f"comparison_period '{resolved_comparison}' must precede reporting_period '{config.reporting_period}'."
        )

    metric_df = execute_readonly_sql(
        "SELECT metric_id FROM metrics WHERE industry_id = ? ORDER BY metric_id",
        [config.industry_id],
        db=db,
    )
    valid_metrics = [str(v) for v in metric_df["metric_id"].tolist()] if not metric_df.empty else []
    resolved_metrics = config.metrics or list(template.default_metrics)
    unknown_metrics = [m for m in resolved_metrics if m not in valid_metrics]
    if unknown_metrics:
        raise ValueError(
            f"Unknown metric(s) {unknown_metrics} for industry '{config.industry_id}'. "
            f"Valid metrics: {valid_metrics}."
        )

    scope_groups = (
        set(adapter.get_scope_groups().keys()) if hasattr(adapter, "get_scope_groups") else set()
    )
    scope_df = execute_readonly_sql(
        "SELECT DISTINCT scope_group FROM observations WHERE industry_id = ?",
        [config.industry_id],
        db=db,
    )
    observed_groups = {str(v) for v in scope_df["scope_group"].tolist()} if not scope_df.empty else set()
    all_scope_groups = sorted(scope_groups | observed_groups)
    if config.reporting_scope not in all_scope_groups:
        raise ValueError(
            f"Unsupported reporting_scope (scope_group) '{config.reporting_scope}'. "
            f"Allowed scope groups: {all_scope_groups}."
        )

    resolved_sections = resolve_sections_for_config(
        template,
        config.selected_sections,
        config.research_depth,
    )

    normalized = config.model_copy(
        update={
            "company_ids": resolved_companies,
            "comparison_period": resolved_comparison,
            "metrics": resolved_metrics,
            "selected_sections": resolved_sections,
        }
    )
    return normalized, template, period_order
