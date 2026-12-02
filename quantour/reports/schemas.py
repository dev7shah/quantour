"""Pydantic v2 contracts and deterministic identity helpers for Quantour Phase 8 reports."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from quantour.intelligence.rag_grounding import ClaimCitation

REPORT_SCHEMA_VERSION = "phase8-reports-v1"

ReportType = Literal[
    "quarterly_industry_benchmark",
    "quarterly_banking_benchmark",
    "company_intelligence_briefing",
    "competitive_benchmarking_report",
    "data_integrity_coverage_report",
]

SectionKey = Literal[
    "executive_summary",
    "industry_overview",
    "revenue_performance",
    "ebitda_profitability",
    "capex_intensity",
    "arpu_subscribers",
    "market_share_hhi",
    "deposit_loan_growth",
    "funding_composition",
    "nii_net_interest_margin",
    "banking_profitability",
    "asset_quality",
    "capital_adequacy",
    "competitive_benchmarking",
    "revenue_growth_decomposition",
    "strategic_commentary",
    "risks_limitations",
    "calculation_methodology",
    "source_references",
]

ResearchDepth = Literal["executive", "standard", "deep_dive"]
SynthesisMode = Literal["deterministic", "ai_assisted"]
ReportReviewState = Literal["draft", "validated", "validation_failed", "reviewed"]
SectionStatus = Literal["ok", "partial_data", "insufficient_data", "not_applicable"]
ReportClaimType = Literal[
    "observed_fact",
    "management_commentary",
    "analytical_interpretation",
    "limitation",
]
DiagnosticSeverity = Literal["INFO", "WARNING", "ERROR"]
MaterialSeverity = Literal["high", "medium", "low"]
ChartType = Literal["bar", "grouped_bar", "line", "stacked_bar", "waterfall", "hhi_band"]


class ReportBaseModel(BaseModel):
    """Strict base model disallowing unknown keys so report schemas never silently drift."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ReportSourceReference(ReportBaseModel):
    """Traceable primary disclosure or regulatory citation attached to report artifacts."""

    source_id: str
    title: str = ""
    publisher: str = ""
    publication_date: str | None = None
    page_number: int | None = None
    document_url: str | None = None
    landing_page_url: str | None = None
    sha256_checksum: str | None = None
    evidence_snippet: str | None = None


class ReportDiagnostic(ReportBaseModel):
    """Structured diagnostic emitted during orchestration, comparability gating, or RAG loading."""

    code: str
    severity: DiagnosticSeverity
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class MaterialityThresholdRule(ReportBaseModel):
    """Configurable, documented heuristic threshold used to prioritize period changes."""

    metric_id: str
    metric_label: str
    comparison_basis: Literal["qoq_pct", "yoy_pct", "qoq_pp", "yoy_pp", "rank_shift", "data_quality"]
    medium_threshold: float = Field(ge=0.0)
    high_threshold: float = Field(ge=0.0)
    unit_label: str
    rationale: str


