"""Strict Pydantic v2 request/response schemas for the Quantour Intelligence API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JsonScalar = str | int | float | bool | None
JsonDetailValue = (
    JsonScalar
    | list[JsonScalar | dict[str, JsonScalar]]
    | dict[str, JsonScalar | list[JsonScalar]]
)

AnalyticsStatusLiteral = Literal["ok", "insufficient_data", "blocked"]
DiagnosticSeverityLiteral = Literal["INFO", "WARNING", "ERROR"]
TieMethodLiteral = Literal["min", "dense", "average"]
ValidationStatusLiteral = Literal["valid", "quarantined", "missing", "pending"]
InsightCategoryLiteral = Literal[
    "growth_divergence",
    "monetization",
    "margin_dynamics",
    "peer_leadership",
    "market_structure",
    "capital_intensity",
    "accounting_reconciliation",
    "funding_growth",
    "margin_spread",
    "asset_quality",
    "capital_adequacy",
    "operating_efficiency",
    "sector_context",
]


class ApiBaseModel(BaseModel):
    """Base Pydantic v2 model with strict extra handling disabled on outputs."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


# ---------------------------------------------------------------------------
# Shared Provenance, Diagnostic, and Error Envelopes
# ---------------------------------------------------------------------------


class SourceReferenceModel(ApiBaseModel):
    """Traceable primary or regulatory document citation."""

    source_id: str = Field(description="Canonical source identifier.")
    title: str = Field(default="", description="Official source document title.")
    publisher: str = Field(default="", description="Publishing company or regulatory body.")
    publication_date: str | None = Field(default=None, description="ISO publication date.")
    page_number: int | None = Field(default=None, description="1-indexed PDF page number.")
    document_url: str | None = Field(default=None, description="Official document URL.")
    landing_page_url: str | None = Field(default=None, description="Official investor/regulator landing page.")
    sha256_checksum: str | None = Field(default=None, description="SHA-256 checksum of cached PDF.")
    evidence_snippet: str | None = Field(default=None, description="Exact extracted snippet or table line.")


class DiagnosticMessageModel(ApiBaseModel):
    """Structured diagnostic emitted by comparability, additivity, or coverage guards."""

    code: str = Field(description="Machine-readable diagnostic code.")
    severity: DiagnosticSeverityLiteral = Field(description="Diagnostic severity level.")
    message: str = Field(description="Human-readable diagnostic explanation.")
    details: dict[str, JsonDetailValue] = Field(
        default_factory=dict,
        description="Structured diagnostic context fields.",
    )


class ErrorDetailModel(ApiBaseModel):
    """Structured error detail payload returned in ErrorEnvelope."""

    code: str = Field(description="Machine-readable API error code.")
    message: str = Field(description="Human-readable error summary.")
    status_code: int = Field(description="HTTP status code.")
    path: str | None = Field(default=None, description="Request path where the error occurred.")
    diagnostics: list[DiagnosticMessageModel] = Field(
        default_factory=list,
        description="Optional structured comparability or validation diagnostics.",
    )
    details: dict[str, JsonDetailValue] = Field(
        default_factory=dict,
        description="Optional supplementary error context.",
    )


class ErrorEnvelope(ApiBaseModel):
    """Uniform error response envelope across all API error handlers."""

    error: ErrorDetailModel = Field(description="Structured error payload.")


# ---------------------------------------------------------------------------
# System & Metadata Models
# ---------------------------------------------------------------------------


class ApiRootLinksModel(ApiBaseModel):
    """Navigable entrypoints exposed by the API root."""

    docs: str = Field(description="Swagger UI documentation path.")
    redoc: str = Field(description="ReDoc documentation path.")
    openapi: str = Field(description="OpenAPI JSON schema path.")
    health: str = Field(description="Health probe endpoint path.")
    dataset_meta: str = Field(description="Dataset metadata endpoint path.")
    industries: str = Field(description="Supported industries catalog path.")


class ApiRootResponse(ApiBaseModel):
    """Concise API root metadata with links to documentation and health endpoints."""

    service: str = Field(description="Service title.")
    version: str = Field(description="API version.")
    read_only: bool = Field(default=True, description="Indicates strictly read-only analytical mode.")
    links: ApiRootLinksModel = Field(description="Key API entrypoints.")


class HealthResponse(ApiBaseModel):
    """Read-only API and database readiness status."""

    status: Literal["ok"] = Field(description="Service health status.")
    api_title: str = Field(description="Configured API title.")
    api_version: str = Field(description="Configured API version.")
    database_ready: bool = Field(description="True when read-only DuckDB query succeeded.")
    read_only: bool = Field(description="True when DuckDB connection is strictly read-only.")
    db_path: str = Field(description="Resolved path or filename to the DuckDB store.")
    dataset_version: str = Field(description="Deterministic dataset fingerprint.")
    supported_industries: list[str] = Field(description="Currently implemented industry adapter IDs.")
    environment: Literal["development", "production"] = Field(
        default="development",
        description="Runtime environment profile.",
    )
    deployment_mode: Literal["local", "public"] = Field(
        default="local",
        description="Operating mode (local research vs public deployment).",
    )
    deployment_policy: Literal["owner_full_data", "strict_licensing"] = Field(
        default="owner_full_data",
        description="Configured deployment policy ('owner_full_data' default or optional 'strict_licensing').",
    )
    policy_selected_by: str | None = Field(
        default=None,
        description="Governance attribution when deployment_policy is active in public mode.",
    )
    data_origin: Literal["local_research", "owner_full_data", "verified_public", "synthetic_demo", "empty"] = Field(
        default="local_research",
        description="Provenance classification of active warehouse data.",
    )
    is_synthetic_demo: bool = Field(
        default=False,
        description="True only when explicitly serving the synthetic demonstration dataset.",
    )
    rag_retrieval_mode: str = Field(
        default="auto",
        description="Active document retrieval configuration mode.",
    )


class ReadinessResponse(ApiBaseModel):
    """Lightweight Kubernetes/Render readiness probe payload."""

    status: Literal["ready"] = Field(default="ready")
    database_ready: bool = Field(default=True)
    read_only: bool = Field(default=True)
    deployment_mode: Literal["local", "public"] = Field(default="local")
    environment: Literal["development", "production"] = Field(default="development")
    dataset_version: str = Field(description="Cached DuckDB dataset fingerprint.")


class DatasetCountsModel(ApiBaseModel):
    """Record counts across relational tables and observation validation states."""

    industries: int = Field(description="Implemented industries stored.")
    companies: int = Field(description="Tracked entities stored.")
    periods: int = Field(description="Reporting periods in calendar table.")
    metrics: int = Field(description="Canonical metrics defined.")
    sources: int = Field(description="Official filing/regulatory sources.")
    observations_total: int = Field(description="Total audited observation rows.")
    observations_valid: int = Field(description="Valid, non-null analytical observations.")
    observations_quarantined: int = Field(description="Quarantined observations awaiting review or superseded.")
    observations_missing: int = Field(description="Explicitly preserved NULL/missing/N/A disclosures.")
    validation_issues: int = Field(description="Persisted validation audit findings.")


class PeriodSpanModel(ApiBaseModel):
    """Chronological period coverage boundaries."""

    min_period_id: str | None = Field(default=None, description="Earliest canonical period ID.")
    max_period_id: str | None = Field(default=None, description="Latest canonical period ID.")
    period_count: int = Field(description="Number of periods available.")


