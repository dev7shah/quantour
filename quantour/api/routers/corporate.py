"""FastAPI routers exposing Part 2 Corporate Intelligence (read-only + loopback local sync/import)."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from quantour.api.cache import database_file_fingerprint, get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.routers.local_market import is_loopback_request
from quantour.api.schemas_corporate import (
    CorporateActionsResponse,
    CorporateAnnouncementsResponse,
    CorporateBackfillRequest,
    CorporateBseImportRequest,
    CorporateCalendarResponse,
    CorporateDocumentSearchResponse,
    CorporateDocumentsResponse,
    CorporateEarningsReleasesResponse,
    CorporateEntitiesResponse,
    CorporateEventDetailResponse,
    CorporateEventsResponse,
    CorporateProcessDocsRequest,
    CorporateProvidersStatusResponse,
    CorporateSyncRequest,
)
from quantour.corporate.documents import CorporateDocumentProcessor, search_corporate_and_base_rag
from quantour.corporate.earnings import build_earnings_calendar, build_earnings_digest
from quantour.corporate.event_market import analyze_entity_event_reactions, compute_event_window_from_series
from quantour.corporate.reports import CorporateReportType, generate_corporate_report, list_corporate_report_templates
from quantour.corporate.service import CorporateService

router = APIRouter(prefix="/corporate", tags=["Corporate Intelligence"])
local_router = APIRouter(prefix="/local/corporate", tags=["Local Corporate Acquisition"])


def _is_loopback_request(request: Request) -> bool:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return is_loopback_request(request, settings)


def require_local_corporate(request: Request, response: Response) -> None:
    """Enforce local mode, loopback client/Host/Origin, zero proxy headers for mutating corporate endpoints."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.deployment_mode != "local" or not is_loopback_request(request, settings):
        raise HTTPException(
            status_code=404,
            detail="Corporate acquisition/import endpoints are available only on the local Quantour server.",
        )
    response.headers["Cache-Control"] = "private, no-store"


def _allow_market_cache(request: Request) -> bool:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return bool(
        settings.deployment_mode == "local"
        and settings.local_market_enabled
        and is_loopback_request(request, settings)
    )


def _mark_private_if_market(response: Response, svc: CorporateService) -> None:
    if svc.allow_market_cache:
        response.headers["Cache-Control"] = "private, no-store"


def _get_service(request: Request, *, read_only: bool = True) -> CorporateService:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    allow_market = _allow_market_cache(request)
    attr = f"corporate_service_{'ro' if read_only else 'rw'}_{'mkt' if allow_market else 'nomkt'}"
    svc = getattr(request.app.state, attr, None)
    if svc is None:
        from quantour.corporate.storage import CorporateStore

        svc = CorporateService(
            store=CorporateStore(db_path=settings.corporate_db_path, read_only=read_only),
            read_only=read_only,
            allow_market_cache=allow_market,
        )
        setattr(request.app.state, attr, svc)
    return svc


def _is_public_mode(settings: ApiSettings) -> bool:
    return settings.deployment_mode == "public" or settings.environment == "production"


def _redact_corporate_paths(payload: Any, settings: ApiSettings) -> Any:
    if not _is_public_mode(settings):
        return payload
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and "local_path" in item:
                item["local_path"] = None
            elif hasattr(item, "local_path"):
                item.local_path = None
    elif isinstance(payload, dict):
        if "local_path" in payload:
            payload["local_path"] = None
        if "db_path" in payload and isinstance(payload["db_path"], str):
            payload["db_path"] = Path(payload["db_path"]).name
        if isinstance(payload.get("documents"), list):
            for d in payload["documents"]:
                if isinstance(d, dict) and "local_path" in d:
                    d["local_path"] = None
                elif hasattr(d, "local_path"):
                    d.local_path = None
    return payload


