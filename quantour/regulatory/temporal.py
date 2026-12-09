"""Reusable temporal alignment, stock-vs-flow aggregation, point-in-time filtering & gap diagnostics."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean
from typing import Any

from quantour.market.calendar import get_trading_calendar, is_trading_day
from quantour.regulatory.models import RegulatorySeriesSpec


def _target_bucket_key(obs_date: date, target_frequency: str) -> str:
    if target_frequency == "weekly":
        iso = obs_date.isocalendar()
        return f"{iso.year:04d}-W{iso.week:02d}"
    if target_frequency == "monthly":
        return f"{obs_date.year:04d}-{obs_date.month:02d}"
    if target_frequency == "quarterly":
        q = ((obs_date.month - 1) // 3) + 1
        return f"{obs_date.year:04d}-Q{q}"
    if target_frequency == "annual":
        return f"{obs_date.year:04d}"
    return obs_date.isoformat()


def resample_series(
    observations: list[dict[str, Any]],
    *,
    series_spec: RegulatorySeriesSpec,
    target_frequency: str,
    rate_method: str = "period_end",
    as_of_date: date | None = None,
) -> list[dict[str, Any]]:
    """Temporally align observations cleanly respecting stock vs flow semantics & point-in-time cutoff."""
    if not observations:
        return []
    filtered: list[dict[str, Any]] = []
    for row in observations:
        val = row.get("canonical_value")
        if val is None:
            continue
        obs_d = row["observation_date"]
        if isinstance(obs_d, str):
            obs_d = date.fromisoformat(obs_d[:10])
        pub_raw = row.get("publication_date")
        pub_d = date.fromisoformat(pub_raw[:10]) if isinstance(pub_raw, str) and pub_raw else pub_raw
        if as_of_date is not None and pub_d is not None and pub_d > as_of_date:
            continue
        filtered.append({**row, "_obs_d": obs_d, "_pub_d": pub_d, "_val": float(val)})

    if not filtered:
        return []
    filtered.sort(key=lambda r: r["_obs_d"])

    if target_frequency == series_spec.observation_frequency and target_frequency == "daily":
        return [
            {
                "bucket": r["_obs_d"].isoformat(),
                "observation_date": r["_obs_d"].isoformat(),
                "publication_date": r["_pub_d"].isoformat() if r["_pub_d"] else None,
                "value": r["_val"],
                "sample_count": 1,
                "aggregation_applied": "native",
            }
            for r in filtered
        ]

    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in filtered:
        buckets[_target_bucket_key(r["_obs_d"], target_frequency)].append(r)

    out: list[dict[str, Any]] = []
    for bkey in sorted(buckets.keys()):
        rows = sorted(buckets[bkey], key=lambda x: x["_obs_d"])
        vals = [x["_val"] for x in rows]
        if series_spec.stock_or_flow == "flow" and series_spec.aggregation_semantics == "sum":
            agg_val = sum(vals)
            agg_note = "sum"
        elif series_spec.stock_or_flow in {"rate", "ratio", "price", "index"} and rate_method == "average":
            agg_val = mean(vals)
            agg_note = "mean"
        else:
            # Never sum stocks, indices, prices, or period-end rates across periods!
            agg_val = vals[-1]
            agg_note = "period_end"
        last = rows[-1]
        out.append(
            {
                "bucket": bkey,
                "observation_date": last["_obs_d"].isoformat(),
                "publication_date": last["_pub_d"].isoformat() if last["_pub_d"] else None,
                "value": round(agg_val, 4),
                "sample_count": len(vals),
                "aggregation_applied": agg_note,
            }
        )
    return out


def diagnose_missing_dates(
    observations: list[dict[str, Any]],
    *,
    series_spec: RegulatorySeriesSpec,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Differentiate non-publication holidays/weekends from missing scheduled records."""
    observed_dates = {
        date.fromisoformat(str(r["observation_date"])[:10])
        for r in observations
        if r.get("canonical_value") is not None
    }
    if series_spec.observation_frequency == "daily":
        cal = get_trading_calendar("nse")
        missing_trading: list[str] = []
        non_pub: list[str] = []
        cur = start_date
        while cur <= end_date:
            if cur not in observed_dates:
                if is_trading_day(cal, cur):
                    missing_trading.append(cur.isoformat())
                else:
                    non_pub.append(cur.isoformat())
            cur += timedelta(days=1)
        return {
            "frequency": "daily",
            "observed_days": len(observed_dates),
            "non_publication_days_count": len(non_pub),
            "missing_trading_days_count": len(missing_trading),
            "missing_trading_days_sample": missing_trading[:25],
            "missing_reason": "non_publication_day" if not missing_trading else "missing_source_record",
        }
    if series_spec.observation_frequency == "monthly":
        expected_months: list[str] = []
        y, m = start_date.year, start_date.month
        while (y, m) <= (end_date.year, end_date.month):
            expected_months.append(f"{y:04d}-{m:02d}")
            m += 1
            if m > 12:
                m = 1
                y += 1
        obs_months = {f"{d.year:04d}-{d.month:02d}" for d in observed_dates}
        missing_m = [ym for ym in expected_months if ym not in obs_months]
        return {
            "frequency": "monthly",
            "expected_periods": len(expected_months),
            "observed_periods": len(obs_months & set(expected_months)),
            "missing_periods": missing_m,
            "missing_reason": "scheduled_reporting_gap" if missing_m else "complete",
        }
    return {
        "frequency": series_spec.observation_frequency,
        "observed_periods": len(observed_dates),
        "missing_periods": [],
        "missing_reason": "event_or_irregular_cadence",
    }