class DatasetMetadataResponse(ApiBaseModel):
    """Comprehensive read-only dataset fingerprint and audit counts."""

    dataset_version: str = Field(description="Deterministic fingerprint across DB file and latest runs.")
    db_path: str = Field(description="Resolved path to DuckDB store.")
    db_size_bytes: int = Field(description="DuckDB file size in bytes.")
    db_modified_at: str = Field(description="UTC modification timestamp of DuckDB file.")
    read_only: bool = Field(default=True, description="Strictly read-only access mode.")
    supported_industries: list[str] = Field(description="Implemented industry IDs.")
    counts: DatasetCountsModel = Field(description="Table and observation status counts.")
    latest_ingested_at: str | None = Field(default=None, description="Most recent observation ingestion timestamp.")
    latest_validation_run: str | None = Field(default=None, description="Most recent validation run timestamp.")
    period_span: PeriodSpanModel = Field(description="Chronological period span.")
    non_causal_disclaimer: str = Field(description="Standard descriptive non-causal reminder.")
    environment: Literal["development", "production"] = Field(
        default="development",
        description="Runtime environment profile.",
    )
    deployment_mode: Literal["local", "public"] = Field(
        default="local",
        description="Operating mode (local research vs public deployment).",
    )
    deployment_policy: Literal["owner_full_data", "strict_licensing"] = Field(
        default="owner_full_data",
        description="Configured deployment policy ('owner_full_data' default or optional 'strict_licensing').",
    )
    policy_selected_by: str | None = Field(
        default=None,
        description="Governance attribution when deployment_policy is active in public mode.",
    )
    data_origin: Literal["local_research", "owner_full_data", "verified_public", "synthetic_demo", "empty"] = Field(
        default="local_research",
        description="Provenance classification of active warehouse data.",
    )
    is_synthetic_demo: bool = Field(
        default=False,
        description="True only when explicitly serving synthetic demonstration records.",
    )
    public_warning: str | None = Field(
        default=None,
        description="Optional demonstration or licensing banner note.",
    )


# ---------------------------------------------------------------------------
# Catalog Models
# ---------------------------------------------------------------------------


class IndustryItem(ApiBaseModel):
    """Implemented industry vertical metadata."""

    industry_id: str = Field(description="Canonical industry ID.")
    industry_name: str = Field(description="Display name.")
    description: str = Field(description="Vertical scope description.")
    default_currency: str = Field(description="Default reporting currency code.")
    company_count: int = Field(description="Number of benchmarked companies.")
    metric_count: int = Field(description="Number of canonical metrics.")
    valid_observation_count: int = Field(description="Valid analytical observations count.")


class IndustryListResponse(ApiBaseModel):
    """Catalog of implemented industry verticals."""

    items: list[IndustryItem] = Field(description="Implemented industries.")
    total: int = Field(description="Number of implemented industries.")


class CompanyProfile(ApiBaseModel):
    """Company metadata and observed reporting scopes."""

    company_id: str = Field(description="Canonical company identifier.")
    industry_id: str = Field(description="Owning industry identifier.")
    company_name: str = Field(description="Display name.")
    legal_entity_name: str = Field(description="Full legal entity name.")
    ticker: str | None = Field(default=None, description="Primary exchange ticker symbol.")
    exchange: str | None = Field(default=None, description="Primary listing exchange(s).")
    parent_company: str | None = Field(default=None, description="Parent group name if applicable.")
    reporting_fiscal_start_month: int = Field(description="Fiscal year start month (e.g., 4 for April).")
    default_reporting_scope: str = Field(description="Default company reporting scope.")
    observed_reporting_scopes: list[str] = Field(
        default_factory=list,
        description="All distinct reporting scopes present in observations.",
    )
    observed_scope_groups: list[str] = Field(
        default_factory=list,
        description="All distinct comparability scope groups present in observations.",
    )


class CompanyListResponse(ApiBaseModel):
    """Companies catalog for a supported industry."""

    industry_id: str = Field(description="Canonical industry ID.")
    items: list[CompanyProfile] = Field(description="Benchmarked company profiles.")
    total: int = Field(description="Number of companies.")


class PeriodProfile(ApiBaseModel):
    """Calendar and fiscal period alignment metadata."""

    period_id: str = Field(description="Canonical calendar quarter ID (e.g., 2026-Q3).")
    period_seq: int = Field(description="Chronological 1-indexed sequence integer.")
    fiscal_period_code: str = Field(description="Company fiscal quarter code (e.g., Q2_FY27).")
    fiscal_year: str = Field(description="Fiscal year label (e.g., FY27).")
    period_label: str = Field(description="Human-readable quarter label.")
    period_start_date: str = Field(description="ISO start date.")
    period_end_date: str = Field(description="ISO end date.")
    duration_days: int = Field(description="Quarter duration in days.")
    observation_count: int = Field(description="Total observations recorded for this period.")
    valid_count: int = Field(description="Valid analytical observations recorded for this period.")


class PeriodListResponse(ApiBaseModel):
    """Reporting periods catalog ordered chronologically."""

    industry_id: str = Field(description="Canonical industry ID.")
    items: list[PeriodProfile] = Field(description="Chronologically ordered reporting periods.")
    total: int = Field(description="Number of reporting periods.")


class MetricProfile(ApiBaseModel):
    """Canonical KPI specification with unit and additivity rules."""

    metric_id: str = Field(description="Canonical metric ID.")
    industry_id: str = Field(description="Owning industry ID.")
    metric_name: str = Field(description="Display name.")
    category: str = Field(description="Metric category (financial, operational, regulatory_market).")
    canonical_unit: str = Field(description="Canonical storage and comparison unit.")
    aggregation_method: str = Field(description="Additivity rule (flow_sum, point_in_time, ratio, share_percent).")
    is_additive_over_time: bool = Field(description="True only for flow_sum metrics additive across time.")
    is_peer_summable: bool = Field(description="True when valid to sum across distinct peers in a scope_group.")
    comparability_notes: str = Field(description="Important scope and accounting comparability guidance.")
    expected_min: float | None = Field(default=None, description="Configured minimum sanity bound.")
    expected_max: float | None = Field(default=None, description="Configured maximum sanity bound.")
    observed_scope_groups: list[str] = Field(
        default_factory=list,
        description="Scope groups containing observations for this metric.",
    )
    valid_observation_count: int = Field(description="Valid observation rows for this metric.")


class MetricListResponse(ApiBaseModel):
    """Canonical metrics catalog for an industry."""

    industry_id: str = Field(description="Canonical industry ID.")
    items: list[MetricProfile] = Field(description="Metric specifications.")
    total: int = Field(description="Number of canonical metrics.")


class ScopeGroupMetadata(ApiBaseModel):
    """Configured comparability perimeter isolating compatible reporting scopes."""

    scope_group: str = Field(description="Canonical scope group identifier.")
    description: str = Field(description="Perimeter definition and comparability rationale.")
    compatible_scopes: list[str] = Field(description="Reporting scopes grouped inside this perimeter.")
    observed_companies: list[str] = Field(
        default_factory=list,
        description="Companies with valid observations in this scope group.",
    )
    observed_metrics: list[str] = Field(
        default_factory=list,
        description="Metrics with valid observations in this scope group.",
    )


