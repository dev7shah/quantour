"""CLI subcommands for Quantour Market Intelligence (`quantour market ...`)."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from quantour.market.models import ADJUSTMENT_POLICIES, MARKET_INTERVALS
from quantour.market.service import MarketService
from quantour.market.storage import resolve_market_db_path


def _add_common_flags(p: argparse.ArgumentParser, *, allow_offline: bool = True) -> None:
    p.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Override local Market Intelligence DuckDB path (defaults to QUANTOUR_LOCAL_MARKET_DB_PATH or data/provider_cache/market_intelligence.duckdb).",
    )
    if allow_offline:
        p.add_argument("--offline", action="store_true", help="Serve only locally stored/cached data with zero network calls.")
    p.add_argument("--format", choices=["table", "json"], default="table", help="Output format")


def add_market_command(subparsers: Any) -> None:
    """Register `quantour market` subcommands cleanly under main CLI parser."""
    mkt = subparsers.add_parser("market", help="Local Market Intelligence operations (Yahoo quotes, OHLCV, analytics, WS stream)")
    sub = mkt.add_subparsers(dest="market_command", required=True)

    inst = sub.add_parser("instruments", help="List verified market instruments and session status")
    inst.add_argument("--group", default=None, help="Filter by instrument group")
    inst.add_argument("--type", dest="instrument_type", default=None, help="Filter by instrument type")
    inst.add_argument("--exchange", default=None, help="Filter by exchange")
    inst.add_argument("--industry", default=None, help="Filter by related industry")
    inst.add_argument("--search", default=None, help="Substring filter")
    _add_common_flags(inst, allow_offline=False)

    ov = sub.add_parser("overview", help="Display market overview across groups")
    ov.add_argument("--group", default=None, help="Optional group filter")
    ov.add_argument("--refresh", action="store_true", help="Force live quote refresh")
    _add_common_flags(ov)

    q = sub.add_parser("quotes", help="Fetch or inspect normalized market quotes")
    q.add_argument("--symbols", nargs="+", default=None, help="Target ticker symbols (defaults to watchlist)")
    q.add_argument("--refresh", action="store_true", help="Force live quote refresh")
    _add_common_flags(q)

    for cmd_name in ("candles", "history"):
        c = sub.add_parser(cmd_name, help="Read or fetch OHLCV candles for an instrument")
        c.add_argument("--symbol", required=True, help="Ticker symbol or alias")
        c.add_argument("--interval", default="1d", choices=list(MARKET_INTERVALS), help="Candle interval")
        c.add_argument("--limit", type=int, default=100, help="Maximum trailing bars (1..5000)")
        c.add_argument("--start", default=None, help="Optional ISO start timestamp/date")
        c.add_argument("--end", default=None, help="Optional ISO end timestamp/date")
        c.add_argument("--adjustment-policy", default="raw_unadjusted", choices=list(ADJUSTMENT_POLICIES))
        c.add_argument("--include-provisional", action="store_true", help="Include unfinished live session candles")
        c.add_argument("--refresh", action="store_true", help="Force Yahoo refresh")
        _add_common_flags(c)

    snap = sub.add_parser("snapshot", help="Single-instrument snapshot with quote, bars, and summary indicators")
    snap.add_argument("--symbol", default="JPL.NS", help="Ticker symbol or alias")
    snap.add_argument("--interval", default="5m", choices=list(MARKET_INTERVALS))
    snap.add_argument("--refresh", action="store_true")
    _add_common_flags(snap)

    ind = sub.add_parser("indicators", help="Compute deterministic returns, technical indicators, volatility, and volume stats")
    ind.add_argument("--symbol", required=True, help="Ticker symbol or alias")
    ind.add_argument("--interval", default="1d", choices=list(MARKET_INTERVALS))
    ind.add_argument("--start", default=None, help="Optional ISO start timestamp/date")
    ind.add_argument("--end", default=None, help="Optional ISO end timestamp/date")
    ind.add_argument("--limit", type=int, default=360)
    ind.add_argument("--adjustment-policy", default="raw_unadjusted", choices=list(ADJUSTMENT_POLICIES))
    ind.add_argument("--no-series", action="store_true", help="Omit per-bar indicator series")
    ind.add_argument("--refresh", action="store_true")
    _add_common_flags(ind)

    cmp_p = sub.add_parser("compare", help="Compare aligned returns, correlation, and beta across instruments")
    cmp_p.add_argument("--symbols", nargs="+", required=True, help="Two or more symbols to compare")
    cmp_p.add_argument("--benchmark", default="^NSEI", help="Optional benchmark symbol")
    cmp_p.add_argument("--interval", default="1d", choices=list(MARKET_INTERVALS))
    cmp_p.add_argument("--start", default=None, help="Optional ISO start timestamp/date")
    cmp_p.add_argument("--end", default=None, help="Optional ISO end timestamp/date")
    cmp_p.add_argument("--corr-window", type=int, default=30)
    cmp_p.add_argument("--limit", type=int, default=360)
    cmp_p.add_argument("--adjustment-policy", default="raw_unadjusted", choices=list(ADJUSTMENT_POLICIES))
    cmp_p.add_argument("--refresh", action="store_true")
    _add_common_flags(cmp_p)

    bf = sub.add_parser("backfill", help="Backfill OHLCV bars into local Market Intelligence DuckDB")
    bf.add_argument("--symbols", nargs="*", default=None, help="Target symbols (defaults to watchlist; use 'all' for full registry)")
    bf.add_argument("--intervals", nargs="+", default=["1d"], choices=[*list(MARKET_INTERVALS), "all"])
    bf.add_argument("--period", default=None, help="Optional yfinance period override (e.g. 1y, 5y, max)")
    bf.add_argument("--no-incremental", action="store_true", help="Refetch full target window instead of incremental sync")
    bf.add_argument("--export-parquet", action="store_true", help="Export finalized candles/ticks via DuckDB COPY PARQUET")
    _add_common_flags(bf)

    ref = sub.add_parser("refresh", help="Refresh quotes (and optionally backfill history)")
    ref.add_argument("--symbols", nargs="*", default=None)
    ref.add_argument("--no-force", action="store_true")
    ref.add_argument("--include-history", action="store_true")
    ref.add_argument("--intervals", nargs="+", default=["1d"], choices=[*list(MARKET_INTERVALS), "all"])
    ref.add_argument("--export-parquet", action="store_true")
    _add_common_flags(ref)

    wl = sub.add_parser("watchlist", help="Inspect or update persistent local watchlist")
    wl.add_argument("--set", nargs="*", default=None, help="Replace watchlist symbols")
    wl.add_argument("--watchlist-id", default="default")
    _add_common_flags(wl, allow_offline=False)

    st_p = sub.add_parser("stream", help="Inspect or run WebSocket market streaming")
    st_p.add_argument("--action", default="status", choices=["status", "listen", "start", "stop"])
    st_p.add_argument("--symbols", nargs="*", default=None)
    st_p.add_argument("--duration", type=float, default=8.0, help="Listen duration in seconds when --action listen")
    st_p.add_argument("--force-even-if-closed", action="store_true")
    _add_common_flags(st_p, allow_offline=False)

    stat = sub.add_parser("status", help="Inspect local Market Intelligence DB storage, counts, and coverage")
    _add_common_flags(stat, allow_offline=False)

    qual = sub.add_parser("quality", help="Inspect market data validation and gap events")
    qual.add_argument("--symbol", default=None)
    qual.add_argument("--interval", default=None)
    qual.add_argument("--severity", default=None, choices=["INFO", "WARNING", "ERROR"])
    qual.add_argument("--limit", type=int, default=100)
    _add_common_flags(qual, allow_offline=False)


def _dump_json(payload: Any) -> int:
    print(json.dumps(payload, indent=2, default=str))
    return 0


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def run_market_command(args: argparse.Namespace) -> int:
    cmd = args.market_command
    db_path = resolve_market_db_path(getattr(args, "db_path", None))
    offline = bool(getattr(args, "offline", False))

    if cmd == "backfill" and offline:
        print("Error: cannot run `quantour market backfill` with --offline.", file=sys.stderr)
        return 2

    if cmd == "watchlist" and args.set is not None and len(args.set) == 0:
        print("Error: --set requires at least one valid market symbol.", file=sys.stderr)
        return 2

    write_cmds = {"backfill"}
    is_read_only = (
        offline
        or cmd in {"instruments", "status", "quality"}
        or (cmd == "watchlist" and args.set is None)
        or (cmd == "stream" and args.action in {"status", "stop"})
    )
    if cmd not in write_cmds and cmd == "refresh" and offline:
        is_read_only = True

    service = MarketService(db_path=db_path, read_only=is_read_only)

    try:
        if cmd == "instruments":
            items = service.list_instruments(
                group=args.group,
                instrument_type=args.instrument_type,
                exchange=args.exchange,
                industry=args.industry,
                search=args.search,
            )
            payload = {"total": len(items), "watchlist_symbols": service.get_watchlist_symbols(), "items": items}
            if args.format == "json":
                return _dump_json(payload)
            print(f"Quantour Market Instruments ({payload['total']} verified)")
            for row in items:
                mark = "*" if row["in_watchlist"] else " "
                px = f"{row['latest_price']:,.2f}" if row["latest_price"] is not None else "—"
                print(
                    f"  {mark} {row['symbol']:20s} | {row['display_name']:28s} | {row['group']:17s} | "
                    f"{row['currency']:3s} | {row['session']['state']:14s} | px={px}"
                )
            return 0

        if cmd == "overview":
            payload = service.overview(group=args.group, refresh=args.refresh, offline=offline)
            if args.format == "json":
                return _dump_json(payload)
            print(f"Quantour Market Overview ({payload['instrument_count']} instruments)")
            for row in payload["items"]:
                inst = row["instrument"]
                q = row["quote"]
                chg = q.get("change_pct") if q.get("change_pct") is not None else q.get("calculated_change_pct")
                chg_str = f"{chg:+.2f}%" if chg is not None else "—"
                px_str = f"{q['price']:,.2f}" if q.get("price") is not None else "—"
                print(
                    f"  {inst['symbol']:20s} | {inst['display_name']:26s} | {px_str:>10s} {q.get('currency', ''):3s} | "
                    f"{chg_str:>8s} | {q.get('freshness_state', '')}"
                )
            return 0

        if cmd == "quotes":
            syms = service.registry.symbols() if (args.symbols == ["all"]) else args.symbols
            res = service.refresh_quotes(syms, force=args.refresh, offline=offline)
            payload = {
                "total": len(res["quotes"]),
                "fetched_count": res["fetched_count"],
                "quality_events": res["quality_events"],
                "rate_limited": res["rate_limited"],
                "errors": res["errors"],
                "quotes": [q.model_dump(mode="json") for q in res["quotes"]],
            }
            if args.format == "json":
                return _dump_json(payload)
            for q in payload["quotes"]:
                print(f"{q['symbol']:20s} px={q['price']} chg%={q['change_pct']} freshness={q['freshness_state']}")
            return 0

        if cmd in ("candles", "history"):
            res = service.get_candles(
                args.symbol,
                interval=args.interval,
                start_utc=args.start,
                end_utc=args.end,
                limit=args.limit,
                include_provisional=args.include_provisional,
                adjustment_policy=args.adjustment_policy,
                refresh=args.refresh,
                offline=offline,
            )
            payload = {**res, "candles": [b.model_dump(mode="json") for b in res["candles"]]}
            if args.format == "json":
                return _dump_json(payload)
            print(f"{res['instrument']['symbol']} ({res['interval']}, {res['adjustment_policy']}): {res['bar_count']} bars [{res['status']}]")
            if res.get("warning"):
                print(f"  Warning: {res['warning']}")
            for b in res["candles"][-10:]:
                print(f"  {b.timestamp_exchange}  O={b.open} H={b.high} L={b.low} C={b.close} V={b.volume}")
            return 0

        if cmd == "snapshot":
            payload = service.snapshot(args.symbol, args.interval, offline=offline, refresh=args.refresh)
            if args.format == "json":
                return _dump_json(payload)
            print(f"{payload['name']} ({payload['symbol']}) px={payload['quote']['price']} {payload['currency']} [{payload['freshness_state']}]")
            return 0

        if cmd == "indicators":
            report = service.get_indicators(
                args.symbol,
                interval=args.interval,
                start_utc=args.start,
                end_utc=args.end,
                limit=args.limit,
                adjustment_policy=args.adjustment_policy,
                include_series=not args.no_series,
                refresh=args.refresh,
                offline=offline,
            )
            payload = report.model_dump(mode="json")
            if args.format == "json":
                return _dump_json(payload)
            li = report.latest_indicators
            print(
                f"{report.display_name} ({report.symbol}, {report.interval}, n={report.bar_count}): "
                f"close={li.close} RSI14={li.rsi_14} SMA20={li.sma_20} SMA50={li.sma_50} MACD={li.macd_line}"
            )
            print(f"  Disclaimer: {report.disclaimer}")
            return 0

        if cmd == "compare":
            bench = None if args.benchmark.lower() in {"none", "null", ""} else args.benchmark
            report = service.compare(
                args.symbols,
                interval=args.interval,
                benchmark_symbol=bench,
                start_utc=args.start,
                end_utc=args.end,
                corr_window=args.corr_window,
                adjustment_policy=args.adjustment_policy,
                limit=args.limit,
                refresh=args.refresh,
                offline=offline,
            )
            payload = report.model_dump(mode="json")
            if args.format == "json":
                return _dump_json(payload)
            print(f"Comparison ({report.interval}, overlap={report.overlapping_points} bars, benchmark={report.benchmark_symbol}):")
            for a in report.assets:
                print(f"  {a.symbol:18s} ret={a.period_return_pct}% excess={a.excess_return_vs_benchmark_pct}% corr={a.correlation_vs_benchmark} beta={a.beta_vs_benchmark}")
            return 0

        if cmd == "backfill":
            syms = service.registry.symbols() if (args.symbols == ["all"]) else (args.symbols or None)
            payload = service.backfill_history(
                syms,
                intervals=args.intervals,
                period=args.period,
                incremental=not args.no_incremental,
                offline=False,
                export_parquet=args.export_parquet,
            )
            if args.format == "json":
                return _dump_json(payload)
            print(f"Backfill {payload['status']}: bars={payload['bars_written']}, quality_events={payload['quality_events']}")
            return 0 if payload["status"] in {"ok", "partial"} else 1

        if cmd == "refresh":
            syms = service.registry.symbols() if (args.symbols == ["all"]) else (args.symbols or None)
            q_res = service.refresh_quotes(syms, force=not args.no_force, offline=offline)
            h_res: dict[str, Any] = {}
            if args.include_history and not offline:
                h_res = service.backfill_history(
                    syms,
                    intervals=args.intervals,
                    offline=False,
                    export_parquet=args.export_parquet,
                )
            payload = {
                "quotes_fetched": q_res["fetched_count"],
                "quotes": [q.model_dump(mode="json") for q in q_res["quotes"]],
                "history": h_res,
                "errors": {**q_res["errors"], **dict(h_res.get("errors", {}))},
            }
            if args.format == "json":
                return _dump_json(payload)
            print(f"Refreshed {len(payload['quotes'])} quotes (live_fetched={payload['quotes_fetched']})")
            return 0

        if cmd == "watchlist":
            if args.set is not None:
                saved = service.update_watchlist(args.set, watchlist_id=args.watchlist_id)
                payload = {"watchlist_id": args.watchlist_id, "symbols": saved}
            else:
                payload = {"watchlist_id": args.watchlist_id, "symbols": service.get_watchlist_symbols(watchlist_id=args.watchlist_id)}
            if args.format == "json":
                return _dump_json(payload)
            print(f"Watchlist '{payload['watchlist_id']}': {', '.join(payload['symbols'])}")
            return 0

        if cmd == "stream":
            if args.action in ("status", "stop"):
                st = service.stream.snapshot_status()
                return _dump_json(st) if args.format == "json" else (print(json.dumps(st, indent=2)) or 0)

            async def _listen() -> dict[str, Any]:
                await service.start_stream(args.symbols, force_even_if_closed=args.force_even_if_closed)
                await asyncio.sleep(max(0.5, float(args.duration)))
                st = service.stream.snapshot_status()
                await service.close()
                return st

            st = asyncio.run(_listen())
            return _dump_json(st) if args.format == "json" else (print(json.dumps(st, indent=2)) or 0)

        if cmd == "status":
            payload = service.status()
            if args.format == "json":
                return _dump_json(payload)
            print(
                f"Market DB ({payload['db_name']}): ready={payload['storage_ready']} "
                f"instruments={payload['counts']['instruments']} candles={payload['counts']['candles']} "
                f"quotes={payload['counts']['quotes']}"
            )
            return 0

        if cmd == "quality":
            payload = service.quality(symbol=args.symbol, interval=args.interval, severity=args.severity, limit=args.limit)
            if args.format == "json":
                return _dump_json(payload)
            print(f"Quality Events: total={payload['total']} by_severity={payload['by_severity']}")
            for ev in payload["events"][:20]:
                print(f"  [{ev['severity']}] {ev['symbol']} ({ev['interval'] or '-'}) {ev['event_type']}: {ev['message']}")
            return 0

    except (ValueError, PermissionError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    return 0
