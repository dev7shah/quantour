"""Unified Data Operations, Capabilities, Cross-Source Analytics, Unified Search, Briefings, and Local BYOK router."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import compute_dataset_version, get_ro_db
from quantour.api.routers.local_market import is_loopback_request
from quantour.core.database import QuantourDatabase
from quantour.intelligence.llm import build_llm_provider, probe_llm_provider_connection
from quantour.ops.analytics_unified import (
    analyze_cross_source_banking,
    analyze_cross_source_macro_market,
    analyze_cross_source_telecom,
    get_unified_event_timeline,
)
from quantour.ops.briefings import (
    generate_unified_briefing,
    list_all_briefing_templates,
    render_briefing_html,
    render_briefing_markdown,
)
from quantour.ops.config import load_ops_config
from quantour.ops.etl import (
    approve_or_reject_review_items,
    get_pending_review_queue,
    process_pending_documents_unified,
)
from quantour.ops.freshness import compute_unified_freshness
from quantour.ops.jobs import OpsStore
from quantour.ops.maintenance import create_verified_backup, inspect_storage_usage
from quantour.ops.registry import build_provider_catalog
from quantour.ops.scheduler import QuantourScheduler, read_scheduler_status
from quantour.ops.search import unified_search
from quantour.ops.versioning import compute_dataset_versions

router = APIRouter(tags=["Data Operations & Unified Platform"])
local_router = APIRouter(prefix="/local/operations", tags=["Local Operations Control"])


def _is_loopback_request(request: Request) -> bool:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    return is_loopback_request(request, settings)


def require_local_ops(request: Request, response: Response) -> None:
    """Enforce local-only loopback execution for operational mutation routes."""
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.deployment_mode != "local" or not is_loopback_request(request, settings):
        raise HTTPException(
            status_code=404,
            detail="Local data operations endpoints are available only on local loopback deployments.",
        )
    response.headers["Cache-Control"] = "private, no-store"


local_router.dependencies = [Depends(require_local_ops)]


def _allow_market_cache(request: Request) -> bool:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    return bool(
        settings.deployment_mode == "local"
        and settings.local_market_enabled
        and is_loopback_request(request, settings)
    )


class BriefingGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    briefing_id: str = "daily_intelligence_briefing"
    company_id: str = "hdfc"
    as_of_date: date | None = None
    export_format: Literal["json", "markdown", "html"] = "json"


class LocalSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["all", "market", "corporate", "fundamentals", "regulatory", "documents"] = "all"
    provider_id: str | None = None
    company_id: str | None = None
    dry_run: bool = False


class LocalBackfillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["market", "corporate", "fundamentals", "fx", "telecom-subscribers", "trai", "banking", "regulatory"]
    years: int | None = Field(default=None, ge=1, le=15)
    months: int | None = Field(default=None, ge=1, le=120)
    dry_run: bool = False


class ReviewActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    staged_ids: list[str] | None = None
    batch_id: str | None = None
    reason: str = ""
    promote: bool = False


class LocalLLMTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["gemini", "groq", "ollama"]
    model: str | None = None
    ollama_base_url: str | None = None


@router.get("/system/capabilities", summary="Discover active Quantour runtime capabilities across public and local modes")
async def get_system_capabilities(
    request: Request,
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> dict[str, Any]:
    """Return authoritative feature flags so web/terminal clients never rely on hostname heuristics alone."""
    loopback = _is_loopback_request(request)
    is_local = settings.deployment_mode == "local" and loopback
    llm_enabled = (settings.llm_provider != "disabled") and (
        is_local or settings.deployment_mode != "public"
    )
    dataset_ver = compute_dataset_version(db, settings.db_path)
    return {
        "api_version": settings.api_version,
        "dataset_version": dataset_ver,
        "environment": settings.environment,
        "deployment_mode": settings.deployment_mode,
        "deployment_policy": settings.deployment_policy,
        "loopback_request": loopback,
        "local_market_enabled": bool(is_local and settings.local_market_enabled),
        "local_corporate_enabled": is_local,
        "local_regulatory_enabled": is_local or settings.deployment_policy == "owner_full_data",
        "local_ops_enabled": is_local,
        "byok_supported": is_local,
        "llm_provider": settings.llm_provider,
        "llm_enabled": llm_enabled,
        "rag_retrieval_mode": settings.rag_retrieval_mode,
    }


@router.get("/search", summary="Unified search and entity disambiguation across all Quantour stores")
async def search_unified_endpoint(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    limit_per_group: int = Query(default=6, ge=1, le=20),
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    return await asyncio.to_thread(
        unified_search,
        q,
        limit_per_group=limit_per_group,
        allow_market_discovery=_allow_market_cache(request),
        fundamentals_db=settings.db_path,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
        rag_core_dir=settings.rag_index_dir,
        rag_corp_dir=settings.corporate_rag_index_dir,
        rag_reg_dir=settings.regulatory_rag_index_dir,
    )


@router.get("/events/timeline", summary="Unified corporate disclosures, MPC policy, and regulatory event timeline")
async def unified_event_timeline_endpoint(
    industry_id: str | None = None,
    company_id: str | None = None,
    source_domain: Literal["all", "corporate", "regulatory", "macro"] = "all",
    event_type: str | None = None,
    materiality: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
    limit: int = Query(default=60, ge=1, le=200),
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    return await asyncio.to_thread(
        get_unified_event_timeline,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
        start_date=start_date,
        end_date=end_date,
        as_of_date=as_of_date,
        industry_id=industry_id,
        company_id=company_id,
        source_domain=source_domain,
        event_type=event_type,
        materiality=materiality,
        limit=limit,
    )


@router.get("/analytics/cross-source", summary="Deterministic cross-source Banking, Telecom, and Macro/Market analytics")
async def cross_source_analytics_endpoint(
    request: Request,
    response: Response,
    domain: Literal["banking", "telecom", "macro_market"] = "banking",
    as_of_date: date | None = None,
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    allow_mkt = _allow_market_cache(request)
    if allow_mkt:
        response.headers["Cache-Control"] = "private, no-store"
    if domain == "banking":
        return await asyncio.to_thread(
            analyze_cross_source_banking,
            fundamentals_db=settings.db_path,
            regulatory_db=settings.regulatory_db_path,
            allow_market_cache=allow_mkt,
            as_of_date=as_of_date,
        )
    if domain == "telecom":
        return await asyncio.to_thread(
            analyze_cross_source_telecom,
            fundamentals_db=settings.db_path,
            regulatory_db=settings.regulatory_db_path,
            allow_market_cache=allow_mkt,
            as_of_date=as_of_date,
        )
    return await asyncio.to_thread(
        analyze_cross_source_macro_market,
        regulatory_db=settings.regulatory_db_path,
        allow_market_cache=allow_mkt,
        as_of_date=as_of_date,
    )


@router.get("/operations/overview", summary="Unified Data Operations health, freshness, jobs, and versions overview")
async def operations_overview_endpoint(
    request: Request,
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    is_pub = settings.deployment_mode == "public"
    corp_db = None if (is_pub and not settings.corporate_db_path.is_file()) else settings.corporate_db_path
    mkt_db = None if is_pub else None
    cfg = load_ops_config()
    cat = build_provider_catalog(cfg)
    store = OpsStore()
    health_map = store.list_provider_health()
    fresh = await asyncio.to_thread(
        compute_unified_freshness,
        fundamentals_db=settings.db_path,
        market_db=mkt_db,
        corporate_db=corp_db,
        regulatory_db=settings.regulatory_db_path,
        ops_store=store,
        is_public_mode=is_pub,
    )
    vers = await asyncio.to_thread(
        compute_dataset_versions,
        fundamentals_db=settings.db_path,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
        rag_core_dir=settings.rag_index_dir,
        rag_corporate_dir=settings.corporate_rag_index_dir,
        rag_regulatory_dir=settings.regulatory_rag_index_dir,
        bundle_manifest_path=settings.public_snapshot_manifest_path,
    )
    storage = {"buckets": [], "total_mb": 0.0} if is_pub else await asyncio.to_thread(inspect_storage_usage)
    review_cnt = 0 if is_pub else await asyncio.to_thread(
        lambda: get_pending_review_queue(
            corporate_db=settings.corporate_db_path,
            regulatory_db=settings.regulatory_db_path,
        )["total_pending_review"]
    )
    providers_rows = [
        {
            **entry.model_dump(mode="json"),
            "live_health": health_map.get(pid),
        }
        for pid, entry in sorted(cat.items())
    ]
    return {
        "deployment_mode": settings.deployment_mode,
        "scheduler": {"running": False} if is_pub else read_scheduler_status()["scheduler"],
        "jobs_summary": {"jobs_total": 0, "running": 0, "pending_or_queued": 0, "failed": 0, "requires_review": 0, "completed": 0, "recent_jobs": []} if is_pub else store.summary_counts(),
        "providers": providers_rows,
        "freshness": fresh,
        "versions": vers,
        "pending_review_total": review_cnt,
        "storage": storage,
    }


@router.get("/operations/providers", summary="Unified provider catalog and operational status")
async def operations_providers_endpoint() -> dict[str, Any]:
    cat = build_provider_catalog()
    health = OpsStore().list_provider_health()
    return {
        "total": len(cat),
        "providers": [
            {**v.model_dump(mode="json"), "live_health": health.get(k)}
            for k, v in sorted(cat.items())
        ],
    }


@router.get("/operations/freshness", summary="Source-cadence-aware freshness report")
async def operations_freshness_endpoint(settings: ApiSettings = Depends(get_settings)) -> dict[str, Any]:
    return await asyncio.to_thread(
        compute_unified_freshness,
        fundamentals_db=settings.db_path,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
        is_public_mode=settings.deployment_mode == "public",
    )


@router.get("/operations/versions", summary="Independent dataset & RAG index versions")
async def operations_versions_endpoint(settings: ApiSettings = Depends(get_settings)) -> dict[str, Any]:
    return await asyncio.to_thread(
        compute_dataset_versions,
        fundamentals_db=settings.db_path,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
        rag_core_dir=settings.rag_index_dir,
        rag_corporate_dir=settings.corporate_rag_index_dir,
        rag_regulatory_dir=settings.regulatory_rag_index_dir,
        bundle_manifest_path=settings.public_snapshot_manifest_path,
    )


@router.get("/operations/briefings/catalog", summary="List unified Research Studio briefings across all domains")
async def operations_briefings_catalog() -> dict[str, Any]:
    return list_all_briefing_templates()


@router.post("/operations/briefings/generate", summary="Generate deterministic cross-source Research Studio briefing")
async def operations_briefings_generate(
    payload: BriefingGenerateRequest,
    request: Request,
    response: Response,
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    allow_mkt = _allow_market_cache(request)
    if allow_mkt:
        response.headers["Cache-Control"] = "private, no-store"
    try:
        brf = await asyncio.to_thread(
            generate_unified_briefing,
            payload.briefing_id,
            company_id=payload.company_id,
            as_of_date=payload.as_of_date,
            allow_market_cache=allow_mkt,
            fundamentals_db=settings.db_path,
            corporate_db=settings.corporate_db_path,
            regulatory_db=settings.regulatory_db_path,
            is_public_mode=settings.deployment_mode == "public",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.export_format == "markdown":
        brf["exported_content"] = render_briefing_markdown(brf)
    elif payload.export_format == "html":
        brf["exported_content"] = render_briefing_html(brf)
    return brf


# ------------------------------------------------------------------
# Local Loopback Operational Control Routes (Never mounted publicly)
# ------------------------------------------------------------------


@local_router.get("/jobs", summary="List durable local acquisition jobs")
async def local_list_jobs(state: str | None = None, limit: int = Query(default=60, ge=1, le=200)) -> dict[str, Any]:
    store = OpsStore()
    jobs = await asyncio.to_thread(store.list_jobs, state=state, limit=limit)
    return {"total": len(jobs), "jobs": [j.model_dump(mode="json") for j in jobs]}


@local_router.post("/sync", summary="Submit & execute one-shot local incremental synchronization")
async def local_trigger_sync(payload: LocalSyncRequest) -> dict[str, Any]:
    sch = QuantourScheduler(dry_run=payload.dry_run)
    sub = await asyncio.to_thread(
        sch.enqueue_sync_jobs,
        category=payload.category,
        provider_id=payload.provider_id,
        company_id=payload.company_id,
    )
    done = (
        []
        if payload.dry_run
        else await asyncio.to_thread(
            sch.run_pending_queue,
            max_jobs=max(10, len(sub)),
            allowed_job_ids={j.job_id for j in sub},
        )
    )
    return {
        "dry_run": payload.dry_run,
        "submitted": len(sub),
        "planned_jobs": [j.model_dump(mode="json") for j in sub] if payload.dry_run else [],
        "executed": [j.model_dump(mode="json") for j in done],
    }


@local_router.post("/backfill", summary="Submit & execute local historical backfill job")
async def local_trigger_backfill(payload: LocalBackfillRequest) -> dict[str, Any]:
    sch = QuantourScheduler(dry_run=payload.dry_run)
    job = await asyncio.to_thread(
        sch.enqueue_backfill_job,
        category=payload.category,
        years=payload.years,
        months=payload.months,
    )
    done = (
        []
        if payload.dry_run
        else await asyncio.to_thread(sch.run_pending_queue, max_jobs=2, allowed_job_ids={job.job_id})
    )
    return {
        "dry_run": payload.dry_run,
        "submitted_job": job.model_dump(mode="json"),
        "executed": [j.model_dump(mode="json") for j in done],
    }


@local_router.post("/jobs/{job_id}/retry", summary="Requeue a failed/interrupted/cancelled local job")
async def local_retry_job(job_id: str) -> dict[str, Any]:
    try:
        j = await asyncio.to_thread(OpsStore().retry_job, job_id, actor="local_api")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return j.model_dump(mode="json")


@local_router.post("/jobs/{job_id}/cancel", summary="Cancel a queued/running local job")
async def local_cancel_job(job_id: str) -> dict[str, Any]:
    try:
        j = await asyncio.to_thread(OpsStore().cancel_job, job_id, actor="local_api")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return j.model_dump(mode="json")


@local_router.post("/documents/process-pending", summary="Process newly discovered documents & update RAG index incrementally")
async def local_process_documents(limit: int = Query(default=10, ge=1, le=100)) -> dict[str, Any]:
    return await asyncio.to_thread(process_pending_documents_unified, limit=limit, refresh_core_rag=False, bm25_only=True)


@local_router.get("/review-queue", summary="Inspect staged/quarantined observations awaiting human approval")
async def local_review_queue(settings: ApiSettings = Depends(get_settings)) -> dict[str, Any]:
    return await asyncio.to_thread(
        get_pending_review_queue,
        corporate_db=settings.corporate_db_path,
        regulatory_db=settings.regulatory_db_path,
    )


@local_router.post("/review-queue/action", summary="Approve or reject staged fundamental observations")
async def local_review_action(payload: ReviewActionRequest, settings: ApiSettings = Depends(get_settings)) -> dict[str, Any]:
    return await asyncio.to_thread(
        approve_or_reject_review_items,
        action=payload.action,
        staged_ids=payload.staged_ids,
        batch_id=payload.batch_id,
        reason=payload.reason,
        promote=payload.promote,
        fundamentals_db=settings.db_path,
    )


@local_router.post("/backup", summary="Create a verified consistent local backup")
async def local_create_backup() -> dict[str, Any]:
    return await asyncio.to_thread(create_verified_backup)


@local_router.post("/llm/test-connection", summary="Test local BYOK Gemini/Groq/Ollama connection via request headers without saving secrets")
async def local_test_llm_connection(
    payload: LocalLLMTestRequest,
    request: Request,
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    api_key = (request.headers.get("x-quantour-llm-key") or "").strip() or None
    gemini_key = api_key if payload.provider == "gemini" else settings.gemini_api_key
    groq_key = api_key if payload.provider == "groq" else settings.groq_api_key
    prov = build_llm_provider(
        provider=payload.provider,
        model=payload.model or settings.llm_model,
        gemini_api_key=gemini_key,
        groq_api_key=groq_key,
        gemini_base_url=settings.gemini_base_url,
        groq_base_url=settings.groq_base_url,
        ollama_base_url=payload.ollama_base_url or settings.ollama_base_url,
        timeout_seconds=12.0,
        max_retries=1,
    )
    return await asyncio.to_thread(probe_llm_provider_connection, prov)