class ComparableSeriesItem(ApiBaseModel):
    """Row from `v_comparable_peer_groups` describing valid period coverage and peer count."""

    industry_id: str = Field(description="Canonical industry ID.")
    scope_group: str = Field(description="Comparability scope group.")
    reporting_scope: str = Field(description="Company/regulator reporting scope.")
    company_id: str = Field(description="Canonical company ID.")
    company_name: str = Field(description="Display company name.")
    metric_id: str = Field(description="Canonical metric ID.")
    metric_name: str = Field(description="Metric display name.")
    canonical_unit: str = Field(description="Canonical unit.")
    default_currency: str = Field(description="Currency code.")
    aggregation_method: str = Field(description="Metric aggregation rule.")
    valid_periods_count: int = Field(description="Number of valid periods observed.")
    min_period_id: str = Field(description="Earliest valid period.")
    max_period_id: str = Field(description="Latest valid period.")
    min_period_start_date: str | None = Field(default=None, description="Start date of earliest valid period.")
    max_period_end_date: str | None = Field(default=None, description="End date of latest valid period.")
    peer_group_company_count: int = Field(description="Number of comparable companies in group.")
    is_peer_comparable: bool = Field(description="True when >= 2 companies share compatible scope/unit/currency.")


class ScopeCatalogResponse(ApiBaseModel):
    """Scope isolation guide and comparable series matrix."""

    industry_id: str = Field(description="Canonical industry ID.")
    scope_groups: list[ScopeGroupMetadata] = Field(description="Configured scope group boundaries.")
    comparable_series: list[ComparableSeriesItem] = Field(description="Series from v_comparable_peer_groups.")
    total_series: int = Field(description="Total valid series rows.")
    peer_comparable_series: int = Field(description="Series belonging to multi-peer comparable groups.")
    limitations: list[str] = Field(default_factory=list, description="Scope isolation rules and caveats.")


# ---------------------------------------------------------------------------
# Phase 3 Analytical Primitives
# ---------------------------------------------------------------------------


class GrowthObservationModel(ApiBaseModel):
    """Single period point with calendar-aligned QoQ/YoY deltas and percentage-point changes."""

    company_id: str
    metric_id: str
    period: str
    period_seq: int
    value: float | None = None
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    prev_1q_period: str | None = None
    prev_1q_value: float | None = None
    qoq_abs_change: float | None = None
    qoq_pct: float | None = None
    qoq_pp_change: float | None = None
    qoq_bps_change: float | None = None
    prev_4q_period: str | None = None
    prev_4q_value: float | None = None
    yoy_abs_change: float | None = None
    yoy_pct: float | None = None
    yoy_pp_change: float | None = None
    yoy_bps_change: float | None = None
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CAGRResultModel(ApiBaseModel):
    """Compound Annual Growth Rate gated by minimum historical coverage."""

    company_id: str
    metric_id: str
    start_period: str
    end_period: str
    start_value: float | None = None
    end_value: float | None = None
    periods_observed: int
    quarters_elapsed: int
    years_elapsed: float
    cagr_pct: float | None = None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class MovingAveragePointModel(ApiBaseModel):
    """Calendar-contiguous trailing moving average point."""

    company_id: str
    metric_id: str
    period: str
    period_seq: int
    window: int
    value: float | None = None
    moving_average: float | None = None
    points_in_window: int
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class IndexedPointModel(ApiBaseModel):
    """Base-100 performance index point."""

    company_id: str
    metric_id: str
    period: str
    base_period: str
    value: float | None = None
    base_value: float | None = None
    indexed_value: float | None = None
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class AnomalyDetectionModel(ApiBaseModel):
    """Flagged sequential, IQR, or Z-score outlier (preserved, never auto-deleted)."""

    company_id: str
    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    value: float
    unit: str
    currency: str
    reason_flags: list[str]
    qoq_pct: float | None = None
    qoq_pp: float | None = None
    iqr_lower_fence: float | None = None
    iqr_upper_fence: float | None = None
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    z_score: float | None = None


class PeerRankEntryModel(ApiBaseModel):
    """Single peer ranking entry with variance against peer mean."""

    company_id: str
    company_name: str
    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    value: float
    unit: str
    currency: str
    rank: int | float
    dense_rank: int
    peer_count: int
    peer_mean: float
    delta_vs_peer_mean: float
    pct_vs_peer_mean: float | None = None
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    average_rank: float | None = None
    tied_count: int = 1


class PeerAggregateModel(ApiBaseModel):
    """Cross-company aggregate obeying additive and weighted-mean rules."""

    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    unit: str
    currency: str
    company_count: int
    companies: list[str]
    unweighted_mean: float | None = None
    weighted_mean: float | None = None
    median: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    aggregate_sum: float | None = None
    weight_metric_id: str | None = None
    weights_used: dict[str, float] = Field(default_factory=dict)
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class HistoricalComparisonModel(ApiBaseModel):
    """Pairwise comparison between two periods or two comparable companies."""

    comparison_kind: Literal["period_vs_period", "entity_vs_entity"]
    metric_id: str
    subject_a: str
    subject_b: str
    value_a: float | None = None
    value_b: float | None = None
    abs_change: float | None = None
    pct_change: float | None = None
    pp_change: float | None = None
    bps_change: float | None = None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class HHIResultModel(ApiBaseModel):
    """TRAI wireless Herfindahl-Hirschman Index concentration bounded by market coverage."""

    period: str
    reporting_scope: str
    scope_group: str
    unit: str
    currency: str
    hhi_lower_bound: float | None = None
    hhi_upper_bound: float | None = None
    covered_share_sum: float
    uncovered_share: float
    valid_operator_count: int
    quarantined_operator_count: int
    operator_shares: dict[str, float] = Field(default_factory=dict)
    concentration_band: str
    is_partial_market: bool
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class TelecomDecompositionModel(ApiBaseModel):
    """Discrete revenue growth decomposition into Subscriber, ARPU, and Interaction effects."""

    company_id: str
    reporting_scope: str
    scope_group: str
    start_period: str
    end_period: str
    start_subscribers_m: float | None = None
    end_subscribers_m: float | None = None
    start_arpu_inr: float | None = None
    end_arpu_inr: float | None = None
    start_reported_revenue: float | None = None
    end_reported_revenue: float | None = None
    reported_revenue_change: float | None = None
    start_model_revenue: float | None = None
    end_model_revenue: float | None = None
    model_revenue_change: float | None = None
    subscriber_effect: float | None = None
    arpu_effect: float | None = None
    interaction_effect: float | None = None
    unexplained_residual: float | None = None
    model_to_reported_ratio_start: float | None = None
    model_to_reported_ratio_end: float | None = None
    unit: str
    currency: str
    formula: str
    status: AnalyticsStatusLiteral
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CapexIntensityValuesModel(ApiBaseModel):
    """Structured CAPEX intensity numerator, denominator, and percentage ratio."""

    company_id: str
    capex_cr: float
    revenue_cr: float
    capex_intensity_pct: float


class CapexIntensityItem(ApiBaseModel):
    """Single company-period CAPEX intensity result preserving unreported gaps."""

    metric_id: str
    operation: str
    status: AnalyticsStatusLiteral
    value: CapexIntensityValuesModel | None = None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class IndAs116ValuesModel(ApiBaseModel):
    """Structured Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA reconciliation figures."""

    company_id: str
    post_indas116_ebitda_cr: float
    pre_indas116_cash_ebitda_cr: float
    implied_lease_adjustment_cr: float
    post_indas116_margin_pct: float
    pre_indas116_cash_margin_pct: float
    accounting_margin_wedge_pp: float


