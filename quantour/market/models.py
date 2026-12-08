"""Typed Pydantic models and constants for Quantour Market Intelligence."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MarketInterval = Literal["1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo"]
MARKET_INTERVALS: tuple[MarketInterval, ...] = ("1m", "2m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo")

AdjustmentPolicy = Literal["raw_unadjusted", "dividend_split_adjusted"]
ADJUSTMENT_POLICIES: tuple[AdjustmentPolicy, ...] = ("raw_unadjusted", "dividend_split_adjusted")

InstrumentType = Literal["equity", "index", "currency", "future"]
InstrumentGroup = Literal[
    "telecom_peers",
    "banking_core",
    "banking_peers",
    "indian_indices",
    "global_benchmarks",
    "fx",
    "commodities",
]

FreshnessState = Literal[
    "streaming",
    "recently_updated",
    "delayed",
    "cached",
    "historical",
    "market_closed",
    "unavailable",
]

StreamHealthState = Literal[
    "idle",
    "connecting",
    "streaming",
    "polling_fallback",
    "closed_session",
    "paused_rate_limit",
    "stopped",
    "error",
]

SessionState = Literal[
    "regular",
    "pre_market",
    "after_market",
    "closed_weekend",
    "closed_holiday",
    "closed_after_hours",
]


class MarketBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MarketCandleRecord(MarketBaseModel):
    """Normalized OHLCV bar stored with explicit provisional/finalized state and adjustment metadata."""

    instrument_id: str
    symbol: str
    interval: MarketInterval
    timestamp_utc: datetime
    timestamp_exchange: str
    open: float
    high: float
    low: float
    close: float
    adj_close: float | None = None
    volume: float | None = None
    dividends: float | None = None
    stock_splits: float | None = None
    is_provisional: bool = False
    is_finalized: bool = True
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted"
    data_source: str = "yahoo_finance"
    acquired_at_utc: datetime | None = None
    tick_count: int = 0


class MarketTickRecord(MarketBaseModel):
    """Normalized streaming tick received over Yahoo WebSocket."""

    instrument_id: str
    symbol: str
    price: float
    timestamp_utc: datetime
    change: float | None = None
    change_pct: float | None = None
    day_volume: float | None = None
    last_size: float | None = None
    exchange: str | None = None
    market_hours: int | None = None
    data_source: str = "yahoo_websocket"
    received_at_utc: datetime


class ProviderQuoteRecord(MarketBaseModel):
    """Comprehensive market quote distinguishing provider-reported fields from Quantour-derived fields."""

    instrument_id: str
    symbol: str
    display_name: str
    instrument_type: str
    group: str
    exchange: str
    full_exchange_name: str | None = None
    currency: str | None = None
    exchange_timezone: str
    provider_market_state: str | None = None
    session_state: SessionState = "closed_after_hours"

    # Primary price & session metrics (provider-reported unless calculated flags denote otherwise)
    price: float | None = None
    previous_close: float | None = None
    open: float | None = None
    day_high: float | None = None
    day_low: float | None = None
    change: float | None = None
    change_pct: float | None = None
    calculated_change: float | None = None
    calculated_change_pct: float | None = None
    volume: float | None = None
    average_volume: float | None = None
    average_volume_10d: float | None = None
    market_cap: float | None = None
    fifty_two_week_high: float | None = None
    fifty_two_week_low: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None

    # Optional provider valuation metadata (kept separate from audited Quantour filings; None if absent)
    trailing_pe: float | None = None
    forward_pe: float | None = None
    price_to_book: float | None = None
    enterprise_value: float | None = None
    dividend_yield: float | None = None
    eps_trailing: float | None = None
    beta: float | None = None
    shares_outstanding: float | None = None
    fifty_day_average: float | None = None
    two_hundred_day_average: float | None = None

    # Provenance & freshness
    market_time_utc: datetime | None = None
    market_time_exchange: str | None = None
    acquired_at_utc: datetime | None = None
    exchange_data_delayed_by: int | None = None
    data_age_seconds: float | None = None
    freshness_state: FreshnessState = "unavailable"
    price_source: Literal["stream_tick", "yahoo_quote", "cached_quote", "last_candle", "unavailable"] = "unavailable"
    provider_status: Literal["ok", "cached", "stale", "unavailable"] = "unavailable"
    calculation_notes: str = (
        "Quote fields are provider-reported by Yahoo Finance; calculated_change/pct and freshness_state "
        "are computed by Quantour. Valuation ratios are market metadata and are never merged into audited filings."
    )
    data_source: str = "yahoo_finance"


class QualityEventRecord(MarketBaseModel):
    """Non-destructive market data quality finding recorded for diagnostics and transparency."""

    event_id: str
    symbol: str
    instrument_id: str
    interval: str | None = None
    event_type: str
    severity: Literal["INFO", "WARNING", "ERROR"] = "WARNING"
    timestamp_utc: datetime | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    detected_at_utc: datetime


class AcquisitionRunRecord(MarketBaseModel):
    """Operational acquisition ledger record for market refresh, backfill, or stream batches."""

    run_id: str
    operation: Literal["quote_refresh", "history_backfill", "snapshot", "stream_flush", "parquet_export"]
    symbols: list[str] = Field(default_factory=list)
    intervals: list[str] = Field(default_factory=list)
    status: Literal["ok", "partial", "cached", "rate_limited", "error"]
    bars_written: int = 0
    quotes_written: int = 0
    ticks_written: int = 0
    quality_events: int = 0
    started_at_utc: datetime
    finished_at_utc: datetime
    error_message: str | None = None


class ProviderStatusRecord(MarketBaseModel):
    """Per-(symbol, interval) stored coverage watermark & provider health status."""

    symbol: str
    instrument_id: str
    interval: str
    earliest_bar_utc: datetime | None = None
    latest_bar_utc: datetime | None = None
    bar_count: int = 0
    provisional_bar_count: int = 0
    last_quote_utc: datetime | None = None
    last_tick_utc: datetime | None = None
    last_refresh_utc: datetime | None = None
    last_error: str | None = None
    backoff_until_utc: datetime | None = None
    stream_state: StreamHealthState = "idle"
    consecutive_failures: int = 0
