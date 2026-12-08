"""Local Yahoo Finance market feed and backward-compatible Market Watch bridge."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import logging
import math
import os
from pathlib import Path
import time
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from quantour.market.models import MarketInterval
from quantour.market.registry import get_instrument_registry
from quantour.market.service import MarketService
from quantour.providers.cache import Acquisition, ProviderCache, ProviderError
from quantour.providers.yahoo import YahooFinanceProvider

DEFAULT_MARKET_CACHE = Path(__file__).resolve().parents[2] / "data" / "provider_cache"
_SNAPSHOT_TTL = 120
_TICK_MAX_AGE = 90
_LOG = logging.getLogger("quantour.market")

StreamStatus = Literal["off", "connecting", "connected", "retrying", "unavailable"]


class MarketInstrument(BaseModel):
    symbol: str
    name: str
    group: str


def _build_watchlist() -> tuple[MarketInstrument, ...]:
    registry = get_instrument_registry()
    items = [
        MarketInstrument(symbol=spec.symbol, name=spec.display_name, group=spec.group)
        for spec in registry.all()
    ]
    return tuple(items)


WATCHLIST: tuple[MarketInstrument, ...] = _build_watchlist()
INSTRUMENTS = {item.symbol: item for item in WATCHLIST}


class MarketCandle(BaseModel):
    time: str
    timestamp: str | None = None
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None

    @model_validator(mode="after")
    def _sync_timestamp(self) -> MarketCandle:
        if self.timestamp is None:
            self.timestamp = self.time
        return self


class MarketQuote(BaseModel):
    price: float | None = None
    previous_close: float | None = None
    open: float | None = None
    day_high: float | None = None
    day_low: float | None = None
    change: float | None = None
    change_percent: float | None = None
    volume: float | None = None
    market_cap: float | None = None
    fifty_two_week_high: float | None = None
    fifty_two_week_low: float | None = None
    market_time: str | None = None
    timestamp: str | None = None
    market_state: str | None = None
    source: Literal["stream", "quote", "bar", "unavailable"] = "unavailable"

    @model_validator(mode="after")
    def _sync_timestamp(self) -> MarketQuote:
        if self.timestamp is None and self.market_time is not None:
            self.timestamp = self.market_time
        elif self.market_time is None and self.timestamp is not None:
            self.market_time = self.timestamp
        return self


class MarketSnapshot(BaseModel):
    symbol: str
    name: str
    group: str
    instrument: MarketInstrument
    currency: str
    exchange_timezone: str | None = None
    interval: MarketInterval
    fetched_at: str
    retrieved_at: str | None = None
    quote_status: Literal["live", "snapshot", "cached", "stale", "unavailable"]
    candles_status: Literal["live", "cached", "stale", "unavailable"]
    stream_status: StreamStatus
    quote: MarketQuote
    bars: list[MarketCandle]
    day_high: float | None = None
    day_low: float | None = None
    year_high: float | None = None
    year_low: float | None = None
    watchlist: list[MarketInstrument]
    warning: str | None = None
    source_url: str


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        return val if math.isfinite(val) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            val = float(text)
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    return None


def _iso_from_epoch(value: Any) -> str | None:
    epoch = _as_float(value)
    if epoch is None:
        return None
    if epoch > 1e11:
        epoch /= 1000.0
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_timestamp(value: Any) -> str | None:
    iso_from_num = _iso_from_epoch(value)
    if iso_from_num is not None:
        return iso_from_num
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return text
    return None


def _is_rate_limit_message(text: str | None) -> bool:
    lowered = (text or "").lower()
    return "rate-limit" in lowered or "rate limit" in lowered or "429" in lowered


def _first_float(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in row:
            val = _as_float(row.get(key))
            if val is not None:
                return val
    return None


def _candles_from_records(records: list[dict[str, Any]]) -> list[MarketCandle]:
    bars: list[MarketCandle] = []
    for row in records:
        raw_ts = row.get("date") or row.get("timestamp") or row.get("time")
        ts = _normalize_timestamp(raw_ts) or (str(raw_ts) if raw_ts is not None else None)
        if not ts:
            continue
        open_px = _first_float(row, "Open", "open")
        high_px = _first_float(row, "High", "high")
        low_px = _first_float(row, "Low", "low")
        close_px = _first_float(row, "Close", "close")
        if open_px is None or high_px is None or low_px is None or close_px is None:
            continue
        bars.append(
            MarketCandle(
                time=ts,
                timestamp=ts,
                open=open_px,
                high=high_px,
                low=low_px,
                close=close_px,
                volume=_first_float(row, "Volume", "volume"),
            )
        )
    return sorted(bars, key=lambda bar: bar.time)


class MarketFeed:
    """In-memory + local MarketStore facade preserving original Market Watch API."""

    def __init__(
        self,
        *,
        provider: YahooFinanceProvider | None = None,
        cache_dir: Path | None = None,
        service: MarketService | None = None,
        start_stream: bool = True,
    ) -> None:
        self._explicit_provider = provider is not None
        self._explicit_service = service is not None
        self.provider = provider or YahooFinanceProvider(cache=ProviderCache(root=cache_dir or DEFAULT_MARKET_CACHE))
        if service is not None:
            self.service = service
        else:
            cache_root = getattr(getattr(provider, "cache", None), "root", None)
            if cache_dir is not None:
                db_override = Path(cache_dir) / "market_intelligence.duckdb"
            elif cache_root is not None:
                db_override = Path(cache_root) / "market_intelligence.duckdb"
            else:
                db_override = None
            self.service = MarketService(db_path=db_override)
        self._start_stream = start_stream
        self._stream_task: asyncio.Task[None] | None = None
        self._stream_status: StreamStatus = "off"
        self._closing: bool = False
        self._ticks: dict[str, tuple[float, float | None, float | None, str | None, float]] = {}
        self._last_fetch: dict[tuple[str, str], float] = {}
        self._rate_limit_until = 0.0
        self._download_lock: asyncio.Lock | None = None

    def _accept_tick(self, message: dict[str, Any]) -> None:
        symbol = str(message.get("id") or "").upper()
        price = _as_float(message.get("price"))
        if symbol in INSTRUMENTS and price is not None and price > 0:
            epoch = _as_float(message.get("time"))
            if epoch is not None and epoch > 1e11:
                epoch /= 1000.0
            tick_ts = epoch if epoch is not None else time.time()
            existing = self._ticks.get(symbol)
            if existing is None or tick_ts >= existing[4]:
                self._ticks[symbol] = (
                    price,
                    _as_float(message.get("change")),
                    _as_float(message.get("change_percent")),
                    _iso_from_epoch(tick_ts),
                    tick_ts,
                )
        if not self._explicit_provider or self._explicit_service:
            self.service.stream.accept_tick(message)

    async def _stream(self) -> None:
        try:
            import yfinance as yf
        except ImportError:
            self._stream_status = "unavailable"
            return

        tickers = list(dict.fromkeys(get_instrument_registry().streaming_symbols() or [item.symbol for item in WATCHLIST]))
        delay = 2.0
        try:
            while not self._closing:
                try:
                    self._stream_status = "connecting"
                    async with yf.AsyncWebSocket(verbose=False) as ws:
                        await ws.subscribe(tickers)
                        self._stream_status = "connected"
                        delay = 2.0
                        await ws.listen(self._accept_tick)
                    if self._closing:
                        break
                    task = asyncio.current_task()
                    if task is not None and task.cancelling() > 0:
                        break
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    self._stream_status = "off"
                    raise
                except Exception as exc:
                    if self._closing:
                        break
                    self._stream_status = "retrying"
                    _LOG.warning("Yahoo stream interrupted: %s", exc)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 60.0)
        finally:
            if self._closing:
                self._stream_status = "off"

    def _ensure_stream(self) -> None:
        if (
            not self._start_stream
            or self._closing
            or self._stream_status == "unavailable"
            or (self._stream_task and not self._stream_task.done())
        ):
            return
        self._stream_task = asyncio.create_task(self._stream())

    async def close(self) -> None:
        self._closing = True
        if self._stream_task:
            self._stream_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._stream_task
            self._stream_task = None
        self._stream_status = "off"
        await self.service.close()

    def _load(self, symbol: str, interval: MarketInterval, *, offline: bool) -> dict[str, Any]:
        """Legacy synchronous loader backed by `YahooFinanceProvider` (used when injected or testing)."""
        key = (symbol, interval)
        now_mono = time.monotonic()
        paused = now_mono < self._rate_limit_until
        warnings: list[str] = []

        if interval in ("1m", "5m"):
            candle_dataset = "intraday"
            candle_kwargs: dict[str, Any] = {"interval": interval}
        elif interval in ("1d", "1wk", "1mo"):
            candle_dataset = "prices"
            end_d = datetime.now(timezone.utc).date() + timedelta(days=1)
            start_d = end_d - timedelta(days=365 if interval == "1d" else 730)
            candle_kwargs = {"start": start_d, "end": end_d}
        else:
            candle_dataset = "intraday"
            candle_kwargs = {"interval": "5m"}

        cached_acq: Acquisition | None = None
        offline_error: str | None = None
        try:
            cached_acq = self.provider.acquire(symbol, candle_dataset, offline=True, **candle_kwargs)
        except ProviderError as exc:
            offline_error = str(exc)

        cache_fresh = False
        if cached_acq is not None and cached_acq.artifacts:
            retrieved_dt = _parse_iso_datetime(cached_acq.artifacts[0].retrieved_at)
            if retrieved_dt is not None:
                cache_fresh = (datetime.now(timezone.utc) - retrieved_dt).total_seconds() < _SNAPSHOT_TTL

        acq = cached_acq
        base_status: Literal["snapshot", "cached", "stale", "unavailable"] = "unavailable"
        if offline:
            if cached_acq is not None:
                base_status = "cached"
            elif offline_error:
                warnings.append(offline_error)
        elif cached_acq is not None and cache_fresh:
            acq = cached_acq
            base_status = "snapshot"
        elif paused:
            warnings.append("Yahoo rate limit paused downloads briefly; showing cached data.")
            if cached_acq is not None:
                base_status = "cached"
        else:
            try:
                acq = self.provider.acquire(
                    symbol,
                    candle_dataset,
                    offline=False,
                    refresh=(cached_acq is not None),
                    **candle_kwargs,
                )
                art = acq.artifacts[0] if acq.artifacts else None
                if art is not None and art.cache_status == "stale":
                    base_status = "cached"
                    if art.warning:
                        warnings.append(art.warning)
                        if _is_rate_limit_message(art.warning):
                            self._rate_limit_until = time.monotonic() + _SNAPSHOT_TTL
                else:
                    base_status = "snapshot"
                    self._last_fetch[key] = now_mono
            except ProviderError as exc:
                warnings.append(str(exc))
                if _is_rate_limit_message(str(exc)):
                    self._rate_limit_until = time.monotonic() + _SNAPSHOT_TTL
                acq = cached_acq
                base_status = "cached" if cached_acq is not None else "unavailable"

        bars = _candles_from_records(acq.records) if acq is not None else []
        bars_status: Literal["live", "cached", "stale", "unavailable"]
        if not bars:
            bars_status = "unavailable"
        elif base_status == "snapshot":
            bars_status = "live"
        elif base_status in ("cached", "stale"):
            bars_status = base_status
        else:
            bars_status = "unavailable"

        meta = dict(acq.metadata or {}) if acq is not None else {}
        first_rec = acq.records[0] if (acq is not None and acq.records) else {}
        art = acq.artifacts[0] if (acq is not None and acq.artifacts) else None
        retrieved_at = art.retrieved_at if art is not None else None
        currency = str(meta.get("currency") or first_rec.get("currency") or "INR")
        exchange_timezone = meta.get("exchangeTimezoneName")

        price = _as_float(meta.get("regularMarketPrice"))
        previous = (
            _as_float(meta.get("regularMarketPreviousClose"))
            or _as_float(meta.get("previousClose"))
            or _as_float(meta.get("chartPreviousClose"))
        )
        open_px = _as_float(meta.get("regularMarketOpen")) or (bars[-1].open if bars else None)
        day_high = _as_float(meta.get("regularMarketDayHigh")) or _as_float(meta.get("dayHigh"))
        day_low = _as_float(meta.get("regularMarketDayLow")) or _as_float(meta.get("dayLow"))
        year_high = _as_float(meta.get("fiftyTwoWeekHigh"))
        year_low = _as_float(meta.get("fiftyTwoWeekLow"))
        volume = _as_float(meta.get("regularMarketVolume")) or (bars[-1].volume if bars else None)
        market_cap = _as_float(meta.get("marketCap"))
        market_time = _normalize_timestamp(meta.get("regularMarketTime"))
        change = _as_float(meta.get("regularMarketChange"))
        change_percent = _as_float(meta.get("regularMarketChangePercent"))
        if change is None and price is not None and previous is not None and previous != 0:
            change = round(price - previous, 2)
            change_percent = round((price - previous) / previous * 100, 4)

        source: Literal["stream", "quote", "bar", "unavailable"] = "quote" if price is not None else "unavailable"
        quote_status: Literal["live", "snapshot", "cached", "stale", "unavailable"] = (
            base_status if price is not None else "unavailable"
        )

        tick = self._ticks.get(symbol)
        if not offline and tick and time.time() - tick[4] <= _TICK_MAX_AGE:
            price, tick_change, tick_percent, tick_time, _ = tick
            change = tick_change if tick_change is not None else (
                round(price - previous, 2) if previous is not None else None
            )
            change_percent = tick_percent if tick_percent is not None else (
                round((price - previous) / previous * 100, 4) if previous is not None and previous != 0 else None
            )
            market_time = tick_time or market_time
            source = "stream"
            quote_status = "live"
        elif price is None and bars:
            price = bars[-1].close
            previous = bars[-2].close if len(bars) > 1 else previous
            change = round(price - previous, 2) if previous is not None else None
            change_percent = (
                round((price - previous) / previous * 100, 4)
                if previous is not None and previous != 0
                else None
            )
            market_time = market_time or bars[-1].time
            source = "bar"
            quote_status = base_status if base_status != "unavailable" else bars_status

        return {
            "currency": currency,
            "exchange_timezone": exchange_timezone,
            "retrieved_at": retrieved_at,
            "quote_status": quote_status,
            "candles_status": bars_status,
            "quote": MarketQuote(
                price=price,
                previous_close=previous,
                open=open_px,
                day_high=day_high,
                day_low=day_low,
                change=change,
                change_percent=change_percent,
                volume=volume,
                market_cap=market_cap,
                fifty_two_week_high=year_high,
                fifty_two_week_low=year_low,
                market_time=market_time,
                timestamp=market_time,
                market_state=meta.get("marketState"),
                source=source,
            ),
            "bars": bars,
            "day_high": day_high,
            "day_low": day_low,
            "year_high": year_high,
            "year_low": year_low,
            "warning": " ".join(dict.fromkeys(warnings)) or None,
        }

    async def snapshot(
        self, symbol: str = "JPL.NS", interval: MarketInterval = "5m", *, offline: bool = False,
    ) -> MarketSnapshot:
        spec = get_instrument_registry().require(symbol)
        norm = spec.symbol
        instrument = INSTRUMENTS.get(norm) or MarketInstrument(
            symbol=spec.symbol, name=spec.display_name, group=spec.group,
        )

        if self._explicit_provider or os.environ.get("QUANTOUR_LEGACY_PROVIDER_FEED") == "1":
            if not offline:
                self._ensure_stream()
            if self._download_lock is None:
                self._download_lock = asyncio.Lock()
            async with self._download_lock:
                data = await asyncio.to_thread(self._load, norm, interval, offline=offline)
            fetched_at = datetime.now(timezone.utc).isoformat()
            return MarketSnapshot(
                symbol=instrument.symbol,
                name=instrument.name,
                group=instrument.group,
                instrument=instrument,
                currency=data["currency"],
                exchange_timezone=data["exchange_timezone"] or spec.exchange_timezone,
                interval=interval,
                fetched_at=fetched_at,
                retrieved_at=data["retrieved_at"] or fetched_at,
                quote_status=data["quote_status"],
                candles_status=data["candles_status"],
                stream_status=("off" if offline else self._stream_status),
                quote=data["quote"],
                bars=data["bars"],
                day_high=data["day_high"],
                day_low=data["day_low"],
                year_high=data["year_high"],
                year_low=data["year_low"],
                watchlist=list(WATCHLIST),
                warning=data["warning"],
                source_url=f"https://finance.yahoo.com/quote/{instrument.symbol}",
            )

        # Full MarketService storage-backed snapshot
        if self._download_lock is None:
            self._download_lock = asyncio.Lock()
        async with self._download_lock:
            snap = await asyncio.to_thread(self.service.snapshot, norm, interval, offline=offline)
        raw_q = snap["quote"]
        src_map = {
            "stream_tick": "stream",
            "yahoo_quote": "quote",
            "cached_quote": "quote",
            "last_candle": "bar",
            "unavailable": "unavailable",
        }
        q_obj = MarketQuote(
            price=raw_q.get("price"),
            previous_close=raw_q.get("previous_close"),
            open=raw_q.get("open"),
            day_high=raw_q.get("day_high"),
            day_low=raw_q.get("day_low"),
            change=raw_q.get("change"),
            change_percent=raw_q.get("change_percent"),
            volume=raw_q.get("volume"),
            market_cap=raw_q.get("market_cap"),
            fifty_two_week_high=raw_q.get("fifty_two_week_high"),
            fifty_two_week_low=raw_q.get("fifty_two_week_low"),
            market_time=raw_q.get("market_time"),
            timestamp=raw_q.get("market_time"),
            market_state=raw_q.get("market_state"),
            source=src_map.get(raw_q.get("source", "unavailable"), "unavailable"),
        )
        bars_obj = [
            MarketCandle(
                time=b["time"],
                timestamp=b["time"],
                open=b["open"],
                high=b["high"],
                low=b["low"],
                close=b["close"],
                volume=b.get("volume"),
            )
            for b in snap["bars"]
        ]
        stream_state = snap.get("stream_status", "idle")
        stream_map: dict[str, StreamStatus] = {
            "idle": "off",
            "stopped": "off",
            "closed_session": "off",
            "connecting": "connecting",
            "streaming": "connected",
            "paused_rate_limit": "retrying",
            "polling_fallback": "retrying",
            "error": "retrying",
        }
        mapped_stream: StreamStatus = "off" if offline else stream_map.get(stream_state, "off")

        raw_q_status = snap.get("quote_status", "unavailable")
        if offline:
            mapped_q_status: Literal["live", "snapshot", "cached", "stale", "unavailable"] = (
                "unavailable" if raw_q_status == "unavailable" else "cached"
            )
        elif raw_q_status == "ok":
            mapped_q_status = "snapshot"
        elif raw_q_status in ("live", "snapshot", "cached", "stale", "unavailable"):
            mapped_q_status = raw_q_status
        else:
            mapped_q_status = "unavailable"

        c_status: Literal["live", "cached", "stale", "unavailable"] = (
            "live" if snap["candles_status"] == "ok" else (
                "unavailable" if snap["candles_status"] == "unavailable" else (
                    "stale" if snap["candles_status"] == "stale" else "cached"
                )
            )
        )
        return MarketSnapshot(
            symbol=instrument.symbol,
            name=instrument.name,
            group=instrument.group,
            instrument=instrument,
            currency=snap["currency"],
            exchange_timezone=spec.exchange_timezone,
            interval=interval,
            fetched_at=snap["fetched_at"],
            retrieved_at=snap["fetched_at"],
            quote_status=mapped_q_status,
            candles_status=c_status,
            stream_status=mapped_stream,
            quote=q_obj,
            bars=bars_obj,
            day_high=q_obj.day_high,
            day_low=q_obj.day_low,
            year_high=q_obj.fifty_two_week_high,
            year_low=q_obj.fifty_two_week_low,
            watchlist=list(WATCHLIST),
            warning=snap.get("warning"),
            source_url=snap["source_url"],
        )
