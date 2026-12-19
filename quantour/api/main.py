"""FastAPI application factory for the Quantour Intelligence API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import json
import logging
import time

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from quantour.api.config import ApiSettings, get_settings
from quantour.api.errors import register_exception_handlers
from quantour.api.public_bundle import require_public_bundle
from quantour.api.routers import analyst, analytics, catalog, corporate, evaluation, evidence, intelligence, local_market, operations, quality, rag, regulatory, reports, system
from quantour.api.schemas import ApiRootLinksModel, ApiRootResponse
from quantour.providers.market import MarketFeed


class _StructuredJsonFormatter(logging.Formatter):
    """Emit structured JSON logs to stderr when structured_logs=True."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        return json.dumps(payload, ensure_ascii=False)


def _configure_api_logging(settings: ApiSettings) -> None:
    api_logger = logging.getLogger("quantour.api")
    api_logger.setLevel(settings.log_level)
    if settings.structured_logs:
        if not any(isinstance(h.formatter, _StructuredJsonFormatter) for h in api_logger.handlers):
            handler = logging.StreamHandler()
            handler.setFormatter(_StructuredJsonFormatter())
            api_logger.handlers = [handler]
            api_logger.propagate = False

OPENAPI_TAGS = [
    {
        "name": "System & Metadata",
        "description": "Readiness probes, dataset version fingerprint, and DuckDB inventory counts.",
    },
    {
        "name": "Catalog",
        "description": "Implemented industry verticals, companies, chronological periods, canonical metrics, and scope boundaries.",
    },
    {
        "name": "Analytics",
        "description": "Scope-isolated, additivity-guarded financial and telecom models backed by read-only DuckDB.",
    },
    {
        "name": "Intelligence",
        "description": "Deterministic, zero-LLM evidence-backed business insights with non-causal caveats.",
    },
    {
        "name": "Evidence & Provenance",
        "description": "Audited observation lineage, PDF page snippets, and primary source provenance explorer.",
    },
    {
        "name": "Data Quality & Governance",
        "description": "Coverage gap matrix, quarantined anomalies, validation findings, and dataset limitations.",
    },
    {
        "name": "AI Analyst",
        "description": "Hybrid Text-to-SQL, verified tools, and RAG AI financial analyst.",
    },
    {
        "name": "Document Intelligence (RAG)",
        "description": "Offline-indexed PDF chunk search (BM25 + FAISS RRF), quality coverage, and index telemetry.",
    },
    {
        "name": "Evaluation Lab",
        "description": "Read-only persisted Phase 7 benchmark scorecards, ablation comparisons, failure taxonomy, and golden dataset metadata.",
    },
    {
        "name": "Research Reports",
        "description": "Automated Phase 8 research briefing generation, claim verification, human review governance, and multi-format exports.",
    },
    {
        "name": "Corporate Intelligence",
        "description": "Part 2 corporate disclosure discovery, deduplicated canonical events, corporate actions, earnings calendar, event-window reactions, and corporate RAG.",
    },
    {
        "name": "Local Corporate Acquisition",
        "description": "Loopback-guarded local corporate sync, historical backfill, manual BSE CSV/JSON import, and document RAG processing.",
    },
    {
        "name": "Regulatory & Macroeconomic Intelligence",
        "description": "Part 3 RBI & TRAI official macroeconomic series, FX reference rates, monetary policy corridor, liquidity, yields, banking system, sectoral credit, and monthly telecom stats.",
    },
    {
        "name": "Local Regulatory Acquisition",
        "description": "Loopback-guarded local RBI/TRAI sync, historical backfill, authorized manual imports, and regulatory RAG indexing.",
    },
    {
        "name": "Data Operations & Unified Platform",
        "description": "Capabilities discovery, unified multi-store search, cross-source timeline & analytics, freshness, dataset versions, and briefings.",
    },
    {
        "name": "Local Operations Control",
        "description": "Loopback-guarded local sync, backfill, job queue controls, pending-review approvals, backups, and BYOK connection checks.",
    },
]


