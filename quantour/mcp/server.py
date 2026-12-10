"""FastMCP / MCPServer entrypoint exposing Quantour's read-only financial tools & resources."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
from typing import Any, Literal

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover - fallback for mcp v1.x SDK
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]

from mcp.types import ToolAnnotations

from quantour.core.sql_queries import DEFAULT_DB_PATH
from quantour.industries.registry import list_supported_industries
from quantour.market.models import MARKET_INTERVALS, AdjustmentPolicy, MarketInterval
from quantour.market.registry import get_instrument_registry
from quantour.market.service import MarketService
from quantour.market.storage import resolve_market_db_path
from quantour.mcp.config import (
    DEFAULT_RAG_INDEX_DIR,
    QuantourMCPConfig,
    configure_stdio_runtime_env,
    redact_sensitive_fields,
)
from quantour.mcp.service import InvalidVerticalPeriod, QuantourMCPService, VerticalAnalysisType
from quantour.reports.schemas import ReportType, ResearchDepth

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    title="Read-Only Quantour Financial Tool",
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

SERVER_INSTRUCTIONS = (
    "Quantour Financial Intelligence MCP Server (read-only analytical warehouse & evidence store). "
    "Use discover_industries_and_companies to find available metric_ids for each scope_group before querying. "
    "Never mix incompatible reporting scopes or non-additive ratios/stocks, never invent unavailable quarters, "
    "and always preserve units, reporting_scope, period_id, source citations, and data-quality limitations."
)


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False)


def create_mcp_server(
    config: QuantourMCPConfig | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    local_market: bool = False,
    local_corporate: bool = False,
    local_regulatory: bool = False,
    unified_ops: bool = False,
) -> FastMCP:
    """Instantiate and register Quantour's read-only typed MCP tools and resources."""
    cfg = config or QuantourMCPConfig()
    service = QuantourMCPService(cfg)

    init_kwargs: dict[str, Any] = {
        "name": cfg.server_name,
        "instructions": SERVER_INSTRUCTIONS,
        "version": cfg.server_version,
    }
    try:
        mcp = FastMCP(**init_kwargs, host=host, port=port)
    except TypeError:
        # MCPServer v2 passes host/port cleanly at run()/settings level rather than __init__ when unsupported
        mcp = FastMCP(**init_kwargs)
        if hasattr(mcp, "settings"):
            try:
                mcp.settings.host = host
                mcp.settings.port = port
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Read-Only MCP Resources
    # ------------------------------------------------------------------
    @mcp.resource(
        "quantour://catalog/summary",
        name="quantour_catalog_summary",
        title="Quantour Semantic Catalog Summary",
        description="Read-only schema grounding catalog: industries, companies, reporting periods, approved views, and comparability constraints.",
        mime_type="application/json",
    )
    def catalog_summary_resource() -> str:
        return _json_dumps(service.get_catalog_resource(None))

    def _register_industry_resources(target_ind: str) -> None:
        @mcp.resource(
            f"quantour://catalog/{target_ind}",
            name=f"quantour_catalog_{target_ind}",
            title=f"Quantour {target_ind.title()} Semantic Catalog",
            description=f"Companies, reporting periods, scope groups, and aliases for the {target_ind} vertical.",
            mime_type="application/json",
        )
        def _cat_ind() -> str:
            return _json_dumps(service.get_catalog_resource(target_ind))

        @mcp.resource(
            f"quantour://metrics/{target_ind}",
            name=f"quantour_metrics_{target_ind}",
            title=f"Quantour {target_ind.title()} Metric Definitions",
            description=f"Canonical metrics, units, expected ranges, additivity, and formulas for {target_ind}.",
            mime_type="application/json",
        )
        def _met_ind() -> str:
            return _json_dumps(service.get_metrics_resource(target_ind))

        @mcp.resource(
            f"quantour://methodology/{target_ind}",
            name=f"quantour_methodology_{target_ind}",
            title=f"Quantour {target_ind.title()} Financial Methodology",
            description=f"Comparability rules, aggregation safeguards, and accounting methodology for {target_ind}.",
            mime_type="application/json",
        )
        def _meth_ind() -> str:
            return _json_dumps(service.get_methodology_resource(target_ind))

    for supported_ind in list_supported_industries():
        _register_industry_resources(supported_ind)

    @mcp.resource(
        "quantour://catalog/{industry_id}",
        name="quantour_catalog_by_industry",
        description="Parameterized semantic catalog resource filtered strictly to one supported industry_id.",
        mime_type="application/json",
    )
    def catalog_by_industry_template(industry_id: str) -> str:
        return _json_dumps(service.get_catalog_resource(industry_id))

    @mcp.resource(
        "quantour://metrics/{industry_id}",
        name="quantour_metrics_by_industry",
        description="Parameterized canonical metrics & formulas resource filtered strictly to one supported industry_id.",
        mime_type="application/json",
    )
    def metrics_by_industry_template(industry_id: str) -> str:
        return _json_dumps(service.get_metrics_resource(industry_id))

    @mcp.resource(
        "quantour://methodology/{industry_id}",
        name="quantour_methodology_by_industry",
        description="Parameterized accounting & comparability methodology resource for one supported industry_id.",
        mime_type="application/json",
    )
    def methodology_by_industry_template(industry_id: str) -> str:
        return _json_dumps(service.get_methodology_resource(industry_id))

    # ------------------------------------------------------------------
    # Read-Only Typed Financial Intelligence Tools
    # ------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def discover_industries_and_companies(industry_id: str | None = None) -> dict[str, Any]:
        """Discover supported industries, covered companies, reporting periods, comparable scope_groups, and coverage summary."""
        return service.discover_industries_and_companies(industry_id=industry_id)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_metric_definitions(
        industry_id: Literal["telecom", "banking"] = "telecom",
        metric_id: str | None = None,
    ) -> dict[str, Any]:
        """List canonical financial metric definitions, units, additivity rules, formulas, and comparability rules for an industry."""
        return service.get_metric_definitions(industry_id=industry_id, metric_id=metric_id)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def query_historical_observations(
        industry_id: Literal["telecom", "banking"],
        metric_id: str,
        company_ids: list[str] | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Query verified historical observations for a metric with strict scope, unit, period, source lineage, and coverage checks."""
        return service.query_historical_observations(
            industry_id=industry_id,
            metric_id=metric_id,
            company_ids=company_ids,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            start_period_id=start_period_id,
            end_period_id=end_period_id,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def analyze_financial_growth(
        industry_id: Literal["telecom", "banking"],
        metric_id: str,
        company_ids: list[str] | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        include_cagr: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Calculate deterministic QoQ/YoY growth (separating % vs pp deltas) and CAGR (>= 8 quarters gate) over comparable scopes."""
        return service.analyze_financial_growth(
            industry_id=industry_id,
            metric_id=metric_id,
            company_ids=company_ids,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            start_period_id=start_period_id,
            end_period_id=end_period_id,
            include_cagr=include_cagr,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def benchmark_competitors(
        industry_id: Literal["telecom", "banking"],
        metric_id: str,
        period_id: str,
        company_ids: list[str] | None = None,
        scope_group: str | None = None,
        reporting_scope: str | None = None,
        compare_company_a: str | None = None,
        compare_company_b: str | None = None,
        higher_is_better: bool = True,
        tie_method: Literal["min", "dense", "average"] = "min",
    ) -> dict[str, Any]:
        """Compute cross-company peer ranking, peer aggregates, and optional head-to-head comparison within a comparable scope_group."""
        return service.benchmark_competitors(
            industry_id=industry_id,
            metric_id=metric_id,
            period_id=period_id,
            company_ids=company_ids,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            compare_company_a=compare_company_a,
            compare_company_b=compare_company_b,
            higher_is_better=higher_is_better,
            tie_method=tie_method,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def analyze_industry_vertical(
        industry_id: Literal["telecom", "banking"],
        analysis_type: VerticalAnalysisType,
        period_id: str | None = None,
        company_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        min_covered_share: float = 80.0,
    ) -> dict[str, Any]:
        """Run Telecom or Banking analytics. Select one quarter with period_id or equal bounds. Revenue decomposition compares two quarters using start and end periods."""
        try:
            return service.analyze_industry_vertical(
                industry_id=industry_id,
                analysis_type=analysis_type,
                period_id=period_id,
                company_id=company_id,
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                start_period_id=start_period_id,
                end_period_id=end_period_id,
                min_covered_share=min_covered_share,
            )
        except InvalidVerticalPeriod as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_research_insights(
        industry_id: Literal["telecom", "banking"] = "telecom",
        company_id: str | None = None,
        metric_id: str | None = None,
        period_id: str | None = None,
        category: str | None = None,
        scope_group: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Return rule-based, zero-LLM analytical insights backed by quantitative figures, sources, and non-causal caveats."""
        return service.get_research_insights(
            industry_id=industry_id,
            company_id=company_id,
            metric_id=metric_id,
            period_id=period_id,
            category=category,
            scope_group=scope_group,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def search_financial_documents(
        query: str,
        industry_id: Literal["telecom", "banking"] = "telecom",
        company_ids: list[str] | None = None,
        period_ids: list[str] | None = None,
        reporting_scopes: list[str] | None = None,
        document_types: list[str] | None = None,
        source_ids: list[str] | None = None,
        retrieval_mode: Literal["auto", "hybrid", "bm25_only"] = "auto",
        top_k: int = 6,
        exclude_disclaimers: bool = True,
        exclude_ocr_noisy: bool = False,
        only_management_commentary: bool = False,
    ) -> dict[str, Any]:
        """Retrieve verified filings and regulatory passages (TRAI/RBI/earnings PDFs) filtered by industry with prompt-injection defense."""
        return service.search_financial_documents(
            query=query,
            industry_id=industry_id,
            company_ids=company_ids,
            period_ids=period_ids,
            reporting_scopes=reporting_scopes,
            document_types=document_types,
            source_ids=source_ids,
            retrieval_mode=retrieval_mode,
            top_k=top_k,
            exclude_disclaimers=exclude_disclaimers,
            exclude_ocr_noisy=exclude_ocr_noisy,
            only_management_commentary=only_management_commentary,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def inspect_source_evidence(
        industry_id: str | None = None,
        observation_id: str | None = None,
        source_id: str | None = None,
        company_id: str | None = None,
        period_id: str | None = None,
        metric_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        validation_status: Literal["valid", "quarantined", "missing", "pending"] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Inspect audit provenance, scaling, source URLs, and checksums. Supply both IDs to verify that an observation belongs to the specified source."""
        return service.inspect_source_evidence(
            industry_id=industry_id,
            observation_id=observation_id,
            source_id=source_id,
            company_id=company_id,
            period_id=period_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            validation_status=validation_status,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_data_quality_diagnostics(
        industry_id: Literal["telecom", "banking"] = "telecom",
        company_id: str | None = None,
        period_id: str | None = None,
        metric_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        only_gaps: bool = False,
        include_quarantined_records: bool = True,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Inspect coverage gaps, quarantined anomalies, validation issues, comparable scopes, and methodological limitations."""
        return service.get_data_quality_diagnostics(
            industry_id=industry_id,
            company_id=company_id,
            period_id=period_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            only_gaps=only_gaps,
            include_quarantined_records=include_quarantined_records,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def generate_deterministic_report(
        industry_id: Literal["telecom", "banking"] = "telecom",
        report_type: ReportType | None = None,
        company_ids: list[str] | None = None,
        reporting_period: str = "2026-Q3",
        comparison_period: str | None = "2026-Q2",
        reporting_scope: str | None = None,
        research_depth: ResearchDepth = "standard",
        include_rag_evidence: bool = True,
        include_markdown: bool = True,
    ) -> dict[str, Any]:
        """Generate a verified, deterministic, zero-LLM research briefing in memory with citations and methodology appendix."""
        return service.generate_deterministic_report(
            industry_id=industry_id,
            report_type=report_type,
            company_ids=company_ids,
            reporting_period=reporting_period,
            comparison_period=comparison_period,
            reporting_scope=reporting_scope,
            research_depth=research_depth,
            include_rag_evidence=include_rag_evidence,
            include_markdown=include_markdown,
        )

    if local_market:
        _register_market_tools(mcp, cfg)
    if local_corporate:
        _register_corporate_tools(mcp, cfg, allow_market_cache=local_market)
    if local_regulatory:
        _register_regulatory_tools(mcp, cfg)
    if unified_ops:
        _register_unified_tools_and_resources(mcp, cfg, allow_market_cache=local_market)

    return mcp


def _validate_market_symbol(symbol: str) -> str:
    raw = str(symbol or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw or any(ord(ch) < 32 for ch in raw):
        raise ToolError("Market symbol contains empty, path-traversal, or control characters.")
    try:
        return get_instrument_registry().require(raw).symbol
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _validate_interval(interval: str) -> MarketInterval:
    if interval not in MARKET_INTERVALS:
        raise ToolError(f"Unsupported interval '{interval}'. Allowed: {list(MARKET_INTERVALS)}")
    return interval  # type: ignore[return-value]


def _register_market_tools(mcp: FastMCP, cfg: QuantourMCPConfig | None = None) -> None:
    def _svc(*, read_only: bool = True) -> MarketService:
        if not read_only:
            raise ToolError("Quantour MCP tools are strictly read-only; live mutations are disabled.")
        mdb = cfg.market_db_path if cfg is not None else None
        return MarketService(db_path=resolve_market_db_path(mdb), read_only=True)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_market_instruments(
        group: str | None = None,
        instrument_type: str | None = None,
        exchange: str | None = None,
        industry: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """List verified Yahoo Finance market instruments, exchange calendars, and stored coverage counts."""
        svc = _svc(read_only=True)
        items = svc.list_instruments(
            group=group,
            instrument_type=instrument_type,
            exchange=exchange,
            industry=industry,
            search=search,
        )
        return redact_sensitive_fields(
            {
                "total": len(items),
                "watchlist_symbols": svc.get_watchlist_symbols(),
                "source_policy": svc.registry.source_policy,
                "items": items,
            }
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_local_market_snapshot(
        symbol: str = "JPL.NS",
        interval: MarketInterval = "5m",
        offline: bool = True,
    ) -> dict[str, Any]:
        """Return a cached market quote, recent OHLCV bars, and summary metrics strictly from read-only local cache."""
        if not offline:
            raise ToolError(
                "Quantour MCP server is strictly read-only; pass offline=True to query cached market data or run `quantour sync --category market`."
            )
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        svc = _svc(read_only=True)
        try:
            payload = svc.snapshot(norm_sym, iv, offline=True)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return redact_sensitive_fields(payload)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_market_history(
        symbol: str,
        interval: MarketInterval = "1d",
        limit: int = 100,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        start: str | None = None,
        end: str | None = None,
        include_provisional: bool = False,
        offline: bool = True,
    ) -> dict[str, Any]:
        """Query bounded historical OHLCV candles strictly from read-only local storage."""
        if not offline:
            raise ToolError("Quantour MCP server is strictly read-only; pass offline=True.")
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        if not (1 <= limit <= 1000):
            raise ToolError("limit must be between 1 and 1000.")
        svc = _svc(read_only=True)
        try:
            res = svc.get_candles(
                norm_sym,
                interval=iv,
                start_utc=start,
                end_utc=end,
                limit=limit,
                include_provisional=include_provisional,
                adjustment_policy=adjustment_policy,
                offline=True,
            )
        except ValueError as exc:
            raise ToolError(f"Invalid date or query parameter: {exc}") from exc
        return redact_sensitive_fields({**res, "candles": [b.model_dump(mode="json") for b in res["candles"]]})

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_market_indicators(
        symbol: str,
        interval: MarketInterval = "1d",
        start: str | None = None,
        end: str | None = None,
        limit: int = 360,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        include_series: bool = False,
        offline: bool = True,
    ) -> dict[str, Any]:
        """Compute deterministic returns, SMA/EMA, RSI-14, MACD, Bollinger, ATR, volatility, and volume stats."""
        if not offline:
            raise ToolError("Quantour MCP server is strictly read-only; pass offline=True.")
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        if not (1 <= limit <= 1000):
            raise ToolError("limit must be between 1 and 1000.")
        svc = _svc(read_only=True)
        try:
            report = svc.get_indicators(
                norm_sym,
                interval=iv,
                start_utc=start,
                end_utc=end,
                limit=limit,
                adjustment_policy=adjustment_policy,
                include_series=include_series,
                offline=True,
            )
        except ValueError as exc:
            raise ToolError(f"Invalid date or query parameter: {exc}") from exc
        return redact_sensitive_fields(report.model_dump(mode="json"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def compare_market_performance(
        symbols: list[str],
        benchmark_symbol: str | None = "^NSEI",
        interval: MarketInterval = "1d",
        start: str | None = None,
        end: str | None = None,
        corr_window: int = 30,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        limit: int = 360,
        offline: bool = True,
    ) -> dict[str, Any]:
        """Compare aligned performance, excess return, correlation matrix, and beta across instruments."""
        if not offline:
            raise ToolError("Quantour MCP server is strictly read-only; pass offline=True.")
        if not (1 <= len(symbols) <= 10):
            raise ToolError("Provide between 1 and 10 symbols.")
        if not (5 <= corr_window <= 252):
            raise ToolError("corr_window must be between 5 and 252.")
        if not (10 <= limit <= 1000):
            raise ToolError("limit must be between 10 and 1000.")
        resolved_syms = [_validate_market_symbol(s) for s in symbols]
        resolved_bench = _validate_market_symbol(benchmark_symbol) if benchmark_symbol else None
        iv = _validate_interval(interval)
        svc = _svc(read_only=True)
        try:
            report = svc.compare(
                resolved_syms,
                benchmark_symbol=resolved_bench,
                interval=iv,
                start_utc=start,
                end_utc=end,
                corr_window=corr_window,
                adjustment_policy=adjustment_policy,
                limit=limit,
                offline=True,
            )
        except ValueError as exc:
            raise ToolError(f"Invalid date or query parameter: {exc}") from exc
        return redact_sensitive_fields(report.model_dump(mode="json"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_market_data_status() -> dict[str, Any]:
        """Inspect local Market Intelligence DuckDB counts, interval coverage watermarks, and run diagnostics."""
        svc = _svc(read_only=True)
        return redact_sensitive_fields(svc.status())

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_market_overview_tool(group: str | None = None) -> dict[str, Any]:
        """Return cached Market Watch overview cards and watchlist quotes (offline read-only)."""
        svc = _svc(read_only=True)
        return redact_sensitive_fields(svc.overview(group=group, offline=True))


def _register_corporate_tools(
    mcp: FastMCP,
    cfg: QuantourMCPConfig | None = None,
    *,
    allow_market_cache: bool = False,
) -> None:
    """Register read-only Corporate Intelligence (Part 2) MCP tools."""

    def _csvc():
        from quantour.corporate.service import CorporateService
        from quantour.corporate.storage import CorporateStore

        store = CorporateStore(db_path=cfg.corporate_db_path if cfg else None, read_only=True)
        return CorporateService(store=store, read_only=True, allow_market_cache=allow_market_cache)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_corporate_entities(industry: str | None = None, listed_only: bool = False) -> dict[str, Any]:
        """List covered corporate entities, identifiers (NSE/BSE/ISIN/CIN/CIK), relationships, and disclosure counts."""
        svc = _csvc()
        items = svc.list_entities(industry=industry, listed_only=listed_only)
        return redact_sensitive_fields({"total": len(items), "items": items})

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_corporate_announcements(
        entity_id: str | None = None,
        category: str | None = None,
        provider: str | None = None,
        search: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Query raw corporate exchange/IR/EDGAR announcements with normalized categories and provenance."""
        svc = _csvc()
        return redact_sensitive_fields(
            svc.list_announcements(
                entity_key=entity_id,
                category=category,
                provider=provider,
                search=search,
                limit=max(1, min(limit, 100)),
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_corporate_events(
        entity_id: str | None = None,
        category: str | None = None,
        materiality: str | None = None,
        search: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """List deduplicated canonical corporate events with multi-provider reconciliation counts."""
        svc = _csvc()
        return redact_sensitive_fields(
            svc.list_events(
                entity_key=entity_id,
                category=category,
                materiality=materiality,
                search=search,
                limit=max(1, min(limit, 100)),
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_corporate_event_detail(event_id: str) -> dict[str, Any]:
        """Retrieve complete details, raw linked source announcements, and documents for a single canonical corporate event."""
        svc = _csvc()
        try:
            return redact_sensitive_fields(svc.get_event_detail(event_id))
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_earnings_calendar(
        entity_id: str | None = None,
        industry: str | None = None,
        upcoming_only: bool = False,
        limit: int = 40,
    ) -> dict[str, Any]:
        """Return confirmed exchange board-meeting dates, completed results dates, and tentative schedules."""
        from quantour.corporate.earnings import build_earnings_calendar

        svc = _csvc()
        return redact_sensitive_fields(
            build_earnings_calendar(
                svc,
                entity_key=entity_id,
                industry=industry,
                upcoming_only=upcoming_only,
                limit=max(1, min(limit, 100)),
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_earnings_digest(entity_id: str, reporting_scope: str | None = None) -> dict[str, Any]:
        """Return earnings release scopes, fundamental QoQ/YoY KPI deltas, revisions, and RAG citations."""
        from quantour.corporate.earnings import build_earnings_digest

        svc = _csvc()
        try:
            return redact_sensitive_fields(
                build_earnings_digest(
                    svc,
                    entity_id,
                    reporting_scope=reporting_scope,
                    fundamental_db_path=cfg.db_path if cfg else None,
                    corporate_index_dir=cfg.corporate_index_dir if cfg else None,
                    base_index_dir=cfg.rag_index_dir if cfg else None,
                )
            )
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_corporate_actions(
        entity_id: str | None = None,
        action_type: str | None = None,
        upcoming_only: bool = False,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List validated corporate actions (dividends, stock splits, bonus/rights issues, buybacks, demergers)."""
        svc = _csvc()
        items = [
            a.model_dump(mode="json")
            for a in svc.list_actions(
                entity_key=entity_id,
                action_type=action_type,
                upcoming_only=upcoming_only,
                limit=max(1, min(limit, 100)),
            )
        ]
        return redact_sensitive_fields({"total": len(items), "items": items})

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_corporate_action_analytics(entity_id: str) -> dict[str, Any]:
        """Compute dividend timeline, trailing 12M DPS, frequency, splits/bonuses, and trailing yield."""
        svc = _csvc()
        try:
            return redact_sensitive_fields(svc.get_action_analytics(entity_id))
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_event_market_reactions(
        entity_id: str,
        category: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Compute deterministic pre/post-disclosure return windows (T0..T+10), relative volume, and benchmark excess returns."""
        from quantour.corporate.event_market import analyze_entity_event_reactions

        svc = _csvc()
        try:
            return redact_sensitive_fields(
                analyze_entity_event_reactions(
                    svc,
                    entity_id,
                    category=category,
                    limit=max(1, min(limit, 50)),
                )
            )
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def search_corporate_documents(
        query: str,
        entity_id: str | None = None,
        reporting_period: str | None = None,
        top_k: int = 6,
    ) -> dict[str, Any]:
        """Semantic BM25 search across indexed corporate disclosures and baseline filings."""
        from quantour.corporate.documents import search_corporate_and_base_rag

        return redact_sensitive_fields(
            search_corporate_and_base_rag(
                query,
                entity_key=entity_id,
                reporting_period=reporting_period,
                top_k=max(1, min(top_k, 15)),
                corporate_index_dir=cfg.corporate_index_dir if cfg else None,
                base_index_dir=cfg.rag_index_dir if cfg else None,
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_corporate_coverage_status() -> dict[str, Any]:
        """Inspect Corporate Intelligence DuckDB counts, provider health/403 status, and document indexing coverage."""
        svc = _csvc()
        return redact_sensitive_fields(
            {
                "providers": [p.model_dump(mode="json") for p in svc.health_status(live_probe=False)],
                "coverage": svc.coverage_summary(),
            }
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def generate_corporate_report_tool(
        report_type: str = "corporate_earnings_digest",
        entity_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate a deterministic Part 2 Corporate Intelligence report cleanly without external LLMs."""
        from quantour.corporate.reports import generate_corporate_report

        svc = _csvc()
        try:
            return redact_sensitive_fields(
                generate_corporate_report(
                    svc,
                    report_type=report_type,  # type: ignore[arg-type]
                    entity_key=entity_id,
                    fundamental_db_path=cfg.db_path if cfg else None,
                    corporate_index_dir=cfg.corporate_index_dir if cfg else None,
                    base_index_dir=cfg.rag_index_dir if cfg else None,
                )
            )
        except (KeyError, ValueError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_corporate_documents_tool(
        entity_id: str | None = None,
        lifecycle_status: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """List corporate disclosure attachments, SHA-256 lifecycle states, and RAG chunk counts."""
        svc = _csvc()
        try:
            docs = svc.list_documents(
                entity_key=entity_id,
                lifecycle_status=lifecycle_status,
                limit=max(1, min(limit, 100)),
            )
        except KeyError as exc:
            raise ToolError(str(exc)) from exc
        return redact_sensitive_fields({"total": len(docs), "items": [d.model_dump(mode="json") for d in docs]})


def _register_regulatory_tools(mcp: FastMCP, cfg: QuantourMCPConfig | None = None) -> None:
    """Register read-only Regulatory & Macroeconomic Intelligence (Part 3) MCP tools."""

    def _rsvc():
        from quantour.regulatory.service import RegulatoryService

        return RegulatoryService(
            db_path=cfg.regulatory_db_path if cfg else None,
            index_dir=cfg.regulatory_rag_dir if cfg else None,
            warehouse_db_path=cfg.db_path if cfg else None,
            read_only=True,
            allow_market_cache=False,
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_regulatory_overview(as_of_date: str | None = None) -> dict[str, Any]:
        """Inspect RBI & TRAI regulatory intelligence counts, dataset freshness states, provider health, and macro headlines."""
        from datetime import date

        svc = _rsvc()
        as_of = date.fromisoformat(as_of_date) if as_of_date else None
        return redact_sensitive_fields(svc.get_overview(as_of_date=as_of))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def query_regulatory_series(
        series_id: str,
        target_frequency: str | None = None,
        rate_method: Literal["period_end", "average"] = "period_end",
        operator_id: str | None = None,
        reporting_scope: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        as_of_date: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Query observations and stock/flow-safe temporal alignment for one registered RBI/TRAI regulatory series."""
        from datetime import date

        svc = _rsvc()
        try:
            return redact_sensitive_fields(
                svc.get_series_observations(
                    series_id=series_id,
                    target_frequency=target_frequency,
                    rate_method=rate_method,
                    operator_id=operator_id,
                    reporting_scope=reporting_scope,
                    start_date=date.fromisoformat(start_date) if start_date else None,
                    end_date=date.fromisoformat(end_date) if end_date else None,
                    as_of_date=date.fromisoformat(as_of_date) if as_of_date else None,
                    limit=max(1, min(limit, 1000)),
                )
            )
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_fx_reference_rates(
        series_id: str = "fx_usd_inr_ref",
        as_of_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve official FBIL/RBI FX reference rates, changes, volatility, normalized comparisons, and MPC windows."""
        from datetime import date

        svc = _rsvc()
        try:
            data = svc.get_fx_analytics(
                series_id=series_id,
                as_of_date=date.fromisoformat(as_of_date) if as_of_date else None,
            )
            return redact_sensitive_fields({**data, "series": data.get("series", [])[-120:]})
        except KeyError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_monetary_policy_and_liquidity(as_of_date: str | None = None) -> dict[str, Any]:
        """Retrieve RBI effective policy rates, LAF corridor, MPC events, MMO liquidity regime, and WACR/TREPS spreads."""
        from datetime import date

        svc = _rsvc()
        as_of = date.fromisoformat(as_of_date) if as_of_date else None
        return redact_sensitive_fields(
            {
                "monetary_policy": svc.get_monetary_policy_analytics(as_of_date=as_of),
                "liquidity": svc.get_liquidity_analytics(as_of_date=as_of),
            }
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_gsec_yield_curve(as_of_date: str | None = None) -> dict[str, Any]:
        """Retrieve SGL G-Sec yield curve (without interpolated fabrication), FBIL 10Y par yield, and T-Bill cutoffs."""
        from datetime import date

        svc = _rsvc()
        return redact_sensitive_fields(svc.get_yield_analytics(as_of_date=date.fromisoformat(as_of_date) if as_of_date else None))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_banking_system_health(as_of_date: str | None = None) -> dict[str, Any]:
        """Retrieve SCB aggregate deposits, bank credit, CD ratio, M3/reserves, and HDFC/ICICI/Axis comparative shares."""
        from datetime import date

        svc = _rsvc()
        as_of = date.fromisoformat(as_of_date) if as_of_date else None
        return redact_sensitive_fields(
            {
                "banking_system": svc.get_banking_system_analytics(as_of_date=as_of),
                "monetary_and_reserves": svc.get_monetary_aggregates_analytics(as_of_date=as_of),
            }
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_sectoral_credit_breakdown(as_of_date: str | None = None) -> dict[str, Any]:
        """Retrieve RBI hierarchical sectoral deployment of non-food credit without parent/child double counting."""
        from datetime import date

        svc = _rsvc()
        return redact_sensitive_fields(svc.get_sectoral_credit_analytics(as_of_date=date.fromisoformat(as_of_date) if as_of_date else None))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_telecom_regulatory_summary(as_of_date: str | None = None) -> dict[str, Any]:
        """Retrieve scope-segregated TRAI monthly wireless/mobile-only/FWA/VLR trends, gated HHI, and QPIR metrics."""
        from datetime import date

        svc = _rsvc()
        return redact_sensitive_fields(svc.get_telecom_regulatory_analytics(as_of_date=date.fromisoformat(as_of_date) if as_of_date else None))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def search_regulatory_documents(
        query: str,
        institution: str | None = None,
        period_id: str | None = None,
        top_k: int = 6,
    ) -> dict[str, Any]:
        """BM25 search across indexed RBI MPC statements/minutes and TRAI monthly/quarterly releases."""
        svc = _rsvc()
        return redact_sensitive_fields(
            svc.search_documents(query, institution=institution, period_id=period_id, top_k=max(1, min(top_k, 15)))
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def generate_regulatory_report_tool(
        report_type: str = "rbi_monetary_policy_liquidity_report",
        format: Literal["markdown", "json"] = "markdown",
    ) -> dict[str, Any]:
        """Generate a deterministic Part 3 RBI/TRAI research briefing in Markdown and structured JSON."""
        from quantour.regulatory.reports import generate_regulatory_report

        svc = _rsvc()
        try:
            return redact_sensitive_fields(generate_regulatory_report(svc, report_type, format=format))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def list_regulatory_series_catalog(
        category: str | None = None,
        provider_id: str | None = None,
    ) -> dict[str, Any]:
        """List registered RBI, FBIL, and TRAI regulatory time series metadata and units."""
        svc = _rsvc()
        specs = svc.registry.list_series(category=category, provider_id=provider_id)
        items = [s.model_dump(mode="json") for s in specs]
        return redact_sensitive_fields({"total": len(items), "items": items})


def _register_unified_tools_and_resources(
    mcp: FastMCP,
    cfg: QuantourMCPConfig,
    *,
    allow_market_cache: bool = False,
) -> None:
    """Register Part 4 unified cross-domain resources and read-only operational/analytical tools."""

    @mcp.resource("quantour://providers/catalog", mime_type="application/json")
    def read_providers_catalog_resource() -> str:
        from quantour.ops.registry import build_provider_catalog

        cat = {k: v.model_dump(mode="json") for k, v in build_provider_catalog().items()}
        return _json_dumps(redact_sensitive_fields(cat))

    @mcp.resource("quantour://datasets/versions", mime_type="application/json")
    def read_dataset_versions_resource() -> str:
        from quantour.ops.versioning import compute_dataset_versions

        vers = compute_dataset_versions(
            fundamentals_db=cfg.db_path,
            market_db=cfg.market_db_path,
            corporate_db=cfg.corporate_db_path,
            regulatory_db=cfg.regulatory_db_path,
            rag_core_dir=cfg.rag_index_dir,
            rag_corporate_dir=cfg.corporate_index_dir,
            rag_regulatory_dir=cfg.regulatory_rag_dir,
        )
        return _json_dumps(redact_sensitive_fields(vers))

    @mcp.resource("quantour://operations/status", mime_type="application/json")
    def read_operations_status_resource() -> str:
        from quantour.ops.freshness import compute_unified_freshness
        from quantour.ops.jobs import OpsStore

        payload = {
            "freshness": compute_unified_freshness(
                fundamentals_db=cfg.db_path,
                market_db=cfg.market_db_path,
                corporate_db=cfg.corporate_db_path,
                regulatory_db=cfg.regulatory_db_path,
            ),
            "jobs": OpsStore(cfg.ops_db_path).summary_counts(),
        }
        return _json_dumps(redact_sensitive_fields(payload))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def search_quantour_unified(query: str, limit_per_group: int = 6) -> dict[str, Any]:
        """Unified search across entities, instruments, metrics, regulatory series, corporate events, and RAG indexes."""
        from quantour.ops.search import unified_search

        try:
            res = unified_search(
                query,
                limit_per_group=max(1, min(limit_per_group, 15)),
                allow_market_discovery=allow_market_cache,
                fundamentals_db=cfg.db_path,
                corporate_db=cfg.corporate_db_path,
                regulatory_db=cfg.regulatory_db_path,
                rag_core_dir=cfg.rag_index_dir,
                rag_corp_dir=cfg.corporate_index_dir,
                rag_reg_dir=cfg.regulatory_rag_dir,
            )
            return redact_sensitive_fields(res)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_cross_source_timeline(
        industry_id: str | None = None,
        company_id: str | None = None,
        source_domain: Literal["all", "corporate", "regulatory", "macro"] = "all",
        as_of_date: str | None = None,
        limit: int = 40,
    ) -> dict[str, Any]:
        """Retrieve a unified chronological event timeline combining corporate disclosures, MPC actions, and regulatory releases."""
        from datetime import date
        from quantour.ops.analytics_unified import get_unified_event_timeline

        return redact_sensitive_fields(
            get_unified_event_timeline(
                corporate_db=cfg.corporate_db_path,
                regulatory_db=cfg.regulatory_db_path,
                industry_id=industry_id,
                company_id=company_id,
                source_domain=source_domain,
                as_of_date=date.fromisoformat(as_of_date) if as_of_date else None,
                limit=max(1, min(limit, 100)),
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_cross_source_analytics(
        domain: Literal["banking", "telecom", "macro_market"] = "banking",
        as_of_date: str | None = None,
    ) -> dict[str, Any]:
        """Compute point-in-time aligned cross-source Banking, Telecom, or Macro/Market analytics without causal claims."""
        from datetime import date
        from quantour.ops.analytics_unified import (
            analyze_cross_source_banking,
            analyze_cross_source_macro_market,
            analyze_cross_source_telecom,
        )

        as_of = date.fromisoformat(as_of_date) if as_of_date else None
        if domain == "banking":
            out = analyze_cross_source_banking(
                fundamentals_db=cfg.db_path,
                regulatory_db=cfg.regulatory_db_path,
                market_db=cfg.market_db_path,
                allow_market_cache=allow_market_cache,
                as_of_date=as_of,
            )
        elif domain == "telecom":
            out = analyze_cross_source_telecom(
                fundamentals_db=cfg.db_path,
                regulatory_db=cfg.regulatory_db_path,
                market_db=cfg.market_db_path,
                allow_market_cache=allow_market_cache,
                as_of_date=as_of,
            )
        else:
            out = analyze_cross_source_macro_market(
                regulatory_db=cfg.regulatory_db_path,
                market_db=cfg.market_db_path,
                allow_market_cache=allow_market_cache,
                as_of_date=as_of,
            )
        return redact_sensitive_fields(out)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_platform_operations_status() -> dict[str, Any]:
        """Inspect unified provider health, dataset freshness, version manifests, and job queue summaries."""
        from quantour.ops.freshness import compute_unified_freshness
        from quantour.ops.jobs import OpsStore
        from quantour.ops.registry import build_provider_catalog
        from quantour.ops.versioning import compute_dataset_versions

        store = OpsStore(cfg.ops_db_path)
        return redact_sensitive_fields(
            {
                "freshness": compute_unified_freshness(
                    fundamentals_db=cfg.db_path,
                    market_db=cfg.market_db_path,
                    corporate_db=cfg.corporate_db_path,
                    regulatory_db=cfg.regulatory_db_path,
                    ops_store=store,
                ),
                "versions": compute_dataset_versions(
                    fundamentals_db=cfg.db_path,
                    market_db=cfg.market_db_path,
                    corporate_db=cfg.corporate_db_path,
                    regulatory_db=cfg.regulatory_db_path,
                    rag_core_dir=cfg.rag_index_dir,
                    rag_corporate_dir=cfg.corporate_index_dir,
                    rag_regulatory_dir=cfg.regulatory_rag_dir,
                ),
                "providers_health": store.list_provider_health(),
                "provider_catalog_count": len(build_provider_catalog()),
                "jobs_summary": store.summary_counts(),
            }
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def generate_unified_research_briefing(
        briefing_id: str = "daily_intelligence_briefing",
        company_id: str = "hdfc",
        as_of_date: str | None = None,
    ) -> dict[str, Any]:
        """Generate a deterministic Part 4 cross-source briefing cleanly without external LLMs."""
        from datetime import date
        from quantour.ops.briefings import generate_unified_briefing

        try:
            res = generate_unified_briefing(
                briefing_id,
                company_id=company_id,
                as_of_date=date.fromisoformat(as_of_date) if as_of_date else None,
                allow_market_cache=allow_market_cache,
                fundamentals_db=cfg.db_path,
                market_db=cfg.market_db_path,
                corporate_db=cfg.corporate_db_path,
                regulatory_db=cfg.regulatory_db_path,
            )
            return redact_sensitive_fields(res)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc


def verify_mcp_datasets(cfg: QuantourMCPConfig) -> dict[str, Any]:
    """Validate warehouse presence, schema compatibility, and RAG index integrity before serving MCP."""
    if not cfg.db_path.is_file():
        raise FileNotFoundError(
            f"Quantour analytical warehouse not found at '{cfg.db_path}'. "
            "Run 'quantour init --demo' (or pass '--init-demo-if-missing' to quantour-mcp), "
            "set QUANTOUR_DATA_DIR to an initialized Quantour data directory, or pass '--db-path <path>'."
        )
    required_tables = {"industries", "companies", "reporting_periods", "metrics", "sources", "observations"}
    with cfg.open_ro_db() as ro_db:
        tables = {r[0] for r in ro_db.conn.execute("SHOW TABLES").fetchall()}
    missing_tables = sorted(required_tables - tables)
    if missing_tables:
        raise ValueError(
            f"Warehouse at '{cfg.db_path}' failed schema compatibility check (missing tables: {missing_tables})."
        )

    verified_indexes: list[str] = []
    from quantour.rag.index_store import _verify_and_read_artifacts

    for label, idx_dir in (
        ("rag_core", cfg.rag_index_dir),
        ("rag_corporate", cfg.corporate_index_dir),
        ("rag_regulatory", cfg.regulatory_rag_dir),
    ):
        if idx_dir is not None and (idx_dir / "manifest.json").is_file():
            manifest, _, _, _ = _verify_and_read_artifacts(idx_dir)
            verified_indexes.append(f"{label}:{manifest.schema_version}:{manifest.chunk_count}")

    return {"db_verified": True, "verified_indexes": verified_indexes}


def serve_stdio(
    config: QuantourMCPConfig | None = None,
    *,
    local_market: bool = False,
    local_corporate: bool = False,
    local_regulatory: bool = False,
    unified_ops: bool = False,
) -> None:
    """Run Quantour MCP server over stdio with stdout kept strictly clean for JSON-RPC."""
    configure_stdio_runtime_env()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    cfg = config or QuantourMCPConfig()
    verify_mcp_datasets(cfg)
    server = create_mcp_server(
        config=cfg,
        local_market=local_market,
        local_corporate=local_corporate,
        local_regulatory=local_regulatory,
        unified_ops=unified_ops,
    )
    server.run(transport="stdio")


def add_mcp_arguments(parser: argparse.ArgumentParser) -> None:
    """Register CLI arguments shared by `quantour-mcp` and `quantour mcp`."""
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport protocol (default: stdio)",
    )
    parser.add_argument(
        "--db-path",
        default=str(DEFAULT_DB_PATH),
        help="Path to Quantour DuckDB warehouse (always opened read-only)",
    )
    parser.add_argument(
        "--rag-index-dir",
        default=str(DEFAULT_RAG_INDEX_DIR),
        help="Path to persisted RAG index directory",
    )
    parser.add_argument("--market-db-path", default=None, help="Optional Market Intelligence DuckDB path")
    parser.add_argument("--corporate-db-path", default=None, help="Optional Corporate Intelligence DuckDB path")
    parser.add_argument("--corporate-index-dir", default=None, help="Optional Corporate RAG index directory")
    parser.add_argument("--regulatory-db-path", default=None, help="Optional Regulatory Intelligence DuckDB path")
    parser.add_argument("--regulatory-rag-dir", default=None, help="Optional Regulatory RAG index directory")
    parser.add_argument("--ops-db-path", default=None, help="Optional Part 4 Ops SQLite DB path")
    parser.add_argument(
        "--rag-mode",
        choices=["auto", "hybrid", "bm25_only", "disabled"],
        default="auto",
        help="RAG retrieval mode (bm25_only avoids local dense model loading)",
    )
    parser.add_argument(
        "--device",
        choices=["auto", "cpu", "cuda"],
        default="cpu",
        help="Embedding inference device when hybrid vectors are enabled",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind host when using streamable-http transport",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Local port when using streamable-http transport",
    )
    parser.add_argument("--local-market", action="store_true", help="Enable personal Yahoo market data over local stdio")
    parser.add_argument("--corporate", action="store_true", help="Enable Part 2 Corporate Intelligence read-only tools")
    parser.add_argument("--regulatory", action="store_true", help="Enable Part 3 Regulatory & Macroeconomic Intelligence tools")
    parser.add_argument("--unified", action="store_true", help="Enable Part 4 unified search, timeline, cross-source, and ops tools")
    parser.add_argument("--all", action="store_true", help="Enable Market, Corporate, Regulatory, and Unified read-only suites over stdio")
    parser.add_argument(
        "--init-demo-if-missing",
        action="store_true",
        help="Automatically seed a synthetic demo workspace at the configured data root if quantour.duckdb is absent",
    )


def run_mcp_cli(args: argparse.Namespace) -> int:
    """Execute the configured Quantour MCP server transport."""
    if args.transport == "streamable-http" and args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(
            "Public non-loopback binding is disabled in Phase 10 without authenticated deployment; use --host 127.0.0.1."
        )
    all_flag = getattr(args, "all", False)
    local_market = bool(all_flag or getattr(args, "local_market", False))
    local_corporate = bool(all_flag or getattr(args, "corporate", False))
    local_regulatory = bool(all_flag or getattr(args, "regulatory", False))
    unified_ops = bool(all_flag or getattr(args, "unified", False))
    if (local_market or local_corporate) and args.transport != "stdio":
        raise ValueError("Local market and corporate data modes require the stdio transport.")
    rag_idx = Path(args.rag_index_dir)
    rag_proc = rag_idx.parent / "processed"
    db_path = Path(args.db_path)
    if getattr(args, "init_demo_if_missing", False) and not db_path.is_file():
        import shutil
        import tempfile
        from quantour.ingestion.licensing import build_public_deployment_bundle
        from quantour.ops.maintenance import initialize_local_workspace

        data_root = db_path.parent.parent if db_path.parent.name == "processed" else db_path.parent
        # Create directory layout/config without mutating or cloning any existing real databases
        initialize_local_workspace(data_dir=data_root, demo=False)
        with tempfile.TemporaryDirectory() as stage_td:
            stage_dir = Path(stage_td) / "demo_bundle"
            build_public_deployment_bundle(
                Path(stage_td) / "_empty_seed.duckdb",
                stage_dir,
                include_synthetic_demo_if_empty=True,
                deployment_policy="strict_licensing",
            )
            demo_db = stage_dir / "quantour_public.duckdb"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(demo_db, db_path)

            demo_rag_src = stage_dir / "rag" / "index"
            rag_is_default = args.rag_index_dir == str(DEFAULT_RAG_INDEX_DIR)
            if demo_rag_src.is_dir():
                if rag_is_default and db_path.resolve() != Path(DEFAULT_DB_PATH).resolve():
                    target_demo_rag = db_path.parent / f".{db_path.stem}_demo_rag_index"
                    target_demo_rag.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(demo_rag_src, target_demo_rag, dirs_exist_ok=True)
                    rag_idx = target_demo_rag
                    rag_proc = rag_idx.parent / "processed"
                elif not (rag_idx / "manifest.json").is_file():
                    rag_idx.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(demo_rag_src, rag_idx, dirs_exist_ok=True)

            demo_reg_db = stage_dir / "regulatory_public.duckdb"
            if getattr(args, "regulatory_db_path", None):
                reg_db = Path(args.regulatory_db_path)
                if not reg_db.is_file() and demo_reg_db.is_file():
                    reg_db.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(demo_reg_db, reg_db)
            elif not (data_root / "provider_cache" / "regulatory_intelligence.duckdb").is_file() and demo_reg_db.is_file():
                dest_reg = data_root / "provider_cache" / "regulatory_intelligence.duckdb"
                dest_reg.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(demo_reg_db, dest_reg)

            demo_reg_rag = stage_dir / "rag" / "regulatory_index"
            if getattr(args, "regulatory_rag_dir", None):
                reg_rag = Path(args.regulatory_rag_dir)
                if not (reg_rag / "manifest.json").is_file() and demo_reg_rag.is_dir():
                    reg_rag.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(demo_reg_rag, reg_rag, dirs_exist_ok=True)
            elif not (data_root / "rag" / "regulatory_index" / "manifest.json").is_file() and demo_reg_rag.is_dir():
                dest_reg_rag = data_root / "rag" / "regulatory_index"
                dest_reg_rag.mkdir(parents=True, exist_ok=True)
                shutil.copytree(demo_reg_rag, dest_reg_rag, dirs_exist_ok=True)
        print(f"Initialized synthetic demo database at {db_path}", file=sys.stderr)
    cfg = QuantourMCPConfig(
        db_path=db_path,
        rag_index_dir=rag_idx,
        rag_processed_dir=rag_proc,
        market_db_path=getattr(args, "market_db_path", None),
        corporate_db_path=getattr(args, "corporate_db_path", None),
        corporate_index_dir=getattr(args, "corporate_index_dir", None),
        regulatory_db_path=getattr(args, "regulatory_db_path", None),
        regulatory_rag_dir=getattr(args, "regulatory_rag_dir", None),
        ops_db_path=getattr(args, "ops_db_path", None),
        rag_retrieval_mode=args.rag_mode,
        rag_embedding_device=args.device,
    )
    try:
        verify_mcp_datasets(cfg)
    except Exception as exc:
        print(f"Quantour MCP dataset check failed: {exc}", file=sys.stderr)
        return 2
    if args.transport == "stdio":
        serve_stdio(
            cfg,
            local_market=local_market,
            local_corporate=local_corporate,
            local_regulatory=local_regulatory,
            unified_ops=unified_ops,
        )
        return 0
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    server = create_mcp_server(
        cfg,
        host=args.host,
        port=args.port,
        local_regulatory=local_regulatory,
        unified_ops=unified_ops,
    )
    try:
        server.run(transport="streamable-http", host=args.host, port=args.port)
    except TypeError:  # pragma: no cover - fallback for mcp v1 FastMCP
        server.run(transport="streamable-http")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Standalone CLI entrypoint (`quantour-mcp`)."""
    parser = argparse.ArgumentParser(
        prog="quantour-mcp",
        description="Run the Quantour Phase 10 read-only MCP financial intelligence server.",
    )
    add_mcp_arguments(parser)
    args = parser.parse_args(argv)
    return run_mcp_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
