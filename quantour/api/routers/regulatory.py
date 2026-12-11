"""FastAPI routers exposing Part 3 Regulatory & Macroeconomic Intelligence."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from quantour.api.cache import database_file_fingerprint, get_ro_cache
from quantour.api.config import get_settings
from quantour.api.public_bundle import read_public_manifest, require_public_bundle
from quantour.api.routers.local_market import is_loopback_request
from quantour.regulatory.reports import REGULATORY_REPORT_SPECS, generate_regulatory_report
from quantour.regulatory.service import RegulatoryService

router = APIRouter(
    tags=["Regulatory & Macroeconomic Intelligence"],
    dependencies=[Depends(require_public_bundle)],
)
local_router = APIRouter(prefix="/local/regulatory", tags=["Local Regulatory Acquisition"])


class RegulatorySyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[str] | None = None
    mode: Literal["incremental", "backfill"] = "incremental"
    process_docs: bool = True


class RegulatoryManualImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload_text: str = Field(..., min_length=10, max_length=2_000_000)
    source_url: str = Field(default="manual://authorized_rbi_fbil_import", max_length=500)
    provider_id: str = Field(default="manual_import", max_length=64)


def _is_loopback_request(request: Request) -> bool:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return is_loopback_request(request, settings)


def require_local_regulatory(request: Request, response: Response) -> None:
    """Enforce local mode, loopback Host/Origin, and zero proxy headers for mutating acquisition endpoints."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.deployment_mode != "local" or not is_loopback_request(request, settings):
        raise HTTPException(
            status_code=404,
            detail="Regulatory acquisition/import endpoints are available only on the local Quantour server.",
        )
    response.headers["Cache-Control"] = "private, no-store"


def _allow_market_cache(request: Request) -> bool:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return bool(
        settings.deployment_mode == "local"
        and settings.local_market_enabled
        and is_loopback_request(request, settings)
    )


def _get_service(request: Request, *, read_only: bool = True) -> RegulatoryService:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    allow_market = _allow_market_cache(request)
    if settings.deployment_mode == "public" and settings.deployment_policy == "strict_licensing":
        manifest = read_public_manifest(settings)
        allow_synth_reg = bool(
            isinstance(manifest, dict)
            and manifest.get("regulatory_data_origin") == "synthetic_demo"
            and manifest.get("data_origin") == "synthetic_demo"
        )
        if allow_synth_reg:
            reg_db_path = settings.regulatory_db_path
            reg_rag_dir = settings.regulatory_rag_index_dir
        else:
            reg_db_path = settings.db_path.parent / "_public_no_regulatory.duckdb"
            reg_rag_dir = settings.db_path.parent / "_public_no_regulatory_rag"
    else:
        reg_db_path = settings.regulatory_db_path
        reg_rag_dir = settings.regulatory_rag_index_dir
    attr = f"regulatory_service_{'ro' if read_only else 'rw'}_{'mkt' if allow_market else 'nomkt'}"
    svc = getattr(request.app.state, attr, None)
    if svc is None:
        svc = RegulatoryService(
            db_path=reg_db_path,
            warehouse_db_path=settings.db_path,
            index_dir=reg_rag_dir,
            read_only=read_only,
            allow_market_cache=allow_market,
        )
        setattr(request.app.state, attr, svc)
    return svc


def _mark_private_if_market(response: Response, svc: RegulatoryService) -> None:
    if svc.allow_market_cache:
        response.headers["Cache-Control"] = "private, no-store"


async def _run_cached_reg(
    request: Request,
    svc: RegulatoryService,
    *,
    namespace: str,
    key: Any,
    builder: Callable[[], dict[str, Any]],
    uses_warehouse: bool = False,
    allow_market_aware: bool = False,
) -> dict[str, Any]:
    if allow_market_aware and svc.allow_market_cache:
        return await asyncio.to_thread(builder)
    wh_fp = (
        database_file_fingerprint(svc.warehouse_db_path)
        if uses_warehouse and svc.warehouse_db_path is not None
        else None
    )
    full_key = (key, wh_fp, svc.allow_market_cache)
    return await asyncio.to_thread(
        lambda: get_ro_cache().get_or_compute(
            db_path=svc.store.db_path,
            namespace=namespace,
            key=full_key,
            builder=builder,
        )
    )


