"""Pydantic v2 API response and request contracts for local Market Intelligence endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from quantour.api.schemas import ApiBaseModel
from quantour.market.analytics import (
    CrossInstrumentComparisonReport,
    InstrumentAnalyticsReport,
)
from quantour.market.models import (
    AdjustmentPolicy,
    FreshnessState,
    MarketCandleRecord,
    MarketInterval,
    ProviderQuoteRecord,
)


class MarketSessionModel(ApiBaseModel):
    state: str
    is_open: bool
    as_of_exchange_time: str
    reason: str


class MarketInstrumentItemModel(ApiBaseModel):
    instrument_id: str
    symbol: str
    display_name: str
    instrument_type: str
    group: str
    exchange: str
    provider_exchange_code: str = ""
    currency: str
    exchange_timezone: str
    trading_calendar: str
    industry: str | None = None
    related_company_id: str | None = None
    provider_support_status: str
    supported_intervals: list[MarketInterval]
    supports_streaming: bool
    default_watchlist: bool
    data_source: str
    aliases: list[str] = Field(default_factory=list)
    notes: str | None = None
    in_watchlist: bool = False
    session: MarketSessionModel
    stored_bar_counts: dict[str, int] = Field(default_factory=dict)
    latest_price: float | None = None
    latest_change_pct: float | None = None
    freshness_state: FreshnessState = "unavailable"
    fundamental_coverage_available: bool = False


class MarketInstrumentsResponse(ApiBaseModel):
    total: int
    watchlist_symbols: list[str]
    source_policy: dict[str, str] = Field(default_factory=dict)
    items: list[MarketInstrumentItemModel]


class MarketOverviewItemModel(ApiBaseModel):
    instrument: dict[str, Any]
    quote: ProviderQuoteRecord
    return_1w_pct: float | None = None
    return_1m_pct: float | None = None
    volatility_20d_ann_pct: float | None = None
    daily_bars_cached: int = 0


class MarketOverviewResponse(ApiBaseModel):
    generated_at_utc: str
    instrument_count: int
    watchlist_symbols: list[str]
    rate_limited: bool = False
    errors: dict[str, str] = Field(default_factory=dict)
    stream_status: dict[str, Any] = Field(default_factory=dict)
    items: list[MarketOverviewItemModel]
    fundamental_separation_note: str


class MarketQuotesResponse(ApiBaseModel):
    total: int
    fetched_count: int
    quality_events: int
    rate_limited: bool = False
    errors: dict[str, str] = Field(default_factory=dict)
    quotes: list[ProviderQuoteRecord]


class MarketCandlesResponse(ApiBaseModel):
    instrument: dict[str, Any]
    interval: MarketInterval
    adjustment_policy: AdjustmentPolicy
    status: str
    bar_count: int
    provisional_included: bool = False
    candles: list[MarketCandleRecord]
    warning: str | None = None


class MarketIndicatorsResponse(InstrumentAnalyticsReport):
    """Typed response wrapping full `InstrumentAnalyticsReport` technical & return analysis."""


class MarketCompareResponse(CrossInstrumentComparisonReport):
    """Typed response wrapping `CrossInstrumentComparisonReport`."""


class MarketStatusResponse(ApiBaseModel):
    read_only: bool
    storage_ready: bool
    db_name: str
    db_size_bytes: int
    counts: dict[str, int]
    registry_instrument_count: int
    watchlist_symbols: list[str]
    rate_limit_active: bool = False
    last_error: str | None = None
    stream: dict[str, Any] = Field(default_factory=dict)
    coverage: list[dict[str, Any]] = Field(default_factory=list)
    recent_runs: list[dict[str, Any]] = Field(default_factory=list)


class MarketQualityResponse(ApiBaseModel):
    total: int
    by_severity: dict[str, int] = Field(default_factory=dict)
    by_event_type: dict[str, int] = Field(default_factory=dict)
    events: list[dict[str, Any]] = Field(default_factory=list)


class MarketRefreshRequest(ApiBaseModel):
    symbols: list[str] | None = None
    force: bool = True
    offline: bool = False
    include_history: bool = False
    intervals: list[MarketInterval] = Field(default_factory=lambda: ["1d"])
    period: str | None = None
    incremental: bool = True
    export_parquet: bool = False


class MarketRefreshResponse(ApiBaseModel):
    quotes_fetched: int = 0
    quotes_quality_events: int = 0
    history_status: str | None = None
    bars_written: int = 0
    history_quality_events: int = 0
    per_interval: dict[str, Any] = Field(default_factory=dict)
    rate_limited: bool = False
    errors: dict[str, str] = Field(default_factory=dict)
    parquet_exports: dict[str, str] = Field(default_factory=dict)


class MarketWatchlistRequest(ApiBaseModel):
    symbols: list[str] = Field(min_length=1, max_length=45)
    watchlist_id: str = "default"


class MarketWatchlistResponse(ApiBaseModel):
    watchlist_id: str = "default"
    symbols: list[str]


class MarketStreamControlRequest(ApiBaseModel):
    action: Literal["start", "stop", "status"] = "status"
    symbols: list[str] | None = None
    force_even_if_closed: bool = False


class MarketStreamControlResponse(ApiBaseModel):
    action: str
    status: dict[str, Any]
