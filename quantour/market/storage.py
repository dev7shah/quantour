"""Isolated local DuckDB + Parquet storage for Quantour Market Intelligence.

Stores all market instruments, quotes, ticks, finalized and provisional candles,
provider watermarks, acquisition runs, quality events, and local watchlist
preferences inside `data/provider_cache/market_intelligence.duckdb` — completely
separate from the audited fundamental `data/processed/quantour.duckdb` warehouse.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Iterator

import duckdb
import pandas as pd

from quantour.market.calendar import candle_period_end_utc

from quantour.market.models import (
    AcquisitionRunRecord,
    AdjustmentPolicy,
    MarketCandleRecord,
    MarketInterval,
    MarketTickRecord,
    ProviderQuoteRecord,
    ProviderStatusRecord,
    QualityEventRecord,
)
from quantour.market.registry import InstrumentRegistry, InstrumentSpec, get_instrument_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MARKET_DB_PATH = REPO_ROOT / "data" / "provider_cache" / "market_intelligence.duckdb"
DEFAULT_MARKET_PARQUET_DIR = REPO_ROOT / "data" / "provider_cache" / "market_parquet"

_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS market_instruments (
    instrument_id VARCHAR PRIMARY KEY,
    symbol VARCHAR NOT NULL UNIQUE,
    display_name VARCHAR NOT NULL,
    instrument_type VARCHAR NOT NULL,
    instrument_group VARCHAR NOT NULL,
    exchange VARCHAR NOT NULL,
    provider_exchange_code VARCHAR,
    currency VARCHAR NOT NULL,
    exchange_timezone VARCHAR NOT NULL,
    trading_calendar VARCHAR NOT NULL,
    industry VARCHAR,
    related_company_id VARCHAR,
    provider_support_status VARCHAR NOT NULL,
    supports_streaming BOOLEAN NOT NULL,
    default_watchlist BOOLEAN NOT NULL,
    data_source VARCHAR NOT NULL,
    aliases_json VARCHAR NOT NULL,
    supported_intervals_json VARCHAR NOT NULL,
    notes VARCHAR,
    updated_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS market_quotes (
    symbol VARCHAR PRIMARY KEY,
    instrument_id VARCHAR NOT NULL,
    market_time_utc TIMESTAMPTZ,
    acquired_at_utc TIMESTAMPTZ NOT NULL,
    freshness_state VARCHAR NOT NULL,
    price_source VARCHAR NOT NULL,
    price DOUBLE,
    previous_close DOUBLE,
    change DOUBLE,
    change_pct DOUBLE,
    volume DOUBLE,
    payload_json VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS market_ticks (
    symbol VARCHAR NOT NULL,
    instrument_id VARCHAR NOT NULL,
    timestamp_utc TIMESTAMPTZ NOT NULL,
    price DOUBLE NOT NULL,
    change DOUBLE,
    change_pct DOUBLE,
    day_volume DOUBLE,
    last_size DOUBLE,
    exchange VARCHAR,
    market_hours INTEGER,
    data_source VARCHAR NOT NULL,
    received_at_utc TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (symbol, timestamp_utc, price)
);

CREATE TABLE IF NOT EXISTS market_candles (
    symbol VARCHAR NOT NULL,
    instrument_id VARCHAR NOT NULL,
    interval VARCHAR NOT NULL,
    timestamp_utc TIMESTAMPTZ NOT NULL,
    timestamp_exchange VARCHAR NOT NULL,
    open DOUBLE NOT NULL,
    high DOUBLE NOT NULL,
    low DOUBLE NOT NULL,
    close DOUBLE NOT NULL,
    adj_close DOUBLE,
    volume DOUBLE,
    dividends DOUBLE,
    stock_splits DOUBLE,
    is_provisional BOOLEAN NOT NULL,
    is_finalized BOOLEAN NOT NULL,
    adjustment_policy VARCHAR NOT NULL,
    data_source VARCHAR NOT NULL,
    acquired_at_utc TIMESTAMPTZ,
    tick_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (symbol, interval, timestamp_utc, is_provisional)
);

CREATE TABLE IF NOT EXISTS market_provider_status (
    symbol VARCHAR NOT NULL,
    instrument_id VARCHAR NOT NULL,
    interval VARCHAR NOT NULL,
    earliest_bar_utc TIMESTAMPTZ,
    latest_bar_utc TIMESTAMPTZ,
    bar_count INTEGER NOT NULL DEFAULT 0,
    provisional_bar_count INTEGER NOT NULL DEFAULT 0,
    last_quote_utc TIMESTAMPTZ,
    last_tick_utc TIMESTAMPTZ,
    last_refresh_utc TIMESTAMPTZ,
    last_error VARCHAR,
    backoff_until_utc TIMESTAMPTZ,
    stream_state VARCHAR NOT NULL DEFAULT 'idle',
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (symbol, interval)
);

CREATE TABLE IF NOT EXISTS market_acquisition_runs (
    run_id VARCHAR PRIMARY KEY,
    operation VARCHAR NOT NULL,
    symbols_json VARCHAR NOT NULL,
    intervals_json VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    bars_written INTEGER NOT NULL,
    quotes_written INTEGER NOT NULL,
    ticks_written INTEGER NOT NULL,
    quality_events INTEGER NOT NULL,
    started_at_utc TIMESTAMPTZ NOT NULL,
    finished_at_utc TIMESTAMPTZ NOT NULL,
    error_message VARCHAR
);

CREATE TABLE IF NOT EXISTS market_data_quality_events (
    event_id VARCHAR PRIMARY KEY,
    symbol VARCHAR NOT NULL,
    instrument_id VARCHAR NOT NULL,
    interval VARCHAR,
    event_type VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    timestamp_utc TIMESTAMPTZ,
    message VARCHAR NOT NULL,
    details_json VARCHAR NOT NULL,
    detected_at_utc TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS market_watchlists (
    watchlist_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    symbols_json VARCHAR NOT NULL,
    updated_at_utc TIMESTAMPTZ NOT NULL
);
"""