class ReportConfig(ReportBaseModel):
    """Typed request & artifact configuration governing reproducible report generation."""

    industry_id: str = Field(default="telecom", min_length=1, max_length=64)
    report_type: ReportType = "quarterly_industry_benchmark"
    company_ids: list[str] = Field(default_factory=lambda: ["jio", "airtel", "vi"])
    reporting_period: str = Field(default="2026-Q3", min_length=1, max_length=32)
    comparison_period: str | None = Field(default="2026-Q2", max_length=32)
    selected_sections: list[SectionKey] = Field(default_factory=list)
    metrics: list[str] = Field(
        default_factory=lambda: [
            "revenue",
            "ebitda",
            "ebitda_margin",
            "capex",
            "arpu",
            "subscribers",
            "market_share",
        ]
    )
    reporting_scope: str = Field(default="india_operator_reported", min_length=1, max_length=64)
    research_depth: ResearchDepth = "standard"
    synthesis_mode: SynthesisMode = "deterministic"
    include_rag_evidence: bool = True
    materiality_overrides: dict[str, float] = Field(
        default_factory=dict,
        description="Optional override mapping `<metric_id>_<basis>` or `<metric_id>` -> medium threshold.",
    )
    max_rag_passages_per_topic: int = Field(default=4, ge=1, le=8)
    max_charts: int = Field(default=6, ge=1, le=12)

    @field_validator("industry_id", "reporting_scope", mode="before")
    @classmethod
    def _clean_lower_id(cls, value: Any) -> str:
        return str(value or "").strip().lower()

    @field_validator("reporting_period", "comparison_period", mode="before")
    @classmethod
    def _clean_period(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned if cleaned else None

    @field_validator("company_ids", "metrics", mode="before")
    @classmethod
    def _clean_id_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        seen: list[str] = []
        for item in value:
            norm = str(item or "").strip().lower()
            if norm and norm not in seen:
                seen.append(norm)
        return seen

    @field_validator("selected_sections", mode="before")
    @classmethod
    def _dedup_sections(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        seen: list[Any] = []
        for item in value:
            norm = str(item or "").strip().lower()
            if norm and norm not in seen:
                seen.append(norm)
        return seen

    @model_validator(mode="after")
    def _resolve_industry_defaults(self) -> ReportConfig:
        if self.industry_id != "telecom":
            if "company_ids" not in self.model_fields_set:
                self.company_ids = []
            if "metrics" not in self.model_fields_set:
                self.metrics = []
            if "reporting_scope" not in self.model_fields_set:
                from quantour.industries.registry import get_adapter

                try:
                    self.reporting_scope = get_adapter(self.industry_id).get_primary_analytical_scope_group()
                except Exception:
                    pass
            if "report_type" not in self.model_fields_set and self.industry_id == "banking":
                self.report_type = "quarterly_banking_benchmark"
        return self


class ReportObservationRecord(ReportBaseModel):
    """Exact DuckDB observation preserved inside the report artifact for independent audit."""

    company_id: str
    company_name: str
    metric_id: str
    metric_name: str
    period_id: str
    fiscal_period_code: str | None = None
    reporting_scope: str
    scope_group: str
    value: float | None = None
    unit: str
    currency: str
    validation_status: str
    null_reason_type: str | None = None
    review_reason: str | None = None
    source_id: str | None = None
    page_number: int | None = None
    document_url: str | None = None


class CalculatedMetricRecord(ReportBaseModel):
    """Phase 3 calculated analytical figure paired with formula, period, scope, and sources."""

    calc_id: str
    operation: str
    metric_id: str
    company_id: str
    period: str
    reporting_scope: str
    scope_group: str
    label: str
    value: float | None = None
    unit: str
    currency: str = "INR"
    formula: str
    status: str = "ok"
    source_ids: list[str] = Field(default_factory=list)


class MaterialChangeItem(ReportBaseModel):
    """Detected and prioritized material period change or governance alert (R6)."""

    change_id: str
    metric_id: str
    metric_name: str
    company_id: str
    company_name: str
    reporting_scope: str
    scope_group: str
    current_period: str
    comparison_period: str
    comparison_kind: Literal["qoq", "yoy", "rank_shift", "data_quality", "structural"]
    current_value: float | None = None
    previous_value: float | None = None
    abs_delta: float | None = None
    pct_delta: float | None = None
    pp_delta: float | None = None
    unit: str
    direction: Literal["up", "down", "flat", "shift", "alert"]
    threshold_applied: str
    priority_score: float = Field(ge=0.0, le=100.0)
    severity: MaterialSeverity
    statistical_note: str
    formula: str
    summary: str
    sources: list[ReportSourceReference] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class ReportTableColumn(ReportBaseModel):
    """Column specification for structured report tables across HTML, Markdown, CSV, and React."""

    key: str
    label: str
    unit: str | None = None
    format_hint: Literal[
        "text",
        "inr_cr",
        "inr",
        "pct",
        "pp",
        "millions",
        "integer",
        "hhi",
        "badge",
    ] = "text"
    align: Literal["left", "right", "center"] = "left"


class ReportTableSpec(ReportBaseModel):
    """Deterministic structured analytical table backing a report section."""

    table_id: str
    title: str
    subtitle: str = ""
    section_key: SectionKey
    columns: list[ReportTableColumn] = Field(default_factory=list)
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    sources: list[ReportSourceReference] = Field(default_factory=list)


class ReportChartSeries(ReportBaseModel):
    """Series specification used both for Next.js ECharts and Jinja2 SVG charts."""

    name: str
    company_id: str | None = None
    color: str | None = None
    data: list[float | None] = Field(default_factory=list)
    secondary_data: list[float | None] = Field(
        default_factory=list,
        description="Optional paired values (e.g., upper bound for HHI bands or comparison period bars).",
    )


class ReportChartSpec(ReportBaseModel):
    """Portable visualization specification rendered to ECharts (UI) and inline SVG (HTML/PDF)."""

    chart_id: str
    title: str
    subtitle: str = ""
    section_key: SectionKey
    chart_type: ChartType
    x_label: str = ""
    y_label: str = ""
    unit: str = ""
    categories: list[str] = Field(default_factory=list)
    series: list[ReportChartSeries] = Field(default_factory=list)
    scope_note: str = ""
    annotations: list[str] = Field(default_factory=list)
    sources: list[ReportSourceReference] = Field(default_factory=list)


class ReportClaimRecord(ReportBaseModel):
    """Single auditable claim distinguishing observed facts, management commentary, and interpretation."""

    claim_id: str
    section_key: SectionKey
    claim_type: ReportClaimType
    statement: str
    company_ids: list[str] = Field(default_factory=list)
    period_id: str | None = None
    scope_group: str | None = None
    cited_source_ids: list[str] = Field(default_factory=list)
    cited_doc_ids: list[str] = Field(default_factory=list)
    numeric_tokens_checked: list[float] = Field(default_factory=list)
    verified: bool = True
    issues: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)


class ReportSectionArtifact(ReportBaseModel):
    """Single assembled, verified section inside a Quantour research report."""

    section_key: SectionKey
    title: str
    order: int = Field(ge=1)
    status: SectionStatus = "ok"
    summary: str
    observed_facts: list[ReportClaimRecord] = Field(default_factory=list)
    management_commentary: list[ReportClaimRecord] = Field(default_factory=list)
    analytical_interpretation: list[ReportClaimRecord] = Field(default_factory=list)
    tables: list[ReportTableSpec] = Field(default_factory=list)
    charts: list[ReportChartSpec] = Field(default_factory=list)
    methodology_note: str | None = None
    formulas: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    diagnostics: list[ReportDiagnostic] = Field(default_factory=list)
    sources: list[ReportSourceReference] = Field(default_factory=list)
    rag_citations: list[ClaimCitation] = Field(default_factory=list)


class MethodologyEntry(ReportBaseModel):
    """Documented formula, unit, comparability boundary, and limitation for the methodology appendix."""

    topic: str
    formula: str
    unit: str
    scope_rule: str
    notes: str


class ReportValidationFinding(ReportBaseModel):
    """Detailed automated validation or claim-audit issue attached to a report."""

    severity: DiagnosticSeverity
    code: str
    section_key: str
    claim_id: str | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class HumanReviewRecord(ReportBaseModel):
    """Explicit human analyst review metadata kept distinct from automated verification (R8)."""

    reviewer_name: str = Field(min_length=1, max_length=120)
    reviewed_at: str
    approved: bool = True
    notes: str = Field(default="", max_length=1500)


class ReportValidationSummary(ReportBaseModel):
    """Verification outcome and review-state governance envelope (R8)."""

    validation_passed: bool
    review_state: ReportReviewState
    automated_validation_is_not_human_review: bool = True
    total_claims_checked: int = 0
    verified_claims_count: int = 0
    numeric_checks_total: int = 0
    numeric_checks_passed: int = 0
    unit_checks_passed: bool = True
    period_alignment_passed: bool = True
    scope_compatibility_passed: bool = True
    formula_checks_passed: bool = True
    citation_checks_total: int = 0
    citation_checks_valid: int = 0
    unsupported_claims_count: int = 0
    contradicted_claims_count: int = 0
    causal_violations_count: int = 0
    insufficient_data_sections: list[str] = Field(default_factory=list)
    findings: list[ReportValidationFinding] = Field(default_factory=list)
    human_review: HumanReviewRecord | None = None


class ReportGenerationTelemetry(ReportBaseModel):
    """Execution telemetry and provider fallback audit record."""

    synthesis_mode_requested: SynthesisMode
    synthesis_mode_effective: SynthesisMode
    provider_name: str = "deterministic"
    model_name: str = "none"
    llm_used: bool = False
    llm_fallback_used: bool = False
    llm_fallback_reason: str | None = None
    llm_tokens_used: int = 0
    rag_enabled: bool = False
    rag_retrieval_mode: str = "unavailable"
    rag_passages_used: int = 0
    generation_latency_ms: float = 0.0
    reproducible_deterministic_mode: bool = True


class ReportArtifact(ReportBaseModel):
    """Complete versioned, verifiable Quantour Phase 8 research report artifact."""

    schema_version: str = REPORT_SCHEMA_VERSION
    report_id: str
    report_title: str
    subtitle: str
    report_type: ReportType
    template_version: str
    dataset_version: str
    index_version: str | None = None
    generated_at: str
    content_sha256: str
    config: ReportConfig
    executive_summary_text: str
    executive_takeaways: list[ReportClaimRecord] = Field(default_factory=list)
    material_changes: list[MaterialChangeItem] = Field(default_factory=list)
    sections: list[ReportSectionArtifact] = Field(default_factory=list)
    financial_observations: list[ReportObservationRecord] = Field(default_factory=list)
    calculated_metrics: list[CalculatedMetricRecord] = Field(default_factory=list)
    methodology_appendix: list[MethodologyEntry] = Field(default_factory=list)
    source_references: list[ReportSourceReference] = Field(default_factory=list)
    rag_citations: list[ClaimCitation] = Field(default_factory=list)
    diagnostics: list[ReportDiagnostic] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    generation_metadata: ReportGenerationTelemetry
    validation: ReportValidationSummary


class ReportTemplateMetadata(ReportBaseModel):
    """Metadata describing one supported report template (R3)."""

    report_type: ReportType
    title: str
    description: str
    template_version: str
    is_flagship: bool = False
    min_companies: int = Field(ge=1)
    max_companies: int = Field(ge=1)
    default_companies: list[str] = Field(default_factory=list)
    default_scope_group: str = "india_operator_reported"
    supported_sections: list[SectionKey] = Field(default_factory=list)
    default_sections_by_depth: dict[ResearchDepth, list[SectionKey]] = Field(default_factory=dict)
    default_metrics: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ReportArtifactSummary(ReportBaseModel):
    """Lightweight summary record returned in artifact listings (no heavy tables/passages)."""

    report_id: str
    report_title: str
    subtitle: str
    report_type: ReportType
    industry_id: str
    reporting_period: str
    comparison_period: str | None = None
    company_ids: list[str] = Field(default_factory=list)
    reporting_scope: str
    synthesis_mode: SynthesisMode
    dataset_version: str
    index_version: str | None = None
    generated_at: str
    content_sha256: str
    review_state: ReportReviewState
    validation_passed: bool
    material_changes_count: int = 0
    sections_count: int = 0
    sources_count: int = 0


def sanitize_json_scalar(value: Any) -> Any:
    """Ensure NaN/Inf floats and non-finite scalars never leak into JSON payloads."""
    if isinstance(value, float):
        return None if not math.isfinite(value) else value
    if isinstance(value, dict):
        return {str(k): sanitize_json_scalar(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_json_scalar(v) for v in value]
    return value


def build_stable_report_id(
    *,
    config: ReportConfig,
    dataset_version: str,
    index_version: str | None,
) -> str:
    """Compute a deterministic report identifier from canonical config + dataset/index versions."""
    type_slug = {
        "quarterly_industry_benchmark": "qib",
        "quarterly_banking_benchmark": "qbb",
        "company_intelligence_briefing": "cib",
        "competitive_benchmarking_report": "cbr",
        "data_integrity_coverage_report": "dic",
    }[config.report_type]
    period_slug = config.reporting_period.lower().replace("-", "")
    payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "dataset_version": dataset_version,
        "index_version": index_version if config.include_rag_evidence else None,
        "config": config.model_dump(mode="json"),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:10]
    if config.report_type == "company_intelligence_briefing" and len(config.company_ids) == 1:
        comp_slug = config.company_ids[0].lower()
        return f"rpt_{type_slug}_{config.industry_id}_{comp_slug}_{period_slug}_{digest}"
    return f"rpt_{type_slug}_{config.industry_id}_{period_slug}_{digest}"


def compute_report_content_sha256(artifact: ReportArtifact) -> str:
    """Hash reproducible report payload while ignoring wall-clock timestamp & latency telemetry."""
    payload = artifact.model_dump(mode="json")
    payload.pop("generated_at", None)
    payload.pop("content_sha256", None)
    gen = payload.get("generation_metadata")
    if isinstance(gen, dict):
        gen.pop("generation_latency_ms", None)
    val = payload.get("validation")
    if isinstance(val, dict) and isinstance(val.get("human_review"), dict):
        val["human_review"].pop("reviewed_at", None)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def to_report_source_refs(items: list[Any]) -> list[ReportSourceReference]:
    """Convert dataclasses or dicts cleanly into deduplicated `ReportSourceReference` models."""
    seen: set[tuple[str, int | None, str | None]] = set()
    refs: list[ReportSourceReference] = []
    for item in items:
        if isinstance(item, ReportSourceReference):
            ref = item
        elif isinstance(item, dict):
            ref = ReportSourceReference.model_validate(item)
        else:
            ref = ReportSourceReference(
                source_id=str(getattr(item, "source_id", "")),
                title=str(getattr(item, "title", "") or ""),
                publisher=str(getattr(item, "publisher", "") or ""),
                publication_date=getattr(item, "publication_date", None),
                page_number=getattr(item, "page_number", None),
                document_url=getattr(item, "document_url", None),
                landing_page_url=getattr(item, "landing_page_url", None),
                sha256_checksum=getattr(item, "sha256_checksum", None),
                evidence_snippet=getattr(item, "evidence_snippet", None),
            )
        if not ref.source_id:
            continue
        key = (ref.source_id, ref.page_number, ref.evidence_snippet)
        if key not in seen:
            seen.add(key)
            refs.append(ref)
    refs.sort(
        key=lambda r: (
            r.source_id,
            r.page_number is None,
            r.page_number if r.page_number is not None else 0,
            r.evidence_snippet or "",
        )
    )
    return refs


def to_report_diagnostics(items: list[Any]) -> list[ReportDiagnostic]:
    """Convert Phase 3/5/6 diagnostics cleanly into deduplicated `ReportDiagnostic` models."""
    seen: set[tuple[str, str, str]] = set()
    diags: list[ReportDiagnostic] = []
    for item in items:
        if isinstance(item, ReportDiagnostic):
            diag = item
        elif isinstance(item, dict):
            diag = ReportDiagnostic.model_validate(item)
        else:
            sev = str(getattr(item, "severity", "INFO")).upper()
            if sev not in {"INFO", "WARNING", "ERROR"}:
                sev = "WARNING"
            diag = ReportDiagnostic(
                code=str(getattr(item, "code", "DIAGNOSTIC")),
                severity=sev,  # type: ignore[arg-type]
                message=str(getattr(item, "message", "")),
                details=sanitize_json_scalar(dict(getattr(item, "details", {}) or {})),
            )
        key = (diag.severity, diag.code, diag.message)
        if key not in seen and diag.message:
            seen.add(key)
            diags.append(diag)
    return diags