async def _run_cached_corp(
    request: Request,
    svc: CorporateService,
    *,
    namespace: str,
    key: Any,
    builder: Callable[[], Any],
    uses_warehouse: bool = False,
    allow_market_aware: bool = False,
) -> Any:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    is_pub = _is_public_mode(settings)
    if allow_market_aware and svc.allow_market_cache:
        return _redact_corporate_paths(await asyncio.to_thread(builder), settings)
    wh_fp = database_file_fingerprint(settings.db_path) if uses_warehouse else None
    full_key = (key, wh_fp, svc.allow_market_cache, is_pub)
    res = await asyncio.to_thread(
        lambda: get_ro_cache().get_or_compute(
            db_path=svc.store.db_path,
            namespace=namespace,
            key=full_key,
            builder=builder,
        )
    )
    return _redact_corporate_paths(res, settings)


@router.get("/entities", response_model=CorporateEntitiesResponse, summary="List covered corporate entities, IDs, relationships & stats")
async def list_corporate_entities(
    request: Request,
    response: Response,
    industry: str | None = None,
    listed_only: bool = False,
) -> CorporateEntitiesResponse:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    items = await _run_cached_corp(
        request,
        svc,
        namespace="corporate.entities",
        key=(industry, listed_only),
        builder=lambda: svc.list_entities(industry=industry, listed_only=listed_only),
        allow_market_aware=True,
    )
    return CorporateEntitiesResponse(total=len(items), items=items)


