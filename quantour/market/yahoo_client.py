"""Yahoo Finance market client: batched quotes, multi-interval OHLCV, and resilient WS streaming."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import math
import random
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

from quantour.market.calendar import (
    evaluate_market_session,
    get_trading_calendar,
    is_candle_period_closed,
)
from quantour.market.models import (
    AdjustmentPolicy,
    FreshnessState,
    MarketCandleRecord,
    MarketInterval,
    MarketTickRecord,
    ProviderQuoteRecord,
    StreamHealthState,
)
from quantour.market.quality import should_accept_tick
from quantour.market.registry import InstrumentRegistry, InstrumentSpec, get_instrument_registry
from quantour.providers.cache import ProviderCache, ProviderError

logger = logging.getLogger("quantour.market.yahoo")

# Verified against yfinance 1.8.0 live responses (2026-12-08)
INTERVAL_DEFAULT_PERIOD: dict[MarketInterval, str] = {
    "1m": "7d",
    "2m": "60d",
    "5m": "60d",
    "15m": "60d",
    "30m": "60d",
    "1h": "730d",
    "1d": "5y",
    "1wk": "max",
    "1mo": "max",
}

INTERVAL_MAX_PERIOD: dict[MarketInterval, str] = {
    "1m": "7d",
    "2m": "60d",
    "5m": "60d",
    "15m": "60d",
    "30m": "60d",
    "1h": "730d",
    "1d": "max",
    "1wk": "max",
    "1mo": "max",
}

INTERVAL_STEP_SECONDS: dict[MarketInterval, int] = {
    "1m": 60,
    "2m": 120,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "1d": 86400,
    "1wk": 604800,
    "1mo": 2592000,
}

# Verified Yahoo info keys for market quotes and optional market valuation metadata
QUOTE_INFO_KEYS: tuple[str, ...] = (
    "regularMarketPrice",
    "currentPrice",
    "regularMarketPreviousClose",
    "previousClose",
    "regularMarketOpen",
    "open",
    "regularMarketDayHigh",
    "dayHigh",
    "regularMarketDayLow",
    "dayLow",
    "regularMarketChange",
    "regularMarketChangePercent",
    "regularMarketVolume",
    "volume",
    "averageVolume",
    "averageDailyVolume10Day",
    "marketCap",
    "fiftyTwoWeekHigh",
    "fiftyTwoWeekLow",
    "bid",
    "ask",
    "bidSize",
    "askSize",
    "trailingPE",
    "forwardPE",
    "priceToBook",
    "enterpriseValue",
    "dividendYield",
    "trailingEps",
    "beta",
    "sharesOutstanding",
    "fiftyDayAverage",
    "twoHundredDayAverage",
    "regularMarketTime",
    "currency",
    "exchange",
    "fullExchangeName",
    "quoteType",
    "marketState",
    "exchangeDataDelayedBy",
)


def _import_yfinance():
    try:
        import yfinance as yf
    except ImportError as exc:
        raise ProviderError(
            "Install market support with: uv pip install -e '.[market]'",
            status_code=503,
        ) from exc
    return yf


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _safe_int(value: Any) -> int | None:
    num = _safe_float(value)
    return int(round(num)) if num is not None else None


def _pick_float(mapping: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in mapping:
            val = _safe_float(mapping[key])
            if val is not None:
                return val
    return None


def _epoch_to_utc(value: Any) -> datetime | None:
    num = _safe_float(value)
    if num is None or num <= 0:
        return None
    if num > 1e11:  # milliseconds
        num /= 1000.0
    return datetime.fromtimestamp(num, tz=timezone.utc)


def _floor_bucket_utc(ts_utc: datetime, interval: MarketInterval) -> datetime:
    step = INTERVAL_STEP_SECONDS[interval]
    epoch = int(ts_utc.timestamp())
    floored = (epoch // step) * step
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def _format_exchange_ts(ts_utc: datetime | None, tz_name: str) -> str | None:
    if ts_utc is None:
        return None
    try:
        return ts_utc.astimezone(ZoneInfo(tz_name)).isoformat()
    except Exception:
        return ts_utc.isoformat()


def _is_rate_limit_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return "ratelimit" in name or "too many requests" in text or "429" in text


def compute_quote_freshness(
    spec: InstrumentSpec,
    *,
    market_time_utc: datetime | None,
    acquired_at_utc: datetime | None,
    price_source: str,
    provider_market_state: str | None = None,
    delayed_minutes: int | None = None,
    now_utc: datetime | None = None,
) -> tuple[FreshnessState, float | None, str]:
    """Compute honest freshness state combining session state, source, and age."""
    now = now_utc or datetime.now(timezone.utc)
    session = evaluate_market_session(
        spec.trading_calendar, now_utc=now, provider_market_state=provider_market_state
    )
    ref_time = market_time_utc or acquired_at_utc
    age = max(0.0, (now - ref_time).total_seconds()) if ref_time else None

    if price_source == "unavailable":
        return "unavailable", age, session.state
    if price_source == "stream_tick" and age is not None and age <= 90:
        return "streaming", age, session.state
    if not session.is_open:
        return "market_closed", age, session.state
    if delayed_minutes and delayed_minutes >= 10:
        return "delayed", age, session.state
    if age is not None and age <= 180 and price_source in ("yahoo_quote", "stream_tick"):
        return "recently_updated", age, session.state
    if price_source == "last_candle":
        return "historical", age, session.state
    return "cached", age, session.state


def normalize_quote_from_info(
    spec: InstrumentSpec,
    info: dict[str, Any],
    *,
    acquired_at_utc: datetime | None = None,
    provider_status: str = "ok",
    price_source: str = "yahoo_quote",
    now_utc: datetime | None = None,
) -> ProviderQuoteRecord:
    """Normalize Yahoo info/quote dictionary into typed `ProviderQuoteRecord` preserving missing values."""
    now = now_utc or datetime.now(timezone.utc)
    acquired = acquired_at_utc or now
    price = _pick_float(info, "regularMarketPrice", "currentPrice", "lastPrice")
    prev_close = _pick_float(info, "regularMarketPreviousClose", "previousClose")
    change = _pick_float(info, "regularMarketChange", "change")
    change_pct = _pick_float(info, "regularMarketChangePercent", "changePercent")

    calc_change: float | None = None
    calc_change_pct: float | None = None
    if price is not None and prev_close not in (None, 0.0):
        calc_change = round(price - prev_close, 6)
        calc_change_pct = round(((price - prev_close) / prev_close) * 100.0, 6)

    market_time_utc = _epoch_to_utc(info.get("regularMarketTime"))
    provider_state = str(info.get("marketState")) if info.get("marketState") is not None else None
    delayed = _safe_int(info.get("exchangeDataDelayedBy"))
    freshness, age, session_state = compute_quote_freshness(
        spec,
        market_time_utc=market_time_utc,
        acquired_at_utc=acquired,
        price_source="unavailable" if price is None else price_source,
        provider_market_state=provider_state,
        delayed_minutes=delayed,
        now_utc=now,
    )

    return ProviderQuoteRecord(
        instrument_id=spec.instrument_id,
        symbol=spec.symbol,
        display_name=spec.display_name,
        instrument_type=spec.instrument_type,
        group=spec.group,
        exchange=spec.exchange,
        full_exchange_name=str(info["fullExchangeName"]) if info.get("fullExchangeName") else None,
        currency=str(info["currency"]) if info.get("currency") else spec.currency,
        exchange_timezone=spec.exchange_timezone,
        provider_market_state=provider_state,
        session_state=session_state,
        price=price,
        previous_close=prev_close,
        open=_pick_float(info, "regularMarketOpen", "open"),
        day_high=_pick_float(info, "regularMarketDayHigh", "dayHigh"),
        day_low=_pick_float(info, "regularMarketDayLow", "dayLow"),
        change=change,
        change_pct=change_pct,
        calculated_change=calc_change,
        calculated_change_pct=calc_change_pct,
        volume=_pick_float(info, "regularMarketVolume", "volume"),
        average_volume=_pick_float(info, "averageVolume"),
        average_volume_10d=_pick_float(info, "averageDailyVolume10Day", "averageVolume10days"),
        market_cap=_pick_float(info, "marketCap"),
        fifty_two_week_high=_pick_float(info, "fiftyTwoWeekHigh"),
        fifty_two_week_low=_pick_float(info, "fiftyTwoWeekLow"),
        bid=_pick_float(info, "bid"),
        ask=_pick_float(info, "ask"),
        bid_size=_pick_float(info, "bidSize"),
        ask_size=_pick_float(info, "askSize"),
        trailing_pe=_pick_float(info, "trailingPE"),
        forward_pe=_pick_float(info, "forwardPE"),
        price_to_book=_pick_float(info, "priceToBook"),
        enterprise_value=_pick_float(info, "enterpriseValue"),
        dividend_yield=_pick_float(info, "dividendYield"),
        eps_trailing=_pick_float(info, "trailingEps"),
        beta=_pick_float(info, "beta"),
        shares_outstanding=_pick_float(info, "sharesOutstanding"),
        fifty_day_average=_pick_float(info, "fiftyDayAverage"),
        two_hundred_day_average=_pick_float(info, "twoHundredDayAverage"),
        market_time_utc=market_time_utc,
        market_time_exchange=_format_exchange_ts(market_time_utc, spec.exchange_timezone),
        acquired_at_utc=acquired,
        exchange_data_delayed_by=delayed,
        data_age_seconds=round(age, 2) if age is not None else None,
        freshness_state=freshness,
        price_source="unavailable" if price is None else price_source,
        provider_status="unavailable" if price is None else provider_status,
        data_source=spec.data_source,
    )


def normalize_history_dataframe(
    spec: InstrumentSpec,
    df: pd.DataFrame,
    *,
    interval: MarketInterval,
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    acquired_at_utc: datetime | None = None,
) -> list[MarketCandleRecord]:
    """Convert yfinance OHLCV DataFrame rows into chronological `MarketCandleRecord` items."""
    if df is None or df.empty:
        return []
    now = acquired_at_utc or datetime.now(timezone.utc)
    frame = df.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        # Single symbol slice or flattened field level
        lvl0 = set(frame.columns.get_level_values(0))
        if spec.symbol in lvl0:
            frame = frame[spec.symbol]
        else:
            frame.columns = frame.columns.get_level_values(0)

    tz = get_trading_calendar(spec.trading_calendar).tz
    bars: list[MarketCandleRecord] = []
    for idx, row in frame.iterrows():
        o = _safe_float(row.get("Open"))
        h = _safe_float(row.get("High"))
        l = _safe_float(row.get("Low"))
        c = _safe_float(row.get("Close"))
        if None in (o, h, l, c):
            continue
        adj_c = _safe_float(row.get("Adj Close"))
        vol = _safe_float(row.get("Volume"))
        divs = _safe_float(row.get("Dividends"))
        splits = _safe_float(row.get("Stock Splits"))

        ts = pd.Timestamp(idx)
        if ts.tzinfo is None:
            ts = ts.tz_localize(tz)
        ts_utc = ts.tz_convert(timezone.utc).to_pydatetime()
        ts_exchange = ts.tz_convert(tz).isoformat()

        if adjustment_policy == "dividend_split_adjusted" and adj_c is not None and c > 0:
            ratio = adj_c / c
            out_o, out_h, out_l, out_c = round(o * ratio, 6), round(h * ratio, 6), round(l * ratio, 6), round(adj_c, 6)
        else:
            out_o, out_h, out_l, out_c = o, h, l, c

        period_closed = is_candle_period_closed(
            spec.trading_calendar,
            ts_utc,
            interval,
            now_utc=now,
        )
        bars.append(
            MarketCandleRecord(
                instrument_id=spec.instrument_id,
                symbol=spec.symbol,
                interval=interval,
                timestamp_utc=ts_utc,
                timestamp_exchange=ts_exchange,
                open=out_o,
                high=out_h,
                low=out_l,
                close=out_c,
                adj_close=adj_c,
                volume=vol,
                dividends=divs,
                stock_splits=splits,
                is_provisional=not period_closed,
                is_finalized=period_closed,
                adjustment_policy=adjustment_policy,
                data_source=spec.data_source,
                acquired_at_utc=now,
                tick_count=0,
            )
        )
    bars.sort(key=lambda b: b.timestamp_utc)
    return bars


@dataclass
class BatchDownloadResult:
    candles_by_symbol: dict[str, list[MarketCandleRecord]]
    errors_by_symbol: dict[str, str]
    rate_limited: bool = False


class YahooMarketClient:
    """Rate-limit-aware batch and single-instrument Yahoo Finance acquisition client."""

    def __init__(
        self,
        *,
        registry: InstrumentRegistry | None = None,
        cache: ProviderCache | None = None,
        ticker_factory: Callable[[str], Any] | None = None,
        tickers_factory: Callable[[list[str]], Any] | None = None,
        download_fn: Callable[..., pd.DataFrame] | None = None,
    ) -> None:
        self.registry = registry or get_instrument_registry()
        self.cache = cache or ProviderCache()
        self._ticker_factory = ticker_factory
        self._tickers_factory = tickers_factory
        self._download_fn = download_fn

    def fetch_quotes_batch(self, symbols: list[str]) -> tuple[dict[str, ProviderQuoteRecord], dict[str, str], bool]:
        """Acquire normalized quotes for a batch of symbols using `yf.Tickers` session pooling."""
        specs = [self.registry.require(s) for s in dict.fromkeys(symbols)]
        if not specs:
            return {}, {}, False

        now = datetime.now(timezone.utc)
        quotes: dict[str, ProviderQuoteRecord] = {}
        errors: dict[str, str] = {}
        rate_limited = False

        if self._tickers_factory is not None:
            tickers_obj = self._tickers_factory([s.symbol for s in specs])
            ticker_map = getattr(tickers_obj, "tickers", {})
        elif self._ticker_factory is not None:
            ticker_map = {s.symbol: self._ticker_factory(s.symbol) for s in specs}
        else:
            yf = _import_yfinance()
            tickers_obj = yf.Tickers(" ".join(s.symbol for s in specs))
            ticker_map = tickers_obj.tickers

        for spec in specs:
            ticker = ticker_map.get(spec.symbol)
            if ticker is None:
                errors[spec.symbol] = "Ticker handle missing from batch session."
                continue
            try:
                raw_info = ticker.get_info() if hasattr(ticker, "get_info") else dict(getattr(ticker, "info", {}) or {})
                info = dict(raw_info or {})
                # Fallback fill from fast_info if regular info omitted price/prevClose
                if info.get("regularMarketPrice") is None and hasattr(ticker, "fast_info"):
                    try:
                        fi = ticker.fast_info
                        if fi.get("lastPrice") is not None:
                            info["regularMarketPrice"] = fi.get("lastPrice")
                        if info.get("regularMarketPreviousClose") is None and fi.get("previousClose") is not None:
                            info["regularMarketPreviousClose"] = fi.get("previousClose")
                    except Exception:
                        pass
                quotes[spec.symbol] = normalize_quote_from_info(
                    spec, info, acquired_at_utc=now, provider_status="ok", price_source="yahoo_quote", now_utc=now
                )
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    rate_limited = True
                    errors[spec.symbol] = f"Yahoo rate limit: {exc}"
                    break
                errors[spec.symbol] = str(exc)

        return quotes, errors, rate_limited

    def fetch_candles_batch(
        self,
        symbols: list[str],
        *,
        interval: MarketInterval,
        period: str | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    ) -> BatchDownloadResult:
        """Download historical OHLCV bars in batch chunks (`yf.download`) with single-symbol fallback."""
        specs = [self.registry.require(s) for s in dict.fromkeys(symbols)]
        if not specs:
            return BatchDownloadResult(candles_by_symbol={}, errors_by_symbol={}, rate_limited=False)

        now = datetime.now(timezone.utc)
        out: dict[str, list[MarketCandleRecord]] = {}
        errors: dict[str, str] = {}
        rate_limited = False

        # Validate start/end range bounds cleanly
        kwargs: dict[str, Any] = {
            "interval": interval,
            "auto_adjust": False,
            "actions": True,
            "progress": False,
            "threads": True,
            "group_by": "ticker",
        }
        if start_utc is not None:
            kwargs["start"] = start_utc.strftime("%Y-%m-%d")
            if end_utc is not None:
                # yfinance `end` date is exclusive on YYYY-MM-DD bounds
                kwargs["end"] = (end_utc + timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            kwargs["period"] = period or INTERVAL_DEFAULT_PERIOD[interval]

        if self._download_fn is not None or (self._ticker_factory is None and len(specs) > 1):
            dl_fn = self._download_fn
            if dl_fn is None:
                dl_fn = _import_yfinance().download
            try:
                frame = dl_fn([s.symbol for s in specs], **kwargs)
                if isinstance(frame, pd.DataFrame) and not frame.empty:
                    for spec in specs:
                        if isinstance(frame.columns, pd.MultiIndex):
                            if spec.symbol not in frame.columns.get_level_values(0):
                                out[spec.symbol] = []
                                continue
                            sub = frame[spec.symbol].dropna(how="all")
                        else:
                            sub = frame.dropna(how="all")
                        out[spec.symbol] = normalize_history_dataframe(
                            spec,
                            sub,
                            interval=interval,
                            adjustment_policy=adjustment_policy,
                            acquired_at_utc=now,
                        )
                    return BatchDownloadResult(candles_by_symbol=out, errors_by_symbol=errors, rate_limited=False)
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    return BatchDownloadResult(
                        candles_by_symbol={},
                        errors_by_symbol={s.symbol: f"Yahoo rate limit: {exc}" for s in specs},
                        rate_limited=True,
                    )
                logger.warning("Batch download failed, falling back to per-symbol history: %s", exc)

        # Single-symbol download or injected ticker factory path
        for spec in specs:
            try:
                if self._ticker_factory is not None:
                    ticker = self._ticker_factory(spec.symbol)
                else:
                    ticker = _import_yfinance().Ticker(spec.symbol)
                hist_kwargs = {
                    k: v for k, v in kwargs.items() if k in ("interval", "period", "start", "end", "auto_adjust", "actions")
                }
                df = ticker.history(**hist_kwargs)
                out[spec.symbol] = normalize_history_dataframe(
                    spec,
                    df,
                    interval=interval,
                    adjustment_policy=adjustment_policy,
                    acquired_at_utc=now,
                )
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    rate_limited = True
                    errors[spec.symbol] = f"Yahoo rate limit: {exc}"
                    break
                errors[spec.symbol] = str(exc)

        return BatchDownloadResult(candles_by_symbol=out, errors_by_symbol=errors, rate_limited=rate_limited)


class MarketStreamManager:
    """Resilient async Yahoo WebSocket stream manager with dynamic subscriptions,
    closed-session awareness, exponential backoff, bounded tick buffer, and
    separate provisional candle assembly."""

    def __init__(
        self,
        *,
        registry: InstrumentRegistry | None = None,
        websocket_factory: Callable[[], Any] | None = None,
        max_tick_buffer: int = 2000,
        heartbeat_timeout_seconds: float = 45.0,
        tick_max_age_seconds: int = 90,
        reconnect_base_delay_seconds: float = 2.0,
        max_reconnect_delay_seconds: float = 60.0,
        on_ticks_flush: Callable[[list[MarketTickRecord], list[MarketCandleRecord]], None] | None = None,
        poll_fallback_fn: Callable[[list[str]], Any] | None = None,
    ) -> None:
        self.registry = registry or get_instrument_registry()
        self._ws_factory = websocket_factory
        self._tick_max_age_seconds = tick_max_age_seconds
        self._heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self._reconnect_base_delay_seconds = max(0.01, float(reconnect_base_delay_seconds))
        self._max_reconnect_delay_seconds = max(self._reconnect_base_delay_seconds, float(max_reconnect_delay_seconds))
        self._on_ticks_flush = on_ticks_flush
        self._poll_fallback_fn = poll_fallback_fn

        self.subscribed_symbols: set[str] = set()
        self.ticks_buffer: deque[MarketTickRecord] = deque(maxlen=max_tick_buffer)
        self.latest_ticks: dict[str, MarketTickRecord] = {}
        self.provisional_bars: dict[tuple[str, MarketInterval], MarketCandleRecord] = {}
        self.state: StreamHealthState = "idle"
        self.last_error: str | None = None
        self.last_message_utc: datetime | None = None
        self.last_heartbeat_utc: datetime | None = None
        self.reconnect_attempts: int = 0
        self.fallback_polls: int = 0
        self.last_fallback_poll_utc: datetime | None = None
        self.dropped_ticks: dict[str, int] = {}

        self._task: asyncio.Task[None] | None = None
        self._ws: Any = None
        self._force_even_if_closed: bool = False
        self._stop_requested: bool = False
        self._pending_flush_ticks: list[MarketTickRecord] = []
        self._state_lock = asyncio.Lock()

    def accept_tick(
        self,
        raw: dict[str, Any],
        *,
        now_utc: datetime | None = None,
        provisional_intervals: tuple[MarketInterval, ...] = ("1m", "5m"),
    ) -> MarketTickRecord | None:
        """Validate, deduplicate, buffer tick, and update isolated provisional candles."""
        now = now_utc or datetime.now(timezone.utc)
        symbol = str(raw.get("id") or "").upper().strip()
        spec = self.registry.get(symbol)
        price = _safe_float(raw.get("price"))
        if spec is None or price is None:
            return None

        ts_utc = _epoch_to_utc(raw.get("time"))
        if ts_utc is None:
            self.dropped_ticks["missing_tick_timestamp"] = self.dropped_ticks.get("missing_tick_timestamp", 0) + 1
            return None
        tick = MarketTickRecord(
            instrument_id=spec.instrument_id,
            symbol=spec.symbol,
            price=price,
            timestamp_utc=ts_utc,
            change=_safe_float(raw.get("change")),
            change_pct=_safe_float(raw.get("change_percent")),
            day_volume=_safe_float(raw.get("day_volume")),
            last_size=_safe_float(raw.get("last_size")),
            exchange=str(raw.get("exchange")) if raw.get("exchange") else None,
            market_hours=_safe_int(raw.get("market_hours")),
            data_source="yahoo_websocket",
            received_at_utc=now,
        )

        prev = self.latest_ticks.get(spec.symbol)
        accepted, reason = should_accept_tick(tick, prev)
        if not accepted:
            key = reason or "rejected"
            self.dropped_ticks[key] = self.dropped_ticks.get(key, 0) + 1
            return None

        self.latest_ticks[spec.symbol] = tick
        self.ticks_buffer.append(tick)
        self._pending_flush_ticks.append(tick)
        self.last_heartbeat_utc = now
        self.last_message_utc = now
        self.state = "streaming"

        tz_name = spec.exchange_timezone
        for iv in provisional_intervals:
            bucket = _floor_bucket_utc(ts_utc, iv)
            bar_key = (spec.symbol, iv)
            existing = self.provisional_bars.get(bar_key)
            if existing is None or existing.timestamp_utc != bucket:
                self.provisional_bars[bar_key] = MarketCandleRecord(
                    instrument_id=spec.instrument_id,
                    symbol=spec.symbol,
                    interval=iv,
                    timestamp_utc=bucket,
                    timestamp_exchange=_format_exchange_ts(bucket, tz_name) or bucket.isoformat(),
                    open=tick.price,
                    high=tick.price,
                    low=tick.price,
                    close=tick.price,
                    adj_close=None,
                    volume=tick.last_size,
                    dividends=None,
                    stock_splits=None,
                    is_provisional=True,
                    is_finalized=False,
                    adjustment_policy="raw_unadjusted",
                    data_source="yahoo_websocket",
                    acquired_at_utc=now,
                    tick_count=1,
                )
            else:
                vol = (existing.volume or 0.0) + (tick.last_size or 0.0) if (existing.volume is not None or tick.last_size is not None) else None
                self.provisional_bars[bar_key] = existing.model_copy(
                    update={
                        "high": max(existing.high, tick.price),
                        "low": min(existing.low, tick.price),
                        "close": tick.price,
                        "volume": vol,
                        "acquired_at_utc": now,
                        "tick_count": existing.tick_count + 1,
                    }
                )
        return tick

    def fresh_tick_for(self, symbol: str, *, now_utc: datetime | None = None) -> MarketTickRecord | None:
        tick = self.latest_ticks.get(symbol)
        if tick is None:
            return None
        now = now_utc or datetime.now(timezone.utc)
        if (now - tick.timestamp_utc).total_seconds() > self._tick_max_age_seconds:
            return None
        return tick

    def drain_pending_flush(self) -> tuple[list[MarketTickRecord], list[MarketCandleRecord]]:
        ticks = list(self._pending_flush_ticks)
        self._pending_flush_ticks.clear()
        bars = list(self.provisional_bars.values())
        return ticks, bars

    async def _close_active_socket(self, ws: Any | None) -> None:
        if ws is None:
            return
        try:
            raw_ws = getattr(ws, "_ws", None)
            transport = getattr(raw_ws, "transport", None)
            if transport is not None:
                transport.close()
            if hasattr(ws, "close"):
                res = ws.close()
                if asyncio.iscoroutine(res):
                    await res
            elif hasattr(raw_ws, "close"):
                res = raw_ws.close()
                if asyncio.iscoroutine(res):
                    await res
        except Exception:
            pass

    def _has_open_subscription(self, now_utc: datetime | None = None) -> bool:
        if self._force_even_if_closed:
            return bool(self.subscribed_symbols)
        now = now_utc or datetime.now(timezone.utc)
        for sym in self.subscribed_symbols:
            spec = self.registry.get(sym)
            if spec is not None and (spec.supports_streaming or self._force_even_if_closed):
                if evaluate_market_session(spec.trading_calendar, now_utc=now).is_open:
                    return True
        return False

    async def _stop_unlocked(self) -> None:
        self._stop_requested = True
        self.state = "stopped"
        if self._task is not None:
            self._task.cancel()
            done, pending = await asyncio.wait({self._task}, timeout=1.5)
            if pending and self._ws is not None:
                await self._close_active_socket(self._ws)
                done, pending = await asyncio.wait({self._task}, timeout=1.5)
            for task in done:
                try:
                    task.result()
                except (asyncio.CancelledError, Exception):
                    pass
            self._task = None
            self._ws = None
        if self._pending_flush_ticks and self._on_ticks_flush is not None:
            ticks, bars = self.drain_pending_flush()
            self._on_ticks_flush(ticks, bars)

    async def start(
        self,
        symbols: list[str] | None = None,
        *,
        force_even_if_closed: bool = False,
        replace: bool = True,
    ) -> dict[str, Any]:
        """Start or update WebSocket subscription for streaming-eligible open symbols."""
        async with self._state_lock:
            self._stop_requested = False
            self._force_even_if_closed = force_even_if_closed
            candidates = (
                [self.registry.require(s) for s in symbols]
                if symbols is not None
                else self.registry.all(default_watchlist_only=True)
            )
            eligible: list[str] = []
            now = datetime.now(timezone.utc)
            for spec in candidates:
                if not spec.supports_streaming and not force_even_if_closed:
                    continue
                session = evaluate_market_session(spec.trading_calendar, now_utc=now)
                if session.is_open or force_even_if_closed:
                    eligible.append(spec.symbol)

            new_set = set(eligible) if (symbols is not None and replace) else (self.subscribed_symbols | set(eligible))
            removed = self.subscribed_symbols - new_set
            added = new_set - self.subscribed_symbols
            self.subscribed_symbols = new_set

            if not self.subscribed_symbols:
                if self._ws is not None and removed and hasattr(self._ws, "unsubscribe"):
                    try:
                        await self._ws.unsubscribe(sorted(removed))
                    except Exception:
                        pass
                await self._stop_unlocked()
                self.state = "closed_session"
                return {"state": self.state, "subscribed": [], "reason": "No open streaming-capable instruments."}

            if self._ws is not None:
                try:
                    if removed and hasattr(self._ws, "unsubscribe"):
                        await self._ws.unsubscribe(sorted(removed))
                    if added:
                        await self._ws.subscribe(sorted(added))
                except Exception as exc:
                    self.last_error = str(exc)

            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._run_loop())
            return {"state": self.state, "subscribed": sorted(self.subscribed_symbols)}

    async def unsubscribe(self, symbols: list[str]) -> dict[str, Any]:
        """Dynamically unsubscribe symbols from the active stream."""
        async with self._state_lock:
            to_remove = {self.registry.require(s).symbol for s in symbols}
            actual_remove = self.subscribed_symbols & to_remove
            self.subscribed_symbols -= to_remove
            if self._ws is not None and actual_remove and hasattr(self._ws, "unsubscribe"):
                try:
                    await self._ws.unsubscribe(sorted(actual_remove))
                except Exception as exc:
                    self.last_error = str(exc)
            if not self.subscribed_symbols and self._task is not None:
                await self._stop_unlocked()
                self.state = "idle"
            return {"state": self.state, "subscribed": sorted(self.subscribed_symbols)}

    async def stop(self) -> None:
        async with self._state_lock:
            await self._stop_unlocked()

    async def _run_loop(self) -> None:
        delay = self._reconnect_base_delay_seconds
        while not self._stop_requested:
            symbols = sorted(self.subscribed_symbols)
            if not symbols:
                self.state = "idle"
                return
            if not self._has_open_subscription():
                self.state = "closed_session"
                return
            stale_triggered = False
            msg_before_conn = self.last_message_utc
            try:
                self.state = "connecting"
                ws_ctx = self._ws_factory() if self._ws_factory is not None else _import_yfinance().AsyncWebSocket(verbose=False)
                async with ws_ctx as ws:
                    self._ws = ws
                    self.last_error = None
                    self.last_heartbeat_utc = datetime.now(timezone.utc)
                    # Snapshot exact subscribed symbols at connect time
                    conn_symbols = sorted(self.subscribed_symbols)
                    await ws.subscribe(conn_symbols)

                    listen_task = asyncio.create_task(ws.listen(lambda msg: self.accept_tick(msg)))
                    watch_interval = max(0.05, min(5.0, self._heartbeat_timeout_seconds / 3.0))

                    async def _flush_watchdog() -> None:
                        nonlocal stale_triggered
                        while not listen_task.done() and not self._stop_requested:
                            await asyncio.sleep(watch_interval)
                            if self._pending_flush_ticks and self._on_ticks_flush is not None:
                                ticks, bars = self.drain_pending_flush()
                                self._on_ticks_flush(ticks, bars)
                            now = datetime.now(timezone.utc)
                            if not self._has_open_subscription(now_utc=now):
                                self.state = "closed_session"
                                listen_task.cancel()
                                await self._close_active_socket(ws)
                                return
                            ref = self.last_message_utc or self.last_heartbeat_utc
                            if ref and (now - ref).total_seconds() > self._heartbeat_timeout_seconds:
                                stale_triggered = True
                                self.last_error = (
                                    f"Silent WebSocket connection exceeded {self._heartbeat_timeout_seconds:.1f}s heartbeat timeout."
                                )
                                self.state = "polling_fallback"
                                listen_task.cancel()
                                await self._close_active_socket(ws)
                                return

                    watchdog = asyncio.create_task(_flush_watchdog())
                    try:
                        await listen_task
                    except asyncio.CancelledError:
                        if self._stop_requested or (not stale_triggered and self.state != "closed_session"):
                            raise
                    finally:
                        watchdog.cancel()
                        try:
                            await watchdog
                        except asyncio.CancelledError:
                            pass
                        if not listen_task.done():
                            listen_task.cancel()
                            try:
                                await listen_task
                            except (asyncio.CancelledError, Exception):
                                pass
                        self._ws = None

                if self._stop_requested or not self.subscribed_symbols:
                    self.state = "stopped" if self._stop_requested else "idle"
                    return
                if self.state == "closed_session" or not self._has_open_subscription():
                    self.state = "closed_session"
                    return

                # Stale heartbeat or unexpected stream EOF: keep polling_fallback while backing off, then reconnect
                if self.last_message_utc and (msg_before_conn is None or self.last_message_utc > msg_before_conn):
                    delay = self._reconnect_base_delay_seconds
                self.reconnect_attempts += 1
                self.state = "polling_fallback"
                if self._poll_fallback_fn is not None and not self._stop_requested:
                    now_fb = datetime.now(timezone.utc)
                    poll_syms = [
                        s
                        for s in sorted(self.subscribed_symbols)
                        if (sp := self.registry.get(s)) is not None
                        and (self._force_even_if_closed or evaluate_market_session(sp.trading_calendar, now_utc=now_fb).is_open)
                    ]
                    if poll_syms:
                        try:
                            await asyncio.to_thread(self._poll_fallback_fn, poll_syms)
                            self.fallback_polls += 1
                            self.last_fallback_poll_utc = datetime.now(timezone.utc)
                        except Exception as poll_exc:
                            self.last_error = f"Polling fallback error: {type(poll_exc).__name__}: {poll_exc}"
                jitter = random.uniform(0.0, min(1.0, delay * 0.25))
                await asyncio.sleep(delay + jitter)
                delay = min(delay * 2.0, self._max_reconnect_delay_seconds)
            except asyncio.CancelledError:
                self._ws = None
                self.state = "stopped"
                raise
            except Exception as exc:
                self._ws = None
                if self._stop_requested:
                    self.state = "stopped"
                    return
                self.reconnect_attempts += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.state = "paused_rate_limit" if _is_rate_limit_error(exc) else "error"
                jitter = random.uniform(0.0, min(1.0, delay * 0.25))
                await asyncio.sleep(delay + jitter)
                delay = min(delay * 2.0, self._max_reconnect_delay_seconds)

    def snapshot_status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "subscribed_symbols": sorted(self.subscribed_symbols),
            "subscribed_count": len(self.subscribed_symbols),
            "buffered_ticks": len(self.ticks_buffer),
            "provisional_bar_count": len(self.provisional_bars),
            "last_message_utc": self.last_message_utc.isoformat() if self.last_message_utc else None,
            "reconnect_attempts": self.reconnect_attempts,
            "fallback_polls": self.fallback_polls,
            "last_fallback_poll_utc": self.last_fallback_poll_utc.isoformat() if self.last_fallback_poll_utc else None,
            "dropped_ticks": dict(self.dropped_ticks),
            "last_error": self.last_error,
        }