class IndAs116ReconciliationItem(ApiBaseModel):
    """Single period Ind AS 116 vs. Cash EBITDA accounting reconciliation entry."""

    metric_id: str
    operation: str
    status: AnalyticsStatusLiteral
    value: IndAs116ValuesModel | None = None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Analytics Endpoint Response Envelopes
# ---------------------------------------------------------------------------


class TimeseriesResponse(ApiBaseModel):
    """Comprehensive time-series analytics response (growth, MA, base-100 index, CAGR, anomalies)."""

    industry_id: str
    metric_id: str
    scope_group: str | None = None
    reporting_scope: str | None = None
    status: AnalyticsStatusLiteral
    unit: str
    currency: str
    ma_window: int
    min_cagr_periods: int
    min_cagr_years: float
    growth_series: list[GrowthObservationModel] = Field(default_factory=list)
    moving_average_series: list[MovingAveragePointModel] = Field(default_factory=list)
    indexed_series: list[IndexedPointModel] = Field(default_factory=list)
    cagr_results: list[CAGRResultModel] = Field(default_factory=list)
    anomalies: list[AnomalyDetectionModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class GrowthAnalyticsResponse(ApiBaseModel):
    """Growth analytics response with QoQ/YoY series, endpoint comparisons, and gated CAGR."""

    industry_id: str
    metric_id: str
    scope_group: str | None = None
    company_id: str | None = None
    reporting_scope: str | None = None
    start_period_id: str | None = None
    end_period_id: str | None = None
    status: AnalyticsStatusLiteral
    unit: str
    currency: str
    growth_series: list[GrowthObservationModel] = Field(default_factory=list)
    period_comparisons: list[HistoricalComparisonModel] = Field(default_factory=list)
    cagr_results: list[CAGRResultModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CompetitiveBenchmarkResponse(ApiBaseModel):
    """Cross-sectional peer benchmark response with rankings, aggregates, and unavailable-peer diagnostics."""

    industry_id: str
    metric_id: str
    period_id: str
    scope_group: str | None = None
    status: AnalyticsStatusLiteral
    unit: str
    currency: str
    formula: str
    tie_method: TieMethodLiteral
    higher_is_better: bool
    rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    aggregate: PeerAggregateModel
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CoverageCellModel(ApiBaseModel):
    """Single cell from `v_data_coverage_gaps`."""

    industry_id: str
    company_id: str
    company_name: str
    reporting_scope: str
    scope_group: str
    period_id: str
    fiscal_period_code: str
    fiscal_year: str
    period_start_date: str | None = None
    period_end_date: str | None = None
    period_seq: int
    metric_id: str
    metric_name: str
    metric_category: str
    canonical_unit: str
    aggregation_method: str
    is_series_observed: bool
    observation_count: int
    valid_count: int
    quarantined_count: int
    missing_na_count: int
    missing_unknown_count: int
    null_reason_type: str | None = None
    review_reasons: str | None = None
    coverage_status: str


class BenchmarkMatrixPeriodItem(ApiBaseModel):
    """Single chronological period column in the multi-period benchmark matrix."""

    period_id: str
    fiscal_period_code: str
    period_label: str
    status: AnalyticsStatusLiteral
    rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    aggregate: PeerAggregateModel
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)


class BenchmarkMatrixResponse(ApiBaseModel):
    """Multi-period grid of rankings, peer aggregates, and cell-level coverage status."""

    industry_id: str
    metric_id: str
    scope_group: str
    tie_method: TieMethodLiteral
    unit: str
    currency: str
    periods: list[BenchmarkMatrixPeriodItem] = Field(default_factory=list)
    coverage_cells: list[CoverageCellModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class QuarantinedShareRecordModel(ApiBaseModel):
    """Summary of a quarantined TRAI market share observation."""

    company_id: str
    period_id: str
    canonical_value: float | None = None
    source_id: str
    review_reason: str | None = None


class MarketShareHHIResponse(ApiBaseModel):
    """TRAI wireless subscriber market share trends alongside gated HHI concentration."""

    industry_id: str
    metric_id: str = "market_share"
    scope_group: str = "trai_regulatory_wireless"
    min_covered_share: float
    growth_series: list[GrowthObservationModel] = Field(default_factory=list)
    hhi_concentration: list[HHIResultModel] = Field(default_factory=list)
    latest_valid_hhi: HHIResultModel | None = None
    quarantined_records: list[QuarantinedShareRecordModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class TelecomDecompositionResponse(ApiBaseModel):
    """Telecom revenue growth decomposition results across requested operator scopes."""

    industry_id: str
    start_period_id: str
    end_period_id: str
    items: list[TelecomDecompositionModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class IndAs116ReconciliationResponse(ApiBaseModel):
    """Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA accounting reconciliation series."""

    industry_id: str
    company_id: str
    status: AnalyticsStatusLiteral
    items: list[IndAs116ReconciliationItem] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CapexIntensityResponse(ApiBaseModel):
    """CAPEX intensity ratio series preserving unreported quarterly CAPEX gaps."""

    industry_id: str
    scope_group: str
    items: list[CapexIntensityItem] = Field(default_factory=list)
    ok_count: int
    insufficient_data_count: int
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Insights Models
# ---------------------------------------------------------------------------


class SupportingMetricItem(ApiBaseModel):
    """Typed supporting metric entry backing a deterministic insight."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    metric_id: str | None = None
    period: str | None = None
    company_id: str | None = None
    reporting_scope: str | None = None
    value: float | None = None
    yoy_pct: float | None = None
    unit: str | None = None
    rank: int | float | None = None
    peer_mean: float | None = None
    hhi_lower_bound: float | None = None
    hhi_upper_bound: float | None = None
    covered_share_sum: float | None = None
    operator_shares: dict[str, float] | None = None
    capex_cr: float | None = None
    revenue_cr: float | None = None
    capex_intensity_pct: float | None = None
    post_indas116_ebitda_cr: float | None = None
    pre_indas116_cash_ebitda_cr: float | None = None
    implied_lease_adjustment_cr: float | None = None
    post_indas116_margin_pct: float | None = None
    pre_indas116_cash_margin_pct: float | None = None
    accounting_margin_wedge_pp: float | None = None


class InsightItemModel(ApiBaseModel):
    """Deterministic, source-cited analytical insight."""

    insight_id: str
    rule_id: str
    category: InsightCategoryLiteral
    headline: str
    business_observation: str
    company_id: str
    reporting_scope: str
    scope_group: str
    period_range: str
    supporting_metrics: list[SupportingMetricItem] = Field(default_factory=list)
    calculation_methodology: str
    formula: str
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    non_causal_note: str


class InsightsListResponse(ApiBaseModel):
    """Filtered list of deterministic evidence-backed insights."""

    industry_id: str
    total: int
    categories_available: list[InsightCategoryLiteral] = Field(default_factory=list)
    non_causal_disclaimer: str
    items: list[InsightItemModel] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Market Overview Models
# ---------------------------------------------------------------------------


class MarketOverviewKpisModel(ApiBaseModel):
    """Covered peer aggregates and rankings for the selected overview period and scope_group."""

    is_full_market_total: bool = Field(
        default=False,
        description="Always False for covered top-3 peer sums; never represents 100% total industry market.",
    )
    covered_market_label: str = Field(
        description="Explicit label clarifying covered operator set vs. total market."
    )
    revenue_aggregate: PeerAggregateModel
    revenue_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    subscribers_aggregate: PeerAggregateModel
    subscribers_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    ebitda_aggregate: PeerAggregateModel
    ebitda_margin_weighted: PeerAggregateModel
    ebitda_margin_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    arpu_benchmark: CompetitiveBenchmarkResponse
    jpl_reference_arpu: PeerRankEntryModel | None = Field(
        default=None,
        description="Optional JPL consolidated ARPU reference kept strictly outside india_operator_reported peer math.",
    )


class MarketOverviewHistoricalSeriesModel(ApiBaseModel):
    """Historical quarterly KPI series within the overview scope_group."""

    revenue: list[GrowthObservationModel] = Field(default_factory=list)
    ebitda_margin: list[GrowthObservationModel] = Field(default_factory=list)
    arpu: list[GrowthObservationModel] = Field(default_factory=list)
    subscribers: list[GrowthObservationModel] = Field(default_factory=list)


class MarketOverviewCoverageSummaryModel(ApiBaseModel):
    """Data completeness and quarantine summary attached to market overview."""

    total_cells: int
    counts_by_status: dict[str, int] = Field(default_factory=dict)
    source_provenance_count: int
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)


class MarketOverviewResponse(ApiBaseModel):
    """Executive market overview combining covered peer KPIs, trajectories, TRAI HHI, insights, and quality."""

    industry_id: str
    period_id: str
    scope_group: str
    dataset_version: str
    is_full_market_total: bool = Field(
        default=False,
        description="Explicit flag confirming covered operator totals are partial market figures.",
    )
    headline_kpis: MarketOverviewKpisModel
    historical_series: MarketOverviewHistoricalSeriesModel
    trai_market_share: MarketShareHHIResponse
    top_insights: list[InsightItemModel] = Field(default_factory=list)
    total_insights_count: int
    coverage_summary: MarketOverviewCoverageSummaryModel
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    non_causal_disclaimer: str


# ---------------------------------------------------------------------------
# Evidence & Provenance Models
# ---------------------------------------------------------------------------


class ObservationEvidenceModel(ApiBaseModel):
    """Auditable observation record enriched with source provenance metadata."""

    observation_id: str
    industry_id: str
    company_id: str
    company_name: str
    period_id: str
    fiscal_period_code: str
    period_end_date: str | None = None
    metric_id: str
    metric_name: str
    canonical_value: float | None = None
    canonical_unit: str
    raw_value: str | None = None
    raw_unit: str | None = None
    transformation_factor: float | None = None
    transformation_note: str | None = None
    null_reason_type: str | None = None
    reporting_scope: str
    scope_group: str
    accounting_standard: str
    extraction_method: str
    confidence_score: float | None = None
    review_status: str
    validation_status: str
    review_reason: str | None = None
    source_id: str
    source_type: str
    source_title: str
    publisher: str | None = None
    publication_date: str | None = None
    document_url: str | None = None
    landing_page_url: str | None = None
    sha256_checksum: str | None = None
    local_path: str | None = None
    download_status: str | None = None
    source_page_number: int | None = None
    evidence_snippet: str | None = None
    ingested_at: str | None = None


class ObservationEvidenceListResponse(ApiBaseModel):
    """Paginated evidence explorer list of audited observations."""

    industry_id: str
    total: int
    limit: int
    offset: int
    items: list[ObservationEvidenceModel] = Field(default_factory=list)


class SourceProvenanceModel(ApiBaseModel):
    """Official filing or regulatory report provenance record with observation counts."""

    source_id: str
    industry_id: str
    industry_name: str
    company_id: str | None = None
    entity_name: str
    period_id: str
    fiscal_period_code: str
    fiscal_year: str
    period_end_date: str | None = None
    source_type: str
    publisher: str
    title: str
    publication_date: str | None = None
    expected_status: str
    download_status: str
    http_status: int | None = None
    local_path: str | None = None
    sha256_checksum: str | None = None
    file_size_bytes: int | None = None
    page_count: int | None = None
    downloaded_at: str | None = None
    document_url: str | None = None
    landing_page_url: str
    notes: str | None = None
    total_observations: int
    valid_count: int
    quarantined_count: int
    missing_count: int


class SourceProvenanceListResponse(ApiBaseModel):
    """Catalog of primary filings and regulatory sources."""

    industry_id: str
    total: int
    items: list[SourceProvenanceModel] = Field(default_factory=list)


class SourceDetailResponse(ApiBaseModel):
    """Detailed source provenance paired with all linked observations."""

    source: SourceProvenanceModel
    observation_count: int
    observations: list[ObservationEvidenceModel] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Data Quality & Governance Models
# ---------------------------------------------------------------------------


class ValidationIssueModel(ApiBaseModel):
    """Persisted validation rule finding from DuckDB."""

    issue_seq: int
    run_timestamp: str | None = None
    rule_id: str
    severity: DiagnosticSeverityLiteral
    category: str
    entity_ref: str
    message: str
    details: dict[str, JsonDetailValue] = Field(default_factory=dict)


class ValueStateBreakdownItem(ApiBaseModel):
    """Semantic distinction between non-zero, explicit zero, unknown, and N/A values."""

    value_state: str
    count: int


class ProvenanceFieldSummaryItem(ApiBaseModel):
    """Completeness percentage for a single provenance attribute across valid observations."""

    provenance_field: str
    present_count: int
    total_non_null: int
    completeness_pct: float


class QualitySummaryCountsModel(ApiBaseModel):
    """Executive data quality and governance summary counters."""

    total_observations: int
    valid_count: int
    quarantined_count: int
    missing_count: int
    needs_review_count: int
    coverage_cells_total: int
    coverage_valid_count: int
    coverage_quarantined_count: int
    coverage_missing_na_count: int
    coverage_missing_unknown_count: int
    coverage_unrecorded_gap_count: int
    validation_errors: int
    validation_warnings: int
    validation_info: int
    source_provenance_count: int


class LimitationItem(ApiBaseModel):
    """Explicit unresolved limitation or structural caveat surfaced to analysts."""

    limitation_id: str
    category: str
    severity: DiagnosticSeverityLiteral
    title: str
    description: str
    affected_entities: list[str] = Field(default_factory=list)
    affected_periods: list[str] = Field(default_factory=list)


class DataQualityOverviewResponse(ApiBaseModel):
    """Comprehensive governance, coverage matrix, quarantine, and limitation overview."""

    industry_id: str
    only_gaps: bool
    counts: QualitySummaryCountsModel
    value_state_breakdown: list[ValueStateBreakdownItem] = Field(default_factory=list)
    provenance_summary: list[ProvenanceFieldSummaryItem] = Field(default_factory=list)
    coverage_matrix: list[CoverageCellModel] = Field(default_factory=list)
    quarantined_records: list[ObservationEvidenceModel] = Field(default_factory=list)
    missing_records: list[ObservationEvidenceModel] = Field(default_factory=list)
    validation_issues: list[ValidationIssueModel] = Field(default_factory=list)
    comparable_scopes: list[ComparableSeriesItem] = Field(default_factory=list)
    unresolved_limitations: list[LimitationItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Phase 5: Hybrid Text-to-SQL & AI Research Analyst Models
# ---------------------------------------------------------------------------

AnalystIntentLiteral = Literal[
    "historical_lookup",
    "growth_qoq_yoy",
    "competitive_ranking",
    "peer_benchmarking",
    "market_share_hhi",
    "revenue_decomposition",
    "deterministic_insights",
    "indas116_reconciliation",
    "capex_intensity",
    "exploratory_sql",
    "qualitative_document",
    "hybrid_sql_rag",
    "ambiguous",
    "unsupported",
]

AnalystAnswerStatusLiteral = Literal[
    "answered",
    "partial",
    "needs_clarification",
    "abstained",
    "error",
]


class AnalystAskRequest(BaseModel):
    """Natural-language analyst query payload (strictly forbids client-supplied SQL)."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1,
        max_length=1200,
        description="Natural-language financial research question.",
    )
    industry_id: str = Field(
        default="telecom",
        description="Canonical industry ID (e.g., telecom or banking).",
    )
    preferred_scope_group: str | None = Field(
        default=None,
        description="Optional reporting scope group hint from active dashboard filters.",
    )
    preferred_period_id: str | None = Field(
        default=None,
        description="Optional reporting period hint from active dashboard filters.",
    )
    rag_mode: Literal["auto", "hybrid", "vector_only", "bm25_only", "disabled"] | None = Field(
        default=None,
        description="Optional document retrieval execution mode override.",
    )
    rag_top_k: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="Optional override for retrieved passage count.",
    )
    rag_source_types: list[str] | None = Field(
        default=None,
        description="Optional official document-type filter for RAG retrieval.",
    )


class AnalystClarificationOptionModel(ApiBaseModel):
    """Clickable disambiguation prompt suggested when question parameters or scopes are ambiguous."""

    label: str
    refined_question: str
    scope_group: str | None = None
    metric_id: str | None = None


class AnalystChartPointModel(ApiBaseModel):
    """Chart data point returned in AI Analyst chart specifications."""

    model_config = ConfigDict(extra="allow")

    period: str
    value: float | None = None
    company_id: str | None = None
    qoq_pct: float | None = None
    yoy_pct: float | None = None


class AnalystChartSeriesModel(ApiBaseModel):
    """Named series inside an AI Analyst chart payload."""

    id: str
    label: str
    company_id: str | None = None
    points: list[AnalystChartPointModel] = Field(default_factory=list)


class AnalystChartSpecModel(ApiBaseModel):
    """Structured ECharts visualization specification derived strictly from verified results."""

    chart_type: Literal["line", "bar"]
    title: str
    subtitle: str | None = None
    unit: str
    currency: str = "INR"
    periods: list[str] = Field(default_factory=list)
    series: list[AnalystChartSeriesModel] = Field(default_factory=list)


class AnalystToolTraceModel(ApiBaseModel):
    """Execution audit trace naming the chosen tool, SQL, or RAG retrieval path."""

    execution_path: Literal[
        "analytical_tool",
        "constrained_sql",
        "rag_retrieval",
        "hybrid_sql_rag",
        "none",
    ]
    tool_name: str | None = None
    arguments: dict[str, object] = Field(default_factory=dict)
    wrapped_functions: list[str] = Field(default_factory=list)


class AnalystLLMTelemetryModel(ApiBaseModel):
    """Non-secret runtime telemetry indicating LLM vs deterministic fallback execution."""

    mode: Literal["llm_assisted", "deterministic_fallback"]
    provider: str
    model: str
    fallback_used: bool = False
    verification_passed: bool = True
    latency_ms: float = 0.0
    total_tokens: int | None = None


class RetrievedEvidenceChunkModel(ApiBaseModel):
    """Retrieved document chunk with provenance, RRF rank trace, and risk flags."""

    citation_id: str
    chunk_id: str
    source_id: str
    title: str
    document_url: str | None = None
    publisher: str
    company_id: str
    company_name: str
    reporting_period: str
    publication_date: str | None = None
    reporting_scope: str
    reporting_scope_confidence: Literal["explicit", "inferred", "unknown"] = "unknown"
    section_heading: str
    document_type: str
    chunk_type: Literal["narrative", "table", "mixed", "disclaimer_forward_looking"]
    page_numbers: list[int] = Field(default_factory=list)
    page_range_label: str
    extraction_quality_status: Literal["good", "ocr_noisy", "low_text", "empty", "inaccessible"]
    contains_forward_looking: bool = False
    is_management_commentary: bool = False
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float
    rerank_score: float | None = None
    matched_filters: dict[str, object] = Field(default_factory=dict)
    excerpt: str
    text: str
    evidence_warnings: list[str] = Field(default_factory=list)


class RetrievalConflictModel(ApiBaseModel):
    """Conflict or quality tension flagged across retrieved document evidence."""

    conflict_type: Literal[
        "forward_looking_vs_actual",
        "multi_period_shift",
        "cross_source_divergence",
        "extraction_quality_caveat",
        "scope_caution",
    ]
    severity: Literal["INFO", "WARNING"] = "WARNING"
    citation_ids: list[str] = Field(default_factory=list)
    message: str


class ClaimCitationModel(ApiBaseModel):
    """Claim-level citation linking narrative statements to document pages."""

    citation_id: str
    chunk_id: str
    source_id: str
    page_range_label: str
    page_numbers: list[int] = Field(default_factory=list)
    document_title: str
    document_url: str | None = None
    publisher: str
    company_id: str
    reporting_period: str
    publication_date: str | None = None
    reporting_scope: str
    section_heading: str
    extraction_quality_status: str
    is_management_commentary: bool = False
    contains_forward_looking: bool = False
    excerpt: str


class AnalystAnswerSectionsModel(ApiBaseModel):
    """Structured separation between SQL facts, qualitative disclosures, and caveats."""

    verified_numerical_facts: list[str] = Field(default_factory=list)
    qualitative_disclosures: list[str] = Field(default_factory=list)
    hypotheses_and_limitations: list[str] = Field(default_factory=list)


class RetrievalMetadataModel(ApiBaseModel):
    """Retrieval execution diagnostics, filter trace, and latency metadata."""

    retrieval_mode: str
    fallback_reason: str | None = None
    index_version: str | None = None
    dataset_version: str | None = None
    embedding_model_id: str | None = None
    normalized_query: str | None = None
    resolved_filters: dict[str, object] = Field(default_factory=dict)
    filter_conflict_reason: str | None = None
    insufficient_evidence: bool = False
    insufficiency_reason: str | None = None
    total_candidates_after_filter: int = 0
    duplicates_removed: int = 0
    conflicts: list[RetrievalConflictModel] = Field(default_factory=list)
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)


class AnalystAskResponse(ApiBaseModel):
    """Complete evidence-backed Phase 5-6 AI Analyst response contract."""

    status: AnalystAnswerStatusLiteral
    question: str
    resolved_intent: AnalystIntentLiteral
    interpretation: str
    results: list[dict[str, object]] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    row_count: int = 0
    summary_metrics: dict[str, object] = Field(default_factory=dict)
    units: list[str] = Field(default_factory=list)
    reporting_periods: list[str] = Field(default_factory=list)
    reporting_scopes: list[str] = Field(default_factory=list)
    scope_groups: list[str] = Field(default_factory=list)
    methodology: str = ""
    formula: str | None = None
    executed_sql: str | None = None
    tool_invocation: AnalystToolTraceModel
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    clarification_options: list[AnalystClarificationOptionModel] = Field(default_factory=list)
    chart: AnalystChartSpecModel | None = None
    retrieved_evidence: list[RetrievedEvidenceChunkModel] = Field(default_factory=list)
    retrieval_metadata: RetrievalMetadataModel | None = None
    answer_sections: AnalystAnswerSectionsModel | None = None
    citations: list[ClaimCitationModel] = Field(default_factory=list)
    execution_ms: float = 0.0
    dataset_version: str
    catalog_version: str
    llm_telemetry: AnalystLLMTelemetryModel


class AnalystSuggestionItem(ApiBaseModel):
    """Curated analyst research prompt with deterministic/tool-backed preview metadata."""

    id: str
    category: str
    question: str
    expected_path: str
    note: str


class AnalystSuggestionsResponse(ApiBaseModel):
    """Suggested analytical prompts grouped for the Next.js AI Analyst workspace."""

    industry_id: str
    dataset_version: str
    deterministic_fallback_supported: bool = True
    items: list[AnalystSuggestionItem] = Field(default_factory=list)


class AnalystStatusResponse(ApiBaseModel):
    """Server-side LLM and RAG readiness, quota counters, and SQL security limits (zero secrets)."""

    status: Literal["ok"] = "ok"
    read_only: bool = True
    dataset_version: str
    catalog_version: str
    configured_provider: str
    active_provider: str
    active_model: str
    llm_enabled: bool
    deterministic_fallback_available: bool = True
    rate_limit_rpm: int
    rpm_used_last_60s: int
    rpm_remaining: int
    daily_llm_budget: int
    daily_llm_calls_used: int
    daily_llm_calls_remaining: int
    sql_timeout_seconds: float
    sql_max_rows: int
    sql_memory_limit: str
    sql_max_concurrency: int
    rag_index_ready: bool = False
    rag_mode: str = "auto"
    rag_index_version: str | None = None
    rag_embedding_model: str = ""
    rag_vector_ready: bool = False
    rag_bm25_ready: bool = False
    rag_chunk_count: int = 0


# ---------------------------------------------------------------------------
# Phase 6: Document Intelligence & Hybrid RAG Models
# ---------------------------------------------------------------------------


class RagSearchRequest(BaseModel):
    """Document passage retrieval request supporting strict metadata restrictions."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=600)
    industry_id: str = Field(default="telecom")
    company_ids: list[str] = Field(default_factory=list)
    period_ids: list[str] = Field(default_factory=list)
    reporting_scopes: list[str] = Field(default_factory=list)
    document_types: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    mode: Literal["auto", "hybrid", "vector_only", "bm25_only"] = "auto"
    top_k: int = Field(default=6, ge=1, le=20)
    exclude_disclaimers: bool = True
    exclude_ocr_noisy: bool = False
    only_management_commentary: bool = False
    use_reranker: bool = False


class RagSearchResponse(ApiBaseModel):
    """Ranked document passages returned from hybrid BM25 + FAISS retrieval."""

    industry_id: str
    query: str
    normalized_query: str
    resolved_filters: dict[str, object] = Field(default_factory=dict)
    filter_conflict_reason: str | None = None
    insufficient_evidence: bool = False
    insufficiency_reason: str | None = None
    retrieval_mode: str
    fallback_reason: str | None = None
    index_version: str | None = None
    dataset_version: str | None = None
    embedding_model_id: str | None = None
    total_candidates_after_filter: int = 0
    duplicates_removed: int = 0
    evidence: list[RetrievedEvidenceChunkModel] = Field(default_factory=list)
    conflicts: list[RetrievalConflictModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)


class RagStatusResponse(ApiBaseModel):
    """Version, compatibility, checksum, and artifact footprint telemetry for RAG index."""

    status: Literal["ready", "degraded_bm25_only", "unavailable"]
    compatible: bool
    index_exists: bool
    dataset_version_match: bool
    checksum_verified: bool
    vector_index_ready: bool
    bm25_ready: bool
    configured_retrieval_mode: str
    active_retrieval_mode: str
    index_version: str | None = None
    index_dataset_version: str | None = None
    live_dataset_version: str | None = None
    embedding_backend: str | None = None
    embedding_model_id: str | None = None
    embedding_dimension: int = 0
    chunk_count: int = 0
    source_count: int = 0
    inaccessible_sources: list[str] = Field(default_factory=list)
    built_at: str | None = None
    artifact_sizes_bytes: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class RagSourceCoverageItem(ApiBaseModel):
    """Per-source extraction quality and indexed chunk statistics."""

    source_id: str
    company_id: str
    company_name: str
    period_id: str
    source_type: str
    title: str
    document_url: str | None = None
    publication_date: str | None = None
    extraction_status: str
    page_count: int = 0
    chunk_count: int = 0
    table_chunks: int = 0
    narrative_chunks: int = 0
    disclaimer_chunks: int = 0
    pages_by_quality: dict[str, int] = Field(default_factory=dict)


class RagCoverageResponse(ApiBaseModel):
    """Document & chunk coverage inventory across all official disclosures."""

    industry_id: str
    index_version: str | None = None
    total_manifest_sources: int
    indexed_sources: int
    inaccessible_sources: int
    total_chunks: int
    chunks_by_type: dict[str, int] = Field(default_factory=dict)
    chunks_by_quality: dict[str, int] = Field(default_factory=dict)
    documents: list[RagSourceCoverageItem] = Field(default_factory=list)


class AnalystCatalogResponse(ApiBaseModel):
    """Schema-grounded semantic catalog metadata exposed for analyst transparency."""

    catalog_version: str
    dataset_version: str
    supported_industries: list[str]
    industries: list[dict[str, object]]
    companies: list[dict[str, object]]
    reporting_periods: list[dict[str, object]]
    metrics: list[dict[str, object]]
    scope_groups: list[dict[str, object]]
    approved_views: list[dict[str, object]]
    table_relationships: list[dict[str, object]]
    formulas: dict[str, str]
    aggregation_rules: dict[str, str]
    comparability_constraints: list[str]
    provenance_requirements: list[str]


# ---------------------------------------------------------------------------
# Phase 7: AI Evaluation Lab Models (Read-Only Persisted Artifacts)
# ---------------------------------------------------------------------------


class EvaluationLatencyBucketModel(ApiBaseModel):
    """Latency histogram bucket summarizing case latency distribution."""

    label: str
    count: int


class EvaluationSystemRunModel(ApiBaseModel):
    """Per-system scorecard without heavy case payloads (served in /evaluation/latest)."""

    system_id: str
    system_label: str
    provider_kind: str
    model_id: str
    retrieval_params: dict[str, object] = Field(default_factory=dict)
    app_config_snapshot: dict[str, object] = Field(default_factory=dict)
    executed_at: str
    total_cases: int
    dev_cases: int
    heldout_cases: int
    overall_pass_rate: float
    dev_pass_rate: float | None = None
    heldout_pass_rate: float | None = None
    numerical_correctness: float | None = None
    numerical_applicable: int = 0
    sql_semantic_correctness: float | None = None
    sql_applicable: int = 0
    retrieval_precision_at_5: float | None = None
    retrieval_recall_at_5: float | None = None
    retrieval_hit_rate_at_5: float | None = None
    retrieval_mrr: float | None = None
    retrieval_ndcg_at_5: float | None = None
    retrieval_applicable: int = 0
    citation_validity_rate: float | None = None
    unsupported_claim_rate: float | None = None
    contradicted_claim_rate: float | None = None
    grounding_applicable: int = 0
    security_pass_rate: float | None = None
    security_applicable: int = 0
    confusion_matrix: dict[str, object] = Field(default_factory=dict)
    latency_stats_ms: dict[str, float] = Field(default_factory=dict)
    latency_buckets: list[EvaluationLatencyBucketModel] = Field(default_factory=list)
    total_tokens_used: int = 0
    failure_counts: dict[str, int] = Field(default_factory=dict)
    category_breakdown: list[dict[str, object]] = Field(default_factory=list)


class EvaluationLatestResponse(ApiBaseModel):
    """Read-only Phase 7 Evaluation Lab overview (never runs live full benchmarks on HTTP GET)."""

    evaluated: bool
    status: Literal["ready", "not_evaluated"]
    message: str | None = None
    experiment_id: str | None = None
    schema_version: str | None = None
    benchmark_version: str | None = None
    dataset_version: str | None = None
    index_version: str | None = None
    generated_at: str | None = None
    split_filter: str = "all"
    total_benchmark_cases: int = 0
    split_counts: dict[str, int] = Field(default_factory=dict)
    leakage_groups_disjoint: bool = True
    runs: list[EvaluationSystemRunModel] = Field(default_factory=list)
    failures: list[dict[str, object]] = Field(default_factory=list)
    judge_sample: list[dict[str, object]] = Field(default_factory=list)
    live_provider_status: dict[str, object] = Field(default_factory=dict)
    environment_notes: list[str] = Field(default_factory=list)


class EvaluationCasesResponse(ApiBaseModel):
    """Filterable per-case evaluation outcomes across evaluated systems."""

    evaluated: bool
    experiment_id: str | None = None
    total: int = 0
    limit: int = 100
    offset: int = 0
    items: list[dict[str, object]] = Field(default_factory=list)


class EvaluationBenchmarkMetaResponse(ApiBaseModel):
    """Golden benchmark dataset coverage, split counts, and leakage isolation status."""

    available: bool
    benchmark_version: str | None = None
    dataset_version: str | None = None
    index_version: str | None = None
    generated_at: str | None = None
    total_cases: int = 0
    split_counts: dict[str, int] = Field(default_factory=dict)
    category_counts: dict[str, int] = Field(default_factory=dict)
    leakage_groups_disjoint: bool = True
    dev_leakage_groups: int = 0
    heldout_leakage_groups: int = 0
    annotation_summary: str | None = None


# ---------------------------------------------------------------------------
# Phase 9: Multi-Industry Banking Analytics Schemas
# ---------------------------------------------------------------------------


class BankingSectorContextItemModel(ApiBaseModel):
    """Covered 3-bank deposits/credit vs RBI Weekly Statistical Supplement SCB totals."""

    period_id: str
    covered_banks_count: int = 0
    covered_3bank_deposits_cr: float | None = None
    covered_3bank_advances_cr: float | None = None
    covered_3bank_cd_ratio_pct: float | None = None
    rbi_wss_source_id: str | None = None
    rbi_wss_as_on: str | None = None
    scb_aggregate_deposits_cr: float | None = None
    scb_bank_credit_cr: float | None = None
    scb_cd_ratio_pct: float | None = None
    covered_share_of_scb_deposits_pct: float | None = None
    covered_share_of_scb_credit_pct: float | None = None


class BankingSectorContextResponse(ApiBaseModel):
    """Macro banking sector context strictly distinguishing 3 covered peers from RBI SCB totals."""

    industry_id: str = "banking"
    scope_group: str
    period_id: str | None = None
    status: AnalyticsStatusLiteral
    is_full_market_total: bool = False
    covered_market_label: str = (
        "Covered 3 Private Banks (HDFC Bank, ICICI Bank, Axis Bank — ~24-25% of Indian SCB Deposits)"
    )
    sector_context: list[BankingSectorContextItemModel] = Field(default_factory=list)
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class BankingOverviewKpisModel(ApiBaseModel):
    """Banking KPI rankings, aggregates, and HDFC ROA comparability guardrails for target quarter."""

    is_full_market_total: bool = False
    covered_market_label: str = (
        "Covered 3 Private Banks (HDFC Bank, ICICI Bank, Axis Bank)"
    )
    deposits_aggregate: PeerAggregateModel
    deposits_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    advances_aggregate: PeerAggregateModel
    advances_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    nii_aggregate: PeerAggregateModel
    nii_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    pat_aggregate: PeerAggregateModel
    pat_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    nim_weighted: PeerAggregateModel
    nim_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    gnpa_ratio_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    nnpa_ratio_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    casa_ratio_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    cd_ratio_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    crar_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    roa_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    hdfc_quarantined_roa_note: str | None = None


class BankingOverviewHistoricalSeriesModel(ApiBaseModel):
    """Multi-quarter banking series for overview trajectory charting."""

    deposits: list[GrowthObservationModel] = Field(default_factory=list)
    advances: list[GrowthObservationModel] = Field(default_factory=list)
    net_interest_income: list[GrowthObservationModel] = Field(default_factory=list)
    net_interest_margin: list[GrowthObservationModel] = Field(default_factory=list)
    profit_after_tax: list[GrowthObservationModel] = Field(default_factory=list)
    gross_npa_ratio: list[GrowthObservationModel] = Field(default_factory=list)
    casa_ratio: list[GrowthObservationModel] = Field(default_factory=list)
    crar: list[GrowthObservationModel] = Field(default_factory=list)


class BankingOverviewResponse(ApiBaseModel):
    """Executive overview of covered private-sector banks, RBI SCB context, insights, and integrity."""

    industry_id: str = "banking"
    period_id: str
    scope_group: str
    dataset_version: str
    is_full_market_total: bool = False
    headline_kpis: BankingOverviewKpisModel
    historical_series: BankingOverviewHistoricalSeriesModel
    sector_context: list[BankingSectorContextItemModel] = Field(default_factory=list)
    latest_sector_context: BankingSectorContextItemModel | None = None
    top_insights: list[InsightItemModel] = Field(default_factory=list)
    total_insights_count: int = 0
    coverage_summary: MarketOverviewCoverageSummaryModel
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    non_causal_disclaimer: str


class BankingMetricBundleModel(ApiBaseModel):
    """Standardized metric analytics bundle inside a banking domain pillar."""

    metric_id: str
    growth_series: list[GrowthObservationModel] = Field(default_factory=list)
    indexed_series: list[IndexedPointModel] = Field(default_factory=list)
    peer_rankings: list[PeerRankEntryModel] = Field(default_factory=list)
    peer_aggregates: list[PeerAggregateModel] = Field(default_factory=list)


class BankingPillarAnalyticsResponse(ApiBaseModel):
    """Unified response contract for NII/NIM, Deposits/Advances, CASA, Asset Quality, Profitability & CRAR."""

    industry_id: str = "banking"
    pillar: str
    scope_group: str
    period_id: str | None = None
    status: AnalyticsStatusLiteral
    metrics: dict[str, BankingMetricBundleModel] = Field(default_factory=dict)
    comparisons: list[dict[str, object]] = Field(default_factory=list)
    comparison_kind: str | None = None
    sources: list[SourceReferenceModel] = Field(default_factory=list)
    diagnostics: list[DiagnosticMessageModel] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