@router.get("/entities/{entity_id}", summary="Get complete entity profile, identity history, events, actions, and releases")
async def get_corporate_entity(request: Request, response: Response, entity_id: str) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        return await asyncio.to_thread(svc.get_entity_profile, entity_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/announcements", response_model=CorporateAnnouncementsResponse, summary="Query raw exchange/IR/EDGAR announcements")
async def list_corporate_announcements(
    request: Request,
    entity_id: str | None = None,
    industry: str | None = None,
    category: str | None = None,
    provider: str | None = None,
    materiality: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> CorporateAnnouncementsResponse:
    svc = _get_service(request, read_only=True)
    try:
        payload = await asyncio.to_thread(
            svc.list_announcements,
            entity_key=entity_id,
            industry=industry,
            category=category,
            provider=provider,
            materiality=materiality,
            start_date=start_date,
            end_date=end_date,
            search=search,
            limit=limit,
            offset=offset,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateAnnouncementsResponse.model_validate(payload)


@router.get("/events", response_model=CorporateEventsResponse, summary="Query deduplicated canonical corporate events")
async def list_corporate_events(
    request: Request,
    entity_id: str | None = None,
    industry: str | None = None,
    category: str | None = None,
    provider: str | None = None,
    materiality: str | None = None,
    reporting_period: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> CorporateEventsResponse:
    svc = _get_service(request, read_only=True)
    try:
        payload = await _run_cached_corp(
            request,
            svc,
            namespace="corporate.events",
            key=(
                entity_id,
                industry,
                category,
                provider,
                materiality,
                reporting_period,
                start_date.isoformat() if start_date else None,
                end_date.isoformat() if end_date else None,
                search.strip().lower() if search else None,
                limit,
                offset,
            ),
            builder=lambda: svc.list_events(
                entity_key=entity_id,
                industry=industry,
                category=category,
                provider=provider,
                materiality=materiality,
                reporting_period=reporting_period,
                start_date=start_date,
                end_date=end_date,
                search=search,
                limit=limit,
                offset=offset,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateEventsResponse.model_validate(payload)


@router.get("/events/{event_id}", response_model=CorporateEventDetailResponse, summary="Get single canonical corporate event with all source links & market reaction")
async def get_corporate_event_detail(request: Request, response: Response, event_id: str) -> CorporateEventDetailResponse:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        detail = _redact_corporate_paths(await asyncio.to_thread(svc.get_event_detail, event_id), settings)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    ev = detail["event"]
    # Compute lightweight single-event reaction if cached MarketService bars exist
    reaction: dict[str, Any] | None = None
    try:
        ent = svc.registry.require(ev["entity_id"])
        from quantour.corporate.models import CorporateEventRecord
        from quantour.corporate.event_market import _bars_by_local_date, _benchmark_symbol_for
        from quantour.market.calendar import get_trading_calendar

        ev_obj = CorporateEventRecord.model_validate(ev)
        cal = get_trading_calendar("nse")
        ent_series: list[tuple[date, dict[str, Any]]] = []
        bench_series: list[tuple[date, dict[str, Any]]] = []
        bench_sym = _benchmark_symbol_for(ent.industry)
        if svc.allow_market_cache and ent.market_symbol and svc.market_service is not None and svc.market_service.store.exists():
            d0 = ev_obj.publication_timestamp_utc.date() - timedelta(days=40)
            d1 = ev_obj.publication_timestamp_utc.date() + timedelta(days=20)
            c_res = svc.market_service.get_candles(ent.market_symbol, interval="1d", start_utc=d0, end_utc=d1, limit=200, offline=True)
            ent_series = _bars_by_local_date(c_res.get("candles") or [], cal.tz)
            b_res = svc.market_service.get_candles(bench_sym, interval="1d", start_utc=d0, end_utc=d1, limit=200, offline=True)
            bench_series = _bars_by_local_date(b_res.get("candles") or [], cal.tz)
        reaction = compute_event_window_from_series(
            ev_obj,
            symbol=ent.market_symbol,
            industry=ent.industry,
            entity_series=ent_series,
            benchmark_symbol=bench_sym,
            benchmark_series=bench_series,
            allow_provisional=False,
        )
        if not svc.allow_market_cache:
            reaction["attribution_note"] = (
                f"{reaction.get('attribution_note', '')} Local market price cache disabled (public mode or Market Watch disabled)."
            ).strip()
    except Exception:
        reaction = None

    return CorporateEventDetailResponse.model_validate({**detail, "market_reaction": reaction})


@router.get("/earnings-calendar", response_model=CorporateCalendarResponse, summary="Unified earnings, board meeting, AGM & IR calendar")
async def get_corporate_earnings_calendar(
    request: Request,
    entity_id: str | None = None,
    industry: str | None = None,
    upcoming_only: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
) -> CorporateCalendarResponse:
    svc = _get_service(request, read_only=True)
    try:
        payload = await _run_cached_corp(
            request,
            svc,
            namespace="corporate.earnings_calendar",
            key=(entity_id, industry, upcoming_only, limit, date.today().isoformat()),
            builder=lambda: build_earnings_calendar(
                svc,
                entity_key=entity_id,
                industry=industry,
                upcoming_only=upcoming_only,
                limit=limit,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateCalendarResponse.model_validate(payload)


@router.get("/earnings-releases", response_model=CorporateEarningsReleasesResponse, summary="List quarterly standalone & consolidated earnings releases")
async def list_corporate_earnings_releases(
    request: Request,
    entity_id: str | None = None,
    reporting_period: str | None = None,
    reporting_scope: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> CorporateEarningsReleasesResponse:
    svc = _get_service(request, read_only=True)
    try:
        items = await _run_cached_corp(
            request,
            svc,
            namespace="corporate.earnings_releases",
            key=(entity_id, reporting_period, reporting_scope, limit),
            builder=lambda: svc.list_earnings_releases(
                entity_key=entity_id,
                reporting_period=reporting_period,
                reporting_scope=reporting_scope,
                limit=limit,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateEarningsReleasesResponse(total=len(items), items=items)


@router.get("/earnings-digest/{entity_id}", summary="Get earnings digest combining fundamentals, QoQ/YoY changes & RAG evidence")
async def get_corporate_earnings_digest(
    request: Request,
    entity_id: str,
    reporting_scope: str | None = None,
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    try:
        return await _run_cached_corp(
            request,
            svc,
            namespace="corporate.earnings_digest",
            key=(entity_id, reporting_scope),
            builder=lambda: build_earnings_digest(
                svc,
                entity_id,
                reporting_scope=reporting_scope,
                fundamental_db_path=settings.db_path,
                corporate_index_dir=settings.corporate_rag_index_dir,
                base_index_dir=settings.rag_index_dir,
            ),
            uses_warehouse=True,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/actions", response_model=CorporateActionsResponse, summary="List corporate actions (dividends, splits, bonus, rights, buybacks, demergers)")
async def list_corporate_actions(
    request: Request,
    entity_id: str | None = None,
    action_type: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    upcoming_only: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
) -> CorporateActionsResponse:
    svc = _get_service(request, read_only=True)
    try:
        items = await _run_cached_corp(
            request,
            svc,
            namespace="corporate.actions",
            key=(
                entity_id,
                action_type,
                start_date.isoformat() if start_date else None,
                end_date.isoformat() if end_date else None,
                upcoming_only,
                limit,
                date.today().isoformat() if upcoming_only else None,
            ),
            builder=lambda: svc.list_actions(
                entity_key=entity_id,
                action_type=action_type,
                start_date=start_date,
                end_date=end_date,
                upcoming_only=upcoming_only,
                limit=limit,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateActionsResponse(total=len(items), items=items)


@router.get("/actions/{entity_id}/analytics", summary="Compute dividend history, trailing 12M DPS, splits/bonuses, and trailing yield")
async def get_corporate_action_analytics(request: Request, response: Response, entity_id: str) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        return await _run_cached_corp(
            request,
            svc,
            namespace="corporate.action_analytics",
            key=entity_id,
            builder=lambda: svc.get_action_analytics(entity_id),
            allow_market_aware=True,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/market-reactions/{entity_id}", summary="Event-window market reactions (prev close, t0..t+10, rel volume, benchmark excess) & chart markers")
async def get_corporate_market_reactions(
    request: Request,
    response: Response,
    entity_id: str,
    category: str | None = None,
    materiality: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        return await asyncio.to_thread(
            analyze_entity_event_reactions,
            svc,
            entity_id,
            category=category,
            materiality=materiality,
            limit=limit,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/documents", response_model=CorporateDocumentsResponse, summary="List discovered, downloaded, chunked, and indexed corporate documents")
async def list_corporate_documents(
    request: Request,
    entity_id: str | None = None,
    lifecycle_status: str | None = None,
    provider: str | None = None,
    reporting_period: str | None = None,
    document_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> CorporateDocumentsResponse:
    svc = _get_service(request, read_only=True)
    try:
        items = await _run_cached_corp(
            request,
            svc,
            namespace="corporate.documents",
            key=(entity_id, lifecycle_status, provider, reporting_period, document_type, limit),
            builder=lambda: svc.list_documents(
                entity_key=entity_id,
                lifecycle_status=lifecycle_status,
                provider=provider,
                reporting_period=reporting_period,
                document_type=document_type,
                limit=limit,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CorporateDocumentsResponse(total=len(items), items=items)


@router.get("/documents/search", response_model=CorporateDocumentSearchResponse, summary="Semantic BM25 search across corporate filings and base RAG documents")
async def search_corporate_documents_endpoint(
    request: Request,
    q: str = Query(min_length=2),
    entity_id: str | None = None,
    reporting_period: str | None = None,
    top_k: int = Query(default=6, ge=1, le=20),
) -> CorporateDocumentSearchResponse:
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    payload = await asyncio.to_thread(
        search_corporate_and_base_rag,
        q,
        entity_key=entity_id,
        reporting_period=reporting_period,
        corporate_index_dir=settings.corporate_rag_index_dir,
        base_index_dir=settings.rag_index_dir,
        top_k=top_k,
    )
    return CorporateDocumentSearchResponse.model_validate(payload)


@router.get("/coverage", summary="Corporate database telemetry, entity counts, provider cursors, runs, and quality events")
async def get_corporate_coverage(request: Request) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)

    def _build() -> dict[str, Any]:
        cov = svc.coverage_summary()
        cov["quality_events"] = svc.store.query_quality_events(limit=30)
        return cov

    return await _run_cached_corp(
        request,
        svc,
        namespace="corporate.coverage",
        key=None,
        builder=_build,
    )


@router.get("/providers/status", response_model=CorporateProvidersStatusResponse, summary="Provider capabilities, HTTP 403 blocks, and acquisition coverage")
async def get_corporate_providers_status(
    request: Request,
    live_probe: bool = False,
) -> CorporateProvidersStatusResponse:
    svc = _get_service(request, read_only=True)
    if live_probe:
        settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
        providers = await asyncio.to_thread(svc.health_status, live_probe=True)
        cov = _redact_corporate_paths(await asyncio.to_thread(svc.coverage_summary), settings)
        return CorporateProvidersStatusResponse(providers=providers, coverage=cov)

    payload = await _run_cached_corp(
        request,
        svc,
        namespace="corporate.providers_status",
        key=False,
        builder=lambda: {"providers": svc.health_status(live_probe=False), "coverage": svc.coverage_summary()},
    )
    return CorporateProvidersStatusResponse(providers=payload["providers"], coverage=payload["coverage"])


@router.get("/reports/templates", summary="List Corporate Intelligence Research Studio report templates")
async def list_corporate_report_presets() -> dict[str, Any]:
    templates = list_corporate_report_templates()
    return {"total": len(templates), "templates": templates}


@router.post("/reports/generate", summary="Generate deterministic Corporate Intelligence briefing (Markdown + JSON)")
async def generate_corporate_report_endpoint(
    request: Request,
    response: Response,
    report_type: CorporateReportType,
    entity_id: str | None = None,
    reporting_scope: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        return await asyncio.to_thread(
            generate_corporate_report,
            svc,
            report_type=report_type,
            entity_key=entity_id,
            reporting_scope=reporting_scope,
            limit=limit,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# --- Local-only mutating acquisition / BSE manual import / RAG document processing ---


@local_router.post("/sync", dependencies=[Depends(require_local_corporate)], summary="Local-only incremental sync for a single entity")
async def local_corporate_sync(request: Request, payload: CorporateSyncRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    try:
        return await asyncio.to_thread(
            svc.sync_entity,
            payload.entity_id,
            providers=payload.providers,
            lookback_days=payload.lookback_days,
            include_annual_reports=payload.include_annual_reports,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@local_router.post("/backfill", dependencies=[Depends(require_local_corporate)], summary="Local-only historical multi-entity backfill")
async def local_corporate_backfill(request: Request, payload: CorporateBackfillRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    try:
        return await asyncio.to_thread(
            svc.backfill_all,
            entity_keys=payload.entity_ids,
            providers=payload.providers,
            lookback_months=payload.lookback_months,
            annual_report_years=payload.annual_report_years,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@local_router.post("/import-bse", dependencies=[Depends(require_local_corporate)], summary="Local-only authorized manual BSE announcement/action import")
async def local_corporate_import_bse(request: Request, payload: CorporateBseImportRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    try:
        return await asyncio.to_thread(
            svc.import_bse_rows,
            payload.rows,
            kind=payload.kind,
            default_entity_key=payload.default_entity_id,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@local_router.post("/process-documents", dependencies=[Depends(require_local_corporate)], summary="Local-only document download, SHA-256 verification, extraction, and RAG update")
async def local_corporate_process_documents(request: Request, payload: CorporateProcessDocsRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    proc = CorporateDocumentProcessor(svc)
    try:
        return await asyncio.to_thread(
            proc.process_documents,
            entity_key=payload.entity_id,
            document_types=payload.document_types,
            limit=payload.limit,
            download_missing=payload.download_missing,
            rebuild_rag=payload.rebuild_rag,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
