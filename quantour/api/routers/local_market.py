"""Local-only Market Intelligence endpoints guarded by loopback & local deployment mode."""

from __future__ import annotations

import asyncio
from datetime import datetime
import ipaddress
from pathlib import Path
import struct
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from quantour.api.config import ApiSettings, get_settings

from quantour.api.schemas_market import (
    MarketCandlesResponse,
    MarketCompareResponse,
    MarketIndicatorsResponse,
    MarketInstrumentsResponse,
    MarketOverviewResponse,
    MarketQualityResponse,
    MarketQuotesResponse,
    MarketRefreshRequest,
    MarketRefreshResponse,
    MarketStatusResponse,
    MarketStreamControlRequest,
    MarketStreamControlResponse,
    MarketWatchlistRequest,
    MarketWatchlistResponse,
)
from quantour.market.models import AdjustmentPolicy, MarketInterval
from quantour.market.service import MarketService
from quantour.providers.market import MarketSnapshot

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"http", "https"} and parsed.hostname in _LOOPBACK_HOSTS
    except ValueError:
        return False


def _normalize_client_ip(raw_host: str) -> str | None:
    raw = str(raw_host or "").split("%", 1)[0].strip()
    try:
        ip = ipaddress.ip_address(raw)
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return str(ip)
    except ValueError:
        return None