def resolve_market_db_path(db_path: Path | str | None = None) -> Path:
    env_override = os.environ.get("QUANTOUR_LOCAL_MARKET_DB_PATH")
    raw = Path(db_path) if db_path is not None else (Path(env_override) if env_override else DEFAULT_MARKET_DB_PATH)
    return raw.expanduser().resolve()


def _lock_for(path: Path) -> threading.RLock:
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(path)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[path] = lock
        return lock


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class MarketStore:
    """Thread-safe DuckDB + optional Parquet repository for local market intelligence."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        read_only: bool = False,
        parquet_dir: Path | str | None = None,
    ) -> None:
        self.db_path = resolve_market_db_path(db_path)
        self.read_only = read_only
        self.parquet_dir = (
            Path(parquet_dir).expanduser().resolve()
            if parquet_dir is not None
            else self.db_path.parent / "market_parquet"
        )
        self._lock = _lock_for(self.db_path)
        self._schema_initialized = False

    def exists(self) -> bool:
        return self.db_path.is_file()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
        if write and self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        if not write and self.read_only and not self.db_path.is_file():
            raise FileNotFoundError(f"Local market database not found at {self.db_path}.")
        with self._lock:
            if not self.read_only:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            use_ro = self.read_only and not write
            last_exc: Exception | None = None
            conn: duckdb.DuckDBPyConnection | None = None
            for attempt in range(8):
                try:
                    conn = duckdb.connect(str(self.db_path), read_only=use_ro)
                    break
                except duckdb.IOException as exc:
                    last_exc = exc
                    time.sleep(0.05 * (attempt + 1))
            if conn is None:
                assert last_exc is not None
                raise last_exc
            try:
                if not use_ro and not self._schema_initialized:
                    conn.execute(_SCHEMA_SQL)
                    self._schema_initialized = True
                yield conn
            finally:
                conn.close()

    def initialize(self, registry: InstrumentRegistry | None = None) -> None:
        with self._connect(write=True):
            pass
        if registry is not None:
            self.sync_instruments(registry)

    def sync_instruments(self, registry: InstrumentRegistry | None = None) -> int:
        if self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        reg = registry or get_instrument_registry()
        now = datetime.now(timezone.utc)
        rows = [
            (
                spec.instrument_id,
                spec.symbol,
                spec.display_name,
                spec.instrument_type,
                spec.group,
                spec.exchange,
                spec.provider_exchange_code,
                spec.currency,
                spec.exchange_timezone,
                spec.trading_calendar,
                spec.industry,
                spec.related_company_id,
                spec.provider_support_status,
                spec.supports_streaming,
                spec.default_watchlist,
                spec.data_source,
                json.dumps(spec.aliases),
                json.dumps(spec.supported_intervals),
                spec.notes,
                now,
            )
            for spec in reg.all()
        ]
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO market_instruments (
                    instrument_id, symbol, display_name, instrument_type, instrument_group,
                    exchange, provider_exchange_code, currency, exchange_timezone, trading_calendar,
                    industry, related_company_id, provider_support_status, supports_streaming,
                    default_watchlist, data_source, aliases_json, supported_intervals_json, notes, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (instrument_id) DO UPDATE SET
                    symbol = excluded.symbol,
                    display_name = excluded.display_name,
                    instrument_type = excluded.instrument_type,
                    instrument_group = excluded.instrument_group,
                    exchange = excluded.exchange,
                    provider_exchange_code = excluded.provider_exchange_code,
                    currency = excluded.currency,
                    exchange_timezone = excluded.exchange_timezone,
                    trading_calendar = excluded.trading_calendar,
                    industry = excluded.industry,
                    related_company_id = excluded.related_company_id,
                    provider_support_status = excluded.provider_support_status,
                    supports_streaming = excluded.supports_streaming,
                    default_watchlist = excluded.default_watchlist,
                    data_source = excluded.data_source,
                    aliases_json = excluded.aliases_json,
                    supported_intervals_json = excluded.supported_intervals_json,
                    notes = excluded.notes,
                    updated_at_utc = excluded.updated_at_utc
                """,
                rows,
            )
        return len(rows)

    def upsert_quotes(self, quotes: list[ProviderQuoteRecord]) -> int:
        if self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        if not quotes:
            return 0
        now = datetime.now(timezone.utc)
        rows = [
            (
                q.symbol,
                q.instrument_id,
                _utc(q.market_time_utc),
                _utc(q.acquired_at_utc) or now,
                q.freshness_state,
                q.price_source,
                q.price,
                q.previous_close,
                q.change,
                q.change_pct,
                q.volume,
                q.model_dump_json(),
            )
            for q in quotes
        ]
        with self._connect(write=True) as conn:
            conn.executemany(
                """
                INSERT INTO market_quotes (
                    symbol, instrument_id, market_time_utc, acquired_at_utc,
                    freshness_state, price_source, price, previous_close,
                    change, change_pct, volume, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (symbol) DO UPDATE SET
                    instrument_id = excluded.instrument_id,
                    market_time_utc = excluded.market_time_utc,
                    acquired_at_utc = excluded.acquired_at_utc,
                    freshness_state = excluded.freshness_state,
                    price_source = excluded.price_source,
                    price = excluded.price,
                    previous_close = excluded.previous_close,
                    change = excluded.change,
                    change_pct = excluded.change_pct,
                    volume = excluded.volume,
                    payload_json = excluded.payload_json
                WHERE market_quotes.acquired_at_utc IS NULL
                   OR COALESCE(excluded.acquired_at_utc, market_quotes.acquired_at_utc) >= market_quotes.acquired_at_utc
                """,
                rows,
            )
            for q in quotes:
                conn.execute(
                    """
                    INSERT INTO market_provider_status (
                        symbol, instrument_id, interval, last_quote_utc, last_refresh_utc
                    ) VALUES (?, ?, '__quote__', ?, ?)
                    ON CONFLICT (symbol, interval) DO UPDATE SET
                        last_quote_utc = excluded.last_quote_utc,
                        last_refresh_utc = excluded.last_refresh_utc
                    """,
                    [q.symbol, q.instrument_id, _utc(q.market_time_utc), _utc(q.acquired_at_utc) or now],
                )
        return len(rows)

    def insert_ticks(self, ticks: list[MarketTickRecord], *, max_per_symbol: int = 5000) -> int:
        if self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        if not ticks:
            return 0
        with self._connect(write=True) as conn:
            tick_df = pd.DataFrame(
                {
                    "symbol": [t.symbol for t in ticks],
                    "instrument_id": [t.instrument_id for t in ticks],
                    "timestamp_utc": pd.to_datetime([_utc(t.timestamp_utc) for t in ticks], utc=True),
                    "price": pd.Series([float(t.price) for t in ticks], dtype="float64"),
                    "change": pd.Series([t.change for t in ticks], dtype="float64"),
                    "change_pct": pd.Series([t.change_pct for t in ticks], dtype="float64"),
                    "day_volume": pd.Series([t.day_volume for t in ticks], dtype="float64"),
                    "last_size": pd.Series([t.last_size for t in ticks], dtype="float64"),
                    "exchange": [t.exchange for t in ticks],
                    "market_hours": pd.Series([t.market_hours for t in ticks], dtype="Int64"),
                    "data_source": [t.data_source for t in ticks],
                    "received_at_utc": pd.to_datetime([_utc(t.received_at_utc) for t in ticks], utc=True),
                }
            )
            conn.register("_stage_ticks", tick_df)
            try:
                conn.execute(
                    """
                    INSERT INTO market_ticks (
                        symbol, instrument_id, timestamp_utc, price, change, change_pct,
                        day_volume, last_size, exchange, market_hours, data_source, received_at_utc
                    )
                    SELECT
                        CAST(symbol AS VARCHAR),
                        CAST(instrument_id AS VARCHAR),
                        CAST(timestamp_utc AS TIMESTAMPTZ),
                        CAST(price AS DOUBLE),
                        CAST(change AS DOUBLE),
                        CAST(change_pct AS DOUBLE),
                        CAST(day_volume AS DOUBLE),
                        CAST(last_size AS DOUBLE),
                        CAST(exchange AS VARCHAR),
                        CAST(market_hours AS INTEGER),
                        CAST(data_source AS VARCHAR),
                        CAST(received_at_utc AS TIMESTAMPTZ)
                    FROM _stage_ticks
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol, timestamp_utc, price ORDER BY received_at_utc DESC NULLS LAST) = 1
                    ON CONFLICT (symbol, timestamp_utc, price) DO NOTHING
                    """
                )
            finally:
                conn.unregister("_stage_ticks")
            touched = {
                s: max(_utc(t.timestamp_utc) for t in ticks if t.symbol == s)
                for s in {t.symbol for t in ticks}
            }
            for sym, latest in touched.items():
                inst_id = next(t.instrument_id for t in ticks if t.symbol == sym)
                conn.execute(
                    """
                    INSERT INTO market_provider_status (symbol, instrument_id, interval, last_tick_utc)
                    VALUES (?, ?, '__quote__', ?)
                    ON CONFLICT (symbol, interval) DO UPDATE SET
                        last_tick_utc = excluded.last_tick_utc
                    """,
                    [sym, inst_id, latest],
                )
                conn.execute(
                    """
                    DELETE FROM market_ticks
                    WHERE symbol = ?
                      AND (timestamp_utc, price) NOT IN (
                          SELECT timestamp_utc, price FROM market_ticks
                          WHERE symbol = ?
                          ORDER BY timestamp_utc DESC
                          LIMIT ?
                      )
                    """,
                    [sym, sym, max_per_symbol],
                )
        return len(ticks)

    def upsert_candles(self, candles: list[MarketCandleRecord]) -> int:
        if self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        if not candles:
            return 0
        now = datetime.now(timezone.utc)
        pairs = {(c.symbol, c.instrument_id, c.interval) for c in candles}

        with self._connect(write=True) as conn:
            candle_df = pd.DataFrame(
                {
                    "symbol": [c.symbol for c in candles],
                    "instrument_id": [c.instrument_id for c in candles],
                    "interval": [c.interval for c in candles],
                    "timestamp_utc": pd.to_datetime([_utc(c.timestamp_utc) for c in candles], utc=True),
                    "timestamp_exchange": [c.timestamp_exchange for c in candles],
                    "open": pd.Series([float(c.open) for c in candles], dtype="float64"),
                    "high": pd.Series([float(c.high) for c in candles], dtype="float64"),
                    "low": pd.Series([float(c.low) for c in candles], dtype="float64"),
                    "close": pd.Series([float(c.close) for c in candles], dtype="float64"),
                    "adj_close": pd.Series([c.adj_close for c in candles], dtype="float64"),
                    "volume": pd.Series([c.volume for c in candles], dtype="float64"),
                    "dividends": pd.Series([c.dividends for c in candles], dtype="float64"),
                    "stock_splits": pd.Series([c.stock_splits for c in candles], dtype="float64"),
                    "is_provisional": pd.Series([bool(c.is_provisional) for c in candles], dtype="bool"),
                    "is_finalized": pd.Series([bool(c.is_finalized) for c in candles], dtype="bool"),
                    "adjustment_policy": [c.adjustment_policy for c in candles],
                    "data_source": [c.data_source for c in candles],
                    "acquired_at_utc": pd.to_datetime([_utc(c.acquired_at_utc) or now for c in candles], utc=True),
                    "tick_count": pd.Series([int(c.tick_count or 0) for c in candles], dtype="int64"),
                }
            )
            conn.register("_stage_candles", candle_df)
            try:
                conn.execute(
                    """
                    INSERT INTO market_candles (
                        symbol, instrument_id, interval, timestamp_utc, timestamp_exchange,
                        open, high, low, close, adj_close, volume, dividends, stock_splits,
                        is_provisional, is_finalized, adjustment_policy, data_source, acquired_at_utc, tick_count
                    )
                    SELECT
                        CAST(symbol AS VARCHAR),
                        CAST(instrument_id AS VARCHAR),
                        CAST(interval AS VARCHAR),
                        CAST(timestamp_utc AS TIMESTAMPTZ),
                        CAST(timestamp_exchange AS VARCHAR),
                        CAST(open AS DOUBLE),
                        CAST(high AS DOUBLE),
                        CAST(low AS DOUBLE),
                        CAST(close AS DOUBLE),
                        CAST(adj_close AS DOUBLE),
                        CAST(volume AS DOUBLE),
                        CAST(dividends AS DOUBLE),
                        CAST(stock_splits AS DOUBLE),
                        CAST(is_provisional AS BOOLEAN),
                        CAST(is_finalized AS BOOLEAN),
                        CAST(adjustment_policy AS VARCHAR),
                        CAST(data_source AS VARCHAR),
                        CAST(acquired_at_utc AS TIMESTAMPTZ),
                        CAST(tick_count AS INTEGER)
                    FROM _stage_candles
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol, interval, timestamp_utc, is_provisional ORDER BY acquired_at_utc DESC NULLS LAST) = 1
                    ON CONFLICT (symbol, interval, timestamp_utc, is_provisional) DO UPDATE SET
                        timestamp_exchange = excluded.timestamp_exchange,
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        adj_close = excluded.adj_close,
                        volume = excluded.volume,
                        dividends = excluded.dividends,
                        stock_splits = excluded.stock_splits,
                        is_finalized = excluded.is_finalized,
                        adjustment_policy = excluded.adjustment_policy,
                        data_source = excluded.data_source,
                        acquired_at_utc = excluded.acquired_at_utc,
                        tick_count = excluded.tick_count
                    WHERE market_candles.acquired_at_utc IS NULL
                       OR COALESCE(excluded.acquired_at_utc, market_candles.acquired_at_utc) >= market_candles.acquired_at_utc
                    """
                )
            finally:
                conn.unregister("_stage_candles")
            # Finalized candles ALWAYS take precedence over provisional candles:
            # clear any provisional bars at or before the latest finalized timestamp per (symbol, interval).
            # Never delete existing finalized (`is_provisional = FALSE`) bars when provisional bars are replayed.
            for sym, _, iv in pairs:
                max_final_row = conn.execute(
                    """
                    SELECT MAX(timestamp_utc) FROM market_candles
                    WHERE symbol = ? AND interval = ? AND is_provisional = FALSE
                    """,
                    [sym, iv],
                ).fetchone()
                max_final = max_final_row[0] if max_final_row else None
                if max_final is not None:
                    conn.execute(
                        """
                        DELETE FROM market_candles
                        WHERE symbol = ? AND interval = ? AND is_provisional = TRUE AND timestamp_utc <= ?
                        """,
                        [sym, iv, max_final],
                    )

            for sym, inst_id, iv in pairs:
                stats = conn.execute(
                    """
                    SELECT
                        MIN(timestamp_utc) FILTER (WHERE is_provisional = FALSE),
                        MAX(timestamp_utc) FILTER (WHERE is_provisional = FALSE),
                        COUNT(*) FILTER (WHERE is_provisional = FALSE),
                        COUNT(*) FILTER (WHERE is_provisional = TRUE)
                    FROM market_candles
                    WHERE symbol = ? AND interval = ?
                    """,
                    [sym, iv],
                ).fetchone()
                earliest, latest, n_final, n_prov = stats if stats else (None, None, 0, 0)
                conn.execute(
                    """
                    INSERT INTO market_provider_status (
                        symbol, instrument_id, interval, earliest_bar_utc, latest_bar_utc,
                        bar_count, provisional_bar_count, last_refresh_utc, last_error, consecutive_failures
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 0)
                    ON CONFLICT (symbol, interval) DO UPDATE SET
                        earliest_bar_utc = excluded.earliest_bar_utc,
                        latest_bar_utc = excluded.latest_bar_utc,
                        bar_count = excluded.bar_count,
                        provisional_bar_count = excluded.provisional_bar_count,
                        last_refresh_utc = excluded.last_refresh_utc,
                        last_error = NULL,
                        consecutive_failures = 0
                    """,
                    [sym, inst_id, iv, earliest, latest, n_final or 0, n_prov or 0, now],
                )
        return len(candles)

    def record_quality_events(self, events: list[QualityEventRecord]) -> int:
        if self.read_only:
            raise PermissionError("MarketStore opened read_only=True; write operations are disabled.")
        if not events:
            return 0
        with self._connect(write=True) as conn:
            q_df = pd.DataFrame(
                {
                    "event_id": [e.event_id for e in events],
                    "symbol": [e.symbol for e in events],
                    "instrument_id": [e.instrument_id for e in events],
                    "interval": [e.interval for e in events],
                    "event_type": [e.event_type for e in events],
                    "severity": [e.severity for e in events],
                    "timestamp_utc": pd.to_datetime([_utc(e.timestamp_utc) for e in events], utc=True),
                    "message": [e.message for e in events],
                    "details_json": [json.dumps(e.details) for e in events],
                    "detected_at_utc": pd.to_datetime([_utc(e.detected_at_utc) for e in events], utc=True),
                }
            )
            conn.register("_stage_q_events", q_df)
            try:
                conn.execute(
                    """
                    INSERT INTO market_data_quality_events (
                        event_id, symbol, instrument_id, interval, event_type, severity,
                        timestamp_utc, message, details_json, detected_at_utc
                    )
                    SELECT
                        CAST(event_id AS VARCHAR),
                        CAST(symbol AS VARCHAR),
                        CAST(instrument_id AS VARCHAR),
                        CAST(interval AS VARCHAR),
                        CAST(event_type AS VARCHAR),
                        CAST(severity AS VARCHAR),
                        CAST(timestamp_utc AS TIMESTAMPTZ),
                        CAST(message AS VARCHAR),
                        CAST(details_json AS VARCHAR),
                        CAST(detected_at_utc AS TIMESTAMPTZ)
                    FROM _stage_q_events
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY detected_at_utc DESC NULLS LAST) = 1
                    ON CONFLICT (event_id) DO UPDATE SET
                        message = excluded.message,
                        details_json = excluded.details_json,
                        detected_at_utc = excluded.detected_at_utc
                    """
                )
            finally:
                conn.unregister("_stage_q_events")
        return len(events)

    def record_acquisition_run(self, run: AcquisitionRunRecord) -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO market_acquisition_runs (
                    run_id, operation, symbols_json, intervals_json, status,
                    bars_written, quotes_written, ticks_written, quality_events,
                    started_at_utc, finished_at_utc, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET
                    status = excluded.status,
                    bars_written = excluded.bars_written,
                    quotes_written = excluded.quotes_written,
                    ticks_written = excluded.ticks_written,
                    quality_events = excluded.quality_events,
                    finished_at_utc = excluded.finished_at_utc,
                    error_message = excluded.error_message
                """,
                [
                    run.run_id,
                    run.operation,
                    json.dumps(run.symbols),
                    json.dumps(run.intervals),
                    run.status,
                    run.bars_written,
                    run.quotes_written,
                    run.ticks_written,
                    run.quality_events,
                    _utc(run.started_at_utc),
                    _utc(run.finished_at_utc),
                    run.error_message,
                ],
            )

    def record_provider_error(
        self,
        spec: InstrumentSpec,
        interval: str,
        error_message: str,
        *,
        backoff_until_utc: datetime | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO market_provider_status (
                    symbol, instrument_id, interval, last_refresh_utc, last_error,
                    backoff_until_utc, consecutive_failures
                ) VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT (symbol, interval) DO UPDATE SET
                    last_refresh_utc = excluded.last_refresh_utc,
                    last_error = excluded.last_error,
                    backoff_until_utc = COALESCE(excluded.backoff_until_utc, market_provider_status.backoff_until_utc),
                    consecutive_failures = market_provider_status.consecutive_failures + 1
                """,
                [spec.symbol, spec.instrument_id, interval, now, error_message[:500], _utc(backoff_until_utc)],
            )

    @staticmethod
    def _calendar_for_symbol(symbol: str) -> str:
        spec = get_instrument_registry().get(symbol)
        return spec.trading_calendar if spec is not None else "nse"

    @staticmethod
    def _effective_end_utc(end_utc: datetime) -> datetime:
        end_u = _utc(end_utc)
        assert end_u is not None
        # Date-only upper bounds parse to 23:59:59.999999; normalize to exclusive midnight for half-open intervals
        return (end_u + timedelta(microseconds=1)) if end_u.microsecond == 999999 else end_u

    @staticmethod
    def _is_exact_point_lookup(start_utc: datetime | None, end_utc: datetime | None) -> bool:
        return start_utc is not None and end_utc is not None and _utc(start_utc) == _utc(end_utc)

    @classmethod
    def _candle_where_sql(
        cls,
        symbol: str,
        interval: MarketInterval,
        *,
        start_utc: datetime | None,
        end_utc: datetime | None,
        include_provisional: bool,
    ) -> tuple[str, list[object]]:
        clauses = ["symbol = ?", "interval = ?"]
        params: list[object] = [symbol, interval]
        if not include_provisional:
            clauses.append("is_provisional = FALSE")
        if start_utc is not None:
            clauses.append("timestamp_utc >= ?")
            params.append(_utc(start_utc))
        if end_utc is not None:
            end_bound = _utc(end_utc) if cls._is_exact_point_lookup(start_utc, end_utc) else cls._effective_end_utc(end_utc)
            clauses.append("timestamp_utc <= ?")
            params.append(end_bound)
        return " AND ".join(clauses), params

    def get_candle_timestamps(
        self,
        symbol: str,
        interval: MarketInterval,
        *,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        include_provisional: bool = False,
    ) -> list[datetime]:
        """Return all stored distinct bar timestamps in `[start_utc, end_utc]` without `limit` truncation."""
        if not self.db_path.is_file():
            return []
        where_sql, params = self._candle_where_sql(
            symbol,
            interval,
            start_utc=start_utc,
            end_utc=end_utc,
            include_provisional=include_provisional,
        )
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"""
                SELECT DISTINCT timestamp_utc
                FROM market_candles
                WHERE {where_sql}
                ORDER BY timestamp_utc ASC
                """,
                params,
            ).fetchall()
        filter_period_end = end_utc is not None and not self._is_exact_point_lookup(start_utc, end_utc)
        eff_end = self._effective_end_utc(end_utc) if filter_period_end and end_utc is not None else None
        cal_id = self._calendar_for_symbol(symbol) if filter_period_end else "nse"
        out: list[datetime] = []
        for (ts_raw,) in rows:
            ts_utc = _utc(ts_raw)
            if ts_utc is None:
                continue
            if eff_end is not None and candle_period_end_utc(cal_id, ts_utc, interval) > eff_end:
                continue
            out.append(ts_utc)
        return out

    def get_candles(
        self,
        symbol: str,
        interval: MarketInterval,
        *,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        limit: int = 500,
        include_provisional: bool = False,
        adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    ) -> list[MarketCandleRecord]:
        if not self.db_path.is_file():
            return []
        where_sql, params = self._candle_where_sql(
            symbol,
            interval,
            start_utc=start_utc,
            end_utc=end_utc,
            include_provisional=include_provisional,
        )
        bounded_limit = max(1, min(limit, 5000))
        filter_period_end = end_utc is not None and not self._is_exact_point_lookup(start_utc, end_utc)
        eff_end = self._effective_end_utc(end_utc) if filter_period_end and end_utc is not None else None
        cal_id = self._calendar_for_symbol(symbol) if filter_period_end else "nse"
        # Over-fetch a small slack when filtering trailing period-spanning candles (1wk/1mo) so `limit` stays intact
        sql_limit = bounded_limit + 8 if filter_period_end else bounded_limit
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"""
                SELECT instrument_id, symbol, interval, timestamp_utc, timestamp_exchange,
                       open, high, low, close, adj_close, volume, dividends, stock_splits,
                       is_provisional, is_finalized, adjustment_policy, data_source, acquired_at_utc, tick_count
                FROM (
                    SELECT * FROM market_candles
                    WHERE {where_sql}
                    ORDER BY timestamp_utc DESC, is_provisional ASC
                    LIMIT ?
                ) sub
                ORDER BY timestamp_utc ASC, is_provisional ASC
                """,
                [*params, sql_limit],
            ).fetchall()

        out: list[MarketCandleRecord] = []
        for r in rows:
            ts_utc = _utc(r[3]) or datetime.now(timezone.utc)
            if eff_end is not None and candle_period_end_utc(cal_id, ts_utc, interval) > eff_end:
                continue
            raw_open, raw_high, raw_low, raw_close = float(r[5]), float(r[6]), float(r[7]), float(r[8])
            adj_close = float(r[9]) if r[9] is not None else None
            use_adj = adjustment_policy == "dividend_split_adjusted" and adj_close is not None and raw_close > 0
            ratio = (adj_close / raw_close) if use_adj else 1.0
            out.append(
                MarketCandleRecord(
                    instrument_id=r[0],
                    symbol=r[1],
                    interval=r[2],
                    timestamp_utc=ts_utc,
                    timestamp_exchange=r[4],
                    open=round(raw_open * ratio, 6),
                    high=round(raw_high * ratio, 6),
                    low=round(raw_low * ratio, 6),
                    close=round(adj_close if use_adj else raw_close, 6),
                    adj_close=adj_close,
                    volume=float(r[10]) if r[10] is not None else None,
                    dividends=float(r[11]) if r[11] is not None else None,
                    stock_splits=float(r[12]) if r[12] is not None else None,
                    is_provisional=bool(r[13]),
                    is_finalized=bool(r[14]),
                    adjustment_policy=adjustment_policy,
                    data_source=r[16],
                    acquired_at_utc=_utc(r[17]),
                    tick_count=int(r[18] or 0),
                )
            )
        return out[-bounded_limit:] if filter_period_end else out

    def get_latest_quote(self, symbol: str) -> ProviderQuoteRecord | None:
        quotes = self.get_latest_quotes([symbol])
        return quotes.get(symbol)

    def get_latest_quotes(self, symbols: list[str] | None = None) -> dict[str, ProviderQuoteRecord]:
        if not self.db_path.is_file():
            return {}
        with self._connect(write=False) as conn:
            if symbols:
                placeholders = ", ".join("?" for _ in symbols)
                rows = conn.execute(
                    f"SELECT symbol, payload_json FROM market_quotes WHERE symbol IN ({placeholders})",
                    symbols,
                ).fetchall()
            else:
                rows = conn.execute("SELECT symbol, payload_json FROM market_quotes").fetchall()
        out: dict[str, ProviderQuoteRecord] = {}
        for sym, payload in rows:
            try:
                out[sym] = ProviderQuoteRecord.model_validate_json(payload)
            except Exception:
                continue
        return out

    def get_provider_statuses(self, symbol: str | None = None) -> list[ProviderStatusRecord]:
        if not self.db_path.is_file():
            return []
        with self._connect(write=False) as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM market_provider_status WHERE symbol = ? ORDER BY interval",
                    [symbol],
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM market_provider_status ORDER BY symbol, interval"
                ).fetchall()
        return [
            ProviderStatusRecord(
                symbol=r[0],
                instrument_id=r[1],
                interval=r[2],
                earliest_bar_utc=_utc(r[3]),
                latest_bar_utc=_utc(r[4]),
                bar_count=int(r[5] or 0),
                provisional_bar_count=int(r[6] or 0),
                last_quote_utc=_utc(r[7]),
                last_tick_utc=_utc(r[8]),
                last_refresh_utc=_utc(r[9]),
                last_error=r[10],
                backoff_until_utc=_utc(r[11]),
                stream_state=r[12] or "idle",
                consecutive_failures=int(r[13] or 0),
            )
            for r in rows
        ]

    def get_recent_runs(self, limit: int = 20) -> list[AcquisitionRunRecord]:
        if not self.db_path.is_file():
            return []
        with self._connect(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM market_acquisition_runs ORDER BY finished_at_utc DESC LIMIT ?",
                [max(1, min(limit, 100))],
            ).fetchall()
        return [
            AcquisitionRunRecord(
                run_id=r[0],
                operation=r[1],
                symbols=json.loads(r[2]),
                intervals=json.loads(r[3]),
                status=r[4],
                bars_written=int(r[5] or 0),
                quotes_written=int(r[6] or 0),
                ticks_written=int(r[7] or 0),
                quality_events=int(r[8] or 0),
                started_at_utc=_utc(r[9]) or datetime.now(timezone.utc),
                finished_at_utc=_utc(r[10]) or datetime.now(timezone.utc),
                error_message=r[11],
            )
            for r in rows
        ]

    def get_quality_events(
        self,
        *,
        symbol: str | None = None,
        interval: str | None = None,
        severity: str | None = None,
        limit: int = 100,
    ) -> list[QualityEventRecord]:
        if not self.db_path.is_file():
            return []
        clauses = ["1 = 1"]
        params: list[object] = []
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol)
        if interval:
            clauses.append("interval = ?")
            params.append(interval)
        if severity:
            clauses.append("severity = ?")
            params.append(severity.upper())
        with self._connect(write=False) as conn:
            rows = conn.execute(
                f"""
                SELECT event_id, symbol, instrument_id, interval, event_type, severity,
                       timestamp_utc, message, details_json, detected_at_utc
                FROM market_data_quality_events
                WHERE {' AND '.join(clauses)}
                ORDER BY detected_at_utc DESC
                LIMIT ?
                """,
                [*params, max(1, min(limit, 500))],
            ).fetchall()
        return [
            QualityEventRecord(
                event_id=r[0],
                symbol=r[1],
                instrument_id=r[2],
                interval=r[3],
                event_type=r[4],
                severity=r[5],
                timestamp_utc=_utc(r[6]),
                message=r[7],
                details=json.loads(r[8]) if r[8] else {},
                detected_at_utc=_utc(r[9]) or datetime.now(timezone.utc),
            )
            for r in rows
        ]

    def get_watchlist(self, watchlist_id: str = "default") -> list[str]:
        if not self.db_path.is_file():
            return []
        with self._connect(write=False) as conn:
            row = conn.execute(
                "SELECT symbols_json FROM market_watchlists WHERE watchlist_id = ?",
                [watchlist_id],
            ).fetchone()
        return json.loads(row[0]) if row else []

    def save_watchlist(self, symbols: list[str], *, watchlist_id: str = "default", name: str = "Primary Watchlist") -> list[str]:
        now = datetime.now(timezone.utc)
        deduped = list(dict.fromkeys(symbols))
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO market_watchlists (watchlist_id, name, symbols_json, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (watchlist_id) DO UPDATE SET
                    name = excluded.name,
                    symbols_json = excluded.symbols_json,
                    updated_at_utc = excluded.updated_at_utc
                """,
                [watchlist_id, name, json.dumps(deduped), now],
            )
        return deduped

    def storage_counts(self) -> dict[str, int]:
        if not self.db_path.is_file():
            return {
                "instruments": 0,
                "quotes": 0,
                "ticks": 0,
                "candles": 0,
                "provisional_candles": 0,
                "quality_events": 0,
                "acquisition_runs": 0,
            }
        with self._connect(write=False) as conn:
            return {
                "instruments": conn.execute("SELECT COUNT(*) FROM market_instruments").fetchone()[0],
                "quotes": conn.execute("SELECT COUNT(*) FROM market_quotes").fetchone()[0],
                "ticks": conn.execute("SELECT COUNT(*) FROM market_ticks").fetchone()[0],
                "candles": conn.execute("SELECT COUNT(*) FROM market_candles WHERE is_provisional = FALSE").fetchone()[0],
                "provisional_candles": conn.execute("SELECT COUNT(*) FROM market_candles WHERE is_provisional = TRUE").fetchone()[0],
                "quality_events": conn.execute("SELECT COUNT(*) FROM market_data_quality_events").fetchone()[0],
                "acquisition_runs": conn.execute("SELECT COUNT(*) FROM market_acquisition_runs").fetchone()[0],
            }

    def export_parquet(self, out_dir: Path | None = None) -> dict[str, str]:
        """Export finalized candles and ticks to DuckDB-native Parquet files (no pyarrow required)."""
        target = (out_dir or self.parquet_dir).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        candles_file = target / "market_candles.parquet"
        ticks_file = target / "market_ticks.parquet"
        with self._connect(write=False) as conn:
            conn.execute(
                f"""
                COPY (
                    SELECT * FROM market_candles
                    ORDER BY symbol, interval, timestamp_utc
                ) TO '{candles_file.as_posix()}' (FORMAT PARQUET)
                """
            )
            conn.execute(
                f"""
                COPY (
                    SELECT * FROM market_ticks
                    ORDER BY symbol, timestamp_utc
                ) TO '{ticks_file.as_posix()}' (FORMAT PARQUET)
                """
            )
        return {
            "candles_parquet": candles_file.as_posix(),
            "ticks_parquet": ticks_file.as_posix(),
        }
