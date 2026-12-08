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
        _register_market_tools(mcp)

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


def _register_market_tools(mcp: FastMCP) -> None:
    def _svc(*, read_only: bool) -> MarketService:
        return MarketService(db_path=resolve_market_db_path(None), read_only=read_only)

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
        """Return a cached market quote, recent OHLCV bars, and summary metrics from local storage.

        Defaults to offline=true (zero Yahoo network calls). Pass offline=false only to request a live refresh.
        """
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        svc = _svc(read_only=offline)
        try:
            payload = svc.snapshot(norm_sym, iv, offline=offline)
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
        """Query bounded historical OHLCV candles from local storage (or Yahoo if offline=false)."""
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        if not (1 <= limit <= 1000):
            raise ToolError("limit must be between 1 and 1000.")
        svc = _svc(read_only=offline)
        try:
            res = svc.get_candles(
                norm_sym,
                interval=iv,
                start_utc=start,
                end_utc=end,
                limit=limit,
                include_provisional=include_provisional,
                adjustment_policy=adjustment_policy,
                offline=offline,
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
        norm_sym = _validate_market_symbol(symbol)
        iv = _validate_interval(interval)
        if not (1 <= limit <= 1000):
            raise ToolError("limit must be between 1 and 1000.")
        svc = _svc(read_only=offline)
        try:
            report = svc.get_indicators(
                norm_sym,
                interval=iv,
                start_utc=start,
                end_utc=end,
                limit=limit,
                adjustment_policy=adjustment_policy,
                include_series=include_series,
                offline=offline,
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
        if not (1 <= len(symbols) <= 10):
            raise ToolError("Provide between 1 and 10 symbols.")
        if not (5 <= corr_window <= 252):
            raise ToolError("corr_window must be between 5 and 252.")
        if not (10 <= limit <= 1000):
            raise ToolError("limit must be between 10 and 1000.")
        resolved_syms = [_validate_market_symbol(s) for s in symbols]
        resolved_bench = _validate_market_symbol(benchmark_symbol) if benchmark_symbol else None
        iv = _validate_interval(interval)
        svc = _svc(read_only=offline)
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
                offline=offline,
            )
        except ValueError as exc:
            raise ToolError(f"Invalid date or query parameter: {exc}") from exc
        return redact_sensitive_fields(report.model_dump(mode="json"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS, structured_output=True)
    def get_market_data_status() -> dict[str, Any]:
        """Inspect local Market Intelligence DuckDB counts, interval coverage watermarks, and run diagnostics."""
        svc = _svc(read_only=True)
        return redact_sensitive_fields(svc.status())


def serve_stdio(config: QuantourMCPConfig | None = None, *, local_market: bool = False) -> None:
    """Run Quantour MCP server over stdio with stdout kept strictly clean for JSON-RPC."""
    configure_stdio_runtime_env()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    server = create_mcp_server(config=config, local_market=local_market)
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


def run_mcp_cli(args: argparse.Namespace) -> int:
    """Execute the configured Quantour MCP server transport."""
    if args.transport == "streamable-http" and args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(
            "Public non-loopback binding is disabled in Phase 10 without authenticated deployment; use --host 127.0.0.1."
        )
    local_market = getattr(args, "local_market", False)
    if local_market and args.transport != "stdio":
        raise ValueError("Local market data requires the stdio transport.")
    rag_idx = Path(args.rag_index_dir)
    rag_proc = rag_idx.parent / "processed"
    cfg = QuantourMCPConfig(
        db_path=Path(args.db_path),
        rag_index_dir=rag_idx,
        rag_processed_dir=rag_proc,
        rag_retrieval_mode=args.rag_mode,
        rag_embedding_device=args.device,
    )
    if args.transport == "stdio":
        serve_stdio(cfg, local_market=local_market)
        return 0
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    server = create_mcp_server(cfg, host=args.host, port=args.port)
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
