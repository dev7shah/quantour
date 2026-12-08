"""Local Market Intelligence Engine (Part 1 of Quantour Continuous Intelligence).

All market instruments, market quotes, OHLCV candles, streaming ticks, and
technical analytics are kept strictly separate from the audited fundamental
DuckDB warehouse (`data/processed/quantour.duckdb`).
"""

from quantour.market.calendar import (
    MarketSessionStatus,
    evaluate_market_session,
    get_trading_calendar,
    is_candle_period_closed,
)
from quantour.market.models import (
    ADJUSTMENT_POLICIES,
    MARKET_INTERVALS,
    AdjustmentPolicy,
    AcquisitionRunRecord,
    FreshnessState,
    InstrumentGroup,
    InstrumentType,
    MarketCandleRecord,
    MarketInterval,
    MarketTickRecord,
    ProviderQuoteRecord,
    ProviderStatusRecord,
    QualityEventRecord,
    StreamHealthState,
)
from quantour.market.registry import (
    InstrumentRegistry,
    InstrumentSpec,
    get_instrument_registry,
    load_instrument_registry,
)

__all__ = [
    "ADJUSTMENT_POLICIES",
    "AcquisitionRunRecord",
    "AdjustmentPolicy",
    "FreshnessState",
    "InstrumentGroup",
    "InstrumentRegistry",
    "InstrumentSpec",
    "InstrumentType",
    "MARKET_INTERVALS",
    "MarketCandleRecord",
    "MarketInterval",
    "MarketSessionStatus",
    "MarketTickRecord",
    "ProviderQuoteRecord",
    "ProviderStatusRecord",
    "QualityEventRecord",
    "StreamHealthState",
    "evaluate_market_session",
    "get_instrument_registry",
    "get_trading_calendar",
    "is_candle_period_closed",
    "load_instrument_registry",
]
