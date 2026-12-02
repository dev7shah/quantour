"""FastAPI router exposing Phase 5 Hybrid Text-to-SQL and AI Research Analyst."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import (
    compute_dataset_version,
    get_ro_db,
    validate_supported_industry,
)
from quantour.api.errors import RateLimitExceededError
from quantour.api.schemas import (
    AnalystAskRequest,
    AnalystAskResponse,
    AnalystCatalogResponse,
    AnalystStatusResponse,
    AnalystSuggestionItem,
    AnalystSuggestionsResponse,
)
from quantour.api.utils import sanitize_json_value
from quantour.core.database import QuantourDatabase
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.llm import AnalystBudgetTracker, build_llm_provider
from quantour.intelligence.semantic_catalog import build_semantic_catalog

router = APIRouter(prefix="/analyst", tags=["AI Analyst"])

_SUGGESTED_QUESTIONS: tuple[AnalystSuggestionItem, ...] = (
    AnalystSuggestionItem(
        id="india_revenue_rank",
        category="Competitive Benchmarking",
        question="Compare India operating revenue of Jio, Airtel, and Vi in Q2 FY27",
        expected_path="analytical_tool (benchmark_peers_with_aggregates)",
        note="Isolates RJIL Standalone, Airtel India Mobile, and Vi Consolidated India within `india_operator_reported`.",
    ),
    AnalystSuggestionItem(
        id="airtel_revenue_decomp",
        category="Revenue Decomposition",
        question="Decompose Bharti Airtel India revenue growth from 2025-Q2 to 2026-Q3",
        expected_path="analytical_tool (decompose_revenue_growth)",
        note="Splits quarterly revenue expansion into ARPU pricing effect, subscriber volume effect, and interaction.",
    ),
    AnalystSuggestionItem(
        id="vi_indas116",
        category="Accounting Reconciliation",
        question="Reconcile Vodafone Idea Ind AS 116 reported vs cash EBITDA margin",
        expected_path="analytical_tool (reconcile_indas116_ebitda)",
        note="Separates post-Ind AS 116 reported EBITDA margin (41.9%) from pre-Ind AS 116 Cash EBITDA margin (21.0%).",
    ),
    AnalystSuggestionItem(
        id="trai_market_share_hhi",
        category="Market Structure & HHI",
        question="What is the latest TRAI wireless market share and HHI concentration?",
        expected_path="analytical_tool (analyze_market_share_and_hhi)",
        note="Reports latest valid TRAI shares (2026-Q2), uncovered BSNL/MTNL remainder, HHI bounds, and 2026-Q3 QPIR status.",
    ),
    AnalystSuggestionItem(
        id="quarantined_audit",
        category="Exploratory SQL & Governance",
        question="Which observations were quarantined and why?",
        expected_path="constrained_sql (v_observation_audit)",
        note="Executes AST-validated read-only DuckDB SQL over `v_observation_audit` with PDF provenance.",
    ),
    AnalystSuggestionItem(
        id="airtel_avg_arpu",
        category="Constrained Text-to-SQL",
        question="What is Airtel 6-quarter average India mobile ARPU?",
        expected_path="constrained_sql (v_analytics_observations)",
        note="Validates non-summable `point_in_time` aggregation via AVG() within `india_operator_reported`.",
    ),
    AnalystSuggestionItem(
        id="capex_intensity_series",
        category="Capital Intensity",
        question="Show Airtel and Vi CAPEX intensity across reported quarters",
        expected_path="analytical_tool (analyze_capex_intensity)",
        note="Computes scope-matched CAPEX/Revenue ratio while explicitly preserving Jio/Vi disclosure gaps.",
    ),
    AnalystSuggestionItem(
        id="scope_guard_demo",
        category="Comparability Guardrail",
        question="Compare Bharti Airtel global consolidated revenue with Vodafone Idea consolidated revenue in Q2 FY27",
        expected_path="guardrail abstention (COMPARABILITY_ERROR)",
        note="Demonstrates structured abstention when global consolidated and India-only scopes are mixed.",
    ),
)


def _get_budget_tracker(request: Request, settings: ApiSettings) -> AnalystBudgetTracker:
    tracker = getattr(request.app.state, "analyst_budget", None)
    if isinstance(tracker, AnalystBudgetTracker):
        return tracker
    tracker = AnalystBudgetTracker(
        max_requests_per_minute=settings.analyst_rate_limit_rpm,
        max_daily_external_calls=settings.analyst_daily_llm_budget,
    )
    request.app.state.analyst_budget = tracker
    return tracker


def _get_llm_provider(request: Request, settings: ApiSettings):
    override = getattr(request.app.state, "analyst_llm_provider", None)
    if override is not None:
        return override
    return build_llm_provider(
        provider=settings.llm_provider,
        model=settings.llm_model,
        gemini_api_key=settings.gemini_api_key,
        groq_api_key=settings.groq_api_key,
        gemini_base_url=settings.gemini_base_url,
        groq_base_url=settings.groq_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
    )


@router.get(
    "/status",
    response_model=AnalystStatusResponse,
    summary="AI Analyst configuration, fallback availability, and quota status",
)
def get_analyst_status(
    request: Request,
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> AnalystStatusResponse:
    """Return safe server-side AI Analyst telemetry without exposing credentials."""
    dataset_version = compute_dataset_version(db, settings.db_path)
    catalog = build_semantic_catalog(db=db, db_path=settings.db_path)
    provider = _get_llm_provider(request, settings)
    tracker = _get_budget_tracker(request, settings)
    snap = tracker.snapshot()
    return AnalystStatusResponse(
        read_only=db.read_only,
        dataset_version=dataset_version,
        catalog_version=catalog.catalog_version,
        configured_provider=settings.llm_provider,
        active_provider=provider.provider_name,
        active_model=provider.model_name,
        llm_enabled=provider.is_available(),
        deterministic_fallback_available=True,
        rate_limit_rpm=snap["rate_limit_rpm"],
        rpm_used_last_60s=snap["rpm_used_last_60s"],
        rpm_remaining=snap["rpm_remaining"],
        daily_llm_budget=snap["daily_llm_budget"],
        daily_llm_calls_used=snap["daily_llm_calls_used"],
        daily_llm_calls_remaining=snap["daily_llm_calls_remaining"],
        sql_timeout_seconds=settings.analyst_sql_timeout_seconds,
        sql_max_rows=settings.analyst_sql_max_rows,
        sql_memory_limit=settings.analyst_sql_memory_limit,
        sql_max_concurrency=settings.analyst_sql_max_concurrency,
    )


@router.get(
    "/catalog",
    response_model=AnalystCatalogResponse,
    summary="Versioned schema-grounding semantic catalog (approved views only)",
)
def get_analyst_catalog(
    db: QuantourDatabase = Depends(get_ro_db),
) -> AnalystCatalogResponse:
    """Expose the safe semantic catalog used for grounding tools and Text-to-SQL."""
    catalog = build_semantic_catalog(db=db)
    data = catalog.model_dump(
        exclude={"company_aliases", "metric_aliases", "period_aliases", "scope_aliases"}
    )
    return AnalystCatalogResponse.model_validate(sanitize_json_value(data))


@router.get(
    "/suggestions",
    response_model=AnalystSuggestionsResponse,
    summary="Curated analytical research prompts for the AI Analyst UI",
)
def get_analyst_suggestions(
    industry_id: str = "telecom",
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> AnalystSuggestionsResponse:
    """Return suggested research prompts backed by validated tools and constrained SQL."""
    norm_industry = validate_supported_industry(industry_id)
    dataset_version = compute_dataset_version(db, settings.db_path)
    return AnalystSuggestionsResponse(
        industry_id=norm_industry,
        dataset_version=dataset_version,
        deterministic_fallback_supported=True,
        items=list(_SUGGESTED_QUESTIONS),
    )


@router.post(
    "/ask",
    response_model=AnalystAskResponse,
    summary="Run Hybrid Text-to-SQL and AI Research Analyst question answering",
)
def ask_analyst(
    payload: AnalystAskRequest,
    request: Request,
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> AnalystAskResponse:
    """Execute evidence-backed Phase 5 orchestration over read-only DuckDB."""
    validate_supported_industry(payload.industry_id)
    tracker = _get_budget_tracker(request, settings)
    allowed, _remaining = tracker.check_request_rate()
    if not allowed:
        raise RateLimitExceededError(
            f"AI Analyst rate limit exceeded ({settings.analyst_rate_limit_rpm} requests/minute).",
            details={"rate_limit_rpm": settings.analyst_rate_limit_rpm},
        )

    provider = _get_llm_provider(request, settings)
    orchestrator = AnalystOrchestrator(
        llm_provider=provider,
        budget_tracker=tracker,
        sql_timeout_seconds=settings.analyst_sql_timeout_seconds,
        sql_max_rows=settings.analyst_sql_max_rows,
        sql_memory_limit=settings.analyst_sql_memory_limit,
        sql_max_concurrency=settings.analyst_sql_max_concurrency,
    )
    resp = orchestrator.answer(
        payload.question,
        db=db,
        preferred_scope_group=payload.preferred_scope_group,
        preferred_period_id=payload.preferred_period_id,
    )
    return AnalystAskResponse.model_validate(sanitize_json_value(resp.model_dump()))