def _container_default_gateways() -> set[str]:
    """Return Linux default-route gateway IP(s) ONLY when executing inside a container."""
    if not (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        return set()
    route_path = Path("/proc/net/route")
    if not route_path.is_file():
        return set()
    gateways: set[str] = set()
    try:
        for line in route_path.read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 3 and cols[1] == "00000000" and cols[2] != "00000000":
                gw_ip = ipaddress.IPv4Address(struct.pack("=I", int(cols[2], 16)))
                if gw_ip.is_private and not gw_ip.is_unspecified:
                    gateways.add(str(gw_ip))
    except Exception:
        return set()
    return gateways


def _is_allowed_client_ip(client_host: str, *, allow_docker_bridge: bool, explicit_gateways: list[str] | None = None) -> bool:
    if client_host in _LOOPBACK_HOSTS:
        return True
    norm = _normalize_client_ip(client_host)
    if norm is None:
        return False
    try:
        if ipaddress.ip_address(norm).is_loopback:
            return True
    except ValueError:
        return False
    if not allow_docker_bridge:
        return False
    allowed_gws = _container_default_gateways()
    for g in explicit_gateways or ():
        ng = _normalize_client_ip(g)
        if ng is not None:
            try:
                if ipaddress.ip_address(ng).is_private or ipaddress.ip_address(ng).is_loopback:
                    allowed_gws.add(ng)
            except ValueError:
                continue
    return norm in allowed_gws


def is_loopback_request(request: Request, settings: ApiSettings | None = None) -> bool:
    """Validate direct host-loopback origin/Host (or exact container bridge gateway) without proxy headers."""
    if request.client is None:
        return False
    cfg = settings or getattr(request.app.state, "settings", None) or get_settings()
    allow_bridge = bool(cfg.deployment_mode == "local" and getattr(cfg, "allow_docker_bridge_loopback", False))
    explicit_gws = list(getattr(cfg, "docker_bridge_gateway_ips", []) or [])
    if not _is_allowed_client_ip(request.client.host, allow_docker_bridge=allow_bridge, explicit_gateways=explicit_gws):
        return False
    if not _is_loopback_url(str(request.url)):
        return False
    if any(name == "forwarded" or name.startswith("x-forwarded-") for name in request.headers):
        return False
    origin = request.headers.get("origin")
    if origin is not None and not _is_loopback_url(origin):
        return False
    return True


def require_local_market(request: Request, response: Response) -> None:
    """Enforce loopback client, loopback Host/Origin, zero proxy headers, and no-store caching."""
    settings: ApiSettings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.deployment_mode != "local" or not is_loopback_request(request, settings):
        raise HTTPException(status_code=404, detail="Market Watch is available on the local Quantour server.")
    response.headers["Cache-Control"] = "private, no-store"


def _get_market_service(request: Request) -> MarketService:
    feed = getattr(request.app.state, "local_market", None)
    if feed is not None and getattr(feed, "service", None) is not None:
        return feed.service
    service = getattr(request.app.state, "market_service", None)
    if service is None:
        service = MarketService()
        request.app.state.market_service = service
    return service


router = APIRouter(
    prefix="/local/market",
    tags=["Local Market Intelligence"],
    dependencies=[Depends(require_local_market)],
)


@router.get("", response_model=MarketSnapshot, summary="Backward-compatible single-instrument Market Watch snapshot")
async def local_market(
    request: Request,
    symbol: str = "JPL.NS",
    interval: MarketInterval = "5m",
    offline: bool = False,
) -> MarketSnapshot:
    try:
        return await request.app.state.local_market.snapshot(symbol, interval, offline=offline)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/instruments", response_model=MarketInstrumentsResponse, summary="List verified market instruments & sessions")
async def list_market_instruments(
    request: Request,
    group: str | None = None,
    instrument_type: str | None = None,
    exchange: str | None = None,
    industry: str | None = None,
    search: str | None = None,
) -> MarketInstrumentsResponse:
    service = _get_market_service(request)
    items = await asyncio.to_thread(
        service.list_instruments,
        group=group,
        instrument_type=instrument_type,
        exchange=exchange,
        industry=industry,
        search=search,
    )
    return MarketInstrumentsResponse(
        total=len(items),
        watchlist_symbols=service.get_watchlist_symbols(),
        source_policy=service.registry.source_policy,
        items=items,
    )


@router.get("/overview", response_model=MarketOverviewResponse, summary="Multi-group Market Overview with cached/live quotes and returns")
async def market_overview(
    request: Request,
    group: str | None = None,
    refresh: bool = False,
    offline: bool = False,
) -> MarketOverviewResponse:
    service = _get_market_service(request)
    try:
        payload = await asyncio.to_thread(service.overview, group=group, refresh=refresh, offline=offline)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketOverviewResponse.model_validate(payload)


@router.get("/quotes", response_model=MarketQuotesResponse, summary="Fetch or read normalized batch quotes")
async def market_quotes(
    request: Request,
    symbols: str | None = Query(default=None, description="Comma-separated symbols (defaults to watchlist)"),
    refresh: bool = False,
    offline: bool = False,
) -> MarketQuotesResponse:
    service = _get_market_service(request)
    parsed_syms = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else None
    try:
        res = await asyncio.to_thread(service.refresh_quotes, parsed_syms, force=refresh, offline=offline)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketQuotesResponse(
        total=len(res["quotes"]),
        fetched_count=res["fetched_count"],
        quality_events=res["quality_events"],
        rate_limited=res["rate_limited"],
        errors=res["errors"],
        quotes=res["quotes"],
    )


@router.get("/candles", response_model=MarketCandlesResponse, summary="Query historical & provisional OHLCV candles")
async def market_candles(
    request: Request,
    symbol: str = "JPL.NS",
    interval: MarketInterval = "1d",
    start: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    end: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    limit: int = Query(default=500, ge=1, le=5000),
    include_provisional: bool = True,
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    refresh: bool = False,
    offline: bool = False,
) -> MarketCandlesResponse:
    service = _get_market_service(request)
    try:
        payload = await asyncio.to_thread(
            service.get_candles,
            symbol,
            interval=interval,
            start_utc=start,
            end_utc=end,
            limit=limit,
            include_provisional=include_provisional,
            adjustment_policy=adjustment_policy,
            refresh=refresh,
            offline=offline,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketCandlesResponse.model_validate(payload)


@router.get("/indicators", response_model=MarketIndicatorsResponse, summary="Compute technical indicators, returns, volatility, and volume analytics")
async def market_indicators(
    request: Request,
    symbol: str = "BHARTIARTL.NS",
    interval: MarketInterval = "1d",
    start: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    end: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    limit: int = Query(default=500, ge=10, le=5000),
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    include_series: bool = True,
    refresh: bool = False,
    offline: bool = False,
) -> MarketIndicatorsResponse:
    service = _get_market_service(request)
    try:
        report = await asyncio.to_thread(
            service.get_indicators,
            symbol,
            interval=interval,
            start_utc=start,
            end_utc=end,
            limit=limit,
            adjustment_policy=adjustment_policy,
            include_series=include_series,
            refresh=refresh,
            offline=offline,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketIndicatorsResponse.model_validate(report.model_dump())


@router.get("/compare", response_model=MarketCompareResponse, summary="Compare aligned performance, correlation matrix, and beta across instruments")
async def market_compare(
    request: Request,
    symbols: str = Query(default="BHARTIARTL.NS,JPL.NS,IDEA.NS", description="Comma-separated symbols"),
    benchmark: str | None = "^NSEI",
    interval: MarketInterval = "1d",
    start: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    end: str | None = Query(default=None, description="Inclusive ISO date (YYYY-MM-DD in exchange TZ) or UTC timestamp"),
    corr_window: int = Query(default=30, ge=5, le=252),
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    limit: int = Query(default=500, ge=10, le=5000),
    refresh: bool = False,
    offline: bool = False,
) -> MarketCompareResponse:
    service = _get_market_service(request)
    parsed_syms = [s.strip() for s in symbols.split(",") if s.strip()]
    try:
        report = await asyncio.to_thread(
            service.compare,
            parsed_syms,
            interval=interval,
            benchmark_symbol=benchmark or None,
            start_utc=start,
            end_utc=end,
            corr_window=corr_window,
            adjustment_policy=adjustment_policy,
            limit=limit,
            refresh=refresh,
            offline=offline,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketCompareResponse.model_validate(report.model_dump())


@router.get("/status", response_model=MarketStatusResponse, summary="Inspect local Market Intelligence DuckDB storage, coverage, and stream health")
async def market_status(request: Request) -> MarketStatusResponse:
    service = _get_market_service(request)
    payload = await asyncio.to_thread(service.status)
    return MarketStatusResponse.model_validate(payload)


@router.get("/quality", response_model=MarketQualityResponse, summary="Inspect market data validation events and gap diagnostics")
async def market_quality(
    request: Request,
    symbol: str | None = None,
    interval: str | None = None,
    severity: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> MarketQualityResponse:
    service = _get_market_service(request)
    try:
        payload = await asyncio.to_thread(
            service.quality,
            symbol=symbol,
            interval=interval,
            severity=severity,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketQualityResponse.model_validate(payload)


@router.get("/watchlist", response_model=MarketWatchlistResponse, summary="Get local customized watchlist")
async def get_watchlist(request: Request, watchlist_id: str = "default") -> MarketWatchlistResponse:
    service = _get_market_service(request)
    return MarketWatchlistResponse(
        watchlist_id=watchlist_id,
        symbols=service.get_watchlist_symbols(watchlist_id=watchlist_id),
    )


@router.post("/watchlist", response_model=MarketWatchlistResponse, summary="Persist local customized watchlist")
async def update_watchlist(request: Request, payload: MarketWatchlistRequest) -> MarketWatchlistResponse:
    service = _get_market_service(request)
    try:
        saved = await asyncio.to_thread(service.update_watchlist, payload.symbols, watchlist_id=payload.watchlist_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketWatchlistResponse(watchlist_id=payload.watchlist_id, symbols=saved)


@router.post("/refresh", response_model=MarketRefreshResponse, summary="Run local-only quote refresh and/or multi-interval backfill")
async def refresh_market_data(request: Request, payload: MarketRefreshRequest) -> MarketRefreshResponse:
    service = _get_market_service(request)
    try:
        q_res = await asyncio.to_thread(
            service.refresh_quotes,
            payload.symbols,
            force=payload.force,
            offline=payload.offline,
        )
        h_res: dict[str, object] = {}
        if payload.include_history and not payload.offline:
            h_res = await asyncio.to_thread(
                service.backfill_history,
                payload.symbols,
                intervals=payload.intervals,
                period=payload.period,
                incremental=payload.incremental,
                offline=payload.offline,
                export_parquet=payload.export_parquet,
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketRefreshResponse(
        quotes_fetched=q_res["fetched_count"],
        quotes_quality_events=q_res["quality_events"],
        history_status=str(h_res["status"]) if "status" in h_res else None,
        bars_written=int(h_res.get("bars_written", 0)),
        history_quality_events=int(h_res.get("quality_events", 0)),
        per_interval=dict(h_res.get("per_interval", {})),
        rate_limited=bool(q_res["rate_limited"] or h_res.get("status") == "rate_limited"),
        errors={**q_res["errors"], **dict(h_res.get("errors", {}))},
        parquet_exports=dict(h_res.get("parquet_exports", {})),
    )


@router.post("/stream", response_model=MarketStreamControlResponse, summary="Start, stop, or inspect local WebSocket streaming")
async def control_market_stream(request: Request, payload: MarketStreamControlRequest) -> MarketStreamControlResponse:
    service = _get_market_service(request)
    try:
        if payload.action == "start":
            await service.start_stream(payload.symbols, force_even_if_closed=payload.force_even_if_closed)
        elif payload.action == "stop":
            await service.stream.stop()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MarketStreamControlResponse(
        action=payload.action,
        status=service.stream.snapshot_status(),
    )
