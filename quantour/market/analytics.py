"""Deterministic market returns, technical indicators, volatility, volume, and cross-instrument analytics.

Every output explicitly separates mathematical definitions from interpretation,
preserves missing values (`None`) when lookback history is insufficient, handles
zero-volume indices/FX cleanly, and emits zero investment advice.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quantour.market.calendar import (
    _INTRADAY_SECONDS,
    get_trading_calendar,
    last_trading_date_of_year,
    week_last_trading_date,
)
from quantour.market.models import AdjustmentPolicy, MarketCandleRecord, MarketInterval
from quantour.market.registry import InstrumentSpec

NON_ADVICE_DISCLAIMER = (
    "Market analytics are descriptive mathematical transformations of historical prices and volumes "
    "with explicit lookback windows. They do not constitute investment advice or buy/sell signals."
)

AnalyticsStatus = Literal["ok", "insufficient_data"]

_ANNUALIZATION_FACTOR: dict[MarketInterval, int] = {
    "1d": 252,
    "1wk": 52,
    "1mo": 12,
}


class AnalyticsBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _clean_float(val: object, digits: int = 6) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, digits)


class ReturnHorizonPoint(AnalyticsBase):
    horizon: str
    return_pct: float | None = None
    start_timestamp: str | None = None
    end_timestamp: str | None = None
    bars_spanned: int | None = None
    status: AnalyticsStatus = "insufficient_data"


class VolatilityDrawdownSummary(AnalyticsBase):
    realized_volatility_20_ann_pct: float | None = None
    realized_volatility_60_ann_pct: float | None = None
    per_bar_return_std_pct: float | None = None
    annualization_factor: int | None = None
    max_drawdown_pct: float | None = None
    current_drawdown_pct: float | None = None
    drawdown_peak_timestamp: str | None = None
    drawdown_trough_timestamp: str | None = None
    latest_intraday_range_pct: float | None = None
    avg_intraday_range_20_pct: float | None = None


class VolumeLiquiditySummary(AnalyticsBase):
    has_positive_volume: bool = False
    latest_volume: float | None = None
    volume_sma_20: float | None = None
    relative_volume_20: float | None = None
    candle_vwap_approx: float | None = None
    candle_vwap_session_date: str | None = None
    opening_gap_pct: float | None = None
    opening_gap_direction: Literal["gap_up", "gap_down", "flat"] | None = None
    notes: list[str] = Field(default_factory=list)


class TechnicalLatestSnapshot(AnalyticsBase):
    close: float | None = None
    sma_20: float | None = None
    sma_50: float | None = None
    sma_200: float | None = None
    ema_12: float | None = None
    ema_26: float | None = None
    ema_50: float | None = None
    rsi_14: float | None = None
    macd_line: float | None = None
    macd_signal: float | None = None
    macd_histogram: float | None = None
    roc_10_pct: float | None = None
    bb_upper: float | None = None
    bb_middle: float | None = None
    bb_lower: float | None = None
    bb_bandwidth_pct: float | None = None
    bb_percent_b: float | None = None
    atr_14: float | None = None


class IndicatorSeriesPoint(AnalyticsBase):
    timestamp_utc: str
    timestamp_exchange: str
    close: float
    sma_20: float | None = None
    sma_50: float | None = None
    sma_200: float | None = None
    ema_12: float | None = None
    ema_26: float | None = None
    ema_50: float | None = None
    rsi_14: float | None = None
    macd_line: float | None = None
    macd_signal: float | None = None
    macd_histogram: float | None = None
    roc_10_pct: float | None = None
    bb_upper: float | None = None
    bb_middle: float | None = None
    bb_lower: float | None = None
    atr_14: float | None = None
    candle_vwap_approx: float | None = None


class InstrumentAnalyticsReport(AnalyticsBase):
    symbol: str
    instrument_id: str
    display_name: str
    currency: str
    interval: MarketInterval
    adjustment_policy: AdjustmentPolicy
    status: AnalyticsStatus
    bar_count: int
    start_timestamp: str | None = None
    end_timestamp: str | None = None
    returns: dict[str, ReturnHorizonPoint] = Field(default_factory=dict)
    window_high: float | None = None
    window_low: float | None = None
    window_range_position_pct: float | None = None
    latest_indicators: TechnicalLatestSnapshot = Field(default_factory=TechnicalLatestSnapshot)
    series: list[IndicatorSeriesPoint] = Field(default_factory=list)
    volatility: VolatilityDrawdownSummary = Field(default_factory=VolatilityDrawdownSummary)
    volume_analytics: VolumeLiquiditySummary = Field(default_factory=VolumeLiquiditySummary)
    formulas: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    disclaimer: str = NON_ADVICE_DISCLAIMER


class ComparisonAssetSummary(AnalyticsBase):
    symbol: str
    instrument_id: str
    display_name: str
    currency: str
    overlapping_bars: int
    period_return_pct: float | None = None
    excess_return_vs_benchmark_pct: float | None = None
    annualized_volatility_pct: float | None = None
    max_drawdown_pct: float | None = None
    beta_vs_benchmark: float | None = None
    correlation_vs_benchmark: float | None = None


class CorrelationMatrixEntry(AnalyticsBase):
    symbol_a: str
    symbol_b: str
    correlation: float | None = None
    overlapping_returns: int = 0


class NormalizedSeriesRow(AnalyticsBase):
    aligned_key: str
    values: dict[str, float | None] = Field(default_factory=dict)
    rolling_correlation: dict[str, float | None] = Field(default_factory=dict)


class CrossInstrumentComparisonReport(AnalyticsBase):
    interval: MarketInterval
    adjustment_policy: AdjustmentPolicy
    alignment_mode: Literal["exchange_calendar_date", "exact_utc_timestamp"]
    benchmark_symbol: str | None = None
    base_value: float = 100.0
    corr_window: int = 30
    status: AnalyticsStatus
    overlapping_points: int = 0
    start_key: str | None = None
    end_key: str | None = None
    currencies: list[str] = Field(default_factory=list)
    assets: list[ComparisonAssetSummary] = Field(default_factory=list)
    correlation_matrix: list[CorrelationMatrixEntry] = Field(default_factory=list)
    normalized_series: list[NormalizedSeriesRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    formulas: dict[str, str] = Field(default_factory=dict)
    disclaimer: str = NON_ADVICE_DISCLAIMER


def _candles_to_frame(candles: list[MarketCandleRecord]) -> pd.DataFrame:
    ordered = sorted(candles, key=lambda c: c.timestamp_utc)
    if not ordered:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "timestamp_utc": [c.timestamp_utc for c in ordered],
            "timestamp_exchange": [c.timestamp_exchange for c in ordered],
            "open": [float(c.open) for c in ordered],
            "high": [float(c.high) for c in ordered],
            "low": [float(c.low) for c in ordered],
            "close": [float(c.close) for c in ordered],
            "volume": [float(c.volume) if c.volume is not None else np.nan for c in ordered],
            "is_provisional": [bool(c.is_provisional) for c in ordered],
        }
    )


def _compute_return_horizons(
    df: pd.DataFrame,
    *,
    spec: InstrumentSpec,
    interval: MarketInterval,
) -> dict[str, ReturnHorizonPoint]:
    out: dict[str, ReturnHorizonPoint] = {}
    if len(df) < 2:
        return out

    closes = df["close"].tolist()
    ts_list = df["timestamp_utc"].tolist()
    ex_list = df["timestamp_exchange"].tolist()
    latest_close = closes[-1]
    latest_ts = ts_list[-1]

    # Latest 1-bar move
    prev_close = closes[-2]
    out["latest_bar"] = ReturnHorizonPoint(
        horizon="latest_bar",
        return_pct=_clean_float(((latest_close / prev_close) - 1.0) * 100.0, 4) if prev_close > 0 else None,
        start_timestamp=ex_list[-2],
        end_timestamp=ex_list[-1],
        bars_spanned=1,
        status="ok" if prev_close > 0 else "insufficient_data",
    )

    horizons = [
        ("1d", 1),
        ("1w", 7),
        ("1m", 30),
        ("3m", 90),
        ("6m", 180),
        ("1y", 365),
    ]
    earliest_ts = ts_list[0]
    span_seconds = (latest_ts - earliest_ts).total_seconds()

    for label, cal_days in horizons:
        if label == "1d" and interval == "1d":
            idx = len(df) - 2
            ref_close = closes[idx]
            out[label] = ReturnHorizonPoint(
                horizon=label,
                return_pct=_clean_float(((latest_close / ref_close) - 1.0) * 100.0, 4) if ref_close > 0 else None,
                start_timestamp=ex_list[idx],
                end_timestamp=ex_list[-1],
                bars_spanned=1,
                status="ok" if ref_close > 0 else "insufficient_data",
            )
            continue

        min_required_days = cal_days * 0.72
        if span_seconds < min_required_days * 86400:
            out[label] = ReturnHorizonPoint(horizon=label, status="insufficient_data")
            continue

        target_dt = latest_ts - timedelta(days=cal_days)
        idx = max(0, max((i for i, t in enumerate(ts_list[:-1]) if t <= target_dt), default=0))
        ref_close = closes[idx]
        if ref_close <= 0:
            out[label] = ReturnHorizonPoint(horizon=label, status="insufficient_data")
            continue
        out[label] = ReturnHorizonPoint(
            horizon=label,
            return_pct=_clean_float(((latest_close / ref_close) - 1.0) * 100.0, 4),
            start_timestamp=ex_list[idx],
            end_timestamp=ex_list[-1],
            bars_spanned=len(df) - 1 - idx,
            status="ok",
        )

    # YTD based on MSCI / standard methodology: baseline MUST be the exact year-end closing bar
    # of Y-1 on the instrument's exchange calendar (reject Dec 26 when Dec 29-31 traded, and reject
    # weekly bars like Mon Dec 29 whose close actually falls in January of Y).
    ex_dates = [date.fromisoformat(ex[:10]) for ex in ex_list]
    latest_year_int = ex_dates[-1].year
    prev_year = latest_year_int - 1
    year_end_date = last_trading_date_of_year(spec.trading_calendar, prev_year)
    cal = get_trading_calendar(spec.trading_calendar)
    prov_flags = df["is_provisional"].tolist() if "is_provisional" in df.columns else [False] * len(df)

    if interval == "1mo":
        prev_year_indices = [
            i for i, d in enumerate(ex_dates)
            if not bool(prov_flags[i]) and d.year == prev_year and d.month == 12
        ]
    elif interval == "1wk":
        prev_year_indices = [
            i
            for i, d in enumerate(ex_dates)
            if not bool(prov_flags[i]) and d.year <= prev_year and week_last_trading_date(spec.trading_calendar, d) == year_end_date
        ]
    elif interval in _INTRADAY_SECONDS:
        step = timedelta(seconds=_INTRADAY_SECONDS[interval])
        eff_close = cal.regular_close_for(year_end_date)
        prev_year_indices = []
        for i, d in enumerate(ex_dates):
            if bool(prov_flags[i]) or d != year_end_date:
                continue
            if cal.is_24x5 or eff_close is None:
                prev_year_indices.append(i)
            else:
                ts_val = ts_list[i].to_pydatetime() if hasattr(ts_list[i], "to_pydatetime") else ts_list[i]
                bar_local = ts_val.astimezone(cal.tz)
                close_dt = datetime.combine(year_end_date, eff_close, tzinfo=cal.tz)
                if bar_local + step >= close_dt - max(step, timedelta(minutes=30)):
                    prev_year_indices.append(i)
    else:
        prev_year_indices = [i for i, d in enumerate(ex_dates) if not bool(prov_flags[i]) and d == year_end_date]

    ytd_base_idx = prev_year_indices[-1] if prev_year_indices else None
    if ytd_base_idx is not None and ytd_base_idx < len(df) - 1 and closes[ytd_base_idx] > 0:
        out["ytd"] = ReturnHorizonPoint(
            horizon="ytd",
            return_pct=_clean_float(((latest_close / closes[ytd_base_idx]) - 1.0) * 100.0, 4),
            start_timestamp=ex_list[ytd_base_idx],
            end_timestamp=ex_list[-1],
            bars_spanned=len(df) - 1 - ytd_base_idx,
            status="ok",
        )
    else:
        out["ytd"] = ReturnHorizonPoint(horizon="ytd", status="insufficient_data")

    if len(df) >= 2 and closes[0] > 0:
        out["since_available_start"] = ReturnHorizonPoint(
            horizon="since_available_start",
            return_pct=_clean_float(((latest_close / closes[0]) - 1.0) * 100.0, 4),
            start_timestamp=ex_list[0],
            end_timestamp=ex_list[-1],
            bars_spanned=len(df) - 1,
            status="ok",
        )

    return out


def _wilder_rsi(closes: pd.Series, period: int = 14) -> pd.Series:
    if len(closes) <= period:
        return pd.Series(np.nan, index=closes.index)
    delta = closes.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    rsi = pd.Series(np.nan, index=closes.index, dtype=float)
    avg_gain = gain.iloc[1 : period + 1].mean()
    avg_loss = loss.iloc[1 : period + 1].mean()

    def _calc(ag: float, al: float) -> float:
        if al == 0.0:
            return 100.0 if ag > 0.0 else 50.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    rsi.iloc[period] = _calc(float(avg_gain), float(avg_loss))
    for idx in range(period + 1, len(closes)):
        avg_gain = (avg_gain * (period - 1) + float(gain.iloc[idx])) / period
        avg_loss = (avg_loss * (period - 1) + float(loss.iloc[idx])) / period
        rsi.iloc[idx] = _calc(float(avg_gain), float(avg_loss))
    return rsi


def _wilder_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    if len(df) <= period:
        return pd.Series(np.nan, index=df.index)
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = pd.Series(np.nan, index=df.index, dtype=float)
    first_val = float(tr.iloc[1 : period + 1].mean())
    atr.iloc[period] = first_val
    prev = first_val
    for idx in range(period + 1, len(df)):
        prev = (prev * (period - 1) + float(tr.iloc[idx])) / period
        atr.iloc[idx] = prev
    return atr


def _masked_ema(series: pd.Series, span: int) -> pd.Series:
    if len(series) < span:
        return pd.Series(np.nan, index=series.index)
    ema = series.ewm(span=span, adjust=False).mean()
    ema.iloc[: span - 1] = np.nan
    return ema


def _compute_volatility(
    df: pd.DataFrame,
    *,
    interval: MarketInterval,
) -> tuple[VolatilityDrawdownSummary, list[str]]:
    warnings: list[str] = []
    if len(df) < 2:
        return VolatilityDrawdownSummary(), ["At least 2 bars are required for volatility and drawdown."]

    closes = df["close"]
    valid_pos = closes > 0
    log_rets = pd.Series(np.nan, index=df.index)
    ratio = closes / closes.shift(1)
    positive_ratio = valid_pos & (closes.shift(1) > 0) & (ratio > 0)
    log_rets[positive_ratio] = np.log(ratio[positive_ratio])

    ann_factor = _ANNUALIZATION_FACTOR.get(interval)
    vol_20: float | None = None
    vol_60: float | None = None
    if ann_factor is not None:
        r20 = log_rets.dropna().tail(20)
        if len(r20) >= 20:
            vol_20 = _clean_float(float(r20.std(ddof=1)) * math.sqrt(ann_factor) * 100.0, 4)
        r60 = log_rets.dropna().tail(60)
        if len(r60) >= 60:
            vol_60 = _clean_float(float(r60.std(ddof=1)) * math.sqrt(ann_factor) * 100.0, 4)
    else:
        warnings.append(
            f"Annualized volatility is omitted for '{interval}' intraday candles; showing per-bar log-return std instead."
        )

    per_bar_std = None
    clean_rets = log_rets.dropna()
    if len(clean_rets) >= 2:
        per_bar_std = _clean_float(float(clean_rets.std(ddof=1)) * 100.0, 4)

    # Drawdown from rolling cumulative peak
    rolling_peak = closes.cummax()
    dd = ((closes - rolling_peak) / rolling_peak.replace(0.0, np.nan)) * 100.0
    trough_pos = int(dd.idxmin()) if dd.notna().any() else None
    max_dd = _clean_float(dd.iloc[trough_pos], 4) if trough_pos is not None else None
    trough_ts = df["timestamp_exchange"].iloc[trough_pos] if trough_pos is not None else None
    peak_ts = None
    if trough_pos is not None:
        peak_val = rolling_peak.iloc[trough_pos]
        peak_candidates = df.iloc[: trough_pos + 1]
        peak_match = peak_candidates[peak_candidates["close"] == peak_val]
        if not peak_match.empty:
            peak_ts = str(peak_match["timestamp_exchange"].iloc[0])

    current_dd = _clean_float(dd.iloc[-1], 4) if dd.notna().iloc[-1] else None

    range_pct = ((df["high"] - df["low"]) / closes.replace(0.0, np.nan)) * 100.0
    latest_range = _clean_float(range_pct.iloc[-1], 4)
    avg_range_20 = _clean_float(range_pct.tail(20).mean(), 4) if len(range_pct.dropna()) >= 5 else None

    return (
        VolatilityDrawdownSummary(
            realized_volatility_20_ann_pct=vol_20,
            realized_volatility_60_ann_pct=vol_60,
            per_bar_return_std_pct=per_bar_std,
            annualization_factor=ann_factor,
            max_drawdown_pct=max_dd,
            current_drawdown_pct=current_dd,
            drawdown_peak_timestamp=peak_ts,
            drawdown_trough_timestamp=trough_ts,
            latest_intraday_range_pct=latest_range,
            avg_intraday_range_20_pct=avg_range_20,
        ),
        warnings,
    )


def _compute_volume_analytics(
    df: pd.DataFrame,
    *,
    interval: MarketInterval,
) -> tuple[VolumeLiquiditySummary, pd.Series]:
    notes: list[str] = []
    vwap_series = pd.Series(np.nan, index=df.index, dtype=float)

    vols = df["volume"]
    positive_mask = vols.notna() & (vols > 0)
    has_positive_vol = bool(positive_mask.any())

    latest_vol = _clean_float(vols.iloc[-1], 2) if not df.empty and pd.notna(vols.iloc[-1]) else None
    vol_sma_20: float | None = None
    rel_vol_20: float | None = None
    candle_vwap: float | None = None
    vwap_date: str | None = None

    if not has_positive_vol:
        notes.append("Provider did not report positive traded volume; relative volume and candle VWAP are omitted.")
    else:
        if len(df) >= 20:
            sma_series = vols.rolling(20, min_periods=20).mean()
            vol_sma_20 = _clean_float(sma_series.iloc[-1], 2)
            if vol_sma_20 and vol_sma_20 > 0 and latest_vol is not None:
                rel_vol_20 = _clean_float(latest_vol / vol_sma_20, 4)

        if interval in ("1m", "2m", "5m", "15m", "30m", "1h"):
            dates = df["timestamp_exchange"].astype(str).str.slice(0, 10)
            typical = (df["high"] + df["low"] + df["close"]) / 3.0
            clean_v = vols.fillna(0.0).clip(lower=0.0)
            pv = typical * clean_v
            cum_pv = pv.groupby(dates).cumsum()
            cum_v = clean_v.groupby(dates).cumsum()
            vwap_series = np.where(cum_v > 0, cum_pv / cum_v, np.nan)
            vwap_series = pd.Series(vwap_series, index=df.index, dtype=float)
            if pd.notna(vwap_series.iloc[-1]):
                candle_vwap = _clean_float(vwap_series.iloc[-1], 4)
                vwap_date = str(dates.iloc[-1])
                notes.append(
                    "candle_vwap_approx is derived from intraday OHLCV typical prices ((H+L+C)/3)*V and is an approximation, not official tick-level VWAP."
                )

    gap_pct: float | None = None
    gap_dir: Literal["gap_up", "gap_down", "flat"] | None = None
    if len(df) >= 2:
        if interval == "1d":
            prev_c = float(df["close"].iloc[-2])
            curr_o = float(df["open"].iloc[-1])
        else:
            dates = df["timestamp_exchange"].astype(str).str.slice(0, 10)
            latest_date = dates.iloc[-1]
            prior_rows = df[dates < latest_date]
            session_rows = df[dates == latest_date]
            prev_c = float(prior_rows["close"].iloc[-1]) if not prior_rows.empty else 0.0
            curr_o = float(session_rows["open"].iloc[0]) if not session_rows.empty else 0.0
        if prev_c > 0 and curr_o > 0:
            raw_gap = ((curr_o - prev_c) / prev_c) * 100.0
            gap_pct = _clean_float(raw_gap, 4)
            if gap_pct is not None:
                gap_dir = "gap_up" if gap_pct > 0.05 else ("gap_down" if gap_pct < -0.05 else "flat")

    return (
        VolumeLiquiditySummary(
            has_positive_volume=has_positive_vol,
            latest_volume=latest_vol,
            volume_sma_20=vol_sma_20,
            relative_volume_20=rel_vol_20,
            candle_vwap_approx=candle_vwap,
            candle_vwap_session_date=vwap_date,
            opening_gap_pct=gap_pct,
            opening_gap_direction=gap_dir,
            notes=notes,
        ),
        vwap_series,
    )


def analyze_instrument_candles(
    spec: InstrumentSpec,
    candles: list[MarketCandleRecord],
    *,
    interval: MarketInterval,
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    max_series_points: int = 360,
    include_series: bool = True,
) -> InstrumentAnalyticsReport:
    """Compute returns, moving averages, oscillators, volatility, drawdown, and volume analytics."""
    df = _candles_to_frame(candles)
    if df.empty:
        return InstrumentAnalyticsReport(
            symbol=spec.symbol,
            instrument_id=spec.instrument_id,
            display_name=spec.display_name,
            currency=spec.currency,
            interval=interval,
            adjustment_policy=adjustment_policy,
            status="insufficient_data",
            bar_count=0,
            warnings=[f"No stored {interval} candles available for {spec.symbol}."],
        )

    closes = df["close"]
    sma20 = closes.rolling(20, min_periods=20).mean()
    sma50 = closes.rolling(50, min_periods=50).mean()
    sma200 = closes.rolling(200, min_periods=200).mean()

    ema12 = _masked_ema(closes, 12)
    ema26 = _masked_ema(closes, 26)
    ema50 = _masked_ema(closes, 50)

    macd_line = ema12 - ema26
    macd_valid = macd_line.dropna()
    macd_signal = pd.Series(np.nan, index=df.index, dtype=float)
    if len(macd_valid) >= 9:
        sig = macd_valid.ewm(span=9, adjust=False).mean()
        sig.iloc[:8] = np.nan
        macd_signal.loc[sig.index] = sig
    macd_hist = macd_line - macd_signal

    rsi14 = _wilder_rsi(closes, 14)
    atr14 = _wilder_atr(df, 14)
    roc10 = closes.pct_change(periods=10) * 100.0

    bb_mid = sma20
    bb_std = closes.rolling(20, min_periods=20).std(ddof=0)
    bb_up = bb_mid + 2.0 * bb_std
    bb_low = bb_mid - 2.0 * bb_std

    bb_bandwidth = _clean_float(
        ((bb_up.iloc[-1] - bb_low.iloc[-1]) / bb_mid.iloc[-1]) * 100.0
        if pd.notna(bb_mid.iloc[-1]) and bb_mid.iloc[-1] > 0
        else None,
        4,
    )
    bb_pct_b = _clean_float(
        (closes.iloc[-1] - bb_low.iloc[-1]) / (bb_up.iloc[-1] - bb_low.iloc[-1])
        if pd.notna(bb_up.iloc[-1]) and bb_up.iloc[-1] != bb_low.iloc[-1]
        else None,
        4,
    )

    returns = _compute_return_horizons(df, spec=spec, interval=interval)
    vol_summary, vol_warnings = _compute_volatility(df, interval=interval)
    vol_liq, vwap_series = _compute_volume_analytics(df, interval=interval)

    win_high = _clean_float(df["high"].max(), 6)
    win_low = _clean_float(df["low"].min(), 6)
    win_pos = None
    if win_high is not None and win_low is not None and win_high > win_low:
        win_pos = _clean_float(((closes.iloc[-1] - win_low) / (win_high - win_low)) * 100.0, 2)

    latest = TechnicalLatestSnapshot(
        close=_clean_float(closes.iloc[-1], 6),
        sma_20=_clean_float(sma20.iloc[-1], 4),
        sma_50=_clean_float(sma50.iloc[-1], 4),
        sma_200=_clean_float(sma200.iloc[-1], 4),
        ema_12=_clean_float(ema12.iloc[-1], 4),
        ema_26=_clean_float(ema26.iloc[-1], 4),
        ema_50=_clean_float(ema50.iloc[-1], 4),
        rsi_14=_clean_float(rsi14.iloc[-1], 2),
        macd_line=_clean_float(macd_line.iloc[-1], 4),
        macd_signal=_clean_float(macd_signal.iloc[-1], 4),
        macd_histogram=_clean_float(macd_hist.iloc[-1], 4),
        roc_10_pct=_clean_float(roc10.iloc[-1], 4),
        bb_upper=_clean_float(bb_up.iloc[-1], 4),
        bb_middle=_clean_float(bb_mid.iloc[-1], 4),
        bb_lower=_clean_float(bb_low.iloc[-1], 4),
        bb_bandwidth_pct=bb_bandwidth,
        bb_percent_b=bb_pct_b,
        atr_14=_clean_float(atr14.iloc[-1], 4),
    )

    series_points: list[IndicatorSeriesPoint] = []
    if include_series:
        tail_idx = df.index[-max(1, min(max_series_points, len(df))) :]
        for i in tail_idx:
            series_points.append(
                IndicatorSeriesPoint(
                    timestamp_utc=df["timestamp_utc"].iloc[i].isoformat(),
                    timestamp_exchange=str(df["timestamp_exchange"].iloc[i]),
                    close=_clean_float(closes.iloc[i], 6) or 0.0,
                    sma_20=_clean_float(sma20.iloc[i], 4),
                    sma_50=_clean_float(sma50.iloc[i], 4),
                    sma_200=_clean_float(sma200.iloc[i], 4),
                    ema_12=_clean_float(ema12.iloc[i], 4),
                    ema_26=_clean_float(ema26.iloc[i], 4),
                    ema_50=_clean_float(ema50.iloc[i], 4),
                    rsi_14=_clean_float(rsi14.iloc[i], 2),
                    macd_line=_clean_float(macd_line.iloc[i], 4),
                    macd_signal=_clean_float(macd_signal.iloc[i], 4),
                    macd_histogram=_clean_float(macd_hist.iloc[i], 4),
                    roc_10_pct=_clean_float(roc10.iloc[i], 4),
                    bb_upper=_clean_float(bb_up.iloc[i], 4),
                    bb_middle=_clean_float(bb_mid.iloc[i], 4),
                    bb_lower=_clean_float(bb_low.iloc[i], 4),
                    atr_14=_clean_float(atr14.iloc[i], 4),
                    candle_vwap_approx=_clean_float(vwap_series.iloc[i], 4),
                )
            )

    warnings = list(vol_warnings)
    if "ytd" in returns and returns["ytd"].status == "insufficient_data" and len(df) >= 2:
        prev_yr = int(str(df["timestamp_exchange"].iloc[-1])[:4]) - 1
        year_end_date = last_trading_date_of_year(spec.trading_calendar, prev_yr)
        warnings.append(
            f"YTD return marked insufficient_data because the prior-year year-end closing bar "
            f"({year_end_date.isoformat()}) is absent in the queried {interval} window starting "
            f"{str(df['timestamp_exchange'].iloc[0])[:10]}; see `since_available_start` return instead."
        )
    if len(df) < 20:
        warnings.append(
            f"Only {len(df)} bars available at interval '{interval}'; indicators requiring >=20 bars (SMA20, Bollinger Bands, Volatility20) remain null."
        )

    formulas = {
        "sma_n": "SUM(close_{t-i}) / N for i=0..N-1",
        "ema_n": "EWMA with alpha = 2 / (N + 1) seeded cleanly after N bars",
        "rsi_14": "100 - 100 / (1 + Wilder_AvgGain_14 / Wilder_AvgLoss_14)",
        "macd": "EMA(12) - EMA(26); Signal = EMA(9, MACD); Histogram = MACD - Signal",
        "roc_10": "((close_t / close_{t-10}) - 1) * 100",
        "bollinger_20_2": "SMA(20) +/- 2 * StdDev(20, population)",
        "atr_14": "Wilder_EMA_14(max(High-Low, |High-PrevClose|, |Low-PrevClose|))",
        "realized_vol": "StdDev(ln(close_t / close_{t-1})) * sqrt(periods_per_year) * 100",
        "candle_vwap_approx": "Session cumulative SUM(((H+L+C)/3) * Volume) / SUM(Volume)",
    }

    return InstrumentAnalyticsReport(
        symbol=spec.symbol,
        instrument_id=spec.instrument_id,
        display_name=spec.display_name,
        currency=spec.currency,
        interval=interval,
        adjustment_policy=adjustment_policy,
        status="ok" if len(df) >= 2 else "insufficient_data",
        bar_count=len(df),
        start_timestamp=str(df["timestamp_exchange"].iloc[0]),
        end_timestamp=str(df["timestamp_exchange"].iloc[-1]),
        returns=returns,
        window_high=win_high,
        window_low=win_low,
        window_range_position_pct=win_pos,
        latest_indicators=latest,
        series=series_points,
        volatility=vol_summary,
        volume_analytics=vol_liq,
        formulas=formulas,
        warnings=warnings,
    )


def compare_instruments(
    series_by_symbol: dict[str, list[MarketCandleRecord]],
    specs_by_symbol: dict[str, InstrumentSpec],
    *,
    interval: MarketInterval = "1d",
    adjustment_policy: AdjustmentPolicy = "raw_unadjusted",
    benchmark_symbol: str | None = None,
    base_value: float = 100.0,
    corr_window: int = 30,
    max_points: int = 360,
) -> CrossInstrumentComparisonReport:
    """Align multi-instrument bars cleanly and compute normalized curves, relative returns, correlations, and beta."""
    symbols = [s for s in specs_by_symbol if series_by_symbol.get(s)]
    align_daily = interval in ("1d", "1wk", "1mo")
    alignment_mode: Literal["exchange_calendar_date", "exact_utc_timestamp"] = (
        "exchange_calendar_date" if align_daily else "exact_utc_timestamp"
    )
    currencies = sorted({specs_by_symbol[s].currency for s in symbols})

    warnings: list[str] = []
    if len(currencies) > 1:
        warnings.append(
            f"Cross-currency comparison across {', '.join(currencies)}: normalized curves reflect local-currency returns without FX translation."
        )

    if len(symbols) < 2:
        return CrossInstrumentComparisonReport(
            interval=interval,
            adjustment_policy=adjustment_policy,
            alignment_mode=alignment_mode,
            benchmark_symbol=benchmark_symbol,
            base_value=base_value,
            corr_window=corr_window,
            status="insufficient_data",
            currencies=currencies,
            warnings=[*warnings, "Select at least two instruments with stored candle history to compare."],
        )

    aligned_maps: dict[str, pd.Series] = {}
    for sym in symbols:
        points: dict[str, float] = {}
        for bar in sorted(series_by_symbol[sym], key=lambda c: c.timestamp_utc):
            key = bar.timestamp_exchange[:10] if align_daily else bar.timestamp_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            points[key] = float(bar.close)
        if points:
            aligned_maps[sym] = pd.Series(points, name=sym, dtype=float).sort_index()

    frame = pd.DataFrame(aligned_maps).dropna(how="any").sort_index()
    if len(frame) < 2:
        return CrossInstrumentComparisonReport(
            interval=interval,
            adjustment_policy=adjustment_policy,
            alignment_mode=alignment_mode,
            benchmark_symbol=benchmark_symbol,
            base_value=base_value,
            corr_window=corr_window,
            status="insufficient_data",
            overlapping_points=len(frame),
            currencies=currencies,
            warnings=[*warnings, "Insufficient overlapping timestamps/dates across selected instruments."],
        )

    if benchmark_symbol and benchmark_symbol not in frame.columns:
        warnings.append(f"Requested benchmark '{benchmark_symbol}' lacks overlapping history and was omitted.")
        benchmark_symbol = None
    if benchmark_symbol is None:
        benchmark_symbol = symbols[0]

    # Simple percentage returns & normalized base-100 curves
    norm_df = pd.DataFrame(index=frame.index)
    for col in frame.columns:
        start_val = float(frame[col].iloc[0])
        norm_df[col] = (frame[col] / start_val) * base_value if start_val > 0 else np.nan

    rets = frame.pct_change().dropna(how="all")
    ann_factor = _ANNUALIZATION_FACTOR.get(interval)

    bench_series = frame[benchmark_symbol]
    bench_ret_total = (float(bench_series.iloc[-1]) / float(bench_series.iloc[0]) - 1.0) * 100.0 if float(bench_series.iloc[0]) > 0 else None
    bench_rets = rets[benchmark_symbol].dropna()

    assets: list[ComparisonAssetSummary] = []
    for sym in symbols:
        spec = specs_by_symbol[sym]
        s = frame[sym]
        s_ret = ((float(s.iloc[-1]) / float(s.iloc[0])) - 1.0) * 100.0 if float(s.iloc[0]) > 0 else None
        excess = (s_ret - bench_ret_total) if (s_ret is not None and bench_ret_total is not None) else None

        r_sym = rets[sym].dropna()
        ann_vol = None
        if ann_factor is not None and len(r_sym) >= 10:
            ann_vol = _clean_float(float(r_sym.std(ddof=1)) * math.sqrt(ann_factor) * 100.0, 4)

        cum_peak = s.cummax()
        max_dd = _clean_float((((s - cum_peak) / cum_peak.replace(0.0, np.nan)) * 100.0).min(), 4)

        beta_val: float | None = None
        corr_val: float | None = None
        if sym == benchmark_symbol:
            beta_val = 1.0 if len(r_sym) >= 2 else None
            corr_val = 1.0 if len(r_sym) >= 2 else None
        else:
            paired = pd.concat([r_sym, bench_rets], axis=1, join="inner").dropna()
            if len(paired) >= 10:
                std_a = float(paired.iloc[:, 0].std(ddof=1))
                std_b = float(paired.iloc[:, 1].std(ddof=1))
                if std_a > 0 and std_b > 0:
                    corr_val = _clean_float(float(paired.iloc[:, 0].corr(paired.iloc[:, 1])), 4)
            if len(paired) >= 20:
                var_b = float(paired.iloc[:, 1].var(ddof=1))
                if var_b > 0:
                    cov = float(paired.iloc[:, 0].cov(paired.iloc[:, 1]))
                    beta_val = _clean_float(cov / var_b, 4)

        assets.append(
            ComparisonAssetSummary(
                symbol=sym,
                instrument_id=spec.instrument_id,
                display_name=spec.display_name,
                currency=spec.currency,
                overlapping_bars=len(frame),
                period_return_pct=_clean_float(s_ret, 4),
                excess_return_vs_benchmark_pct=_clean_float(excess, 4),
                annualized_volatility_pct=ann_vol,
                max_drawdown_pct=max_dd,
                beta_vs_benchmark=beta_val,
                correlation_vs_benchmark=corr_val,
            )
        )

    # Full pairwise Pearson correlation matrix with min_obs >= 10 & zero-variance guards
    corr_entries: list[CorrelationMatrixEntry] = []
    for sym_a in symbols:
        for sym_b in symbols:
            paired = pd.concat([rets[sym_a], rets[sym_b]], axis=1, join="inner").dropna()
            n_obs = len(paired)
            c_val: float | None = None
            if n_obs >= 10:
                std_a = float(paired.iloc[:, 0].std(ddof=1))
                std_b = float(paired.iloc[:, 1].std(ddof=1))
                if std_a > 0 and std_b > 0:
                    c_val = _clean_float(float(paired.iloc[:, 0].corr(paired.iloc[:, 1])), 4)
            corr_entries.append(
                CorrelationMatrixEntry(
                    symbol_a=sym_a,
                    symbol_b=sym_b,
                    correlation=c_val,
                    overlapping_returns=n_obs,
                )
            )

    # Rolling correlation vs benchmark
    rolling_corr_df = pd.DataFrame(index=frame.index)
    for sym in symbols:
        if sym == benchmark_symbol:
            continue
        if len(rets) >= corr_window:
            rc = rets[sym].rolling(corr_window, min_periods=corr_window).corr(rets[benchmark_symbol])
            rolling_corr_df[sym] = rc.reindex(frame.index)
        else:
            rolling_corr_df[sym] = np.nan

    if len(rets) < 10:
        warnings.append(f"Only {len(rets)} overlapping return observations available; correlation requires >= 10 and beta requires >= 20.")

    # Tail sample / bounded point return for normalized charts
    keys = list(frame.index)
    if len(keys) > max_points:
        step = max(1, len(keys) // max_points)
        sampled = list(range(0, len(keys) - 1, step)) + [len(keys) - 1]
    else:
        sampled = list(range(len(keys)))

    series_rows: list[NormalizedSeriesRow] = []
    for pos in sampled:
        k = keys[pos]
        series_rows.append(
            NormalizedSeriesRow(
                aligned_key=str(k),
                values={sym: _clean_float(norm_df.loc[k, sym], 4) for sym in symbols},
                rolling_correlation={
                    sym: _clean_float(rolling_corr_df.loc[k, sym], 4)
                    for sym in rolling_corr_df.columns
                },
            )
        )

    return CrossInstrumentComparisonReport(
        interval=interval,
        adjustment_policy=adjustment_policy,
        alignment_mode=alignment_mode,
        benchmark_symbol=benchmark_symbol,
        base_value=base_value,
        corr_window=corr_window,
        status="ok",
        overlapping_points=len(frame),
        start_key=str(keys[0]),
        end_key=str(keys[-1]),
        currencies=currencies,
        assets=assets,
        correlation_matrix=corr_entries,
        normalized_series=series_rows,
        warnings=warnings,
        formulas={
            "normalized_base_100": "(close_t / close_t0) * 100 over exact aligned overlap",
            "excess_return": "asset_return_pct - benchmark_return_pct (over same overlap)",
            "pearson_corr": "Corr(r_i, r_j) requiring >= 10 overlapping non-zero-variance returns",
            "realized_beta": "Cov(r_i, r_benchmark) / Var(r_benchmark) requiring >= 20 overlapping returns",
        },
    )
