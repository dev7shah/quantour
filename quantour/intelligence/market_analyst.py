"""Local-only deterministic Market Intelligence handler for Quantour AI Analyst.

Activated strictly when `deployment_mode == 'local'` AND `local_market_enabled=True`.
Uses a strictly read-only `MarketService(read_only=True)` over the isolated
local market DuckDB warehouse (`data/provider_cache/market_intelligence.duckdb`),
never weakening fundamental AI Analyst abstention, prompt-injection guards, or
investment-advice / price-forecasting refusals.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import re
from typing import Any

from quantour.analytics.schemas import DiagnosticMessage
from quantour.market.analytics import NON_ADVICE_DISCLAIMER
from quantour.market.registry import InstrumentSpec, get_instrument_registry
from quantour.market.service import MarketService
from quantour.market.storage import resolve_market_db_path

_MARKET_CUE_RE = re.compile(
    r"\b(?:"
    r"stock\s+price|share\s+price|market\s+price|current\s+price|closing?\s+price|last\s+price|latest\s+(?:available\s+)?(?:[\w&.\-]+\s+){0,4}price|ltp|quote|"
    r"ohlcv|candlestick|intraday|trading\s+volume|unusual(?:ly)?\s+high(?:\s+\w+){0,2}\s+volume|volume\s+anomal(?:y|ies)|relative\s+volume|52[- ]?week|"
    r"rsi(?:-?14)?|sma(?:-?\d+)?|ema(?:-?\d+)?|moving\s+average|ma[- ]?(?:20|50|200)|"
    r"macd|bollinger|atr(?:-?14)?|roc(?:-?10)?|vwap|"
    r"historical\s+volatility|realized\s+volatility|volatility|drawdown|beta|correlation|"
    r"(?:1|one)[- ]?(?:day|week|month|year)\s+(?:return|performance|comparison)|"
    r"(?:3|three|6|six)[- ]?month\s+(?:return|performance|comparison)|"
    r"(?:1|one|3|three|6|six)[- ]?(?:day|week|month|year)\b.*\b(?:return|performance|comparison|perform|change)|"
    r"(?:ytd|year[- ]?to[- ]?date)|"
    r"market\s+performance|perform(?:ed|ance)\s+(?:against|vs\.?|versus|across)|"
    r"technical\s+indicators?|exchange\s+rate|spot\s+rate|futures|"
    r"nifty(?:\s+50|\s+bank|\s+it|\s+infra|\s+100|\s+500|\s+next\s+50|\s+midcap)?|"
    r"sensex|india\s+vix|usdinr|eurusd|eurinr|gbpinr|"
    r"tracked\s+(?:instruments?|stocks?|banking|telecom)|banking\s+watchlist|market\s+watchlist"
    r")\b"
    r"|[A-Z0-9^]+\.(?:NS|BO)\b"
    r"|[A-Z]{6}=X\b"
    r"|[A-Z]{2}=F\b"
    r"|\^[A-Z0-9]+",
    re.IGNORECASE,
)

_FUNDAMENTAL_STATEMENT_CUE_RE = re.compile(
    r"\b(?:"
    r"net\s+interest\s+income|net\s+interest\s+margin|gross\s+npa|net\s+npa|gnpa|nnpa|casa|crar|cet1|"
    r"capital\s+adequacy|provision\s+coverage|pcr|operating\s+revenue|revenue|ebitda|arpu|capex|subscribers?|"
    r"market\s+share|hhi|ind\s+as\s+116|trai|rbi|net\s+debt|debt\s+to\s+equity|ev/ebitda|roce|roe|roa|"
    r"deposits?|advances|loans?|net\s+profit|pat|credit\s+cost|slippage|cagr|qoq|yoy|"
    r"free\s+cash\s+flow|fcf|standalone|consolidated|q[1-4]\s*fy\d{2,4}|202[0-9]-q[1-4]|"
    r"banking_standalone|banking_consolidated|india_operator_reported|jpl_digital_consolidated|"
    r"quarterly\s+(?:financial\s+)?results|income\s+statement|balance\s+sheet|"
    r"filing|filings|press\s+release|annual\s+report|management\s+commentary|md&a|quarantined?"
    r")\b",
    re.IGNORECASE,
)

_TECHNICAL_CUE_RE = re.compile(
    r"\b(?:rsi(?:-?14)?|sma(?:-?\d+)?|ema(?:-?\d+)?|moving\s+average|"
    r"ma[- ]?(?:20|50|200)|macd|bollinger|atr(?:-?14)?|roc(?:-?10)?|"
    r"vwap|volatility|drawdown|technical|indicators?)\b",
    re.IGNORECASE,
)

_COMPARE_CUE_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|against|relative|correlation|corr|beta|perform(?:ed|ance)?)\b",
    re.IGNORECASE,
)

_UNIVERSE_RANK_VOLATILITY_RE = re.compile(r"\b(?:highest|most|top|rank).*(?:volatility)\b|\bvolatility.*(?:highest|most|tracked|banking)\b", re.IGNORECASE)
_UNIVERSE_VOLUME_ANOMALY_RE = re.compile(r"\b(?:unusual(?:ly)?\s+high|anomal(?:y|ies)|spike|elevated)\b.*\bvolume\b|\bvolume\b.*\b(?:tracked|instruments?|watchlist)\b", re.IGNORECASE)
_UNIVERSE_YTD_RE = re.compile(r"\b(?:ytd|year[- ]?to[- ]?date)\b", re.IGNORECASE)
_BANKING_GROUP_RE = re.compile(r"\bbanking\b", re.IGNORECASE)
_TELECOM_GROUP_RE = re.compile(r"\btelecom\b", re.IGNORECASE)
_TRACKED_UNIVERSE_RE = re.compile(r"\b(?:tracked\s+(?:instruments?|stocks?|banking\s+stocks?)|banking\s+watchlist|market\s+watchlist|watchlist)\b", re.IGNORECASE)


def _resolve_universe_specs(question: str) -> list[InstrumentSpec]:
    reg = get_instrument_registry()
    if _BANKING_GROUP_RE.search(question):
        return [s for s in reg.all() if s.group in ("banking_core", "banking_peers")]
    if _TELECOM_GROUP_RE.search(question):
        return [s for s in reg.all() if s.group == "telecom_peers"]
    if _TRACKED_UNIVERSE_RE.search(question):
        return [s for s in reg.all(default_watchlist_only=True)] or reg.all()
    return []


def _extract_horizon_days(question: str) -> tuple[str | None, int | None]:
    q = question.lower()
    if re.search(r"\b(?:1|one)[- ]?week\b|\b7[- ]?day\b", q):
        return ("1w", 8)
    if re.search(r"\b(?:1|one)[- ]?month\b|\b30[- ]?day\b", q):
        return ("1m", 32)
    if re.search(r"\b(?:3|three)[- ]?month\b|\b90[- ]?day\b", q):
        return ("3m", 93)
    if re.search(r"\b(?:6|six)[- ]?month\b|\b180[- ]?day\b", q):
        return ("6m", 184)
    if re.search(r"\b(?:1|one)[- ]?year\b|\b12[- ]?month\b|\b365[- ]?day\b", q):
        return ("1y", 367)
    if _UNIVERSE_YTD_RE.search(q):
        return ("ytd", None)
    return (None, None)


def _extract_requested_ma_window(question: str) -> int | None:
    m = re.search(r"\b(?:(\d{1,3})[- ]?day\s+(?:simple\s+|exponential\s+)?moving\s+average|(?:sma|ema|ma)[- ]?(\d{1,3}))\b", question, re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1) or m.group(2)
    return int(raw) if raw else None


def is_local_market_question(question: str) -> tuple[bool, list[InstrumentSpec]]:
    """Return True when the query targets local market prices, technicals, comparisons, or tracked universes
    and does NOT ask about audited fundamental financial statement KPIs or regulatory disclosures."""
    if _FUNDAMENTAL_STATEMENT_CUE_RE.search(question):
        return False, []

    reg = get_instrument_registry()
    specs = reg.resolve_text(question)
    universe = _resolve_universe_specs(question)

    if _MARKET_CUE_RE.search(question):
        if specs:
            return True, specs
        if universe:
            return True, universe
        return False, []

    # Direct comparison between two+ market instruments without fundamental KPIs (e.g. "Compare Jio Platforms and Reliance Industries")
    if len(specs) >= 2 and _COMPARE_CUE_RE.search(question):
        return True, specs

    return False, []


def _store_missing_response(resolved_db: Path, specs: list[InstrumentSpec]) -> dict[str, Any]:
    return {
        "status": "abstained",
        "tool_name": "local_market_store_check",
        "wrapped_functions": ["quantour.market.service.MarketService.status"],
        "arguments": {"symbols": [s.symbol for s in specs]},
        "interpretation": (
            f"Local Market Intelligence storage has not been populated at {resolved_db.name}; "
            "run `quantour market backfill` first. Market data remains missing and separate from audited filings."
        ),
        "results": [],
        "columns": [],
        "units": [],
        "methodology": "Local Yahoo Finance market store check (read-only).",
        "formula": None,
        "diagnostics": [
            DiagnosticMessage(
                code="LOCAL_MARKET_STORAGE_EMPTY",
                severity="WARNING",
                message=f"No local market DuckDB found at {resolved_db.name}; cached data is missing.",
            ).to_dict()
        ],
        "limitations": [
            "Local market quotes and historical candles are missing because no market backfill has been stored locally.",
            NON_ADVICE_DISCLAIMER,
        ],
    }


def _answer_volatility_ranking(
    service: MarketService,
    specs: list[InstrumentSpec],
    separation_note: str,
) -> dict[str, Any]:
    equities = [s for s in specs if s.instrument_type == "equity"] or specs
    rows: list[dict[str, Any]] = []
    for spec in equities:
        rep = service.get_indicators(spec.symbol, interval="1d", include_series=False, offline=True)
        v20 = rep.volatility.realized_volatility_20_ann_pct
        v60 = rep.volatility.realized_volatility_60_ann_pct
        if v20 is None and v60 is None:
            continue
        rows.append(
            {
                "symbol": spec.symbol,
                "display_name": spec.display_name,
                "currency": spec.currency,
                "bar_count": rep.bar_count,
                "end_timestamp": rep.end_timestamp,
                "realized_volatility_20_ann_pct": v20,
                "realized_volatility_60_ann_pct": v60,
                "max_drawdown_pct": rep.volatility.max_drawdown_pct,
                "fundamental_coverage_available": spec.related_company_id is not None,
            }
        )
    rows.sort(
        key=lambda r: (
            r["realized_volatility_60_ann_pct"]
            if r["realized_volatility_60_ann_pct"] is not None
            else (r["realized_volatility_20_ann_pct"] or -1.0)
        ),
        reverse=True,
    )
    if not rows:
        return {
            "status": "abstained",
            "tool_name": "get_market_indicators",
            "wrapped_functions": ["quantour.market.analytics.analyze_instrument_candles"],
            "arguments": {"symbols": [s.symbol for s in equities], "interval": "1d"},
            "interpretation": "Insufficient stored daily candles across tracked instruments to rank historical volatility.",
            "results": [],
            "columns": [],
            "units": ["%"],
            "methodology": "Annualized log-return realized volatility ranking across tracked instruments.",
            "formula": "StdDev(ln(close_t / close_{t-1})) * sqrt(252) * 100",
            "diagnostics": [
                DiagnosticMessage(code="INSUFFICIENT_MARKET_HISTORY", severity="WARNING", message="Need >= 20 daily bars per stock.").to_dict()
            ],
            "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
        }
    top = rows[0]
    summary = ", ".join(
        f"{r['display_name']} ({r['symbol']}): 60d vol={r['realized_volatility_60_ann_pct'] if r['realized_volatility_60_ann_pct'] is not None else '—'}%, "
        f"20d vol={r['realized_volatility_20_ann_pct'] if r['realized_volatility_20_ann_pct'] is not None else '—'}%"
        for r in rows[:5]
    )
    interpretation = (
        f"Highest annualized historical volatility among tracked instruments: {top['display_name']} ({top['symbol']}) "
        f"[60d={top['realized_volatility_60_ann_pct'] if top['realized_volatility_60_ann_pct'] is not None else '—'}%, "
        f"20d={top['realized_volatility_20_ann_pct'] if top['realized_volatility_20_ann_pct'] is not None else '—'}%]. "
        f"Top peers: {summary}. {separation_note} {NON_ADVICE_DISCLAIMER}"
    )
    return {
        "status": "answered",
        "tool_name": "get_market_indicators",
        "wrapped_functions": ["quantour.market.service.MarketService.get_indicators", "quantour.market.analytics.analyze_instrument_candles"],
        "arguments": {"symbols": [r["symbol"] for r in rows], "interval": "1d", "metric": "historical_volatility"},
        "interpretation": interpretation,
        "results": rows,
        "columns": list(rows[0].keys()),
        "units": ["%"],
        "methodology": "Annualized 60-day and 20-day realized log-return volatility computed deterministically over local daily closes.",
        "formula": "StdDev(ln(close_t / close_{t-1})) * sqrt(252) * 100",
        "diagnostics": [],
        "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
    }


def _answer_volume_anomaly_scan(
    service: MarketService,
    specs: list[InstrumentSpec],
    separation_note: str,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    skipped_zero_vol: list[str] = []
    for spec in specs:
        rep = service.get_indicators(spec.symbol, interval="1d", include_series=False, offline=True)
        va = rep.volume_analytics
        if not va.has_positive_volume or va.relative_volume_20 is None:
            skipped_zero_vol.append(spec.symbol)
            continue
        rows.append(
            {
                "symbol": spec.symbol,
                "display_name": spec.display_name,
                "end_timestamp": rep.end_timestamp,
                "latest_volume": va.latest_volume,
                "volume_sma_20": va.volume_sma_20,
                "relative_volume_20": va.relative_volume_20,
                "elevated_volume_flag": va.relative_volume_20 >= 1.5,
            }
        )
    rows.sort(key=lambda r: r["relative_volume_20"], reverse=True)
    if not rows:
        return {
            "status": "abstained",
            "tool_name": "get_market_indicators",
            "wrapped_functions": ["quantour.market.analytics.analyze_instrument_candles"],
            "arguments": {"symbols": [s.symbol for s in specs], "interval": "1d"},
            "interpretation": "No tracked instruments had >= 20 days of positive trading volume data to compute relative volume.",
            "results": [],
            "columns": [],
            "units": ["ratio"],
            "methodology": "20-day relative volume ratio scan across tracked local instruments.",
            "formula": "relative_volume_20 = latest_volume / SMA(volume, 20)",
            "diagnostics": [
                DiagnosticMessage(code="MISSING_VOLUME_HISTORY", severity="WARNING", message="Insufficient positive-volume history.").to_dict()
            ],
            "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
        }
    anomalies = [r for r in rows if r["elevated_volume_flag"]]
    featured = anomalies if anomalies else rows[:5]
    desc = ", ".join(
        f"{r['display_name']} ({r['symbol']}): {r['relative_volume_20']:.2f}x avg"
        for r in featured[:5]
    )
    lead = (
        f"Detected {len(anomalies)} instrument(s) with unusually high trading volume (>=1.50x 20-day average): {desc}."
        if anomalies
        else f"No tracked instrument exceeded the 1.50x 20-day volume anomaly threshold on the latest daily bar; highest relative volumes: {desc}."
    )
    notes = [
        f"Zero-volume indices/currencies omitted from volume scan: {', '.join(skipped_zero_vol)}."
    ] if skipped_zero_vol else []
    return {
        "status": "answered",
        "tool_name": "get_market_indicators",
        "wrapped_functions": ["quantour.market.service.MarketService.get_indicators", "quantour.market.analytics.analyze_instrument_candles"],
        "arguments": {"symbols": [r["symbol"] for r in rows], "interval": "1d", "metric": "relative_volume_20"},
        "interpretation": f"{lead} {separation_note} {NON_ADVICE_DISCLAIMER}",
        "results": rows,
        "columns": list(rows[0].keys()),
        "units": ["ratio"],
        "methodology": "Compares latest daily traded volume against its trailing 20-day simple moving average (anomaly >= 1.50x).",
        "formula": "relative_volume_20 = latest_volume / SMA(volume, 20)",
        "diagnostics": [
            DiagnosticMessage(code="ZERO_VOLUME_OMITTED", severity="INFO", message=n).to_dict() for n in notes
        ],
        "limitations": [*notes, separation_note, NON_ADVICE_DISCLAIMER],
    }


def _answer_ytd_group_comparison(
    service: MarketService,
    specs: list[InstrumentSpec],
    separation_note: str,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for spec in specs:
        rep = service.get_indicators(spec.symbol, interval="1d", include_series=False, offline=True)
        ytd = rep.returns.get("ytd")
        since_pt = rep.returns.get("since_available_start")
        m1 = rep.returns.get("1m")
        rows.append(
            {
                "symbol": spec.symbol,
                "display_name": spec.display_name,
                "currency": spec.currency,
                "bar_count": rep.bar_count,
                "start_timestamp": rep.start_timestamp,
                "end_timestamp": rep.end_timestamp,
                "ytd_return_pct": ytd.return_pct if ytd and ytd.status == "ok" else None,
                "ytd_status": ytd.status if ytd else "insufficient_data",
                "return_1m_pct": m1.return_pct if m1 and m1.status == "ok" else None,
                "since_available_start_pct": since_pt.return_pct if since_pt and since_pt.status == "ok" else None,
                "fundamental_coverage_available": spec.related_company_id is not None,
            }
        )
    valid_rows = [r for r in rows if r["ytd_return_pct"] is not None]
    if not valid_rows:
        return {
            "status": "abstained",
            "tool_name": "get_market_indicators",
            "wrapped_functions": ["quantour.market.analytics.analyze_instrument_candles"],
            "arguments": {"symbols": [s.symbol for s in specs], "interval": "1d", "horizon": "ytd"},
            "interpretation": "Stored daily history across the selected group does not reach January of the calendar year for YTD comparison.",
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": ["%"],
            "methodology": "Calendar-year YTD return ranking requiring start-of-year daily coverage.",
            "formula": "ytd_return = ((close_latest / close_prev_year_end) - 1) * 100",
            "diagnostics": [
                DiagnosticMessage(code="INSUFFICIENT_YTD_HISTORY", severity="WARNING", message="Need January-start daily bars for YTD.").to_dict()
            ],
            "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
        }
    rows.sort(
        key=lambda r: (r["ytd_return_pct"] is not None, r["ytd_return_pct"] if r["ytd_return_pct"] is not None else -9999.0),
        reverse=True,
    )
    highlights = ", ".join(
        f"{r['display_name']} ({r['symbol']}): {r['ytd_return_pct']:+.2f}%"
        for r in rows
        if r["ytd_return_pct"] is not None
    )
    interpretation = f"Calendar Year-To-Date (YTD) performance ranking: {highlights}. {separation_note} {NON_ADVICE_DISCLAIMER}"
    return {
        "status": "answered",
        "tool_name": "get_market_indicators",
        "wrapped_functions": ["quantour.market.service.MarketService.get_indicators", "quantour.market.analytics.analyze_instrument_candles"],
        "arguments": {"symbols": [r["symbol"] for r in rows], "interval": "1d", "horizon": "ytd"},
        "interpretation": interpretation,
        "results": rows,
        "columns": list(rows[0].keys()),
        "units": ["%"],
        "methodology": "Deterministic calendar-year YTD cumulative returns from local Yahoo Finance daily closes.",
        "formula": "ytd_return = ((close_latest / close_year_start) - 1) * 100",
        "diagnostics": [],
        "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
    }


def answer_local_market_question(
    question: str,
    specs: list[InstrumentSpec],
    *,
    market_db_path: Path | None = None,
) -> dict[str, Any]:
    """Answer a validated local market question deterministically and strictly read-only."""
    resolved_db = resolve_market_db_path(market_db_path)
    if not resolved_db.is_file():
        return _store_missing_response(resolved_db, specs)

    service = MarketService(db_path=resolved_db, read_only=True)
    separation_note = (
        "Yahoo Finance local market prices and metadata are strictly separate from Quantour's audited fundamental filings "
        "warehouse (no audited financial statement coverage is implied for market-only instruments)."
    )

    # Universe / watchlist ranking & scan modes
    if _UNIVERSE_RANK_VOLATILITY_RE.search(question):
        return _answer_volatility_ranking(service, specs, separation_note)
    if _UNIVERSE_VOLUME_ANOMALY_RE.search(question):
        return _answer_volume_anomaly_scan(service, specs, separation_note)
    if len(specs) >= 2 and _UNIVERSE_YTD_RE.search(question) and (_BANKING_GROUP_RE.search(question) or _TRACKED_UNIVERSE_RE.search(question)):
        return _answer_ytd_group_comparison(service, specs, separation_note)

    is_compare = len(specs) >= 2 and bool(_COMPARE_CUE_RE.search(question))
    is_technical = bool(_TECHNICAL_CUE_RE.search(question))

    if is_compare:
        symbols = [s.symbol for s in specs]
        benchmark = "^NSEI" if "^NSEI" in symbols else symbols[-1]
        horizon_label, horizon_days = _extract_horizon_days(question)
        raw_series: dict[str, list[Any]] = {}
        for sym in symbols:
            candles = service.get_candles(sym, interval="1d", limit=1000, include_provisional=False, offline=True)["candles"]
            if horizon_days is not None and candles:
                cutoff = candles[-1].timestamp_utc - timedelta(days=horizon_days)
                sliced = [c for c in candles if c.timestamp_utc >= cutoff]
                if len(sliced) >= 2:
                    candles = sliced
            raw_series[sym] = candles

        from quantour.market.analytics import compare_instruments

        specs_map = {s.symbol: s for s in specs}
        report = compare_instruments(raw_series, specs_map, interval="1d", benchmark_symbol=benchmark)
        if report.status != "ok" or not report.assets:
            return {
                "status": "abstained",
                "tool_name": "compare_market_performance",
                "wrapped_functions": ["quantour.market.analytics.compare_instruments"],
                "arguments": {"symbols": symbols, "benchmark_symbol": benchmark, "interval": "1d", "horizon": horizon_label},
                "interpretation": (
                    f"Insufficient stored daily candles to compare {', '.join(symbols)}. "
                    f"{' '.join(report.warnings)}"
                ).strip(),
                "results": [],
                "columns": [],
                "units": report.currencies,
                "methodology": "Aligned multi-instrument return, excess return, correlation, and beta comparison.",
                "formula": report.formulas.get("normalized_base_100"),
                "diagnostics": [
                    DiagnosticMessage(code="INSUFFICIENT_MARKET_HISTORY", severity="WARNING", message=w).to_dict()
                    for w in report.warnings
                ],
                "limitations": [*report.warnings, separation_note, NON_ADVICE_DISCLAIMER],
            }
        rows = [a.model_dump(mode="json") for a in report.assets]
        highlights = [
            f"{a.display_name} ({a.symbol}): {a.period_return_pct:+.2f}% "
            f"(excess vs {report.benchmark_symbol}: "
            f"{f'{a.excess_return_vs_benchmark_pct:+.2f}%' if a.excess_return_vs_benchmark_pct is not None else '—'}, "
            f"corr={a.correlation_vs_benchmark if a.correlation_vs_benchmark is not None else '—'})"
            for a in report.assets
            if a.period_return_pct is not None
        ]
        win_desc = f" ({horizon_label} window)" if horizon_label else ""
        interpretation = (
            f"Over {report.overlapping_points} aligned 1d bars{win_desc} ({report.start_key} to {report.end_key}) benchmarked against {report.benchmark_symbol}: "
            + "; ".join(highlights)
            + f". {separation_note} {NON_ADVICE_DISCLAIMER}"
        )
        return {
            "status": "answered",
            "tool_name": "compare_market_performance",
            "wrapped_functions": [
                "quantour.market.service.MarketService.compare",
                "quantour.market.analytics.compare_instruments",
            ],
            "arguments": {"symbols": symbols, "benchmark_symbol": benchmark, "interval": "1d", "horizon": horizon_label},
            "interpretation": interpretation,
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": report.currencies,
            "methodology": "Local Yahoo Finance daily close comparison using calendar-date alignment, correlation, and realized beta.",
            "formula": "; ".join(f"{k}: {v}" for k, v in report.formulas.items()),
            "diagnostics": [
                DiagnosticMessage(code="MARKET_COMPARISON_NOTE", severity="INFO", message=w).to_dict()
                for w in report.warnings
            ],
            "limitations": [*report.warnings, separation_note, NON_ADVICE_DISCLAIMER],
        }

    # Technical indicators or Quote + Return summary for primary instrument
    spec = specs[0]
    ind_report = service.get_indicators(spec.symbol, interval="1d", include_series=False, offline=True)
    quote_res = service.refresh_quotes([spec.symbol], offline=True)
    quote = quote_res["quotes"][0]

    if is_technical:
        if ind_report.bar_count == 0:
            return {
                "status": "abstained",
                "tool_name": "get_market_indicators",
                "wrapped_functions": ["quantour.market.analytics.analyze_instrument_candles"],
                "arguments": {"symbol": spec.symbol, "interval": "1d"},
                "interpretation": f"No stored daily candles were found locally for {spec.display_name} ({spec.symbol}); cannot compute indicators.",
                "results": [],
                "columns": [],
                "units": [spec.currency],
                "methodology": "Local Market Intelligence technical indicator calculation (read-only).",
                "formula": None,
                "diagnostics": [
                    DiagnosticMessage(
                        code="MISSING_MARKET_CANDLES",
                        severity="WARNING",
                        message=f"No cached daily bars available for {spec.symbol}.",
                    ).to_dict()
                ],
                "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
            }
        li = ind_report.latest_indicators
        requested_ma = _extract_requested_ma_window(question)
        custom_ma_val: float | None = None
        if requested_ma is not None and requested_ma not in (20, 50, 200) and requested_ma >= 2:
            raw_bars = service.get_candles(spec.symbol, interval="1d", limit=max(requested_ma + 5, 100), include_provisional=False, offline=True)["candles"]
            if len(raw_bars) >= requested_ma:
                custom_ma_val = round(sum(b.close for b in raw_bars[-requested_ma:]) / requested_ma, 4)

        row = {
            "symbol": spec.symbol,
            "display_name": spec.display_name,
            "currency": spec.currency,
            "interval": "1d",
            "bar_count": ind_report.bar_count,
            "end_timestamp": ind_report.end_timestamp,
            **li.model_dump(mode="json"),
            "volatility_20d_ann_pct": ind_report.volatility.realized_volatility_20_ann_pct,
            "volatility_60d_ann_pct": ind_report.volatility.realized_volatility_60_ann_pct,
            "max_drawdown_pct": ind_report.volatility.max_drawdown_pct,
            "return_1m_pct": ind_report.returns["1m"].return_pct if "1m" in ind_report.returns else None,
        }
        if requested_ma is not None and custom_ma_val is not None:
            row[f"sma_{requested_ma}"] = custom_ma_val

        parts = [f"{spec.display_name} ({spec.symbol}, {ind_report.bar_count} daily bars ending {ind_report.end_timestamp}):"]
        if requested_ma == 20 and li.sma_20 is not None:
            parts.append(f"20-day SMA (SMA-20)={li.sma_20:.2f} {spec.currency}")
        elif requested_ma == 50 and li.sma_50 is not None:
            parts.append(f"50-day SMA (SMA-50)={li.sma_50:.2f} {spec.currency}")
        elif requested_ma == 200 and li.sma_200 is not None:
            parts.append(f"200-day SMA (SMA-200)={li.sma_200:.2f} {spec.currency}")
        elif requested_ma is not None and custom_ma_val is not None:
            parts.append(f"{requested_ma}-day SMA={custom_ma_val:.2f} {spec.currency}")

        if li.close is not None:
            parts.append(f"Close {li.close:.2f} {spec.currency}")
        if li.rsi_14 is not None:
            parts.append(f"RSI-14={li.rsi_14:.2f}")
        if li.sma_20 is not None and requested_ma != 20:
            parts.append(f"SMA-20={li.sma_20:.2f}")
        if li.sma_50 is not None and requested_ma != 50:
            parts.append(f"SMA-50={li.sma_50:.2f}")
        if li.macd_line is not None:
            parts.append(f"MACD={li.macd_line:.4f} (signal={li.macd_signal if li.macd_signal is not None else '—'})")
        if ind_report.volatility.realized_volatility_20_ann_pct is not None:
            parts.append(f"20d Ann Vol={ind_report.volatility.realized_volatility_20_ann_pct:.2f}%")
        interpretation = f"{parts[0]} " + ", ".join(parts[1:]) + f". {separation_note} {NON_ADVICE_DISCLAIMER}"
        return {
            "status": "answered",
            "tool_name": "get_market_indicators",
            "wrapped_functions": [
                "quantour.market.service.MarketService.get_indicators",
                "quantour.market.analytics.analyze_instrument_candles",
            ],
            "arguments": {"symbol": spec.symbol, "interval": "1d"},
            "interpretation": interpretation,
            "results": [row],
            "columns": list(row.keys()),
            "units": [spec.currency],
            "methodology": "Deterministic pandas/Wilder technical indicators over stored local Yahoo Finance OHLCV candles.",
            "formula": "; ".join(f"{k}: {v}" for k, v in ind_report.formulas.items()),
            "diagnostics": [
                DiagnosticMessage(code="MARKET_ANALYTICS_WARNING", severity="INFO", message=w).to_dict()
                for w in ind_report.warnings
            ],
            "limitations": [*ind_report.warnings, separation_note, NON_ADVICE_DISCLAIMER],
        }

    # Quote / price / return lookup
    if quote.price is None and ind_report.bar_count == 0:
        return {
            "status": "abstained",
            "tool_name": "get_local_market_quote",
            "wrapped_functions": ["quantour.market.service.MarketService.refresh_quotes"],
            "arguments": {"symbol": spec.symbol},
            "interpretation": f"Local market quote and candle history are unavailable for {spec.display_name} ({spec.symbol}).",
            "results": [],
            "columns": [],
            "units": [spec.currency],
            "methodology": "Local Yahoo Finance market quote lookup (read-only).",
            "formula": None,
            "diagnostics": [
                DiagnosticMessage(
                    code="MARKET_QUOTE_UNAVAILABLE",
                    severity="WARNING",
                    message=f"No cached quote or candles stored for {spec.symbol}.",
                ).to_dict()
            ],
            "limitations": [separation_note, NON_ADVICE_DISCLAIMER],
        }

    ret_1m = ind_report.returns["1m"].return_pct if "1m" in ind_report.returns else None
    ret_1w = ind_report.returns["1w"].return_pct if "1w" in ind_report.returns else None
    chg_pct = quote.change_pct if quote.change_pct is not None else quote.calculated_change_pct
    row = {
        "symbol": spec.symbol,
        "display_name": spec.display_name,
        "currency": quote.currency or spec.currency,
        "price": quote.price,
        "previous_close": quote.previous_close,
        "change_pct": chg_pct,
        "return_1w_pct": ret_1w,
        "return_1m_pct": ret_1m,
        "volume": quote.volume,
        "market_cap": quote.market_cap,
        "freshness_state": quote.freshness_state,
        "session_state": quote.session_state,
        "market_time_exchange": quote.market_time_exchange,
        "fundamental_coverage_available": spec.related_company_id is not None,
    }
    cov_note = (
        f"Note: {spec.display_name} ({spec.symbol}) has local Yahoo market coverage only and no audited financial statement coverage in Quantour's fundamental warehouse."
        if spec.related_company_id is None
        else f"Note: {separation_note}"
    )
    ret_part = f", 1-month return={ret_1m:+.2f}%" if ret_1m is not None else ""
    chg_part = f" ({chg_pct:+.2f}%)" if chg_pct is not None else ""
    px_str = f"{quote.price:.2f}" if quote.price is not None else "unavailable"
    interpretation = (
        f"From local Yahoo Finance storage, {spec.display_name} ({spec.symbol}) latest price is "
        f"{px_str} {quote.currency or spec.currency}{chg_part}{ret_part} "
        f"[freshness={quote.freshness_state}, session={quote.session_state}]. "
        f"{cov_note} {NON_ADVICE_DISCLAIMER}"
    )
    return {
        "status": "answered",
        "tool_name": "get_local_market_quote",
        "wrapped_functions": ["quantour.market.service.MarketService.refresh_quotes"],
        "arguments": {"symbol": spec.symbol},
        "interpretation": interpretation,
        "results": [row],
        "columns": list(row.keys()),
        "units": [quote.currency or spec.currency],
        "methodology": "Local Yahoo Finance market quote + stored daily return lookup (strictly read-only).",
        "formula": "1m_return = ((close_t / close_t_minus_30d) - 1) * 100",
        "diagnostics": [],
        "limitations": [cov_note, NON_ADVICE_DISCLAIMER],
    }
