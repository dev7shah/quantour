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
from quantour.rag.index_store import check_compatibility

router = APIRouter(prefix="/analyst", tags=["AI Analyst"])

_SUGGESTED_QUESTIONS: tuple[AnalystSuggestionItem, ...] = (
    AnalystSuggestionItem(
        id="vi_turnaround_rag",
        category="Document Intelligence (RAG)",
        question="What did Vodafone Idea management say about turnaround momentum and equity infusion?",
        expected_path="qualitative_document (Hybrid BM25+FAISS RRF)",
        note="Retrieves cited management commentary passages from Vodafone Idea Q4 FY26 PR and quarterly filings with page provenance.",
    ),
    AnalystSuggestionItem(
        id="hybrid_airtel_sql_rag",
        category="Hybrid SQL + RAG",
        question="What was Bharti Airtel India Mobile ARPU in 2026-Q3 alongside management commentary on 5G and smartphone drivers?",
        expected_path="hybrid_sql_rag (Phase 3 Analytics + Hybrid RAG)",
        note="Combines verified DuckDB ARPU figures with Airtel IR Pack Section 5 MD&A disclosures, separating numbers from commentary.",
    ),
    AnalystSuggestionItem(
        id="trai_fwa_m2m_rag",
        category="Regulatory Disclosures (RAG)",
        question="What did TRAI disclose about 5G FWA, UBR, and M2M cellular connections in September 2026?",
        expected_path="qualitative_document (trai_sub_pr_2026_q3)",
        note="Retrieves official TRAI evidence, including the September subscription release and the later quarterly report.",
    ),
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


def _get_llm_provider(
    request: Request,
    settings: ApiSettings,
    *,
    is_loopback: bool = False,
):
    override = getattr(request.app.state, "analyst_llm_provider", None)
    if override is not None:
        return override

    hdr_provider = (request.headers.get("x-quantour-llm-provider") or "").strip().lower()
    hdr_key = (request.headers.get("x-quantour-llm-key") or "").strip() or None
    hdr_model = (request.headers.get("x-quantour-llm-model") or "").strip() or None
    hdr_ollama = (request.headers.get("x-quantour-ollama-url") or "").strip() or None

    if hdr_provider or hdr_key:
        if settings.deployment_mode != "local" or not is_loopback:
            from fastapi import HTTPException
            raise HTTPException(
                status_code=403,
                detail="Client BYOK LLM headers are restricted to local loopback deployments; hosted mode uses disabled LLM.",
            )
        eff_prov = hdr_provider or ("gemini" if hdr_key else "auto")
        if eff_prov not in {"gemini", "groq", "ollama", "disabled", "auto"}:
            eff_prov = "auto"
        return build_llm_provider(
            provider=eff_prov,
            model=hdr_model or settings.llm_model,
            gemini_api_key=hdr_key if eff_prov == "gemini" else settings.gemini_api_key,
            groq_api_key=hdr_key if eff_prov == "groq" else settings.groq_api_key,
            gemini_base_url=settings.gemini_base_url,
            groq_base_url=settings.groq_base_url,
            ollama_base_url=hdr_ollama or settings.ollama_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            temperature=settings.llm_temperature,
            max_output_tokens=settings.llm_max_output_tokens,
        )

    return build_llm_provider(
        provider=settings.llm_provider,
        model=settings.llm_model,
        gemini_api_key=settings.gemini_api_key,
        groq_api_key=settings.groq_api_key,
        gemini_base_url=settings.gemini_base_url,
        groq_base_url=settings.groq_base_url,
        ollama_base_url=settings.ollama_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
    )


_BANKING_SUGGESTED_QUESTIONS: tuple[AnalystSuggestionItem, ...] = (
    AnalystSuggestionItem(
        id="bank_nii_nim_trend",
        category="Margin & Spread Intelligence",
        question="What was HDFC Bank Net Interest Income and NIM trajectory from 2025-Q2 to 2026-Q3?",
        expected_path="analytical_tool (analyze_nii_and_nim / growth_qoq_yoy)",
        note="Fetches exact 3-month standalone NII flows and bank-reported annualised NIM without mixing consolidated scope.",
    ),
    AnalystSuggestionItem(
        id="bank_gnpa_ranking",
        category="Asset Quality Benchmarking",
        question="Rank HDFC Bank, ICICI Bank, and Axis Bank by lowest Gross NPA ratio in 2026-Q3",
        expected_path="analytical_tool (compute_peer_ranking, higher_is_better=False)",
        note="Applies inverse ordering for Gross NPA ratio under comparable standalone banking_standalone scope.",
    ),
    AnalystSuggestionItem(
        id="bank_icici_rag",
        category="Document Intelligence (RAG)",
        question="What did ICICI Bank press release say about CASA deposits, credit growth, and asset quality?",
        expected_path="qualitative_document (Hybrid BM25+FAISS RRF)",
        note="Retrieves page-cited passages from verified ICICI Bank quarterly filings strictly isolated to banking.",
    ),
    AnalystSuggestionItem(
        id="bank_hybrid_axis_nim_rag",
        category="Hybrid SQL + RAG",
        question="Compare Axis Bank NII and NIM in 2026-Q3 alongside management commentary on deposit mobilization and asset quality",
        expected_path="hybrid_sql_rag (SQL + Banking Hybrid RAG)",
        note="Combines verified DuckDB financials with Axis Bank press release & investor presentation commentary.",
    ),
    AnalystSuggestionItem(
        id="bank_roa_quarantine",
        category="Comparability & Quarantine Guard",
        question="Which banking observations were quarantined and why?",
        expected_path="constrained_sql (v_observation_audit)",
        note="Surfaces HDFC Bank's non-annualised quarterly XBRL ROA quarantine (0.45%-0.49%) with source provenance.",
    ),
    AnalystSuggestionItem(
        id="bank_capital_adequacy",
        category="Capital Resilience",
        question="Compare Basel III CRAR and CET1 capital ratios across HDFC Bank, ICICI Bank, and Axis Bank in 2026-Q3",
        expected_path="analytical_tool (benchmark_peers_with_aggregates)",
        note="Uses verified Earnings Release profit-inclusive ratios (excluding distorted HDFC XBRL CET1 field).",
    ),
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
    from quantour.api.routers.rag import get_cached_retriever  # avoid top-level circular import

    dataset_version = compute_dataset_version(db, settings.db_path)
    catalog = build_semantic_catalog(db=db, db_path=settings.db_path)
    provider = _get_llm_provider(request, settings)
    tracker = _get_budget_tracker(request, settings)
    snap = tracker.snapshot()
    expected_emb = (
        "disabled"
        if settings.rag_retrieval_mode == "bm25_only" or settings.rag_embedding_backend == "disabled"
        else settings.rag_embedding_model
    )
    compat = check_compatibility(
        settings.rag_index_dir,
        db_path=settings.db_path,
        expected_embedding_model_id=expected_emb,
    )
    retriever, _ = get_cached_retriever(request, settings, db)
    vec_ready = bool(
        retriever is not None
        and retriever.index.vector_ready
        and retriever.embedding_provider is not None
        and retriever.embedding_provider.is_available()
        and settings.rag_retrieval_mode != "bm25_only"
    )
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
        rag_index_ready=bool(retriever is not None and retriever.index.bm25_ready),
        rag_mode=(
            "hybrid"
            if (vec_ready and settings.rag_retrieval_mode in {"auto", "hybrid"})
            else ("vector_only" if (vec_ready and settings.rag_retrieval_mode == "vector_only") else ("bm25_only" if retriever is not None else "unavailable"))
        ),
        rag_index_version=compat.index_version,
        rag_embedding_model=compat.embedding_model_id or settings.rag_embedding_model,
        rag_vector_ready=vec_ready,
        rag_bm25_ready=bool(retriever is not None and retriever.index.bm25_ready),
        rag_chunk_count=len(retriever.index.chunks) if retriever is not None else 0,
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
    items = (
        list(_BANKING_SUGGESTED_QUESTIONS)
        if norm_industry == "banking"
        else list(_SUGGESTED_QUESTIONS)
    )
    return AnalystSuggestionsResponse(
        industry_id=norm_industry,
        dataset_version=dataset_version,
        deterministic_fallback_supported=True,
        items=items,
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

    from quantour.api.routers.local_market import is_loopback_request
    from quantour.api.routers.rag import get_cached_retriever  # avoid top-level circular import

    is_loopback = is_loopback_request(request, settings)
    local_market_allowed = bool(
        settings.deployment_mode == "local" and settings.local_market_enabled and is_loopback
    )

    from quantour.api.public_bundle import read_public_manifest

    manifest = read_public_manifest(settings) if settings.deployment_mode == "public" else None
    allow_synth_reg = bool(
        isinstance(manifest, dict)
        and manifest.get("regulatory_data_origin") == "synthetic_demo"
        and manifest.get("data_origin") == "synthetic_demo"
    )
    reg_allowed = bool(
        settings.deployment_mode == "local"
        or settings.deployment_policy == "owner_full_data"
        or allow_synth_reg
    )
    provider = _get_llm_provider(request, settings, is_loopback=is_loopback)
    cached_retriever, _ = get_cached_retriever(request, settings, db)
    orchestrator = AnalystOrchestrator(
        llm_provider=provider,
        budget_tracker=tracker,
        sql_timeout_seconds=settings.analyst_sql_timeout_seconds,
        sql_max_rows=settings.analyst_sql_max_rows,
        sql_memory_limit=settings.analyst_sql_memory_limit,
        sql_max_concurrency=settings.analyst_sql_max_concurrency,
        rag_retriever=cached_retriever,
        rag_index_dir=settings.rag_index_dir,
        rag_retrieval_mode=settings.rag_retrieval_mode,
        rag_embedding_backend=settings.rag_embedding_backend,
        rag_embedding_model=settings.rag_embedding_model,
        rag_embedding_device=settings.rag_embedding_device,
        rag_top_k=settings.rag_top_k,
        rag_bm25_candidates=settings.rag_bm25_candidates,
        rag_vector_candidates=settings.rag_vector_candidates,
        rag_rrf_k=settings.rag_rrf_k,
        local_market_enabled=local_market_allowed,
        local_corporate_enabled=bool(settings.deployment_mode == "local" and is_loopback),
        corporate_db_path=settings.corporate_db_path,
        corporate_rag_index_dir=settings.corporate_rag_index_dir,
        local_regulatory_enabled=reg_allowed,
        warehouse_db_path=db.db_path,
        regulatory_db_path=(
            settings.regulatory_db_path if reg_allowed else settings.db_path.parent / "_public_no_regulatory.duckdb"
        ),
        regulatory_rag_index_dir=(
            settings.regulatory_rag_index_dir if reg_allowed else settings.db_path.parent / "_public_no_regulatory_rag"
        ),
        local_ops_enabled=bool(settings.deployment_mode == "local" and is_loopback),
    )
    resp = orchestrator.answer(
        payload.question,
        db=db,
        industry_id=payload.industry_id,
        preferred_scope_group=payload.preferred_scope_group,
        preferred_period_id=payload.preferred_period_id,
        rag_mode=payload.rag_mode,
        rag_top_k=payload.rag_top_k,
        rag_source_types=payload.rag_source_types,
    )
    return AnalystAskResponse.model_validate(sanitize_json_value(resp.model_dump()))
