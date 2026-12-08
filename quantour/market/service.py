"""Unified Market Intelligence service coordinating registry, storage, Yahoo client, streaming, quality, and analytics."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date, datetime, time as dt_time, timedelta, timezone
import math
import os
from pathlib import Path
import time
from typing import Any
import uuid

from quantour.market.analytics import (
    CrossInstrumentComparisonReport,
    InstrumentAnalyticsReport,
    analyze_instrument_candles,
    compare_instruments,
)
from quantour.market.calendar import (
    _INTRADAY_SECONDS,
    candle_period_end_utc,
    evaluate_market_session,
    expected_trading_dates,
    get_trading_calendar,
    trading_session_windows,
)
from quantour.market.models import (
    MARKET_INTERVALS,
    AcquisitionRunRecord,
    AdjustmentPolicy,
    MarketCandleRecord,
    MarketInterval,
    ProviderQuoteRecord,
    ProviderStatusRecord,
    QualityEventRecord,
)
from quantour.market.quality import validate_candles, validate_quote
from quantour.market.registry import InstrumentRegistry, InstrumentSpec, get_instrument_registry
from quantour.market.storage import MarketStore
from quantour.market.yahoo_client import (
    INTERVAL_DEFAULT_PERIOD,
    MarketStreamManager,
    YahooMarketClient,
    compute_quote_freshness,
)

DEFAULT_QUOTE_TTL_SECONDS = 120
DEFAULT_CANDLE_TTL_SECONDS = 120


def _run_id(prefix: str) -> str:
    return f"{prefix}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"


def _parse_candle_bound(
    raw: datetime | date | str | None,
    spec: InstrumentSpec,
    *,
    is_end: bool = False,
) -> datetime | None:
    """Parse ISO date or timestamp into UTC using exchange timezone for date-only bounds."""
    if raw is None:
        return None
    tz = get_trading_calendar(spec.trading_calendar).tz
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if len(text) == 10 and "T" not in text and " " not in text:
            d = date.fromisoformat(text)
            boundary_t = dt_time(23, 59, 59, 999999) if is_end else dt_time(0, 0, 0)
            return datetime.combine(d, boundary_t, tzinfo=tz).astimezone(timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    elif isinstance(raw, date) and not isinstance(raw, datetime):
        boundary_t = dt_time(23, 59, 59, 999999) if is_end else dt_time(0, 0, 0)
        return datetime.combine(raw, boundary_t, tzinfo=tz).astimezone(timezone.utc)
    else:
        parsed = raw

    if parsed.tzinfo is None:
        if is_end and parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0 and parsed.microsecond == 0:
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
        return parsed.replace(tzinfo=tz).astimezone(timezone.utc)
    return parsed.astimezone(timezone.utc)


def _closed_daily_dates(
    spec: InstrumentSpec,
    cov_start: datetime,
    eff_end: datetime,
) -> list[date]:
    cal = get_trading_calendar(spec.trading_calendar)
    tz = cal.tz
    eff_end_bound = MarketStore._effective_end_utc(eff_end)
    req_dates = expected_trading_dates(
        spec.trading_calendar,
        cov_start.astimezone(tz).date(),
        eff_end.astimezone(tz).date(),
    )
    return [
        d
        for d in req_dates
        if candle_period_end_utc(
            spec.trading_calendar,
            datetime.combine(d, dt_time(0, 0), tzinfo=tz).astimezone(timezone.utc),
            "1d",
        )
        <= eff_end_bound
    ]


def _completed_period_anchors(
    spec: InstrumentSpec,
    interval: MarketInterval,
    cov_start: datetime,
    eff_end: datetime,
) -> list[datetime]:
    """Return expected start UTC timestamps of `1wk`/`1mo` candles closing cleanly within `[cov_start, eff_end]`."""
    cal = get_trading_calendar(spec.trading_calendar)
    tz = cal.tz
    eff_end_bound = MarketStore._effective_end_utc(eff_end)
    s_d = cov_start.astimezone(tz).date()
    e_d = eff_end.astimezone(tz).date()
    out: list[datetime] = []
    if interval == "1mo":
        y, m = s_d.year, s_d.month
        while (y, m) <= (e_d.year, e_d.month):
            m_start = datetime.combine(date(y, m, 1), dt_time(0, 0), tzinfo=tz).astimezone(timezone.utc)
            if m_start >= cov_start and candle_period_end_utc(spec.trading_calendar, m_start, "1mo") <= eff_end_bound:
                out.append(m_start)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out

    cur_d = s_d - timedelta(days=s_d.weekday())
    end_mon = e_d - timedelta(days=e_d.weekday())
    while cur_d <= end_mon:
        w_start = datetime.combine(cur_d, dt_time(0, 0), tzinfo=tz).astimezone(timezone.utc)
        if w_start >= cov_start - timedelta(days=4) and candle_period_end_utc(spec.trading_calendar, w_start, "1wk") <= eff_end_bound:
            out.append(w_start)
        cur_d += timedelta(days=7)
    return out


def _detect_partial_range_coverage(
    spec: InstrumentSpec,
    interval: MarketInterval,
    timestamps_utc: list[datetime],
    start_dt: datetime | None,
    end_dt: datetime | None,
    now: datetime,
) -> str | None:
    """Return a coverage warning when stored bars only partially span a requested date range."""
    cal = get_trading_calendar(spec.trading_calendar)
    tz = cal.tz
    if start_dt is None and end_dt is None:
        if interval in _INTRADAY_SECONDS and timestamps_utc:
            step_sec = _INTRADAY_SECONDS[interval]
            step_min = step_sec / 60.0
            seen_dates = sorted({ts.astimezone(tz).date() for ts in timestamps_utc})[-30:]
            for cur_d in seen_dates:
                day_start = datetime.combine(cur_d, dt_time(0, 0), tzinfo=tz).astimezone(timezone.utc)
                day_end = min(now, datetime.combine(cur_d, dt_time(23, 59, 59, 999999), tzinfo=tz).astimezone(timezone.utc))
                windows = trading_session_windows(spec.trading_calendar, day_start, day_end)
                day_exp = sum(m for _, _, m in windows) / step_min
                if day_exp >= 30.0:
                    lo = bisect_left(timestamps_utc, day_start)
                    hi = bisect_right(timestamps_utc, day_end)
                    if (hi - lo) <= 3:
                        got_start = timestamps_utc[0].astimezone(tz).date().isoformat()
                        got_end = timestamps_utc[-1].astimezone(tz).date().isoformat()
                        return (
                            f"Partial historical coverage for {spec.symbol} ({interval}): stored {len(timestamps_utc)} bar(s) "
                            f"({got_start} to {got_end}) with incomplete session coverage on {cur_d.isoformat()}."
                        )
        return None
    eff_end = min(end_dt, now) if end_dt is not None else now
    if start_dt is not None and start_dt > eff_end:
        return None

    req_start_str = start_dt.astimezone(tz).date().isoformat() if start_dt else "earliest"
    req_end_str = eff_end.astimezone(tz).date().isoformat()
    cov_start = (
        start_dt
        if start_dt is not None
        else (
            datetime.combine(timestamps_utc[0].astimezone(tz).date(), dt_time(0, 0), tzinfo=tz).astimezone(timezone.utc)
            if timestamps_utc
            else None
        )
    )
    if cov_start is None:
        return None

    def _msg(n_bars: int, got_start: str, got_end: str) -> str:
        return (
            f"Partial historical coverage for {spec.symbol} ({interval}): stored {n_bars} bar(s) "
            f"({got_start} to {got_end}) vs requested range {req_start_str} to {req_end_str}."
        )

    if interval in _INTRADAY_SECONDS:
        step_sec = _INTRADAY_SECONDS[interval]
        step_min = step_sec / 60.0
        step_td = timedelta(seconds=step_sec)
        windows = trading_session_windows(spec.trading_calendar, cov_start, eff_end)
        total_active_mins = sum(m for _, _, m in windows)
        if not windows or total_active_mins <= 0.0:
            return None

        if not timestamps_utc:
            if start_dt is not None and total_active_mins >= max(step_min * 2.0, 30.0):
                return f"No candles available for {spec.symbol} ({interval}) across requested window {req_start_str} to {req_end_str}."
            return None

        first_ts = timestamps_utc[0]
        last_ts = timestamps_utc[-1]
        min_ratio = 0.15 if cal.is_24x5 else 0.25
        expected_total = total_active_mins / step_min
        density_incomplete = expected_total >= 4.0 and len(timestamps_utc) < max(2, math.ceil(expected_total * min_ratio))

        if not density_incomplete:
            for w0, w1, active_mins in windows:
                w_exp = active_mins / step_min
                if w_exp < 15.0:
                    continue
                lo = bisect_left(timestamps_utc, w0 - step_td)
                hi = bisect_right(timestamps_utc, w1 + timedelta(seconds=1))
                if (hi - lo) < max(2, math.ceil(w_exp * min_ratio)):
                    density_incomplete = True
                    break

        gap_slack_mins = 240.0 if cal.is_24x5 else max(60.0, step_min * 2.0)
        missed_head_mins = 0.0
        missed_tail_mins = 0.0
        if start_dt is not None:
            for w0, w1, _ in windows:
                if first_ts <= w0:
                    break
                missed_head_mins += (min(first_ts, w1) - w0).total_seconds() / 60.0
        if end_dt is not None:
            tail_cursor = last_ts + step_td
            for w0, w1, _ in windows:
                if w1 <= tail_cursor:
                    continue
                missed_tail_mins += (w1 - max(w0, tail_cursor)).total_seconds() / 60.0

        head_incomplete = start_dt is not None and missed_head_mins > gap_slack_mins
        tail_incomplete = end_dt is not None and missed_tail_mins > gap_slack_mins
        if head_incomplete or tail_incomplete or density_incomplete:
            return _msg(
                len(timestamps_utc),
                first_ts.astimezone(tz).date().isoformat(),
                last_ts.astimezone(tz).date().isoformat(),
            )
        return None

    if not timestamps_utc:
        if interval == "1d":
            closed_dates = _closed_daily_dates(spec, cov_start, eff_end)
            if start_dt is not None and (len(closed_dates) >= 2 or (eff_end - cov_start) >= timedelta(days=3)):
                return f"No candles available for {spec.symbol} ({interval}) across requested window {req_start_str} to {req_end_str}."
            return None
        if interval in ("1wk", "1mo"):
            completed = _completed_period_anchors(spec, interval, cov_start, eff_end)
            if start_dt is not None and len(completed) >= 2:
                return f"No candles available for {spec.symbol} ({interval}) across requested window {req_start_str} to {req_end_str}."
            return None
        if start_dt is not None and (eff_end - start_dt) >= timedelta(days=3):
            return f"No candles available for {spec.symbol} ({interval}) across requested window {req_start_str} to {req_end_str}."
        return None

    first_ts = timestamps_utc[0]
    last_ts = timestamps_utc[-1]
    if interval == "1d":
        bar_dates = {ts.astimezone(tz).date() for ts in timestamps_utc}
        closed_dates = _closed_daily_dates(spec, cov_start, eff_end)
        first_d = first_ts.astimezone(tz).date()
        last_d = last_ts.astimezone(tz).date()
        missed_head_days = sum(1 for d in closed_dates if d < first_d)
        missed_tail_days = sum(1 for d in closed_dates if d > last_d)
        interior_gap = False
        if len(bar_dates) >= 2 and len(closed_dates) >= 4:
            sorted_bar_dates = sorted(bar_dates)
            for d_a, d_b in zip(sorted_bar_dates, sorted_bar_dates[1:]):
                if d_b > d_a + timedelta(days=1):
                    missed_mid = sum(1 for d in closed_dates if d_a < d < d_b)
                    if missed_mid >= 3:
                        interior_gap = True
                        break
        head_incomplete = start_dt is not None and missed_head_days >= 3
        tail_incomplete = end_dt is not None and missed_tail_days >= 3
        density_incomplete = (
            (
                start_dt is not None
                and len(closed_dates) >= 3
                and len(bar_dates) < max(2, math.ceil(len(closed_dates) * 0.65))
            )
            or interior_gap
        )
    else:
        completed = _completed_period_anchors(spec, interval, cov_start, eff_end)
        head_tol = timedelta(days=10)
        head_anchor = completed[0] if (interval == "1mo" and completed) else cov_start
        tail_tol = timedelta(days=10)
        head_incomplete = start_dt is not None and (first_ts - head_anchor) > head_tol
        tail_incomplete = end_dt is not None and bool(completed) and (completed[-1] - last_ts) > tail_tol
        min_expected = len(completed)
        density_incomplete = (
            start_dt is not None
            and min_expected >= 4
            and len(timestamps_utc) < max(2, int(min_expected * (0.65 if interval == "1mo" else 0.5)))
        )

    if head_incomplete or tail_incomplete or density_incomplete:
        return _msg(
            len(timestamps_utc),
            first_ts.astimezone(tz).date().isoformat(),
            last_ts.astimezone(tz).date().isoformat(),
        )
    return None


class MarketService:
    """High-level Market Intelligence engine for local API, Web, Terminal, MCP, CLI, and AI Analyst."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        read_only: bool = False,
        registry: InstrumentRegistry | None = None,
        store: MarketStore | None = None,
        client: YahooMarketClient | None = None,
        stream_manager: MarketStreamManager | None = None,
        quote_ttl_seconds: int = DEFAULT_QUOTE_TTL_SECONDS,
        candle_ttl_seconds: int = DEFAULT_CANDLE_TTL_SECONDS,
    ) -> None:
        self.registry = registry or get_instrument_registry()
        self.store = store or MarketStore(db_path=db_path, read_only=read_only)
        self.client = client or YahooMarketClient(registry=self.registry)
        self.read_only = read_only
        self.quote_ttl_seconds = quote_ttl_seconds
        self.candle_ttl_seconds = candle_ttl_seconds
        self.stream = stream_manager or MarketStreamManager(
            registry=self.registry,
            on_ticks_flush=self._flush_stream_payload if not read_only else None,
        )
        self._rate_limit_until_monotonic: float = 0.0
        self._last_error: str | None = None

    def _flush_stream_payload(self, ticks: list[Any], provisional_bars: list[MarketCandleRecord]) -> None:
        if self.read_only:
            return
        if ticks:
            self.store.insert_ticks(ticks)
        if provisional_bars:
            self.store.upsert_candles(provisional_bars)

    def ensure_initialized(self) -> None:
        if not self.read_only and not self.store.exists():
            self.store.initialize(self.registry)
        elif not self.read_only:
            statuses = self.store.storage_counts()
            if statuses.get("instruments", 0) == 0:
                self.store.sync_instruments(self.registry)

    def _overlay_live_tick(self, quote: ProviderQuoteRecord, now: datetime) -> ProviderQuoteRecord:
        spec = self.registry.require(quote.symbol)
        tick = self.stream.fresh_tick_for(spec.symbol, now_utc=now)
        if tick is None:
            freshness, age, session_state = compute_quote_freshness(
                spec,
                market_time_utc=quote.market_time_utc,
                acquired_at_utc=quote.acquired_at_utc,
                price_source=quote.price_source,
                provider_market_state=quote.provider_market_state,
                delayed_minutes=quote.exchange_data_delayed_by,
                now_utc=now,
            )
            return quote.model_copy(
                update={
                    "freshness_state": freshness,
                    "data_age_seconds": round(age, 2) if age is not None else None,
                    "session_state": session_state,
                }
            )
        calc_change = quote.calculated_change
        calc_pct = quote.calculated_change_pct
        if quote.previous_close not in (None, 0.0):
            calc_change = round(tick.price - quote.previous_close, 6)
            calc_pct = round(((tick.price - quote.previous_close) / quote.previous_close) * 100.0, 6)
        freshness, age, session_state = compute_quote_freshness(
            spec,
            market_time_utc=tick.timestamp_utc,
            acquired_at_utc=now,
            price_source="stream_tick",
            provider_market_state=quote.provider_market_state,
            delayed_minutes=0,
            now_utc=now,
        )
        return quote.model_copy(
            update={
                "price": tick.price,
                "change": tick.change if tick.change is not None else quote.change,
                "change_pct": tick.change_pct if tick.change_pct is not None else quote.change_pct,
                "calculated_change": calc_change,
                "calculated_change_pct": calc_pct,
                "volume": tick.day_volume if tick.day_volume is not None else quote.volume,
                "market_time_utc": tick.timestamp_utc,
                "freshness_state": freshness,
                "data_age_seconds": round(age, 2) if age is not None else None,
                "session_state": session_state,
                "price_source": "stream_tick",
                "provider_status": "ok",
            }
        )

    def _quote_from_candle_fallback(self, spec: InstrumentSpec, now: datetime) -> ProviderQuoteRecord:
        candles = self.store.get_candles(spec.symbol, "1d", limit=2) if self.store.exists() else []
        if not candles:
            candles = self.store.get_candles(spec.symbol, "5m", limit=2) if self.store.exists() else []
        session = evaluate_market_session(spec.trading_calendar, now_utc=now)
        if not candles:
            return ProviderQuoteRecord(
                instrument_id=spec.instrument_id,
                symbol=spec.symbol,
                display_name=spec.display_name,
                instrument_type=spec.instrument_type,
                group=spec.group,
                exchange=spec.exchange,
                currency=spec.currency,
                exchange_timezone=spec.exchange_timezone,
                session_state=session.state,
                freshness_state="unavailable",
                price_source="unavailable",
                provider_status="unavailable",
                data_source=spec.data_source,
            )
        last_bar = candles[-1]
        prev_close = candles[-2].close if len(candles) >= 2 else None
        chg = round(last_bar.close - prev_close, 6) if prev_close not in (None, 0.0) else None
        pct = round(((last_bar.close - prev_close) / prev_close) * 100.0, 6) if prev_close not in (None, 0.0) else None
        freshness, age, session_state = compute_quote_freshness(
            spec,
            market_time_utc=last_bar.timestamp_utc,
            acquired_at_utc=last_bar.acquired_at_utc,
            price_source="last_candle",
            now_utc=now,
        )
        return ProviderQuoteRecord(
            instrument_id=spec.instrument_id,
            symbol=spec.symbol,
            display_name=spec.display_name,
            instrument_type=spec.instrument_type,
            group=spec.group,
            exchange=spec.exchange,
            currency=spec.currency,
            exchange_timezone=spec.exchange_timezone,
            session_state=session_state,
            price=last_bar.close,
            previous_close=prev_close,
            open=last_bar.open,
            day_high=last_bar.high,
            day_low=last_bar.low,
            calculated_change=chg,
            calculated_change_pct=pct,
            volume=last_bar.volume,
            market_time_utc=last_bar.timestamp_utc,
            market_time_exchange=last_bar.timestamp_exchange,
            acquired_at_utc=last_bar.acquired_at_utc,
            data_age_seconds=round(age, 2) if age is not None else None,
            freshness_state=freshness,
            price_source="last_candle",
            provider_status="cached",
            data_source=spec.data_source,
        )

    def get_watchlist_symbols(self, watchlist_id: str = "default") -> list[str]:
        stored = self.store.get_watchlist(watchlist_id) if self.store.exists() else []
        valid = [s for s in stored if self.registry.get(s) is not None]
        if valid:
            return valid
        return self.registry.symbols(default_watchlist_only=True)

    def update_watchlist(self, symbols: list[str], *, watchlist_id: str = "default") -> list[str]:
        if self.read_only:
            raise PermissionError("Cannot update watchlist on a read-only MarketService.")
        resolved = [self.registry.require(s).symbol for s in symbols]
        if not resolved:
            raise ValueError("Watchlist must contain at least one verified instrument symbol.")
        self.ensure_initialized()
        return self.store.save_watchlist(resolved, watchlist_id=watchlist_id)

    def list_instruments(
        self,
        *,
        group: str | None = None,
        instrument_type: str | None = None,
        exchange: str | None = None,
        industry: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        specs = self.registry.all(
            group=group,
            instrument_type=instrument_type,
            exchange=exchange,
            industry=industry,
            search=search,
        )
        watchlist_set = set(self.get_watchlist_symbols())
        quotes = self.store.get_latest_quotes([s.symbol for s in specs]) if self.store.exists() else {}
        statuses = self.store.get_provider_statuses() if self.store.exists() else []
        bars_by_sym: dict[str, dict[str, int]] = {}
        for st in statuses:
            if st.interval != "__quote__":
                bars_by_sym.setdefault(st.symbol, {})[st.interval] = st.bar_count

        rows: list[dict[str, Any]] = []
        for spec in specs:
            session = evaluate_market_session(spec.trading_calendar, now_utc=now)
            quote = quotes.get(spec.symbol)
            if quote is not None:
                quote = self._overlay_live_tick(quote, now)
            rows.append(
                {
                    **spec.model_dump(),
                    "in_watchlist": spec.symbol in watchlist_set,
                    "session": {
                        "state": session.state,
                        "is_open": session.is_open,
                        "as_of_exchange_time": session.as_of_exchange_time,
                        "reason": session.reason,
                    },
                    "stored_bar_counts": bars_by_sym.get(spec.symbol, {}),
                    "latest_price": quote.price if quote else None,
                    "latest_change_pct": (quote.change_pct if quote and quote.change_pct is not None else quote.calculated_change_pct) if quote else None,
                    "freshness_state": quote.freshness_state if quote else "unavailable",
                    "fundamental_coverage_available": spec.related_company_id is not None,
                }
            )
        return rows

    def refresh_quotes(
        self,
        symbols: list[str] | None = None,
        *,
        force: bool = False,
        offline: bool = False,
    ) -> dict[str, Any]:
        """Refresh batch quotes cleanly, checking TTL and backoff limits."""
        now = datetime.now(timezone.utc)
        started = now
        specs = [self.registry.require(s) for s in symbols] if symbols else [
            self.registry.require(s) for s in self.get_watchlist_symbols()
        ]
        target_symbols = [s.symbol for s in specs]
        cached_map = self.store.get_latest_quotes(target_symbols) if self.store.exists() else {}

        to_fetch: list[str] = []
        for sym in target_symbols:
            existing = cached_map.get(sym)
            if offline:
                continue
            if not force and existing is not None and existing.acquired_at_utc is not None:
                if (now - existing.acquired_at_utc).total_seconds() < self.quote_ttl_seconds:
                    continue
            to_fetch.append(sym)

        paused = time.monotonic() < self._rate_limit_until_monotonic
        fetched_count = 0
        quality_count = 0
        errors: dict[str, str] = {}
        rate_limited = False

        if to_fetch and not offline and not paused and not self.read_only:
            self.ensure_initialized()
            fetched, errors, rate_limited = self.client.fetch_quotes_batch(to_fetch)
            if rate_limited:
                self._rate_limit_until_monotonic = time.monotonic() + 120.0
                self._last_error = "Yahoo Finance rate limit triggered; serving cached data."
            if fetched:
                q_events: list[QualityEventRecord] = []
                for sym, q in fetched.items():
                    q_events.extend(validate_quote(self.registry.require(sym), q, now_utc=now))
                fetched_count = self.store.upsert_quotes(list(fetched.values()))
                if q_events:
                    quality_count = self.store.record_quality_events(q_events)
                cached_map.update(fetched)
            for sym, msg in errors.items():
                self.store.record_provider_error(
                    self.registry.require(sym),
                    "__quote__",
                    msg,
                    backoff_until_utc=(now + timedelta(seconds=120)) if rate_limited else None,
                )
            self.store.record_acquisition_run(
                AcquisitionRunRecord(
                    run_id=_run_id("quote"),
                    operation="quote_refresh",
                    symbols=to_fetch,
                    intervals=["__quote__"],
                    status="rate_limited" if rate_limited else ("partial" if errors else "ok"),
                    quotes_written=fetched_count,
                    quality_events=quality_count,
                    started_at_utc=started,
                    finished_at_utc=datetime.now(timezone.utc),
                    error_message="; ".join(f"{k}:{v}" for k, v in errors.items()) or None,
                )
            )

        out_quotes: list[ProviderQuoteRecord] = []
        for spec in specs:
            q = cached_map.get(spec.symbol)
            if q is None:
                q = self._quote_from_candle_fallback(spec, now)
            else:
                if q.symbol in errors:
                    q = q.model_copy(update={"provider_status": "stale"})
                elif not offline and q.symbol not in to_fetch and q.price_source == "yahoo_quote":
                    q = q.model_copy(update={"provider_status": "cached"})
                q = self._overlay_live_tick(q, now)
            out_quotes.append(q)

        return {
            "quotes": out_quotes,
            "fetched_count": fetched_count,
            "quality_events": quality_count,
            "rate_limited": rate_limited or paused,
            "errors": errors,
        }

    def backfill_history(
        self,
        symbols: list[str] | None = None,
        *,
        intervals: list[MarketInterval] = ("1d",),
        period: str | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        incremental: bool = True,
        offline: bool = False,
        export_parquet: bool = False,
    ) -> dict[str, Any]:
        """Acquire and validate historical OHLCV bars into local storage with incremental support."""
        if offline:
            raise ValueError("Cannot backfill from Yahoo while offline=True.")
        if self.read_only:
            raise PermissionError("Cannot backfill into a read-only MarketService.")
        if time.monotonic() < self._rate_limit_until_monotonic:
            raise RuntimeError("Yahoo acquisition temporarily paused due to rate limits.")

        self.ensure_initialized()
        now = datetime.now(timezone.utc)
        started = now
        specs = [self.registry.require(s) for s in (symbols or self.get_watchlist_symbols())]
        if isinstance(intervals, str):
            intervals = [intervals]  # type: ignore[list-item]
        expanded_intervals: list[MarketInterval] = (
            list(MARKET_INTERVALS)
            if "all" in intervals  # type: ignore[operator]
            else list(dict.fromkeys(intervals))
        )
        statuses = {(st.symbol, st.interval): st for st in self.store.get_provider_statuses()}

        total_bars = 0
        total_quality = 0
        per_interval: dict[str, dict[str, Any]] = {}
        all_errors: dict[str, str] = {}
        any_rate_limit = False

        for iv in expanded_intervals:
            if iv not in INTERVAL_DEFAULT_PERIOD:
                raise ValueError(f"Unsupported interval: {iv}")

            # Split symbols needing full window vs incremental delta when incremental=True
            full_syms: list[str] = []
            inc_batches: list[tuple[datetime, list[str]]] = []
            for spec in specs:
                st = statuses.get((spec.symbol, iv))
                if incremental and start_utc is None and period is None and st and st.latest_bar_utc:
                    overlap = timedelta(days=3) if iv in ("1d", "1wk", "1mo") else timedelta(hours=12)
                    inc_start = st.latest_bar_utc - overlap
                    # Keep 1m strictly within 7-day Yahoo lookback bound
                    if iv == "1m":
                        floor_7d = now - timedelta(days=6, hours=20)
                        if inc_start < floor_7d:
                            inc_start = floor_7d
                    inc_batches.append((inc_start, [spec.symbol]))
                else:
                    full_syms.append(spec.symbol)

            iv_bars = 0
            iv_events = 0

            async_batches: list[tuple[list[str], datetime | None]] = []
            # Chunk full batch by 10 tickers to stay fast & gentle on Yahoo endpoints
            for i in range(0, len(full_syms), 10):
                async_batches.append((full_syms[i : i + 10], start_utc))
            # Merge similar incremental dates
            for inc_dt, syms in inc_batches:
                async_batches.append((syms, inc_dt))

            for batch_syms, batch_start in async_batches:
                dl = self.client.fetch_candles_batch(
                    batch_syms,
                    interval=iv,
                    period=period if batch_start is None else None,
                    start_utc=batch_start,
                    end_utc=end_utc,
                    adjustment_policy="raw_unadjusted",
                )
                if dl.rate_limited:
                    any_rate_limit = True
                    self._rate_limit_until_monotonic = time.monotonic() + 120.0
                for sym, err in dl.errors_by_symbol.items():
                    all_errors[f"{sym}:{iv}"] = err
                    self.store.record_provider_error(
                        self.registry.require(sym),
                        iv,
                        err,
                        backoff_until_utc=(now + timedelta(seconds=120)) if dl.rate_limited else None,
                    )
                accepted_all: list[MarketCandleRecord] = []
                events_all: list[QualityEventRecord] = []
                for sym, bars in dl.candles_by_symbol.items():
                    spec = self.registry.require(sym)
                    valid_bars, q_ev = validate_candles(spec, iv, bars, now_utc=now)
                    accepted_all.extend(valid_bars)
                    events_all.extend(q_ev)
                if accepted_all:
                    iv_bars += self.store.upsert_candles(accepted_all)
                if events_all:
                    iv_events += self.store.record_quality_events(events_all)
                if any_rate_limit:
                    break

            total_bars += iv_bars
            total_quality += iv_events
            per_interval[iv] = {"bars_written": iv_bars, "quality_events": iv_events}
            if any_rate_limit:
                break

        parquet_info = self.store.export_parquet() if export_parquet and not self.read_only else {}
        status = "rate_limited" if any_rate_limit else ("partial" if all_errors else "ok")
        run = AcquisitionRunRecord(
            run_id=_run_id("backfill"),
            operation="history_backfill",
            symbols=[s.symbol for s in specs],
            intervals=list(expanded_intervals),
            status=status,
            bars_written=total_bars,
            quality_events=total_quality,
            started_at_utc=started,
            finished_at_utc=datetime.now(timezone.utc),
            error_message="; ".join(f"{k}:{v}" for k, v in list(all_errors.items())[:10]) or None,
        )
        self.store.record_acquisition_run(run)
        return {
            "status": status,
            "bars_written": total_bars,
            "quality_events": total_quality,
            "per_interval": per_interval,
            "errors": all_errors,
            "parquet_exports": parquet_info,
            "run_id": run.run_id,
        }

    def _coverage_timestamps_with_provisional(
        self,
        spec: InstrumentSpec,
        interval: MarketInterval,
        start_dt: datetime | None,
        end_dt: datetime | None,
        include_provisional: bool,
    ) -> list[datetime]:
        """Collect all stored distinct timestamps in `[start_dt, end_dt]` (unaffected by `limit`)."""
        cov_ts = (
            self.store.get_candle_timestamps(
                spec.symbol,
                interval,
                start_utc=start_dt,
                end_utc=end_dt,
                include_provisional=include_provisional,
            )
            if self.store.exists()
            else []
        )
        if include_provisional and interval in ("1m", "5m"):
            prov = self.stream.provisional_bars.get((spec.symbol, interval))
            if prov is not None:
                in_start = start_dt is None or prov.timestamp_utc >= start_dt
                in_end = end_dt is None or (
                    prov.timestamp_utc <= MarketStore._effective_end_utc(end_dt)
                    and candle_period_end_utc(spec.trading_calendar, prov.timestamp_utc, interval)
                    <= MarketStore._effective_end_utc(end_dt)
                )
                if in_start and in_end and (not cov_ts or prov.timestamp_utc > cov_ts[-1]):
                    cov_ts.append(prov.timestamp_utc)
        return cov_ts

    def get_candles(
        self,
        symbol: str,
        *,
        interval: MarketInterval = "1d",
        start_utc: datetime | date | str | None = None,
        end_utc: datetime | date | str | None = None,
        limit: int = 500,
        include_provisional: bool = True,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        refresh: bool = False,
        offline: bool = False,
    ) -> dict[str, Any]:
        spec = self.registry.require(symbol)
        start_dt = _parse_candle_bound(start_utc, spec, is_end=False)
        end_dt = _parse_candle_bound(end_utc, spec, is_end=True)
        if start_dt is not None and end_dt is not None and start_dt > end_dt:
            raise ValueError("start date/timestamp must not be after end date/timestamp.")
        now = datetime.now(timezone.utc)
        bars = self.store.get_candles(
            spec.symbol,
            interval,
            start_utc=start_dt,
            end_utc=end_dt,
            limit=limit,
            include_provisional=include_provisional,
            adjustment_policy=adjustment_policy,
        ) if self.store.exists() else []
        needs_cov = start_dt is not None or end_dt is not None or interval in _INTRADAY_SECONDS
        cov_timestamps = (
            self._coverage_timestamps_with_provisional(spec, interval, start_dt, end_dt, include_provisional)
            if needs_cov
            else []
        )

        statuses = {
            st.interval: st for st in (self.store.get_provider_statuses(spec.symbol) if self.store.exists() else [])
        }
        iv_status = statuses.get(interval)
        stale = (
            iv_status is None
            or iv_status.last_refresh_utc is None
            or (now - iv_status.last_refresh_utc).total_seconds() >= self.candle_ttl_seconds
        )
        partial_before = _detect_partial_range_coverage(spec, interval, cov_timestamps, start_dt, end_dt, now)
        source_status = "cached"
        warning: str | None = None
        provider_wrote = False

        if not offline and not self.read_only and (not bars or refresh or partial_before is not None or stale):
            if time.monotonic() < self._rate_limit_until_monotonic:
                warning = "Yahoo rate limit cooldown active; showing stored candles."
                source_status = "stale" if bars else "cached"
            else:
                self.ensure_initialized()
                dl = self.client.fetch_candles_batch(
                    [spec.symbol],
                    interval=interval,
                    period=INTERVAL_DEFAULT_PERIOD[interval] if start_dt is None else None,
                    start_utc=start_dt,
                    end_utc=end_dt,
                    adjustment_policy="raw_unadjusted",
                )
                if dl.rate_limited:
                    self._rate_limit_until_monotonic = time.monotonic() + 120.0
                    warning = "Yahoo rate limit encountered; serving stored candles."
                    source_status = "stale" if bars else "unavailable"
                elif spec.symbol in dl.errors_by_symbol:
                    warning = dl.errors_by_symbol[spec.symbol]
                    self.store.record_provider_error(spec, interval, warning)
                    source_status = "stale" if bars else "unavailable"
                else:
                    raw_bars = dl.candles_by_symbol.get(spec.symbol, [])
                    valid_bars, q_ev = validate_candles(spec, interval, raw_bars, now_utc=now)
                    if valid_bars:
                        self.store.upsert_candles(valid_bars)
                        provider_wrote = True
                        source_status = "ok"
                    else:
                        source_status = "cached" if bars else "unavailable"
                    if q_ev:
                        self.store.record_quality_events(q_ev)
                    bars = self.store.get_candles(
                        spec.symbol,
                        interval,
                        start_utc=start_dt,
                        end_utc=end_dt,
                        limit=limit,
                        include_provisional=include_provisional,
                        adjustment_policy=adjustment_policy,
                    )
        elif bars:
            source_status = "cached"
        else:
            source_status = "unavailable"

        # Overlay in-memory provisional streaming candle ONLY when inside requested [start_dt, end_dt] bounds
        if include_provisional and interval in ("1m", "5m"):
            prov = self.stream.provisional_bars.get((spec.symbol, interval))
            if prov is not None:
                in_start = start_dt is None or prov.timestamp_utc >= start_dt
                in_end = end_dt is None or (
                    prov.timestamp_utc <= MarketStore._effective_end_utc(end_dt)
                    and candle_period_end_utc(spec.trading_calendar, prov.timestamp_utc, interval)
                    <= MarketStore._effective_end_utc(end_dt)
                )
                if in_start and in_end and (not bars or prov.timestamp_utc > bars[-1].timestamp_utc):
                    bars = [*bars, prov]
                    bars = bars[-limit:]

        if provider_wrote and needs_cov:
            cov_timestamps = self._coverage_timestamps_with_provisional(spec, interval, start_dt, end_dt, include_provisional)
        partial_after = _detect_partial_range_coverage(spec, interval, cov_timestamps, start_dt, end_dt, now)
        if partial_after is not None:
            warning = f"{warning} {partial_after}".strip() if warning else partial_after
            if source_status in ("ok", "cached"):
                source_status = "partial"

        return {
            "instrument": spec.model_dump(),
            "interval": interval,
            "adjustment_policy": adjustment_policy,
            "status": source_status,
            "bar_count": len(bars),
            "provisional_included": any(b.is_provisional for b in bars),
            "candles": bars,
            "warning": warning,
        }

    def get_indicators(
        self,
        symbol: str,
        *,
        interval: MarketInterval = "1d",
        start_utc: datetime | date | str | None = None,
        end_utc: datetime | date | str | None = None,
        limit: int = 500,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        include_series: bool = True,
        refresh: bool = False,
        offline: bool = False,
    ) -> InstrumentAnalyticsReport:
        spec = self.registry.require(symbol)
        data = self.get_candles(
            spec.symbol,
            interval=interval,
            start_utc=start_utc,
            end_utc=end_utc,
            limit=limit,
            include_provisional=False,
            adjustment_policy=adjustment_policy,
            refresh=refresh,
            offline=offline,
        )
        max_pts = min(limit, 5000) if (start_utc is not None or end_utc is not None) else min(limit, 360)
        return analyze_instrument_candles(
            spec,
            data["candles"],
            interval=interval,
            adjustment_policy=adjustment_policy,
            max_series_points=max_pts,
            include_series=include_series,
        )

    def compare(
        self,
        symbols: list[str],
        *,
        interval: MarketInterval = "1d",
        benchmark_symbol: str | None = "^NSEI",
        start_utc: datetime | date | str | None = None,
        end_utc: datetime | date | str | None = None,
        corr_window: int = 30,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
        limit: int = 500,
        refresh: bool = False,
        offline: bool = False,
    ) -> CrossInstrumentComparisonReport:
        resolved_specs: dict[str, InstrumentSpec] = {}
        for s in symbols:
            spec = self.registry.require(s)
            resolved_specs[spec.symbol] = spec
        if benchmark_symbol:
            bspec = self.registry.require(benchmark_symbol)
            resolved_specs[bspec.symbol] = bspec
            bench = bspec.symbol
        else:
            bench = None

        series: dict[str, list[MarketCandleRecord]] = {}
        for sym in resolved_specs:
            res = self.get_candles(
                sym,
                interval=interval,
                start_utc=start_utc,
                end_utc=end_utc,
                limit=limit,
                include_provisional=False,
                adjustment_policy=adjustment_policy,
                refresh=refresh,
                offline=offline,
            )
            series[sym] = res["candles"]

        return compare_instruments(
            series,
            resolved_specs,
            interval=interval,
            adjustment_policy=adjustment_policy,
            benchmark_symbol=bench,
            corr_window=corr_window,
        )

    def overview(
        self,
        *,
        refresh: bool = False,
        offline: bool = False,
        group: str | None = None,
    ) -> dict[str, Any]:
        specs = self.registry.all(group=group)
        symbols = [s.symbol for s in specs]
        quote_res = self.refresh_quotes(symbols, force=refresh, offline=offline)
        quotes_by_sym = {q.symbol: q for q in quote_res["quotes"]}

        # Enrich with cached 1D return analytics when daily bars exist
        items: list[dict[str, Any]] = []
        for spec in specs:
            q = quotes_by_sym[spec.symbol]
            d_bars = self.store.get_candles(spec.symbol, "1d", limit=260) if self.store.exists() else []
            ret_1w = None
            ret_1m = None
            vol_20 = None
            if len(d_bars) >= 6:
                rep = analyze_instrument_candles(spec, d_bars, interval="1d", include_series=False)
                ret_1w = rep.returns.get("1w").return_pct if "1w" in rep.returns else None
                ret_1m = rep.returns.get("1m").return_pct if "1m" in rep.returns else None
                vol_20 = rep.volatility.realized_volatility_20_ann_pct
            items.append(
                {
                    "instrument": spec.model_dump(),
                    "quote": q.model_dump(mode="json"),
                    "return_1w_pct": ret_1w,
                    "return_1m_pct": ret_1m,
                    "volatility_20d_ann_pct": vol_20,
                    "daily_bars_cached": len(d_bars),
                }
            )

        return {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "instrument_count": len(items),
            "watchlist_symbols": self.get_watchlist_symbols(),
            "rate_limited": quote_res["rate_limited"],
            "errors": quote_res["errors"],
            "stream_status": self.stream.snapshot_status(),
            "items": items,
            "fundamental_separation_note": (
                "Market prices and market metadata come from Yahoo Finance in local mode only "
                "and remain strictly separated from Quantour's 914 audited fundamental observations."
            ),
        }

    def status(self) -> dict[str, Any]:
        counts = self.store.storage_counts()
        db_size = self.store.db_path.stat().st_size if self.store.exists() else 0
        statuses = self.store.get_provider_statuses() if self.store.exists() else []
        runs = self.store.get_recent_runs(limit=15) if self.store.exists() else []
        return {
            "read_only": self.read_only,
            "storage_ready": self.store.exists(),
            "db_name": self.store.db_path.name,
            "db_size_bytes": db_size,
            "counts": counts,
            "registry_instrument_count": len(self.registry.all()),
            "watchlist_symbols": self.get_watchlist_symbols(),
            "rate_limit_active": time.monotonic() < self._rate_limit_until_monotonic,
            "last_error": self._last_error,
            "stream": self.stream.snapshot_status(),
            "coverage": [st.model_dump(mode="json") for st in statuses],
            "recent_runs": [r.model_dump(mode="json") for r in runs],
        }

    def quality(
        self,
        *,
        symbol: str | None = None,
        interval: str | None = None,
        severity: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        if symbol:
            symbol = self.registry.require(symbol).symbol
        events = self.store.get_quality_events(symbol=symbol, interval=interval, severity=severity, limit=limit)
        by_sev: dict[str, int] = {}
        by_type: dict[str, int] = {}
        for ev in events:
            by_sev[ev.severity] = by_sev.get(ev.severity, 0) + 1
            by_type[ev.event_type] = by_type.get(ev.event_type, 0) + 1
        return {
            "total": len(events),
            "by_severity": by_sev,
            "by_event_type": by_type,
            "events": [e.model_dump(mode="json") for e in events],
        }

    def snapshot(
        self,
        symbol: str = "JPL.NS",
        interval: MarketInterval = "5m",
        *,
        offline: bool = False,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Rich single-instrument snapshot preserving legacy `/local/market` fields cleanly."""
        spec = self.registry.require(symbol)
        candle_res = self.get_candles(
            spec.symbol,
            interval=interval,
            limit=240,
            include_provisional=True,
            refresh=refresh,
            offline=offline,
        )
        quote_res = self.refresh_quotes([spec.symbol], force=refresh, offline=offline)
        quote: ProviderQuoteRecord = quote_res["quotes"][0]
        analytics = analyze_instrument_candles(
            spec,
            candle_res["candles"],
            interval=interval,
            include_series=False,
        )
        return {
            "symbol": spec.symbol,
            "name": spec.display_name,
            "group": spec.group,
            "currency": quote.currency or spec.currency,
            "interval": interval,
            "fetched_at": (quote.acquired_at_utc or datetime.now(timezone.utc)).isoformat(),
            "quote_status": "live" if quote.freshness_state == "streaming" else quote.provider_status,
            "freshness_state": quote.freshness_state,
            "session_state": quote.session_state,
            "candles_status": candle_res["status"],
            "stream_status": self.stream.state,
            "quote": {
                "price": quote.price,
                "previous_close": quote.previous_close,
                "open": quote.open,
                "day_high": quote.day_high,
                "day_low": quote.day_low,
                "change": quote.change if quote.change is not None else quote.calculated_change,
                "change_percent": quote.change_pct if quote.change_pct is not None else quote.calculated_change_pct,
                "volume": quote.volume,
                "average_volume": quote.average_volume,
                "market_cap": quote.market_cap,
                "fifty_two_week_high": quote.fifty_two_week_high,
                "fifty_two_week_low": quote.fifty_two_week_low,
                "bid": quote.bid,
                "ask": quote.ask,
                "trailing_pe": quote.trailing_pe,
                "forward_pe": quote.forward_pe,
                "price_to_book": quote.price_to_book,
                "beta": quote.beta,
                "dividend_yield": quote.dividend_yield,
                "market_time": quote.market_time_utc.isoformat() if quote.market_time_utc else None,
                "market_state": quote.provider_market_state or quote.session_state,
                "source": quote.price_source,
            },
            "bars": [
                {
                    "time": b.timestamp_utc.isoformat(),
                    "timestamp_exchange": b.timestamp_exchange,
                    "open": b.open,
                    "high": b.high,
                    "low": b.low,
                    "close": b.close,
                    "volume": b.volume,
                    "is_provisional": b.is_provisional,
                }
                for b in candle_res["candles"]
            ],
            "analytics_summary": {
                "rsi_14": analytics.latest_indicators.rsi_14,
                "sma_20": analytics.latest_indicators.sma_20,
                "sma_50": analytics.latest_indicators.sma_50,
                "macd_histogram": analytics.latest_indicators.macd_histogram,
                "candle_vwap_approx": analytics.volume_analytics.candle_vwap_approx,
                "max_drawdown_pct": analytics.volatility.max_drawdown_pct,
            },
            "watchlist": [
                {"symbol": s.symbol, "name": s.display_name, "group": s.group}
                for s in self.registry.all()
            ],
            "instrument": spec.model_dump(),
            "warning": candle_res["warning"] or (quote_res["errors"].get(spec.symbol)),
            "source_url": f"https://finance.yahoo.com/quote/{spec.symbol}",
        }

    async def start_stream(self, symbols: list[str] | None = None, *, force_even_if_closed: bool = False) -> dict[str, Any]:
        if self.read_only:
            raise PermissionError("Cannot run background WebSocket writes in read-only mode.")
        self.ensure_initialized()
        return await self.stream.start(symbols, force_even_if_closed=force_even_if_closed)

    async def close(self) -> None:
        await self.stream.stop()
