"""Market data integrity validation, gap detection, and quality event generation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import math
from typing import Iterable

from quantour.market.calendar import candle_closes_by, evaluate_market_session, get_trading_calendar, is_expected_trading_timestamp
from quantour.market.models import (
    MarketCandleRecord,
    MarketInterval,
    MarketTickRecord,
    ProviderQuoteRecord,
    QualityEventRecord,
)
from quantour.market.registry import InstrumentSpec

_INTERVAL_STEP: dict[MarketInterval, timedelta] = {
    "1m": timedelta(minutes=1),
    "2m": timedelta(minutes=2),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "1wk": timedelta(days=7),
    "1mo": timedelta(days=28),
}


def _event_id(*parts: object) -> str:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]
    return f"mqe_{digest}"


def validate_candles(
    spec: InstrumentSpec,
    interval: MarketInterval,
    candles: Iterable[MarketCandleRecord],
    *,
    now_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> tuple[list[MarketCandleRecord], list[QualityEventRecord]]:
    """Validate OHLCV candles without silently deleting suspicious rows.

    Out-of-domain non-finite values are rejected structurally only when OHLC numbers cannot be represented;
    all structural/economic anomalies are recorded as `QualityEventRecord`s alongside preserved rows.
    A bounded download can truncate its last bar. Exclude bars spanning the cutoff before storing them.
    """
    now = now_utc or datetime.now(timezone.utc)
    sorted_bars = sorted(candles, key=lambda b: (b.timestamp_utc, not b.is_provisional))
    events: list[QualityEventRecord] = []
    seen_ts: set[tuple[datetime, bool]] = set()
    accepted: list[MarketCandleRecord] = []
    step = _INTERVAL_STEP[interval]
    prev_bar: MarketCandleRecord | None = None

    for bar in sorted_bars:
        if end_utc is not None and not candle_closes_by(spec.trading_calendar, bar.timestamp_utc, interval, end_utc):
            continue
        key = (bar.timestamp_utc, bar.is_provisional)
        if key in seen_ts:
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "duplicate_bar", bar.timestamp_utc.isoformat(), bar.is_provisional),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="duplicate_timestamp",
                    severity="WARNING",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"Duplicate {interval} candle timestamp detected for {spec.symbol}.",
                    details={"is_provisional": bar.is_provisional},
                    detected_at_utc=now,
                )
            )
            continue
        seen_ts.add(key)

        ohlc = (bar.open, bar.high, bar.low, bar.close)
        if not all(math.isfinite(v) for v in ohlc):
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "non_finite", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="non_finite_ohlc",
                    severity="ERROR",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"Non-finite OHLC values rejected in {interval} candle for {spec.symbol}.",
                    detected_at_utc=now,
                )
            )
            continue

        if min(ohlc) <= 0:
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "non_positive", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="non_positive_price",
                    severity="WARNING",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"Non-positive OHLC price recorded in {spec.symbol} ({interval}).",
                    details={"open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close},
                    detected_at_utc=now,
                )
            )

        if bar.high < max(bar.open, bar.close, bar.low) or bar.low > min(bar.open, bar.close, bar.low):
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "ohlc_bounds", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="ohlc_bounds_violation",
                    severity="ERROR",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"OHLC range invariant violated ({bar.low}..{bar.high} vs O={bar.open}, C={bar.close}).",
                    details={"open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close},
                    detected_at_utc=now,
                )
            )

        if bar.volume is not None and bar.volume < 0:
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "neg_vol", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="negative_volume",
                    severity="WARNING",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"Negative volume ({bar.volume}) reported in {spec.symbol} ({interval}).",
                    details={"volume": bar.volume},
                    detected_at_utc=now,
                )
            )

        if bar.timestamp_utc > now + timedelta(minutes=10):
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "future_ts", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="future_timestamp",
                    severity="WARNING",
                    timestamp_utc=bar.timestamp_utc,
                    message=f"Future timestamp {bar.timestamp_utc.isoformat()} detected for {spec.symbol}.",
                    detected_at_utc=now,
                )
            )

        if bar.is_provisional:
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, interval, "provisional", bar.timestamp_utc.isoformat()),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    interval=interval,
                    event_type="provisional_intraday_bar",
                    severity="INFO",
                    timestamp_utc=bar.timestamp_utc,
                    message=(
                        f"Provisional unfinished {interval} candle assembled from streaming ticks."
                        if bar.tick_count > 0
                        else f"Provisional unfinished {interval} candle retained (active session not yet closed)."
                    ),
                    details={"tick_count": bar.tick_count, "data_source": bar.data_source},
                    detected_at_utc=now,
                )
            )

        if prev_bar is not None and not bar.is_provisional and not prev_bar.is_provisional:
            if interval in ("1m", "2m", "5m", "15m", "30m"):
                cal = get_trading_calendar(spec.trading_calendar)
                prev_local = prev_bar.timestamp_utc.astimezone(cal.tz)
                curr_local = bar.timestamp_utc.astimezone(cal.tz)
                delta = bar.timestamp_utc - prev_bar.timestamp_utc
                if prev_local.date() == curr_local.date() and delta > step * 2:
                    if is_expected_trading_timestamp(spec.trading_calendar, prev_bar.timestamp_utc + step):
                        missing_steps = int(delta // step) - 1
                        events.append(
                            QualityEventRecord(
                                event_id=_event_id(spec.symbol, interval, "intraday_gap", prev_bar.timestamp_utc.isoformat(), bar.timestamp_utc.isoformat()),
                                symbol=spec.symbol,
                                instrument_id=spec.instrument_id,
                                interval=interval,
                                event_type="missing_intraday_bars",
                                severity="INFO",
                                timestamp_utc=bar.timestamp_utc,
                                message=f"Detected gap of ~{missing_steps} missing {interval} bar(s) within same session.",
                                details={
                                    "previous_utc": prev_bar.timestamp_utc.isoformat(),
                                    "current_utc": bar.timestamp_utc.isoformat(),
                                    "missing_bars_estimate": missing_steps,
                                },
                                detected_at_utc=now,
                            )
                        )
            elif interval == "1d" and prev_bar.close > 0:
                raw_jump = abs(bar.close - prev_bar.close) / prev_bar.close
                if bar.stock_splits and bar.stock_splits not in (0.0, 1.0):
                    events.append(
                        QualityEventRecord(
                            event_id=_event_id(spec.symbol, interval, "split", bar.timestamp_utc.isoformat()),
                            symbol=spec.symbol,
                            instrument_id=spec.instrument_id,
                            interval=interval,
                            event_type="corporate_action_split",
                            severity="INFO",
                            timestamp_utc=bar.timestamp_utc,
                            message=f"Stock split factor {bar.stock_splits} recorded for {spec.symbol}.",
                            details={"stock_splits": bar.stock_splits},
                            detected_at_utc=now,
                        )
                    )
                elif raw_jump >= 0.35 and bar.adj_close and prev_bar.adj_close and prev_bar.adj_close > 0:
                    adj_jump = abs(bar.adj_close - prev_bar.adj_close) / prev_bar.adj_close
                    if abs(raw_jump - adj_jump) >= 0.2:
                        events.append(
                            QualityEventRecord(
                                event_id=_event_id(spec.symbol, interval, "unadjusted_discontinuity", bar.timestamp_utc.isoformat()),
                                symbol=spec.symbol,
                                instrument_id=spec.instrument_id,
                                interval=interval,
                                event_type="potential_split_discontinuity",
                                severity="WARNING",
                                timestamp_utc=bar.timestamp_utc,
                                message=f"Large raw price jump ({raw_jump:.1%}) vs adjusted ({adj_jump:.1%}); verify split/bonus adjustment.",
                                details={"raw_jump": round(raw_jump, 4), "adj_jump": round(adj_jump, 4)},
                                detected_at_utc=now,
                            )
                        )

        accepted.append(bar)
        prev_bar = bar

    return accepted, events


def validate_quote(
    spec: InstrumentSpec,
    quote: ProviderQuoteRecord,
    *,
    now_utc: datetime | None = None,
    stale_after_seconds: int = 180,
) -> list[QualityEventRecord]:
    """Check quote currency alignment, missing fields, and open-session staleness."""
    now = now_utc or datetime.now(timezone.utc)
    events: list[QualityEventRecord] = []

    if quote.currency and quote.currency.upper() != spec.currency.upper():
        events.append(
            QualityEventRecord(
                event_id=_event_id(spec.symbol, "currency_mismatch", quote.currency),
                symbol=spec.symbol,
                instrument_id=spec.instrument_id,
                event_type="currency_mismatch",
                severity="ERROR",
                timestamp_utc=quote.market_time_utc,
                message=f"Provider currency {quote.currency} differs from registry currency {spec.currency}.",
                details={"provider_currency": quote.currency, "expected_currency": spec.currency},
                detected_at_utc=now,
            )
        )

    session = evaluate_market_session(
        spec.trading_calendar, now_utc=now, provider_market_state=quote.provider_market_state
    )
    if session.is_open and quote.market_time_utc is not None:
        age = (now - quote.market_time_utc).total_seconds()
        delay_pad = max(0, (quote.exchange_data_delayed_by or 0) * 60)
        if age > stale_after_seconds + delay_pad:
            events.append(
                QualityEventRecord(
                    event_id=_event_id(spec.symbol, "stale_quote", int(quote.market_time_utc.timestamp())),
                    symbol=spec.symbol,
                    instrument_id=spec.instrument_id,
                    event_type="stale_open_session_quote",
                    severity="WARNING",
                    timestamp_utc=quote.market_time_utc,
                    message=f"Open-session quote for {spec.symbol} is {int(age)}s old (beyond {stale_after_seconds + delay_pad}s budget).",
                    details={"age_seconds": round(age, 1), "delay_minutes": quote.exchange_data_delayed_by},
                    detected_at_utc=now,
                )
            )
    return events


def should_accept_tick(
    tick: MarketTickRecord,
    previous_tick: MarketTickRecord | None,
) -> tuple[bool, str | None]:
    """Validate incoming streaming tick against monotonicity, positivity, and duplicate rules."""
    if not math.isfinite(tick.price) or tick.price <= 0:
        return False, "non_positive_tick_price"
    if previous_tick is not None:
        if tick.timestamp_utc < previous_tick.timestamp_utc:
            return False, "out_of_order_tick"
        if (
            tick.timestamp_utc == previous_tick.timestamp_utc
            and tick.price == previous_tick.price
            and tick.day_volume == previous_tick.day_volume
        ):
            return False, "duplicate_tick"
    return True, None