@router.get("/regulatory/overview", summary="Unified RBI & TRAI regulatory intelligence overview")
async def get_regulatory_overview(
    request: Request,
    response: Response,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    as_of_key = as_of_date.isoformat() if as_of_date else None
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.overview",
        key=(as_of_key, date.today().isoformat()),
        builder=lambda: svc.get_overview(as_of_date=as_of_date),
        uses_warehouse=True,
        allow_market_aware=True,
    )


@router.get("/regulatory/series", summary="List registered regulatory & macroeconomic time series definitions")
async def list_regulatory_series(
    request: Request,
    category: str | None = None,
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    items = [s.model_dump(mode="json") for s in svc.registry.list_series(category=category)]
    return {"total": len(items), "items": items}


@router.get("/regulatory/series/{series_id}", summary="Query observations and temporal alignment for one regulatory series")
async def get_regulatory_series_data(
    request: Request,
    series_id: str,
    target_frequency: str | None = None,
    rate_method: Literal["period_end", "average"] = "period_end",
    operator_id: str | None = None,
    reporting_scope: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
    limit: int = Query(default=500, ge=1, le=5000),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    try:
        return await _run_cached_reg(
            request,
            svc,
            namespace="regulatory.series_data",
            key=(
                series_id,
                target_frequency,
                rate_method,
                operator_id,
                reporting_scope,
                start_date.isoformat() if start_date else None,
                end_date.isoformat() if end_date else None,
                as_of_date.isoformat() if as_of_date else None,
                limit,
            ),
            builder=lambda: svc.get_series_observations(
                series_id=series_id,
                target_frequency=target_frequency,
                rate_method=rate_method,
                operator_id=operator_id,
                reporting_scope=reporting_scope,
                start_date=start_date,
                end_date=end_date,
                as_of_date=as_of_date,
                limit=limit,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/regulatory/freshness", summary="Inspect publication cadence freshness states and provider health")
async def get_regulatory_freshness(request: Request) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.freshness",
        key=date.today().isoformat(),
        builder=lambda: {
            "freshness": [f.model_dump(mode="json") for f in svc.get_freshness()],
            "provider_health": [h.model_dump(mode="json") for h in svc.get_provider_health()],
            "quality_events": svc.store.query_quality_events(limit=50),
            "revisions": svc.store.query_revisions(limit=50),
        },
    )


@router.get("/regulatory/documents", summary="List acquired RBI MPC and TRAI regulatory PDFs & lifecycle status")
async def list_regulatory_documents(
    request: Request,
    category: str | None = None,
    provider: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    docs = await asyncio.to_thread(svc.store.query_documents, category=category, provider=provider, limit=limit)
    return {"total": len(docs), "items": [d.model_dump(mode="json") for d in docs]}


@router.get("/regulatory/documents/search", summary="BM25 retrieval over indexed RBI policy and TRAI regulatory documents")
async def search_regulatory_documents(
    request: Request,
    q: str = Query(..., min_length=2, max_length=256),
    institution: str | None = None,
    document_type: str | None = None,
    period_id: str | None = None,
    top_k: int = Query(default=8, ge=1, le=20),
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await asyncio.to_thread(
        svc.search_documents,
        q,
        institution=institution,
        document_type=document_type,
        period_id=period_id,
        top_k=top_k,
    )


@router.get("/regulatory/reports", summary="List deterministic Part 3 regulatory & macroeconomic report templates")
async def list_regulatory_reports() -> dict[str, Any]:
    return {"reports": [{"report_type": k, **v} for k, v in REGULATORY_REPORT_SPECS.items()]}


@router.get("/regulatory/reports/{report_type}", summary="Generate deterministic Part 3 report (JSON + Markdown)")
async def get_regulatory_report(
    request: Request,
    report_type: str,
    format: Literal["markdown", "json"] = "markdown",
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    try:
        return await asyncio.to_thread(generate_regulatory_report, svc, report_type, format=format)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/macro/fx", summary="Official FBIL/RBI reference exchange rate analytics (INR/USD, EUR, GBP, JPY, AED)")
async def get_macro_fx(
    request: Request,
    response: Response,
    series_id: str = "fx_usd_inr_ref",
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    _mark_private_if_market(response, svc)
    try:
        return await _run_cached_reg(
            request,
            svc,
            namespace="regulatory.macro_fx",
            key=(
                series_id,
                start_date.isoformat() if start_date else None,
                end_date.isoformat() if end_date else None,
                as_of_date.isoformat() if as_of_date else None,
            ),
            builder=lambda: svc.get_fx_analytics(
                series_id=series_id,
                start_date=start_date,
                end_date=end_date,
                as_of_date=as_of_date,
            ),
            allow_market_aware=True,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/macro/policy", summary="RBI Monetary Policy rates, LAF corridor, MPC events, and covered bank NIM context")
async def get_macro_policy(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.macro_policy",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_monetary_policy_analytics(as_of_date=as_of_date),
        uses_warehouse=True,
    )


@router.get("/macro/liquidity", summary="RBI Banking System Liquidity (MMO) and overnight money market spreads")
async def get_macro_liquidity(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.macro_liquidity",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_liquidity_analytics(as_of_date=as_of_date),
    )


@router.get("/macro/yields", summary="RBI G-Sec SGL yield curve, FBIL 10Y par yield, and T-Bill auction cutoffs")
async def get_macro_yields(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.macro_yields",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_yield_analytics(as_of_date=as_of_date),
    )


@router.get("/macro/context", summary="RBI monetary aggregates (M0/M3), FX reserves, and NSO/DPIIT macro indicators")
async def get_macro_context(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)

    def _build() -> dict[str, Any]:
        with svc.store.read_session():
            reserves = svc.get_monetary_aggregates_analytics(as_of_date=as_of_date)
            macro = svc.get_macro_context_analytics(as_of_date=as_of_date)
            return {"monetary_and_reserves": reserves, "macro_indicators": macro}

    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.macro_context",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=_build,
    )


@router.get("/banking/system", summary="RBI Scheduled Commercial Bank system deposits, credit, CD ratio, and covered bank share")
async def get_banking_system(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.banking_system",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_banking_system_analytics(as_of_date=as_of_date),
        uses_warehouse=True,
    )


@router.get("/banking/sectoral-credit", summary="Hierarchical RBI Sectoral Deployment of Bank Credit (SIBC & HBS)")
async def get_sectoral_credit(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.sectoral_credit",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_sectoral_credit_analytics(as_of_date=as_of_date),
    )


@router.get("/telecom/subscribers", summary="TRAI monthly telecom subscriber & operator market share analytics")
@router.get("/telecom/regulatory", summary="TRAI monthly & quarterly telecom regulatory intelligence")
async def get_telecom_regulatory(request: Request, as_of_date: date | None = None) -> dict[str, Any]:
    svc = _get_service(request, read_only=True)
    return await _run_cached_reg(
        request,
        svc,
        namespace="regulatory.telecom",
        key=as_of_date.isoformat() if as_of_date else None,
        builder=lambda: svc.get_telecom_regulatory_analytics(as_of_date=as_of_date),
        uses_warehouse=True,
    )


# ------------------------------------------------------------------
# Loopback-Guarded Local Acquisition Endpoints
# ------------------------------------------------------------------
@local_router.post("/sync", dependencies=[Depends(require_local_regulatory)], summary="Run local RBI/TRAI acquisition sync or backfill")
async def local_regulatory_sync(request: Request, body: RegulatorySyncRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    return await asyncio.to_thread(
        svc.sync,
        categories=body.categories,
        mode=body.mode,
        process_docs=body.process_docs,
    )


@local_router.post("/import", dependencies=[Depends(require_local_regulatory)], summary="Import authorized regulatory CSV/JSON payload")
async def local_regulatory_import(request: Request, body: RegulatoryManualImportRequest) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    return await asyncio.to_thread(
        svc.import_manual,
        payload_text=body.payload_text,
        source_url=body.source_url,
        provider_id=body.provider_id,
    )


@local_router.post("/process-docs", dependencies=[Depends(require_local_regulatory)], summary="Download, extract, and BM25-index pending regulatory documents")
async def local_process_regulatory_docs(request: Request, limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
    svc = _get_service(request, read_only=False)
    return await asyncio.to_thread(svc.doc_manager.process_and_index, limit=limit, download_missing=True, rebuild_rag=True)
