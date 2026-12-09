"""Event-window market reaction, volume anomaly, and benchmark comparison (reusing Part 1 MarketService)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time as dt_time, timedelta
from typing import Any

from quantour.corporate.models import CorporateEventRecord
from quantour.corporate.service import CorporateService
from quantour.market.calendar import get_trading_calendar, is_trading_day

_EVENT_ATTRIBUTION_NOTE = (
    "Observed market movement around disclosure timing (event-window correlation metrics; not causal attribution)."
)

_HIGH_IMPORTANCE_CATEGORIES = {
    "financial_results",
    "earnings_release",
    "acquisition",
    "divestiture",
    "merger",
    "dividend",
    "stock_split",
    "bonus_issue",
    "rights_issue",
    "buyback",
    "management_change",
    "credit_rating",
    "regulatory",
}


def assign_effective_trading_session(
    publication_timestamp_utc: datetime,
    *,
    calendar_id: str = "nse",
) -> dict[str, Any]:
    """Map an announcement publication timestamp to its effective market reaction trading date."""
    cal = get_trading_calendar(calendar_id)
    ts_utc = (
        publication_timestamp_utc.replace(tzinfo=UTC)
        if publication_timestamp_utc.tzinfo is None
        else publication_timestamp_utc.astimezone(UTC)
    )
    local_dt = ts_utc.astimezone(cal.tz)
    local_date = local_dt.date()
    local_time = local_dt.time().replace(tzinfo=None)

    timing = "after_close_next_session"
    cur = local_date
    if is_trading_day(cal, local_date):
        open_t = cal.regular_open or dt_time(9, 15)
        close_t = cal.regular_close_for(local_date) or cal.regular_close or dt_time(15, 30)
        if local_time < open_t:
            timing = "pre_open"
            eff_date = local_date
        elif local_time <= close_t:
            timing = "intraday"
            eff_date = local_date
        else:
            timing = "after_close_next_session"
            cur = local_date + timedelta(days=1)
            while not is_trading_day(cal, cur):
                cur += timedelta(days=1)
            eff_date = cur
    else:
        timing = "non_trading_day_next_session"
        cur = local_date + timedelta(days=1)
        while not is_trading_day(cal, cur):
            cur += timedelta(days=1)
        eff_date = cur

    prev_d = eff_date - timedelta(days=1)
    while not is_trading_day(cal, prev_d):
        prev_d -= timedelta(days=1)

    return {
        "calendar_id": cal.calendar_id,
        "timezone": cal.timezone_name,
        "published_local_iso": local_dt.isoformat(),
        "published_date": local_date.isoformat(),
        "session_timing": timing,
        "effective_session_date": eff_date,
        "pre_event_close_date": prev_d,
    }


def _bars_by_local_date(candles: list[Any], tz: Any) -> list[tuple[date, dict[str, Any]]]:
    by_d: dict[date, dict[str, Any]] = {}
    for c in candles:
        ts = c.timestamp_utc if hasattr(c, "timestamp_utc") else c.get("timestamp_utc")
        if isinstance(ts, str):
            ts_dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        else:
            ts_dt = ts
        if ts_dt is None:
            continue
        if ts_dt.tzinfo is None:
            ts_dt = ts_dt.replace(tzinfo=UTC)
        local_d = ts_dt.astimezone(tz).date()
        close_val = float(c.close if hasattr(c, "close") else c["close"])
        open_val = float(c.open if hasattr(c, "open") else c["open"])
        high_val = float(c.high if hasattr(c, "high") else c["high"])
        low_val = float(c.low if hasattr(c, "low") else c["low"])
        vol_val = float((c.volume if hasattr(c, "volume") else c.get("volume")) or 0.0)
        is_prov = bool(c.is_provisional if hasattr(c, "is_provisional") else c.get("is_provisional", False))
        existing = by_d.get(local_d)
        if existing is not None and not existing["is_provisional"] and is_prov:
            continue
        by_d[local_d] = {
            "date": local_d,
            "open": open_val,
            "high": high_val,
            "low": low_val,
            "close": close_val,
            "volume": vol_val,
            "is_provisional": is_prov,
        }
    return sorted(by_d.items(), key=lambda kv: kv[0])


def _benchmark_symbol_for(industry: str) -> str:
    return "^NSEBANK" if industry == "banking" else "^NSEI"


def compute_event_window_from_series(
    event: CorporateEventRecord,
    *,
    symbol: str | None,
    industry: str,
    entity_series: list[tuple[date, dict[str, Any]]],
    benchmark_symbol: str | None = None,
    benchmark_series: list[tuple[date, dict[str, Any]]] | None = None,
    calendar_id: str = "nse",
    allow_provisional: bool = False,
) -> dict[str, Any]:
    """Compute exact pre/post-event return, volume anomaly, and benchmark excess metrics."""
    session_info = assign_effective_trading_session(event.publication_timestamp_utc, calendar_id=calendar_id)
    eff_date: date = session_info["effective_session_date"]
    bench_sym = benchmark_symbol or _benchmark_symbol_for(industry)

    base: dict[str, Any] = {
        "event_id": event.event_id,
        "entity_id": event.entity_id,
        "symbol": symbol,
        "benchmark_symbol": bench_sym,
        "primary_category": event.primary_category,
        "materiality": event.materiality,
        "canonical_title": event.canonical_title,
        "publication_timestamp_utc": event.publication_timestamp_utc.isoformat(),
        "published_local_iso": session_info["published_local_iso"],
        "session_timing": session_info["session_timing"],
        "effective_session_date": eff_date.isoformat(),
        "pre_event_close_date": session_info["pre_event_close_date"].isoformat(),
        "t0_date_actual": None,
        "pre_event_close_date_actual": None,
        "data_available": False,
        "price_status": "unavailable",
        "t0_is_provisional": False,
        "has_provisional_prices": False,
        "prev_close": None,
        "t0_close": None,
        "t0_return_pct": None,
        "t1_return_pct": None,
        "t3_return_pct": None,
        "t5_return_pct": None,
        "t10_return_pct": None,
        "relative_volume_t0": None,
        "benchmark_t0_return_pct": None,
        "benchmark_t5_return_pct": None,
        "excess_t0_return_pct": None,
        "excess_t5_return_pct": None,
        "attribution_note": _EVENT_ATTRIBUTION_NOTE,
    }
    if not symbol or not entity_series:
        return base

    dates = [d for d, _ in entity_series]
    date_to_idx = {d: i for i, d in enumerate(dates)}
    # Require exact match on effective_session_date; never promote a later trading session as T0
    t0_idx = date_to_idx.get(eff_date)
    if t0_idx is None:
        base["attribution_note"] = (
            f"{_EVENT_ATTRIBUTION_NOTE} Event-day candle ({eff_date.isoformat()}) is missing from cache; "
            "later trading sessions were not substituted as T0."
        )
        return base

    cal = get_trading_calendar(calendar_id)

    def _step_session(anchor: date, steps: int) -> date:
        cur = anchor
        step_dir = 1 if steps >= 0 else -1
        rem = abs(steps)
        guard = 0
        while rem > 0 and guard < 60:
            cur += timedelta(days=step_dir)
            guard += 1
            if is_trading_day(cal, cur):
                rem -= 1
        return cur

    t0_bar = entity_series[t0_idx][1]
    t0_is_prov = bool(t0_bar.get("is_provisional"))
    prev_session_target = _step_session(eff_date, -1)
    prev_idx = date_to_idx.get(prev_session_target)
    prev_bar = entity_series[prev_idx][1] if prev_idx is not None else None
    prev_is_prov = bool(prev_bar.get("is_provisional")) if prev_bar is not None else False

    base["t0_is_provisional"] = t0_is_prov
    if t0_is_prov and not allow_provisional:
        base["has_provisional_prices"] = True
        base["price_status"] = "provisional_withheld"
        if prev_bar and prev_bar["close"] > 0 and not prev_is_prov:
            base["prev_close"] = round(prev_bar["close"], 4)
            base["pre_event_close_date_actual"] = dates[prev_idx].isoformat()
        base["attribution_note"] = (
            f"{_EVENT_ATTRIBUTION_NOTE} Event-day candle ({eff_date.isoformat()}) is provisional "
            "(unfinalized session bar); T0 close and returns are withheld until finalized."
        )
        return base

    base["data_available"] = True
    base["t0_date_actual"] = dates[t0_idx].isoformat()
    base["t0_close"] = round(t0_bar["close"], 4)

    skipped_provisional_horizons: list[str] = []
    included_provisional_horizons: list[str] = []
    if t0_is_prov:
        included_provisional_horizons.append("T0")

    prev_close: float | None = None
    if prev_bar and prev_bar["close"] > 0:
        if prev_is_prov and not allow_provisional:
            skipped_provisional_horizons.append("T-1")
        else:
            if prev_is_prov:
                included_provisional_horizons.append("T-1")
            prev_close = float(prev_bar["close"])
            base["prev_close"] = round(prev_close, 4)
            base["pre_event_close_date_actual"] = dates[prev_idx].isoformat()

    def _ret(offset: int) -> float | None:
        if prev_close is None:
            return None
        target_d = eff_date if offset == 0 else _step_session(eff_date, offset)
        idx = date_to_idx.get(target_d)
        if idx is None:
            return None
        bar = entity_series[idx][1]
        if bool(bar.get("is_provisional")):
            if not allow_provisional:
                skipped_provisional_horizons.append(f"T+{offset}" if offset else "T0")
                return None
            included_provisional_horizons.append(f"T+{offset}" if offset else "T0")
        return round(((bar["close"] / prev_close) - 1.0) * 100.0, 3)

    base["t0_return_pct"] = _ret(0)
    base["t1_return_pct"] = _ret(1)
    base["t3_return_pct"] = _ret(3)
    base["t5_return_pct"] = _ret(5)
    base["t10_return_pct"] = _ret(10)

    # Relative volume on T0 vs trailing 20 prior sessions (excluding unfinalized provisional bars by default)
    prior_vols = [
        entity_series[j][1]["volume"]
        for j in range(max(0, t0_idx - 20), t0_idx)
        if entity_series[j][1]["volume"] > 0 and (allow_provisional or not entity_series[j][1].get("is_provisional"))
    ]
    if t0_bar["volume"] > 0 and len(prior_vols) >= 3:
        avg_vol = sum(prior_vols) / len(prior_vols)
        if avg_vol > 0:
            base["relative_volume_t0"] = round(t0_bar["volume"] / avg_vol, 3)

    # Benchmark alignment on exact same trading dates (not just offsets in case of single-stock halt)
    if benchmark_series:
        bench_map = {d: b for d, b in benchmark_series}
        t0_date_actual = dates[t0_idx]
        t5_date_actual = _step_session(eff_date, 5)

        def _usable_bench(bbar: dict[str, Any] | None) -> float | None:
            if bbar is None:
                return None
            if bool(bbar.get("is_provisional")):
                base["has_provisional_prices"] = True
                if not allow_provisional:
                    return None
            return float(bbar["close"])

        b_prev = _usable_bench(bench_map.get(prev_session_target))
        b_t0 = _usable_bench(bench_map.get(t0_date_actual))
        b_t5 = _usable_bench(bench_map.get(t5_date_actual))
        if b_prev and b_prev > 0 and b_t0 is not None:
            b_r0 = round(((b_t0 / b_prev) - 1.0) * 100.0, 3)
            base["benchmark_t0_return_pct"] = b_r0
            if base["t0_return_pct"] is not None:
                base["excess_t0_return_pct"] = round(base["t0_return_pct"] - b_r0, 3)
        if b_prev and b_prev > 0 and b_t5 is not None:
            b_r5 = round(((b_t5 / b_prev) - 1.0) * 100.0, 3)
            base["benchmark_t5_return_pct"] = b_r5
            if base["t5_return_pct"] is not None:
                base["excess_t5_return_pct"] = round(base["t5_return_pct"] - b_r5, 3)

    if included_provisional_horizons:
        base["has_provisional_prices"] = True
        base["price_status"] = "provisional"
        base["attribution_note"] = (
            f"{_EVENT_ATTRIBUTION_NOTE} Provisional (unfinalized) candle(s) included at "
            f"{', '.join(dict.fromkeys(included_provisional_horizons))}."
        )
    elif skipped_provisional_horizons:
        base["has_provisional_prices"] = True
        base["price_status"] = "finalized_partial_provisional_withheld"
        base["attribution_note"] = (
            f"{_EVENT_ATTRIBUTION_NOTE} Withheld unfinalized provisional candle(s) at "
            f"{', '.join(dict.fromkeys(skipped_provisional_horizons))}."
        )
    else:
        base["price_status"] = "finalized"

    return base


def analyze_entity_event_reactions(
    service: CorporateService,
    entity_key: str,
    *,
    category: str | None = None,
    materiality: str | None = None,
    limit: int = 30,
    include_provisional: bool = False,
) -> dict[str, Any]:
    """Evaluate event-window market reactions and chart overlay markers using cached Part 1 bars."""
    ent = service.registry.require(entity_key)
    events, total_matching = service.store.query_events(
        entity_id=ent.entity_id,
        category=category,
        materiality=materiality,
        limit=max(1, min(limit * 3, 200)),
    )
    if not category and not materiality:
        # Prioritize exchange-timestamped material disclosures/actions/earnings (skip undated IR scrapes)
        important = [
            e
            for e in events
            if (e.primary_category in _HIGH_IMPORTANCE_CATEGORIES or e.materiality != "routine_administrative")
            and e.primary_category != "annual_report"
        ]
        if important:
            events = important[:limit]
        else:
            events = events[:limit]
    else:
        events = events[:limit]

    cal = get_trading_calendar("nse")
    entity_series: list[tuple[date, dict[str, Any]]] = []
    bench_sym = _benchmark_symbol_for(ent.industry)
    bench_series: list[tuple[date, dict[str, Any]]] = []

    market_disabled = not getattr(service, "allow_market_cache", True)
    if ent.market_symbol and events and not market_disabled:
        min_d = min(e.publication_timestamp_utc.date() for e in events) - timedelta(days=45)
        max_d = max(e.publication_timestamp_utc.date() for e in events) + timedelta(days=25)
        try:
            mkt = service.market_service
            if mkt is not None and mkt.store.exists():
                m_res = mkt.get_candles(
                    ent.market_symbol,
                    interval="1d",
                    start_utc=min_d,
                    end_utc=max_d,
                    limit=2000,
                    offline=True,
                )
                entity_series = _bars_by_local_date(m_res.get("candles") or [], cal.tz)
                b_res = mkt.get_candles(
                    bench_sym,
                    interval="1d",
                    start_utc=min_d,
                    end_utc=max_d,
                    limit=2000,
                    offline=True,
                )
                bench_series = _bars_by_local_date(b_res.get("candles") or [], cal.tz)
        except Exception:
            entity_series = []
            bench_series = []

    reactions = [
        compute_event_window_from_series(
            ev,
            symbol=ent.market_symbol,
            industry=ent.industry,
            entity_series=entity_series,
            benchmark_symbol=bench_sym,
            benchmark_series=bench_series,
            calendar_id="nse",
            allow_provisional=include_provisional,
        )
        for ev in events
    ]

    chart_markers = [
        {
            "event_id": r["event_id"],
            "time": r.get("t0_date_actual") or r["effective_session_date"],
            "category": r["primary_category"],
            "materiality": r["materiality"],
            "title": r["canonical_title"],
            "t0_return_pct": r["t0_return_pct"],
            "excess_t5_return_pct": r["excess_t5_return_pct"],
            "relative_volume_t0": r["relative_volume_t0"],
            "t0_is_provisional": r.get("t0_is_provisional", False),
            "price_status": r.get("price_status"),
        }
        for r in reactions
    ]

    with_data = [r for r in reactions if r["data_available"] and r["t0_return_pct"] is not None]
    avg_abs_t0 = (
        round(sum(abs(r["t0_return_pct"]) for r in with_data) / len(with_data), 3)
        if with_data
        else None
    )

    attr_note = (
        f"{_EVENT_ATTRIBUTION_NOTE} Local market price cache disabled (public mode or Market Watch disabled)."
        if market_disabled
        else _EVENT_ATTRIBUTION_NOTE
    )
    return {
        "entity_id": ent.entity_id,
        "display_name": ent.display_name,
        "market_symbol": ent.market_symbol,
        "benchmark_symbol": bench_sym,
        "market_data_enabled": not market_disabled,
        "total_events_matched": total_matching,
        "evaluated_count": len(reactions),
        "events_with_market_data": len(with_data),
        "avg_abs_t0_move_pct": avg_abs_t0,
        "attribution_note": attr_note,
        "reactions": reactions,
        "chart_markers": chart_markers,
    }