async def _warm_public_caches(application: FastAPI, prefix: str) -> None:
    paths = ["/meta/dataset", "/health", "/industries"]
    for industry in ("telecom", "banking"):
        paths.extend(
            f"/industries/{industry}/{catalog}"
            for catalog in ("periods", "companies", "metrics", "scopes")
        )
    paths.extend(
        (
            "/analytics/market-overview",
            "/analytics/banking/overview",
            "/analytics/banking/nii-nim?scope_group=banking_standalone",
            "/analytics/banking/deposits-advances?scope_group=banking_standalone",
            "/analytics/banking/funding-casa?scope_group=banking_standalone",
            "/analytics/banking/asset-quality?scope_group=banking_standalone",
            "/analytics/banking/profitability?scope_group=banking_standalone",
            "/analytics/banking/capital-adequacy?scope_group=banking_standalone",
            "/analytics/timeseries?industry_id=telecom&metric_id=revenue&scope_group=india_operator_reported",
            "/analytics/timeseries?industry_id=banking&metric_id=deposits&scope_group=banking_standalone",
            "/evidence/observations?industry_id=telecom&limit=250&offset=0",
            "/evidence/observations?industry_id=banking&limit=500&offset=0",
        )
    )
    for industry in ("telecom", "banking"):
        paths.extend(
            f"{path}?industry_id={industry}"
            for path in ("/insights", "/evidence/sources", "/quality/overview")
        )
    app_settings = getattr(application.state, "settings", None)
    if app_settings is not None and app_settings.regulatory_db_path.is_file():
        paths.extend(
            (
                "/regulatory/overview",
                "/macro/fx?series_id=fx_usd_inr_ref",
                "/macro/policy",
                "/macro/liquidity",
                "/macro/yields",
                "/macro/context",
                "/banking/system",
                "/banking/sectoral-credit",
                "/telecom/regulatory",
            )
        )
    if app_settings is not None and app_settings.corporate_db_path.is_file():
        paths.extend(
            (
                "/corporate/entities",
                "/corporate/events?limit=60",
                "/corporate/providers/status?live_probe=false",
                "/corporate/reports/templates",
            )
        )

    logger = logging.getLogger("quantour.api")
    # Use the same parameter parsing, bundle checks and DB teardown as live traffic.
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://quantour.local") as client:
        for path in paths:
            try:
                response = await client.get(f"{prefix}{path}")
            except Exception:
                logger.exception("Public cache warm-up failed for %s", path)
                continue
            if response.is_error:
                logger.warning("Public cache warm-up for %s returned %s", path, response.status_code)
                if response.status_code == 503:
                    return


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    """Create and configure the read-only Quantour FastAPI application."""
    active_settings = settings or get_settings()
    _configure_api_logging(active_settings)
    api_logger = logging.getLogger("quantour.api")
    prefix = active_settings.api_prefix

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if active_settings.deployment_mode != "public" or active_settings.environment != "production":
            try:
                yield
            finally:
                if active_settings.deployment_mode == "local" and active_settings.local_market_enabled:
                    await application.state.local_market.close()
            return

        async def warm_after_startup() -> None:
            await asyncio.sleep(1.0)
            await _warm_public_caches(application, prefix)

        warmup = asyncio.create_task(warm_after_startup())
        try:
            yield
        finally:
            warmup.cancel()
            with suppress(asyncio.CancelledError):
                await warmup

    application = FastAPI(
        title=active_settings.api_title,
        version=active_settings.api_version,
        description=(
            "Read-only REST API for competitive benchmarking, auditable financial analytics, "
            "and primary-source evidence exploration over DuckDB."
        ),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        dependencies=[Depends(require_public_bundle)],
    )

    application.state.settings = active_settings
    application.dependency_overrides[get_settings] = lambda: active_settings

    # Register HTTP observability/timeout BEFORE CORSMiddleware so Starlette executes CORSMiddleware outermost,
    # guaranteeing CORS headers are preserved even on 504 timeout or 500 error responses.
    @application.middleware("http")
    async def _observability_and_timeout_middleware(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await asyncio.wait_for(
                call_next(request),
                timeout=float(active_settings.request_timeout_seconds),
            )
        except TimeoutError:
            response = JSONResponse(
                status_code=504,
                content={
                    "error": {
                        "code": "REQUEST_TIMEOUT",
                        "message": f"Request exceeded configured {active_settings.request_timeout_seconds:.0f}s budget.",
                        "status_code": 504,
                        "path": request.url.path,
                        "diagnostics": [],
                        "details": {},
                    }
                },
            )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
        response.headers["X-Quantour-Mode"] = f"{active_settings.environment}/{active_settings.deployment_mode}"
        if (
            request.method == "GET"
            and active_settings.environment == "production"
            and "Cache-Control" not in response.headers
            and request.url.path.startswith(f"{active_settings.api_prefix}/")
        ):
            probe = request.url.path in {f"{active_settings.api_prefix}/health", f"{active_settings.api_prefix}/ready"}
            response.headers["Cache-Control"] = (
                "no-store" if probe or response.status_code >= 400 else "public, max-age=120"
            )
        if active_settings.structured_logs:
            api_logger.info(
                f"{request.method} {request.url.path} status={response.status_code} ms={elapsed_ms}"
            )
        return response

    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "HEAD", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Process-Time-Ms", "X-Quantour-Mode"],
    )

    register_exception_handlers(application)

    application.include_router(system.router, prefix=prefix)
    application.include_router(catalog.router, prefix=prefix)
    application.include_router(analytics.router, prefix=prefix)
    application.include_router(intelligence.router, prefix=prefix)
    application.include_router(evidence.router, prefix=prefix)
    application.include_router(quality.router, prefix=prefix)
    application.include_router(analyst.router, prefix=prefix)
    application.include_router(rag.router, prefix=prefix)
    application.include_router(evaluation.router, prefix=prefix)
    application.include_router(reports.router, prefix=prefix)
    application.include_router(corporate.router, prefix=prefix)
    if active_settings.deployment_mode == "local":
        application.include_router(corporate.local_router, prefix=prefix)
    application.include_router(regulatory.router, prefix=prefix)
    if active_settings.deployment_mode == "local":
        application.include_router(regulatory.local_router, prefix=prefix)
    application.include_router(operations.router, prefix=prefix)
    if active_settings.deployment_mode == "local":
        application.include_router(operations.local_router, prefix=prefix)
    if active_settings.deployment_mode == "local" and active_settings.local_market_enabled:
        application.state.local_market = MarketFeed()
        application.include_router(local_market.router, prefix=prefix)

    @application.head("/", response_model=ApiRootResponse, include_in_schema=False)
    @application.get(
        "/",
        response_model=ApiRootResponse,
        tags=["System & Metadata"],
        summary="API root metadata and documentation links",
    )
    def api_root() -> ApiRootResponse:
        base = prefix
        return ApiRootResponse(
            service=active_settings.api_title,
            version=active_settings.api_version,
            read_only=True,
            links=ApiRootLinksModel(
                docs="/docs",
                redoc="/redoc",
                openapi="/openapi.json",
                health=f"{base}/health",
                dataset_meta=f"{base}/meta/dataset",
                industries=f"{base}/industries",
            ),
        )

    return application


app = create_app()
