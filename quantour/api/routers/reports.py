"""FastAPI router exposing Phase 8 Automated Research Briefings & Report Studio endpoints (R11)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import (
    compute_dataset_version,
    get_ro_db,
    validate_supported_industry,
)
from quantour.api.errors import InvalidParameterError, QuantourApiError, RateLimitExceededError, ResourceNotFoundError
from quantour.api.public_bundle import is_synthetic_public_bundle, read_public_json
from quantour.api.utils import sanitize_json_value
from quantour.core.database import QuantourDatabase
from quantour.core.public_bundle import PUBLIC_REPORTS
from quantour.core.sql_queries import execute_readonly_sql
from quantour.industries.registry import get_adapter, list_supported_industries
from quantour.intelligence.llm import AnalystBudgetTracker
from quantour.rag.index_store import check_compatibility
from quantour.reports.materiality import DEFAULT_MATERIALITY_RULES
from quantour.reports.orchestrator import SCOPE_GROUP_LABELS, generate_research_report
from quantour.reports.renderer import (
    load_saved_report_artifact,
    load_saved_report_artifacts,
    render_report_csv_bundle,
    render_report_html,
    render_report_json,
    render_report_markdown,
    summarize_artifact,
    write_report_exports,
)
from quantour.reports.schemas import (
    MaterialityThresholdRule,
    ReportArtifact,
    ReportArtifactSummary,
    ReportConfig,
    ReportTemplateMetadata,
    SectionKey,
)
from quantour.reports.templates import SECTION_CATALOG, list_report_templates, validate_report_config
from quantour.reports.verifier import apply_human_review, verify_report_artifact

router = APIRouter(prefix="/reports", tags=["Research Reports"])

ReportExportFormat = Literal["html", "markdown", "csv", "json"]


class ReportCatalogCompanyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str
    company_name: str
    default_reporting_scope: str


class ReportCatalogPeriodItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_id: str
    fiscal_period_code: str
    period_label: str


class ReportCatalogMetricItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_id: str
    metric_name: str
    canonical_unit: str
    aggregation_method: str


class ReportCatalogScopeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_group: str
    label: str
    description: str = ""


class ReportSectionOptionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_key: SectionKey
    order: int
    title: str
    description: str


class ReportConfigOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supported_industries: list[str]
    industry_id: str
    dataset_version: str
    companies: list[ReportCatalogCompanyItem]
    periods: list[ReportCatalogPeriodItem]
    metrics: list[ReportCatalogMetricItem]
    scope_groups: list[ReportCatalogScopeItem]
    templates: list[ReportTemplateMetadata]
    sections: list[ReportSectionOptionItem]
    default_materiality_rules: list[MaterialityThresholdRule]
    rag_ready: bool
    rag_mode: str
    index_version: str | None = None
    llm_enabled: bool
    configured_provider: str
    rate_limit_rpm: int
    max_sections: int
    generation_timeout_seconds: float
    disk_save_enabled: bool


class ReportTemplatesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    templates: list[ReportTemplateMetadata]
    total: int


class ReportArtifactListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reports_dir: str
    total: int
    items: list[ReportArtifactSummary]


class ReportGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: ReportConfig = Field(default_factory=ReportConfig)
    save_artifact: bool = Field(
        default=False,
        description="Persist JSON into configured reports_dir only when QUANTOUR_REPORTS_ALLOW_DISK_SAVE=true.",
    )


class ReportValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: ReportArtifact


class ReportReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: ReportArtifact
    reviewer_name: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=1500)
    approved: bool = True


class ReportExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: ReportArtifact
    format: ReportExportFormat = "markdown"


def _get_report_budget_tracker(request: Request, settings: ApiSettings) -> AnalystBudgetTracker:
    tracker = getattr(request.app.state, "report_budget_tracker", None)
    if tracker is None:
        tracker = AnalystBudgetTracker(
            max_requests_per_minute=settings.reports_rate_limit_rpm,
            max_daily_external_calls=settings.analyst_daily_llm_budget,
        )
        request.app.state.report_budget_tracker = tracker
    return tracker


def _export_response(artifact: ReportArtifact, fmt: ReportExportFormat) -> Response:
    if fmt == "html":
        return Response(
            content=render_report_html(artifact),
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{artifact.report_id}.html"'},
        )
    if fmt == "markdown":
        return Response(
            content=render_report_markdown(artifact),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{artifact.report_id}.md"'},
        )
    if fmt == "csv":
        return Response(
            content=render_report_csv_bundle(artifact),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{artifact.report_id}_tables.csv"'},
        )
    return Response(
        content=render_report_json(artifact),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{artifact.report_id}.json"'},
    )


@router.get(
    "/config",
    response_model=ReportConfigOptionsResponse,
    summary="Discover supported report templates, catalog dimensions, thresholds, and runtime capabilities",
)
def get_report_config_options(
    request: Request,
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ReportConfigOptionsResponse:
    """Return available report configurations grounded strictly in live DuckDB and RAG/LLM readiness."""
    norm_industry = validate_supported_industry(industry_id)
    dataset_version = compute_dataset_version(db, settings.db_path)

    comp_df = execute_readonly_sql(
        "SELECT company_id, company_name, default_reporting_scope FROM companies "
        "WHERE industry_id = ? ORDER BY company_id",
        [norm_industry],
        db=db,
    )
    per_df = execute_readonly_sql(
        "SELECT period_id, fiscal_period_code, period_label FROM reporting_periods "
        "ORDER BY period_start_date ASC",
        db=db,
    )
    met_df = execute_readonly_sql(
        "SELECT metric_id, metric_name, canonical_unit, aggregation_method FROM metrics "
        "WHERE industry_id = ? ORDER BY metric_id",
        [norm_industry],
        db=db,
    )

    adapter = get_adapter(norm_industry)
    raw_groups = adapter.get_scope_groups() if hasattr(adapter, "get_scope_groups") else {}
    scope_items = [
        ReportCatalogScopeItem(
            scope_group=sg,
            label=SCOPE_GROUP_LABELS.get(sg, sg),
            description=f"Compatible scopes: {', '.join(scopes)}",
        )
        for sg, scopes in sorted(raw_groups.items())
    ]

    from quantour.api.routers.analyst import _get_llm_provider
    from quantour.api.routers.rag import get_cached_retriever

    retriever, _ = get_cached_retriever(request, settings, db)
    compat = check_compatibility(settings.rag_index_dir, db_path=settings.db_path)
    provider = _get_llm_provider(request, settings)
    rag_mode = (
        "hybrid"
        if (retriever is not None and retriever.index.vector_ready and settings.rag_retrieval_mode in {"auto", "hybrid"})
        else ("bm25_only" if retriever is not None else "unavailable")
    )

    industry_templates = list_report_templates(norm_industry)
    allowed_sections = {sk for t in industry_templates for sk in t.supported_sections}
    industry_metrics = {str(r["metric_id"]) for _, r in met_df.iterrows()} | {
        m for t in industry_templates for m in t.default_metrics
    }
    if norm_industry == "telecom":
        industry_metrics.add("capex_intensity")
    shared_rule_ids = {"rank_shift", "data_quality"}
    sections = [
        ReportSectionOptionItem(
            section_key=k,
            order=meta[0],
            title=meta[1],
            description=meta[2],
        )
        for k, meta in sorted(SECTION_CATALOG.items(), key=lambda it: it[1][0])
        if k in allowed_sections
    ]
    industry_materiality_rules = [
        rule
        for rule in DEFAULT_MATERIALITY_RULES
        if rule.metric_id in industry_metrics or rule.metric_id in shared_rule_ids
    ]

    return ReportConfigOptionsResponse(
        supported_industries=list_supported_industries(),
        industry_id=norm_industry,
        dataset_version=dataset_version,
        companies=[
            ReportCatalogCompanyItem(
                company_id=str(r["company_id"]),
                company_name=str(r["company_name"]),
                default_reporting_scope=str(r["default_reporting_scope"]),
            )
            for _, r in comp_df.iterrows()
        ],
        periods=[
            ReportCatalogPeriodItem(
                period_id=str(r["period_id"]),
                fiscal_period_code=str(r["fiscal_period_code"]),
                period_label=str(r["period_label"]),
            )
            for _, r in per_df.iterrows()
        ],
        metrics=[
            ReportCatalogMetricItem(
                metric_id=str(r["metric_id"]),
                metric_name=str(r["metric_name"]),
                canonical_unit=str(r["canonical_unit"]),
                aggregation_method=str(r["aggregation_method"]),
            )
            for _, r in met_df.iterrows()
        ],
        scope_groups=scope_items,
        templates=industry_templates,
        sections=sections,
        default_materiality_rules=industry_materiality_rules,
        rag_ready=bool(retriever is not None and retriever.index.bm25_ready),
        rag_mode=rag_mode,
        index_version=compat.index_version,
        llm_enabled=provider.is_available(),
        configured_provider=settings.llm_provider,
        rate_limit_rpm=settings.reports_rate_limit_rpm,
        max_sections=settings.reports_max_sections,
        generation_timeout_seconds=settings.reports_generation_timeout_seconds,
        disk_save_enabled=settings.reports_allow_disk_save,
    )


@router.get(
    "/templates",
    response_model=ReportTemplatesResponse,
    summary="List supported report templates and their comparability constraints",
)
def get_report_templates(
    industry_id: str | None = Query(default=None, description="Optional industry vertical filter."),
) -> ReportTemplatesResponse:
    """Return metadata for implemented research report templates."""
    norm = validate_supported_industry(industry_id) if industry_id is not None else None
    items = list_report_templates(norm)
    return ReportTemplatesResponse(templates=items, total=len(items))


def _is_preset_only_public_reports(settings: ApiSettings) -> bool:
    return settings.deployment_mode == "public" and (
        settings.deployment_policy != "owner_full_data"
        or is_synthetic_public_bundle(settings)
    )


@router.get(
    "/artifacts",
    response_model=ReportArtifactListResponse,
    summary="List pre-generated or saved report artifacts",
)
def list_report_artifacts(
    industry_id: str | None = Query(default=None, description="Optional industry vertical filter."),
    settings: ApiSettings = Depends(get_settings),
) -> ReportArtifactListResponse:
    """List persisted JSON report artifacts cleanly without touching verified historical data."""
    norm = validate_supported_industry(industry_id) if industry_id is not None else None
    if _is_preset_only_public_reports(settings):
        presets = read_public_json(settings, PUBLIC_REPORTS) or []
        items = [
            summarize_artifact(ReportArtifact.model_validate(preset))
            for preset in presets
            if (norm is None or preset["config"]["industry_id"] == norm)
            and preset["config"]["include_rag_evidence"]
        ]
        return ReportArtifactListResponse(reports_dir="reports", total=len(items), items=items)
    items = load_saved_report_artifacts(settings.reports_dir)
    if norm is not None:
        items = [it for it in items if getattr(it, "industry_id", None) == norm or f"_{norm}_" in it.report_id]
    return ReportArtifactListResponse(
        reports_dir="reports" if settings.deployment_mode == "public" else settings.reports_dir.as_posix(),
        total=len(items),
        items=items,
    )


@router.get(
    "/artifacts/{report_id}",
    response_model=ReportArtifact,
    summary="Retrieve a pre-generated or saved report artifact by ID",
)
def get_report_artifact(
    report_id: str,
    settings: ApiSettings = Depends(get_settings),
) -> ReportArtifact:
    """Load one saved `ReportArtifact` safely with path-traversal protection."""
    artifact = None
    if _is_preset_only_public_reports(settings):
        presets = read_public_json(settings, PUBLIC_REPORTS) or []
        match = next((preset for preset in presets if preset["report_id"] == report_id), None)
        if match is not None:
            artifact = ReportArtifact.model_validate(match)
    else:
        try:
            artifact = load_saved_report_artifact(settings.reports_dir, report_id)
        except ValueError as exc:
            raise InvalidParameterError(str(exc), code="INVALID_REPORT_ID") from exc
    if artifact is None:
        raise ResourceNotFoundError(
            f"Report artifact '{report_id}' was not found.",
            code="REPORT_ARTIFACT_NOT_FOUND",
            details={"report_id": report_id},
        )
    return artifact


@router.get(
    "/artifacts/{report_id}/export",
    summary="Export a saved report artifact in HTML, Markdown, CSV, or JSON format",
)
def export_saved_report_artifact(
    report_id: str,
    format: ReportExportFormat = Query(default="markdown", description="Export format."),
    settings: ApiSettings = Depends(get_settings),
) -> Response:
    """Export an existing saved report artifact using reproducible Jinja2/CSV formatters."""
    artifact = get_report_artifact(report_id=report_id, settings=settings)
    return _export_response(artifact, format)


@router.post(
    "/generate",
    response_model=ReportArtifact,
    summary="Generate and verify a structured Quantour research briefing over read-only DuckDB & RAG",
)
def generate_report_endpoint(
    payload: ReportGenerateRequest,
    request: Request,
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ReportArtifact:
    """Execute Phase 8 report orchestration without mutating raw files or verified observations."""
    validate_supported_industry(payload.config.industry_id)
    if len(payload.config.selected_sections) > settings.reports_max_sections:
        raise InvalidParameterError(
            f"Requested {len(payload.config.selected_sections)} sections, exceeding limit of {settings.reports_max_sections}.",
            code="REPORT_SECTION_LIMIT_EXCEEDED",
        )
    if payload.save_artifact and not settings.reports_allow_disk_save:
        raise QuantourApiError(
            "Server-side disk saving is disabled (`QUANTOUR_REPORTS_ALLOW_DISK_SAVE=false`) for stateless free-tier compatibility.",
            status_code=status.HTTP_403_FORBIDDEN,
            code="REPORT_DISK_SAVE_DISABLED",
        )

    if _is_preset_only_public_reports(settings):
        try:
            config, _, _ = validate_report_config(payload.config, db=db)
        except ValueError as exc:
            raise InvalidParameterError(str(exc), code="INVALID_REPORT_CONFIG") from exc
        presets = read_public_json(settings, PUBLIC_REPORTS) or []
        config_json = config.model_dump(mode="json")
        for preset in presets:
            if preset["config"] == config_json:
                return ReportArtifact.model_validate(preset)
        raise InvalidParameterError(
            "Open a bundled example in strict licensing or synthetic demonstration mode. Custom report generation is active in local and owner_full_data deployments.",
            code="PUBLIC_REPORT_PRESET_REQUIRED",
        )

    tracker = _get_report_budget_tracker(request, settings)
    allowed, _rem = tracker.check_request_rate()
    if not allowed:
        raise RateLimitExceededError(
            f"Report generation rate limit exceeded ({settings.reports_rate_limit_rpm} requests/minute).",
            code="REPORT_RATE_LIMIT_EXCEEDED",
            details={"rate_limit_rpm": settings.reports_rate_limit_rpm},
        )

    from quantour.api.routers.analyst import _get_budget_tracker, _get_llm_provider
    from quantour.api.routers.rag import get_cached_retriever

    retriever, _ = get_cached_retriever(request, settings, db)
    provider = _get_llm_provider(request, settings) if payload.config.synthesis_mode == "ai_assisted" else None
    llm_budget = _get_budget_tracker(request, settings)

    try:
        artifact = generate_research_report(
            payload.config,
            db=db,
            db_path=settings.db_path,
            raw_dir=settings.raw_dir,
            rag_retriever=retriever,
            rag_index_dir=settings.rag_index_dir,
            rag_processed_dir=settings.rag_processed_dir,
            rag_retrieval_mode=settings.rag_retrieval_mode,
            rag_embedding_backend=settings.rag_embedding_backend,
            rag_embedding_model=settings.rag_embedding_model,
            rag_embedding_device=settings.rag_embedding_device,
            llm_provider=provider,
            budget_tracker=llm_budget,
        )
    except ValueError as exc:
        raise InvalidParameterError(str(exc), code="INVALID_REPORT_CONFIG") from exc

    if payload.save_artifact and settings.reports_allow_disk_save:
        write_report_exports(
            artifact,
            json_path=settings.reports_dir / f"{artifact.report_id}.json",
        )

    return ReportArtifact.model_validate(sanitize_json_value(artifact.model_dump()))


@router.post(
    "/validate",
    response_model=ReportArtifact,
    summary="Run independent claim, unit, period, scope, and citation verification on a report artifact",
)
def validate_report_endpoint(payload: ReportValidateRequest) -> ReportArtifact:
    """Re-verify every numeric figure, formula, scope tag, and `[DOC-k]` citation deterministically."""
    verified = verify_report_artifact(payload.artifact, preserve_human_review=False)
    return ReportArtifact.model_validate(sanitize_json_value(verified.model_dump()))


@router.post(
    "/review",
    response_model=ReportArtifact,
    summary="Record explicit human analyst review after passing automated verification (blocked if failed)",
)
def review_report_endpoint(payload: ReportReviewRequest) -> ReportArtifact:
    """Record explicit analyst review state while blocking any report whose automated checks fail."""
    try:
        reviewed = apply_human_review(
            payload.artifact,
            reviewer_name=payload.reviewer_name,
            notes=payload.notes,
            approved=payload.approved,
        )
    except ValueError as exc:
        raise QuantourApiError(
            str(exc),
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="REPORT_VALIDATION_FAILED",
        ) from exc
    return ReportArtifact.model_validate(sanitize_json_value(reviewed.model_dump()))


@router.post(
    "/export",
    summary="Render a stateless HTML, Markdown, CSV, or JSON export directly from a submitted artifact",
)
def export_stateless_report(payload: ReportExportRequest) -> Response:
    """Render export format without requiring server-side writable storage (R12 free-hosting safe)."""
    return _export_response(payload.artifact, payload.format)
