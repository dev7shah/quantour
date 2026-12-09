"""Deterministic regulatory & cross-source analytical computations for Quantour Part 3.

Covers:
1. Official FX Reference Rates analytics, annualized vol, correlations, and MPC event windows
2. RBI Monetary Policy corridor, cumulative bps changes, elapsed days, and covered-bank NIM context
3. Banking System Liquidity surplus/deficit classification, regime streaks, and WACR/TREPS/Repo spreads
4. Government Securities yield curve (without fabricated interpolation) & T-Bill primary/secondary spreads
5. SCB Banking System deposits/credit growth & HDFC/ICICI/Axis comparative ratios (with explicit population caveats)
6. Sectoral Deployment of Bank Credit (strict hierarchy, zero parent+child double counting)
7. Monetary Aggregates (M0/M3) & FX Reserves composition
8. Secondary Macro Context (CPI, WPI, IIP, GDP, Merchandise Trade)
9. TRAI Monthly & Quarterly Telecom Intelligence (scope-isolated, methodology breaks, gated HHI, fundamentals link)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
import math
import os
from pathlib import Path
from statistics import mean, stdev
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from quantour.market.calendar import get_trading_calendar, is_trading_day
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry
from quantour.regulatory.storage import RegulatoryStore


def _provenance_flags(
    rows: list[dict[str, Any]],
    *,
    official_attribution: str | None = None,
    synthetic_attribution: str = "Quantour SYNTHETIC_DEMO (illustrative placeholder data; NOT official RBI/FBIL/TRAI statistics)",
) -> dict[str, Any]:
    is_synth = any(
        r.get("source_provider") == "synthetic_demo"
        or bool((r.get("metadata") or {}).get("is_synthetic_demo"))
        for r in rows
    )
    out: dict[str, Any] = {
        "is_synthetic_demo": is_synth,
        "data_origin": "synthetic_demo" if is_synth else ("official_regulatory_cache" if rows else "unavailable"),
    }
    if official_attribution is not None:
        out["source_attribution"] = synthetic_attribution if is_synth else official_attribution
    if is_synth:
        out["synthetic_demo_warning"] = (
            "SYNTHETIC DEMONSTRATION DATA — NOT OFFICIAL RBI/FBIL/TRAI STATISTICS."
        )
    return out


def _parse_d(v: Any) -> date:
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _pct_change(curr: float | None, prev: float | None) -> float | None:
    if curr is None or prev is None or prev == 0:
        return None
    return round(((curr / prev) - 1.0) * 100.0, 2)


def _find_prior_by_days(rows: list[dict[str, Any]], target_d: date, *, max_slack_days: int = 10) -> dict[str, Any] | None:
    best = None
    best_dist = 10**9
    for r in rows:
        rd = _parse_d(r["observation_date"])
        diff = abs((rd - target_d).days)
        if rd <= target_d and (target_d - rd).days <= max_slack_days and diff < best_dist:
            best = r
            best_dist = diff
    return best


def _find_yoy_comparable(rows: list[dict[str, Any]], ref_d: date) -> dict[str, Any] | None:
    target = date(ref_d.year - 1, ref_d.month, min(ref_d.day, 28))
    candidates = [r for r in rows if abs((_parse_d(r["observation_date"]) - target).days) <= 20]
    if not candidates:
        return None
    return min(candidates, key=lambda r: abs((_parse_d(r["observation_date"]) - target).days))


def _check_period_comparability(
    curr: dict[str, Any],
    prev: dict[str, Any] | None,
    *,
    expected_months_apart: int,
) -> tuple[bool, str | None]:
    """Validate calendar adjacency, reporting scope, and methodology consistency before differencing."""
    if prev is None or curr.get("canonical_value") is None or prev.get("canonical_value") is None:
        return False, "Missing comparable prior period observation."
    d_c = _parse_d(curr["observation_date"])
    d_p = _parse_d(prev["observation_date"])
    months_diff = (d_c.year - d_p.year) * 12 + (d_c.month - d_p.month)
    reasons: list[str] = []
    if months_diff != expected_months_apart:
        reasons.append(f"non-adjacent periods ({months_diff}m apart; expected {expected_months_apart}m)")
    if curr.get("reporting_scope") != prev.get("reporting_scope"):
        reasons.append(f"scope changed ({prev.get('reporting_scope')} -> {curr.get('reporting_scope')})")
    if curr.get("methodology_version") != prev.get("methodology_version"):
        reasons.append(f"methodology changed ({prev.get('methodology_version')} -> {curr.get('methodology_version')})")
    if curr.get("revision_status") == "methodology_break" or prev.get("revision_status") == "methodology_break":
        q_reason = str(curr.get("quarantine_reason") or "methodology break across period boundary").rstrip(". ")
        reasons.append(q_reason)
    if reasons:
        return False, "Suppressed due to " + "; ".join(reasons) + "."
    return True, None


def _find_comparable_period_prior(
    rows: list[dict[str, Any]],
    curr: dict[str, Any],
    *,
    months_back: int,
) -> tuple[dict[str, Any] | None, str | None]:
    """Locate an exact-month prior row only when scope and methodology match cleanly."""
    if len(rows) < 2:
        return None, None
    d_c = _parse_d(curr["observation_date"])
    exact_matches = []
    for r in rows:
        if r is curr or r.get("observation_date") == curr.get("observation_date"):
            continue
        d_p = _parse_d(r["observation_date"])
        if (d_c.year - d_p.year) * 12 + (d_c.month - d_p.month) == months_back:
            exact_matches.append(r)
    if exact_matches:
        same_scope = [r for r in exact_matches if r.get("reporting_scope") == curr.get("reporting_scope")]
        candidate = same_scope[-1] if same_scope else exact_matches[-1]
        ok, reason = _check_period_comparability(curr, candidate, expected_months_apart=months_back)
        return (candidate if ok else None), reason
    prior_rows = [r for r in rows if _parse_d(r["observation_date"]) < d_c]
    if prior_rows:
        if months_back == 1:
            _, reason = _check_period_comparability(curr, prior_rows[-1], expected_months_apart=1)
            return None, reason
        return None, f"Suppressed due to missing exact {months_back}m prior observation ({curr.get('period_id') or d_c.isoformat()})."
    return None, None


def _resolve_warehouse_db_path(explicit_path: Path | None = None) -> Path | None:
    if explicit_path is not None:
        return explicit_path if explicit_path.is_file() else None
    env_db = os.getenv("QUANTOUR_DB_PATH")
    if env_db:
        p = Path(env_db)
        if p.is_file():
            return p
    default_db = Path(__file__).resolve().parents[2] / "data" / "processed" / "quantour.duckdb"
    return default_db if default_db.is_file() else None


def _query_warehouse_kpis(
    metrics: list[str],
    companies: list[str],
    *,
    scopes: list[str] | None = None,
    as_of_date: date | None = None,
    warehouse_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    db_path = _resolve_warehouse_db_path(warehouse_db_path)
    if db_path is None or not db_path.is_file():
        return []
    ph_m = ",".join("?" for _ in metrics)
    ph_c = ",".join("?" for _ in companies)
    params: list[Any] = [*metrics, *companies]
    extra_clauses = ""
    if scopes:
        ph_s = ",".join("?" for _ in scopes)
        extra_clauses += f" AND reporting_scope IN ({ph_s})"
        params.extend(scopes)
    if as_of_date is not None:
        extra_clauses += " AND period_end_date <= ? AND COALESCE(publication_date, period_end_date) <= ?"
        params.extend([as_of_date, as_of_date])
    try:
        conn = duckdb.connect(str(db_path), read_only=True)
        try:
            cur = conn.execute(
                f"""
                SELECT company_id, company_name, period_id, period_end_date, metric_id,
                       reporting_scope, canonical_value, canonical_unit, yoy_pct, qoq_pct, publication_date
                FROM v_kpi_timeseries
                WHERE metric_id IN ({ph_m}) AND company_id IN ({ph_c}) {extra_clauses}
                ORDER BY period_end_date ASC, company_id ASC, metric_id ASC
                """,
                params,
            )
            cols = [c[0] for c in cur.description]
            out = []
            for row in cur.fetchall():
                d = dict(zip(cols, row, strict=True))
                if isinstance(d.get("period_end_date"), date):
                    d["period_end_date"] = d["period_end_date"].isoformat()
                if isinstance(d.get("publication_date"), date):
                    d["publication_date"] = d["publication_date"].isoformat()
                out.append(d)
            return out
        finally:
            conn.close()
    except Exception:
        return []


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 10 or len(xs) != len(ys):
        return None
    mx = mean(xs)
    my = mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return round(num / (dx * dy), 4)


# =====================================================================
# 1. FX Reference Rates Analytics
# =====================================================================
def analyze_fx_reference(
    store: RegulatoryStore,
    *,
    base_series: str = "fx_usd_inr_ref",
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
    market_service: Any | None = None,
) -> dict[str, Any]:
    reg = get_regulatory_registry()
    spec = reg.require(base_series)
    rows, _ = store.query_observations(
        series_id=base_series,
        reporting_scope="official_daily_reference_rate",
        start_date=start_date,
        end_date=end_date,
        as_of_date=as_of_date,
        limit=2000,
        ascending=True,
    )
    if not rows:
        return {"series_id": base_series, "status": "unavailable", "observations": [], "summary": {}}

    vals = [(r["observation_date"], float(r["canonical_value"])) for r in rows if r.get("canonical_value") is not None]
    latest_d_str, latest_v = vals[-1]
    latest_d = _parse_d(latest_d_str)

    p1 = vals[-2][1] if len(vals) >= 2 else None
    pw = _find_prior_by_days(rows[:-1], date.fromordinal(latest_d.toordinal() - 7))
    pm = _find_prior_by_days(rows[:-1], date.fromordinal(latest_d.toordinal() - 30))
    pq = _find_prior_by_days(rows[:-1], date.fromordinal(latest_d.toordinal() - 90))
    pytd_rows = [r for r in rows if _parse_d(r["observation_date"]).year < latest_d.year]
    pytd = pytd_rows[-1] if pytd_rows else None

    rets = [((vals[i][1] / vals[i - 1][1]) - 1.0) for i in range(1, len(vals)) if vals[i - 1][1] > 0]
    vol_ann = round(stdev(rets[-252:]) * math.sqrt(252) * 100.0, 2) if len(rets) >= 15 else None
    rolling_20 = round(mean(v for _, v in vals[-20:]), 4)
    rolling_60 = round(mean(v for _, v in vals[-60:]), 4)

    # Normalized multi-currency comparison index (first overlapping date = 100)
    ccy_comparison: dict[str, list[dict[str, Any]]] = {}
    for sid in ("fx_usd_inr_ref", "fx_eur_inr_ref", "fx_gbp_inr_ref", "fx_jpy_inr_ref"):
        c_rows, _ = store.query_observations(
            series_id=sid,
            reporting_scope="official_daily_reference_rate",
            start_date=start_date,
            end_date=end_date,
            as_of_date=as_of_date,
            limit=2000,
            ascending=True,
        )
        c_vals = [(r["observation_date"], float(r["canonical_value"])) for r in c_rows if r.get("canonical_value")]
        if c_vals:
            base_v = c_vals[0][1]
            ccy_comparison[sid] = [
                {"date": d, "rate": v, "indexed_100": round((v / base_v) * 100.0, 2)}
                for d, v in c_vals
            ]

    # MPC Event window moves on FX (use decision/announcement dates; exclude delayed minutes)
    decision_types = {"mpc_resolution", "governor_statement", "policy_rate_change"}
    type_priority = {"mpc_resolution": 0, "governor_statement": 1, "policy_rate_change": 2}
    raw_events = store.query_policy_events(as_of_date=as_of_date, limit=120)
    by_ann_date: dict[str, dict[str, Any]] = {}
    for ev in raw_events:
        if ev.get("event_type") not in decision_types:
            continue
        ev_d = str(ev["announcement_date"])[:10]
        cur = by_ann_date.get(ev_d)
        if cur is None or type_priority.get(ev.get("event_type", ""), 9) < type_priority.get(cur.get("event_type", ""), 9):
            by_ann_date[ev_d] = ev
    mpc_events = [by_ann_date[d] for d in sorted(by_ann_date.keys(), reverse=True)[:12]]

    by_d = {d: v for d, v in vals}
    sorted_ds = [d for d, _ in vals]
    cal = get_trading_calendar("nse")

    def _next_session_on_or_after(d: date) -> date:
        cur = d
        while not is_trading_day(cal, cur):
            cur = date.fromordinal(cur.toordinal() + 1)
        return cur

    def _advance_sessions(d: date, steps: int) -> date:
        cur = d
        taken = 0
        while taken < steps:
            cur = date.fromordinal(cur.toordinal() + 1)
            if is_trading_day(cal, cur):
                taken += 1
        return cur

    mpc_windows = []
    for ev in mpc_events:
        ev_d = str(ev["announcement_date"])[:10]
        t0_sched = _next_session_on_or_after(_parse_d(ev_d))
        t0_d_str = t0_sched.isoformat()
        pre_ds = [d for d in sorted_ds if d < t0_d_str]
        if not pre_ds or t0_d_str not in by_d:
            continue
        v_pre = by_d[pre_ds[-1]]
        v_t0 = by_d[t0_d_str]
        t5_sched_str = _advance_sessions(t0_sched, 5).isoformat()
        t5_d = t5_sched_str if t5_sched_str in by_d else None
        v_t5 = by_d[t5_d] if t5_d is not None else None
        mpc_windows.append(
            {
                "event_date": ev_d,
                "event_type": ev.get("event_type"),
                "title": ev["title"],
                "pre_rate": v_pre,
                "t0_date": t0_d_str,
                "t0_rate": v_t0,
                "t5_date": t5_d,
                "t5_rate": v_t5,
                "t0_change_pct": _pct_change(v_t0, v_pre),
                "t5_change_pct": _pct_change(v_t5, v_pre) if v_t5 is not None else None,
            }
        )

    # Optional descriptive correlation vs Nifty 50 Spot if cached market service is allowed
    benchmark_corr: dict[str, Any] = {"available": False, "note": "Descriptive return correlation only; never implies causality."}
    if market_service is not None:
        try:
            corr_end_d = min(latest_d, as_of_date) if as_of_date is not None else latest_d
            corr_start_d = date.fromordinal(corr_end_d.toordinal() - 375)
            ist = ZoneInfo("Asia/Kolkata")
            start_utc = datetime(corr_start_d.year, corr_start_d.month, corr_start_d.day, tzinfo=ist).astimezone(timezone.utc)
            end_utc = datetime(corr_end_d.year, corr_end_d.month, corr_end_d.day, 23, 59, 59, tzinfo=ist).astimezone(timezone.utc)
            market_store = getattr(market_service, "store", None)
            if market_store is not None and hasattr(market_store, "get_candles"):
                candles = market_store.get_candles(
                    "^NSEI",
                    "1d",
                    start_utc=start_utc,
                    end_utc=end_utc,
                    limit=500,
                    include_provisional=False,
                )
            elif market_store is not None and hasattr(market_store, "query_candles"):
                candles = market_store.query_candles("^NSEI", interval="1d", start_date=corr_start_d, end_date=corr_end_d)
            else:
                candles = []
            nifty_by_d: dict[str, float] = {}
            for c in candles:
                if isinstance(c, dict):
                    d_key = str(c.get("timestamp_exchange") or c.get("timestamp_utc") or "")[:10]
                    close_v = c.get("close")
                else:
                    ts_ex = getattr(c, "timestamp_exchange", None)
                    ts_u = getattr(c, "timestamp_utc", None)
                    if ts_ex:
                        d_key = str(ts_ex)[:10]
                    elif ts_u is not None:
                        d_key = ts_u.astimezone(ist).date().isoformat()
                    else:
                        d_key = ""
                    close_v = getattr(c, "close", None)
                if d_key and close_v is not None and float(close_v) > 0:
                    nifty_by_d[d_key] = float(close_v)
            common_ds = sorted(d for d in by_d if d in nifty_by_d)
            if len(common_ds) >= 20:
                fx_r = [(by_d[common_ds[i]] / by_d[common_ds[i - 1]]) - 1.0 for i in range(1, len(common_ds))]
                ni_r = [(nifty_by_d[common_ds[i]] / nifty_by_d[common_ds[i - 1]]) - 1.0 for i in range(1, len(common_ds))]
                benchmark_corr = {
                    "available": True,
                    "benchmark": "NIFTY 50 (^NSEI)",
                    "overlap_sessions": len(common_ds),
                    "daily_return_correlation": _pearson(fx_r, ni_r),
                    "note": "Descriptive correlation between official FBIL/RBI FX returns and Nifty 50 daily returns; correlation does not imply causality.",
                }
        except Exception:
            pass

    prov = _provenance_flags(
        rows,
        official_attribution="FBIL Reference Rate disseminated via RBI ReferenceRateArchive / HBS",
        synthetic_attribution="Quantour SYNTHETIC_DEMO (illustrative FX rate; NOT official central-bank or benchmark data)",
    )
    return {
        "series_id": base_series,
        "display_name": spec.display_name,
        "canonical_unit": spec.canonical_unit,
        **prov,
        "direction_note": (
            "Higher INR per FX quote represents INR depreciation against that foreign currency (lower represents INR appreciation)."
        ),
        "latest": {
            "date": latest_d_str,
            "rate": latest_v,
            "daily_change_pct": _pct_change(latest_v, p1),
            "weekly_change_pct": _pct_change(latest_v, pw["canonical_value"] if pw else None),
            "monthly_change_pct": _pct_change(latest_v, pm["canonical_value"] if pm else None),
            "quarterly_change_pct": _pct_change(latest_v, pq["canonical_value"] if pq else None),
            "ytd_change_pct": _pct_change(latest_v, pytd["canonical_value"] if pytd else None),
            "rolling_20d_avg": rolling_20,
            "rolling_60d_avg": rolling_60,
            "annualized_volatility_pct": vol_ann,
            "period_min": min(v for _, v in vals),
            "period_max": max(v for _, v in vals),
            "observation_count": len(vals),
        },
        "series": [{"date": d, "value": v} for d, v in vals],
        "normalized_comparison": ccy_comparison,
        "mpc_event_windows": mpc_windows[:8],
        "benchmark_correlation": benchmark_corr,
    }


# =====================================================================
# 2. RBI Monetary Policy Analytics & Bank NIM Comparison
# =====================================================================
def analyze_monetary_policy(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
    warehouse_db_path: Path | None = None,
) -> dict[str, Any]:
    targets = ("policy_repo_rate", "sdf_rate", "msf_rate", "reverse_repo_rate", "bank_rate", "crr_ratio", "slr_ratio")
    by_sid: dict[str, list[dict[str, Any]]] = {}
    latest_rates: dict[str, dict[str, Any]] = {}
    ref_today = as_of_date or date.today()
    for sid in targets:
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=500, ascending=True)
        by_sid[sid] = rows
        if rows:
            last = rows[-1]
            prev = rows[-2] if len(rows) >= 2 else None
            chg_bps = round((last["canonical_value"] - prev["canonical_value"]) * 100.0, 1) if prev else None
            latest_rates[sid] = {
                "value": last["canonical_value"],
                "effective_date": last["observation_date"],
                "previous_value": prev["canonical_value"] if prev else None,
                "last_change_bps": chg_bps,
                "days_since_effective": (ref_today - _parse_d(last["observation_date"])).days,
                "source_url": last["source_url"],
            }

    # Build corridor series combining effective policy dates & WSS weekly checks
    repo_val = latest_rates.get("policy_repo_rate", {}).get("value")
    sdf_val = latest_rates.get("sdf_rate", {}).get("value")
    msf_val = latest_rates.get("msf_rate", {}).get("value")
    corridor_width_bps = round((msf_val - sdf_val) * 100.0, 1) if (msf_val is not None and sdf_val is not None) else None

    # Covered bank standalone NIM trends alongside Repo Rate (bounded to as_of_date)
    bank_nims = _query_warehouse_kpis(
        ["net_interest_margin"],
        ["hdfc", "icici", "axis"],
        scopes=["hdfc_standalone", "icici_standalone", "axis_standalone"],
        as_of_date=as_of_date,
        warehouse_db_path=warehouse_db_path,
    )

    events = store.query_policy_events(as_of_date=as_of_date, limit=60)
    flat_rows = [r for sub in by_sid.values() for r in sub]
    return {
        **_provenance_flags(flat_rows),
        "latest_rates": latest_rates,
        "corridor": {
            "repo_rate": repo_val,
            "sdf_floor_rate": sdf_val,
            "msf_ceiling_rate": msf_val,
            "corridor_width_bps": corridor_width_bps,
        },
        "rate_history": {
            sid: [{"date": r["observation_date"], "value": r["canonical_value"]} for r in rows]
            for sid, rows in by_sid.items()
            if rows
        },
        "events": events,
        "covered_bank_nims": bank_nims,
        "comparability_note": (
            "Effective policy dates differ from MPC announcement dates and quarterly bank reporting ends; "
            "displaying bank NIM alongside Policy Repo Rate provides macro context without implying sole causality."
        ),
    }


# =====================================================================
# 3. Banking System Liquidity & Overnight Money Market Analytics
# =====================================================================
def analyze_banking_liquidity(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    sids = (
        "net_liquidity_outstanding",
        "net_liquidity_todays_ops",
        "sdf_absorption_balance",
        "msf_injection_amount",
        "vrr_repo_injection_amount",
        "vrrr_reverse_repo_amount",
        "net_durable_liquidity",
        "wacr_call_rate",
        "treps_overnight_rate",
        "market_repo_overnight_rate",
        "omo_net_purchase_monthly",
    )
    by_sid: dict[str, list[dict[str, Any]]] = {}
    for sid in sids:
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=1500, ascending=True)
        by_sid[sid] = rows

    repo_rows, _ = store.query_observations(series_id="policy_repo_rate", as_of_date=as_of_date, limit=500, ascending=True)
    latest_repo = float(repo_rows[-1]["canonical_value"]) if repo_rows else None

    net_liq_rows = by_sid["net_liquidity_outstanding"]
    regime_summary: dict[str, Any] = {}
    if net_liq_rows:
        last = net_liq_rows[-1]
        v = float(last["canonical_value"])
        # RBI Section F sign convention: (+) = injection / system deficit; (-) = absorption / system surplus
        surplus_days = sum(1 for r in net_liq_rows if float(r["canonical_value"]) < 0)
        deficit_days = sum(1 for r in net_liq_rows if float(r["canonical_value"]) > 0)
        vals = [float(r["canonical_value"]) for r in net_liq_rows]
        regime_summary = {
            "as_of_date": last["observation_date"],
            "latest_net_liquidity_cr": v,
            "regime_label": "System Surplus (RBI Net Absorption)" if v < 0 else "System Deficit (RBI Net Injection)",
            "sign_convention": "RBI MMO Section F: positive (+) = net injection/deficit, negative (-) = net absorption/surplus.",
            "rolling_14d_avg_cr": round(mean(vals[-14:]), 2),
            "surplus_observations": surplus_days,
            "deficit_observations": deficit_days,
        }

    durable_rows = by_sid["net_durable_liquidity"]
    durable_summary = {}
    if durable_rows:
        d_last = durable_rows[-1]
        dv = float(d_last["canonical_value"])
        durable_summary = {
            "as_of_date": d_last["observation_date"],
            "net_durable_liquidity_cr": dv,
            "regime_label": "Durable Surplus" if dv > 0 else "Durable Deficit",
            "sign_convention": "RBI MMO Section I: positive (+) = durable surplus, negative (-) = durable deficit.",
        }

    wacr_rows = by_sid["wacr_call_rate"]
    treps_rows = by_sid["treps_overnight_rate"]
    mrepo_rows = by_sid["market_repo_overnight_rate"]
    latest_wacr = float(wacr_rows[-1]["canonical_value"]) if wacr_rows else None
    latest_treps = float(treps_rows[-1]["canonical_value"]) if treps_rows else None
    latest_mrepo = float(mrepo_rows[-1]["canonical_value"]) if mrepo_rows else None

    spreads_bps = {
        "policy_repo_rate_pct": latest_repo,
        "wacr_pct": latest_wacr,
        "treps_pct": latest_treps,
        "market_repo_pct": latest_mrepo,
        "wacr_minus_repo_bps": round((latest_wacr - latest_repo) * 100.0, 1) if (latest_wacr and latest_repo) else None,
        "treps_minus_repo_bps": round((latest_treps - latest_repo) * 100.0, 1) if (latest_treps and latest_repo) else None,
        "market_repo_minus_repo_bps": round((latest_mrepo - latest_repo) * 100.0, 1) if (latest_mrepo and latest_repo) else None,
    }

    flat_rows = [r for sub in by_sid.values() for r in sub]
    return {
        **_provenance_flags(flat_rows),
        "headline_liquidity": regime_summary,
        "durable_liquidity": durable_summary,
        "money_market_spreads": spreads_bps,
        "series": {
            sid: [{"date": r["observation_date"], "value": r["canonical_value"]} for r in rows[-180:]]
            for sid, rows in by_sid.items()
            if rows
        },
        "note": "Overlapping LAF operations (VRR/VRRR/MSF/SDF) are reported separately and never summed blindly.",
    }


# =====================================================================
# 4. Government Securities & Treasury Bill Yield Analytics
# =====================================================================
def analyze_gsec_yields(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    sids_tenors = [
        ("tbill_91d_yield", "91D T-Bill (SGL)", 0.25, "sgl_secondary_market"),
        ("tbill_182d_yield", "182D T-Bill (SGL)", 0.50, "sgl_secondary_market"),
        ("tbill_364d_yield", "364D T-Bill (SGL)", 1.00, "sgl_secondary_market"),
        ("gsec_1y_sgl_yield", "1Y G-Sec (SGL)", 1.0, "sgl_secondary_market"),
        ("gsec_2y_sgl_yield", "2Y G-Sec (SGL)", 2.0, "sgl_secondary_market"),
        ("gsec_5y_sgl_yield", "5Y G-Sec (SGL)", 5.0, "sgl_secondary_market"),
        ("gsec_10y_sgl_yield", "10Y G-Sec (SGL)", 10.0, "sgl_secondary_market"),
        ("gsec_15y_sgl_yield", "15Y G-Sec (SGL)", 15.0, "sgl_secondary_market"),
        ("gsec_30y_sgl_yield", "30Y G-Sec (SGL)", 30.0, "sgl_secondary_market"),
    ]
    curve_points: list[dict[str, Any]] = []
    histories: dict[str, list[dict[str, Any]]] = {}
    for sid, label, yrs, scope in sids_tenors:
        rows, _ = store.query_observations(series_id=sid, reporting_scope=scope, as_of_date=as_of_date, limit=500, ascending=True)
        if rows:
            histories[sid] = [{"date": r["observation_date"], "value": r["canonical_value"]} for r in rows]
            curve_points.append(
                {
                    "series_id": sid,
                    "label": label,
                    "maturity_years": yrs,
                    "yield_pct": rows[-1]["canonical_value"],
                    "as_of_date": rows[-1]["observation_date"],
                    "reporting_scope": scope,
                }
            )
        else:
            curve_points.append(
                {
                    "series_id": sid,
                    "label": label,
                    "maturity_years": yrs,
                    "yield_pct": None,
                    "as_of_date": None,
                    "reporting_scope": scope,
                    "missing_note": "No observation cached; never interpolated.",
                }
            )

    par10_rows, _ = store.query_observations(series_id="gsec_10y_par_yield", as_of_date=as_of_date, limit=250, ascending=True)
    auc91_rows, _ = store.query_observations(series_id="tbill_91d_yield", reporting_scope="primary_auction_cutoff", as_of_date=as_of_date, limit=250, ascending=True)
    repo_rows, _ = store.query_observations(series_id="policy_repo_rate", as_of_date=as_of_date, limit=500, ascending=True)

    y10_sgl = histories.get("gsec_10y_sgl_yield", [{}])[-1].get("value") if histories.get("gsec_10y_sgl_yield") else None
    y91_sgl = histories.get("tbill_91d_yield", [{}])[-1].get("value") if histories.get("tbill_91d_yield") else None
    y10_par = par10_rows[-1]["canonical_value"] if par10_rows else None
    repo_v = repo_rows[-1]["canonical_value"] if repo_rows else None

    flat_rows = [*par10_rows, *auc91_rows, *repo_rows]
    return {
        **_provenance_flags(flat_rows),
        "yield_curve_sgl": curve_points,
        "latest_benchmarks": {
            "gsec_10y_par_yield_fbil": {"value": y10_par, "date": par10_rows[-1]["observation_date"]} if par10_rows else None,
            "gsec_10y_sgl_yield": {"value": y10_sgl, "date": histories["gsec_10y_sgl_yield"][-1]["date"]} if y10_sgl else None,
            "tbill_91d_auction_cutoff": {"value": auc91_rows[-1]["canonical_value"], "date": auc91_rows[-1]["observation_date"]} if auc91_rows else None,
            "spread_10y_minus_91d_bps": round((y10_sgl - y91_sgl) * 100.0, 1) if (y10_sgl is not None and y91_sgl is not None) else None,
            "spread_10y_par_minus_repo_bps": round(((y10_par or y10_sgl) - repo_v) * 100.0, 1) if ((y10_par or y10_sgl) and repo_v) else None,
        },
        "histories": histories,
        "par_10y_history": [{"date": r["observation_date"], "value": r["canonical_value"]} for r in par10_rows],
        "tbill_91d_auction_history": [{"date": r["observation_date"], "value": r["canonical_value"]} for r in auc91_rows],
        "methodology_note": (
            "Secondary SGL residual-maturity yields, weekly FBIL 10Y constant-maturity par yields, and primary T-Bill "
            "auction cutoffs are separated strictly; missing tenors remain null without fabricated interpolation."
        ),
    }


# =====================================================================
# 5. Banking System Aggregates & Covered Bank Market Share
# =====================================================================
def analyze_banking_system(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
    warehouse_db_path: Path | None = None,
) -> dict[str, Any]:
    sids = (
        "scb_aggregate_deposits",
        "scb_demand_deposits",
        "scb_time_deposits",
        "scb_bank_credit",
        "scb_food_credit",
        "scb_non_food_credit",
        "scb_investments_gsec",
        "scb_cash_balances",
        "scb_cd_ratio",
    )
    latest: dict[str, Any] = {}
    histories: dict[str, list[dict[str, Any]]] = {}
    all_rows: dict[str, list[dict[str, Any]]] = {}
    for sid in sids:
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=500, ascending=True)
        # Keep only one canonical row per observation_date if multiple scopes exist (prefer WSS SCBs)
        by_d: dict[str, dict[str, Any]] = {}
        for r in rows:
            d_s = r["observation_date"]
            if d_s not in by_d or r["source_provider"] == "rbi_wss":
                by_d[d_s] = r
        dedup = [by_d[d] for d in sorted(by_d.keys())]
        all_rows[sid] = dedup
        if dedup:
            last = dedup[-1]
            yoy_row = _find_yoy_comparable(dedup, _parse_d(last["observation_date"]))
            latest[sid] = {
                "value": last["canonical_value"],
                "date": last["observation_date"],
                "yoy_growth_pct": _pct_change(last["canonical_value"], yoy_row["canonical_value"] if yoy_row else None),
                "yoy_base_date": yoy_row["observation_date"] if yoy_row else None,
                "unit": last["canonical_unit"],
            }
            histories[sid] = [{"date": r["observation_date"], "value": r["canonical_value"]} for r in dedup[-120:]]

    # Deposit mix (Demand vs Time share)
    dep_mix = None
    agg_d = latest.get("scb_aggregate_deposits", {}).get("value")
    dem_d = latest.get("scb_demand_deposits", {}).get("value")
    tim_d = latest.get("scb_time_deposits", {}).get("value")
    if agg_d and dem_d is not None and tim_d is not None:
        dep_mix = {
            "demand_share_pct": round((dem_d / agg_d) * 100.0, 2),
            "time_share_pct": round((tim_d / agg_d) * 100.0, 2),
        }

    # Connect to HDFC / ICICI / Axis standalone deposits & advances (bounded to as_of_date)
    bank_kpis = _query_warehouse_kpis(
        ["deposits", "advances", "credit_to_deposit_ratio"],
        ["hdfc", "icici", "axis"],
        scopes=["hdfc_standalone", "icici_standalone", "axis_standalone"],
        as_of_date=as_of_date,
        warehouse_db_path=warehouse_db_path,
    )
    by_comp_metric: dict[tuple[str, str], dict[str, Any]] = {}
    for row in bank_kpis:
        by_comp_metric[(row["company_id"], row["metric_id"])] = row

    peer_vs_system: list[dict[str, Any]] = []
    sum_dep = 0.0
    sum_adv = 0.0
    for cid in ("hdfc", "icici", "axis"):
        dep = by_comp_metric.get((cid, "deposits"))
        adv = by_comp_metric.get((cid, "advances"))
        cdr = by_comp_metric.get((cid, "credit_to_deposit_ratio"))
        if not dep and not adv and not cdr:
            continue
        dep_v = float(dep["canonical_value"]) if dep and dep.get("canonical_value") else None
        adv_v = float(adv["canonical_value"]) if adv and adv.get("canonical_value") else None
        if dep_v:
            sum_dep += dep_v
        if adv_v:
            sum_adv += adv_v
        # Match nearest SCB system observation on or before quarter end
        ref_period_end = (dep or adv or {}).get("period_end_date")
        sys_dep_ref = _find_prior_by_days(all_rows.get("scb_aggregate_deposits", []), _parse_d(ref_period_end), max_slack_days=25) if ref_period_end else None
        sys_cred_ref = _find_prior_by_days(all_rows.get("scb_bank_credit", []), _parse_d(ref_period_end), max_slack_days=25) if ref_period_end else None
        peer_vs_system.append(
            {
                "company_id": cid,
                "period_id": (dep or adv or {}).get("period_id"),
                "period_end_date": ref_period_end,
                "standalone_deposits_cr": dep_v,
                "standalone_yoy_deposits_pct": dep.get("yoy_pct") if dep else None,
                "approx_share_of_scb_deposits_pct": round((dep_v / float(sys_dep_ref["canonical_value"])) * 100.0, 2) if (dep_v and sys_dep_ref) else None,
                "standalone_advances_cr": adv_v,
                "standalone_yoy_advances_pct": adv.get("yoy_pct") if adv else None,
                "approx_ratio_to_scb_credit_pct": round((adv_v / float(sys_cred_ref["canonical_value"])) * 100.0, 2) if (adv_v and sys_cred_ref) else None,
                "standalone_cd_ratio_pct": cdr.get("canonical_value") if cdr else None,
            }
        )

    flat_rows = [r for sub in all_rows.values() for r in sub]
    return {
        **_provenance_flags(flat_rows),
        "latest": latest,
        "deposit_mix": dep_mix,
        "covered_banks_vs_system": peer_vs_system,
        "covered_3bank_summary": {
            "combined_standalone_deposits_cr": round(sum_dep, 2),
            "combined_standalone_advances_cr": round(sum_adv, 2),
            "accounting_compatibility_note": (
                "Covered bank standalone figures (HDFC+ICICI+Axis) represent only three private banks, NOT the entire "
                "Indian banking sector. Furthermore, GAAP Net Advances may differ in consolidation/off-book scope from "
                "RBI Form-A Scheduled Commercial Bank Credit."
            ),
        },
        "histories": histories,
    }


# =====================================================================
# 6. Sectoral Deployment of Bank Credit (Strict Non-Overlapping Hierarchy)
# =====================================================================
def analyze_sectoral_credit(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    reg = get_regulatory_registry()
    sec_specs = reg.list_series(category="sectoral_credit")
    rows, _ = store.query_observations(category="sectoral_credit", as_of_date=as_of_date, limit=5000, ascending=True)
    by_sid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_sid[r["series_id"]].append(r)

    nf_rows = by_sid.get("sectoral_non_food_credit", [])
    latest_nf = nf_rows[-1]["canonical_value"] if nf_rows else None
    latest_d = nf_rows[-1]["observation_date"] if nf_rows else None

    categories: list[dict[str, Any]] = []
    for sp in sec_specs:
        s_rows = by_sid.get(sp.series_id, [])
        if not s_rows:
            continue
        last = s_rows[-1]
        yoy = _find_yoy_comparable(s_rows, _parse_d(last["observation_date"]))
        # Denominator match on same observation_date when available
        nf_same_d = next((x["canonical_value"] for x in nf_rows if x["observation_date"] == last["observation_date"]), latest_nf)
        share = round((float(last["canonical_value"]) / float(nf_same_d)) * 100.0, 2) if (nf_same_d and float(nf_same_d) > 0) else None
        categories.append(
            {
                "series_id": sp.series_id,
                "display_name": sp.display_name,
                "hierarchy_parent_id": sp.hierarchy_parent_id,
                "hierarchy_level": sp.hierarchy_level,
                "is_rollup_parent": sp.is_rollup_parent,
                "observation_date": last["observation_date"],
                "value_cr": last["canonical_value"],
                "share_of_non_food_credit_pct": share if sp.series_id != "sectoral_gross_bank_credit" else None,
                "yoy_growth_pct": _pct_change(last["canonical_value"], yoy["canonical_value"] if yoy else None),
            }
        )

    return {
        **_provenance_flags(rows),
        "as_of_date": latest_d,
        "non_food_credit_cr": latest_nf,
        "categories": categories,
        "histories": {
            sid: [{"date": r["observation_date"], "value": r["canonical_value"]} for r in by_sid[sid][-72:]]
            for sid in (
                "sectoral_non_food_credit",
                "sectoral_agriculture",
                "sectoral_industry",
                "sectoral_services",
                "sectoral_personal_loans",
                "sectoral_industry_telecom",
                "sectoral_industry_infrastructure",
                "sectoral_services_nbfc",
                "sectoral_personal_housing",
            )
            if by_sid.get(sid)
        },
        "hierarchy_warning": (
            "Parent categories (e.g. Industry, Services, Personal Loans, Infrastructure) already contain their "
            "child subsectors; never sum parents and children together. Banking system telecom exposure is "
            "system-wide surveyed bank lending and does not directly equal debt of Jio/Airtel/Vodafone Idea."
        ),
    }


# =====================================================================
# 7. Monetary Aggregates & FX Reserves + Secondary Macro Context
# =====================================================================
def analyze_monetary_and_reserves(store: RegulatoryStore, *, as_of_date: date | None = None) -> dict[str, Any]:
    sids = (
        "broad_money_m3",
        "currency_in_circulation",
        "currency_with_public",
        "reserve_money_m0",
        "fx_reserves_total_usd",
        "fx_reserves_fca_usd",
        "fx_reserves_gold_usd",
        "fx_reserves_sdr_usd",
        "fx_reserves_imf_usd",
    )
    latest: dict[str, Any] = {}
    histories: dict[str, list[dict[str, Any]]] = {}
    all_res_rows: list[dict[str, Any]] = []
    for sid in sids:
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=500, ascending=True)
        all_res_rows.extend(rows)
        if rows:
            last = rows[-1]
            yoy = _find_yoy_comparable(rows, _parse_d(last["observation_date"]))
            latest[sid] = {
                "value": last["canonical_value"],
                "date": last["observation_date"],
                "unit": last["canonical_unit"],
                "yoy_growth_pct": _pct_change(last["canonical_value"], yoy["canonical_value"] if yoy else None),
            }
            histories[sid] = [{"date": r["observation_date"], "value": r["canonical_value"]} for r in rows[-120:]]

    res_comp = {}
    tot_res = latest.get("fx_reserves_total_usd", {}).get("value")
    if tot_res and tot_res > 0:
        for k in ("fx_reserves_fca_usd", "fx_reserves_gold_usd", "fx_reserves_sdr_usd", "fx_reserves_imf_usd"):
            v = latest.get(k, {}).get("value")
            if v is not None:
                res_comp[k] = round((v / tot_res) * 100.0, 2)

    return {
        **_provenance_flags(all_res_rows),
        "latest": latest,
        "fx_reserves_composition_pct": res_comp,
        "histories": histories,
        "note": "Domestic monetary liabilities (INR Crore) and External FX Reserve Assets (US$ Million) are isolated strictly.",
    }


def analyze_macro_context(store: RegulatoryStore, *, as_of_date: date | None = None) -> dict[str, Any]:
    sids = (
        "cpi_combined_index",
        "wpi_all_commodities_index",
        "iip_general_index",
        "gdp_real_quarterly",
        "merchandise_exports_usd",
        "merchandise_imports_usd",
    )
    out: dict[str, Any] = {}
    for sid in sids:
        # For CPI avoid mixing Base=2012 vs Base=2024: prefer default scope "india_cpi_combined" first
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=300, ascending=True)
        if sid == "cpi_combined_index":
            rows_2024 = [r for r in rows if r["reporting_scope"] == "india_cpi_combined"]
            rows = rows_2024 or rows
        elif sid == "wpi_all_commodities_index":
            rows_def = [r for r in rows if r["reporting_scope"] == "india_wpi_all_commodities"]
            rows = rows_def or rows
        if rows:
            last = rows[-1]
            yoy = _find_yoy_comparable(rows, _parse_d(last["observation_date"]))
            out[sid] = {
                "value": last["canonical_value"],
                "date": last["observation_date"],
                "unit": last["canonical_unit"],
                "methodology_version": last["methodology_version"],
                "source_institution": last["source_institution"],
                "yoy_pct": _pct_change(last["canonical_value"], yoy["canonical_value"] if yoy else None),
                "history": [{"date": r["observation_date"], "value": r["canonical_value"]} for r in rows[-48:]],
            }
    return out


# =====================================================================
# 9. TRAI Monthly & Quarterly Telecom Regulatory Intelligence
# =====================================================================
def analyze_telecom_regulatory(
    store: RegulatoryStore,
    *,
    as_of_date: date | None = None,
    warehouse_db_path: Path | None = None,
) -> dict[str, Any]:
    nat_sids = (
        "trai_total_telephone_subs",
        "trai_wireless_subs",
        "trai_mobile_only_subs",
        "trai_wireline_subs",
        "trai_broadband_total_subs",
        "trai_broadband_wired_subs",
        "trai_broadband_wireless_subs",
        "trai_fwa_5g_subs",
        "trai_fwa_ubr_subs",
        "trai_active_vlr_subs",
        "trai_active_vlr_pct",
        "trai_rural_wireless_subs",
        "trai_urban_wireless_subs",
        "trai_teledensity_total",
        "trai_teledensity_rural",
        "trai_teledensity_urban",
        "trai_qpir_gross_revenue",
        "trai_qpir_agr",
        "trai_qpir_regulatory_arpu",
    )
    national: dict[str, Any] = {}
    histories: dict[str, list[dict[str, Any]]] = {}
    for sid in nat_sids:
        rows, _ = store.query_observations(series_id=sid, as_of_date=as_of_date, limit=300, ascending=True)
        if rows:
            last = rows[-1]
            step_months = 3 if last.get("observation_frequency") == "quarterly" else 1
            prev_1m, mom_note = _find_comparable_period_prior(rows, last, months_back=step_months)
            yoy, yoy_note = _find_comparable_period_prior(rows, last, months_back=12)
            net_add = round(last["canonical_value"] - prev_1m["canonical_value"], 3) if prev_1m else None
            national[sid] = {
                "value": last["canonical_value"],
                "date": last["observation_date"],
                "period_id": last["period_id"],
                "unit": last["canonical_unit"],
                "reporting_scope": last["reporting_scope"],
                "methodology_version": last["methodology_version"],
                "mom_net_add": net_add,
                "mom_pct": _pct_change(last["canonical_value"], prev_1m["canonical_value"] if prev_1m else None),
                "yoy_pct": _pct_change(last["canonical_value"], yoy["canonical_value"] if yoy else None),
                **({"mom_comparability_note": mom_note} if mom_note else {}),
                **({"yoy_comparability_note": yoy_note} if yoy_note else {}),
            }
            histories[sid] = [
                {
                    "date": r["observation_date"],
                    "period_id": r["period_id"],
                    "value": r["canonical_value"],
                    "reporting_scope": r["reporting_scope"],
                    "methodology_version": r["methodology_version"],
                }
                for r in rows
            ]

    # Operator-level latest + history + HHI (only over full-market Annexure II share denominator)
    op_rows, _ = store.query_observations(series_id="trai_operator_wireless_subs", as_of_date=as_of_date, limit=1500, ascending=True)
    share_rows, _ = store.query_observations(series_id="trai_operator_market_share", as_of_date=as_of_date, limit=1500, ascending=True)
    vlr_op_rows, _ = store.query_observations(series_id="trai_operator_active_vlr_pct", as_of_date=as_of_date, limit=1500, ascending=True)

    by_op_subs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_op_share: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_op_vlr: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in op_rows:
        if r.get("operator_id"):
            by_op_subs[r["operator_id"]].append(r)
    for r in share_rows:
        if r.get("operator_id"):
            by_op_share[r["operator_id"]].append(r)
    for r in vlr_op_rows:
        if r.get("operator_id"):
            by_op_vlr[r["operator_id"]].append(r)

    operators_summary: list[dict[str, Any]] = []
    latest_shares: dict[str, float] = {}
    for op_id in ("jio", "airtel", "vi", "bsnl", "mtnl"):
        s_list = by_op_subs.get(op_id, [])
        sh_list = by_op_share.get(op_id, [])
        v_list = by_op_vlr.get(op_id, [])
        if not s_list and not sh_list:
            continue
        last_s = s_list[-1] if s_list else None
        prev_s, mom_sub_note = _find_comparable_period_prior(s_list, last_s, months_back=1) if last_s else (None, None)
        yoy_s, yoy_sub_note = _find_comparable_period_prior(s_list, last_s, months_back=12) if last_s else (None, None)
        last_sh = sh_list[-1] if sh_list else None
        prev_sh, mom_sh_note = _find_comparable_period_prior(sh_list, last_sh, months_back=1) if last_sh else (None, None)
        if last_sh and last_sh.get("canonical_value") is not None:
            latest_shares[op_id] = float(last_sh["canonical_value"])
        comp_notes = [n for n in (mom_sub_note, yoy_sub_note, mom_sh_note) if n]
        operators_summary.append(
            {
                "operator_id": op_id,
                "period_id": (last_s or last_sh)["period_id"],
                "reporting_scope": (last_s or last_sh).get("reporting_scope"),
                "methodology_version": (last_s or last_sh).get("methodology_version"),
                "wireless_mobile_subs_mn": last_s["canonical_value"] if last_s else None,
                "mom_net_add_mn": round(last_s["canonical_value"] - prev_s["canonical_value"], 3) if (last_s and prev_s) else None,
                "yoy_growth_pct": _pct_change(last_s["canonical_value"], yoy_s["canonical_value"] if yoy_s else None) if last_s else None,
                "market_share_pct": last_sh["canonical_value"] if last_sh else None,
                "mom_share_change_pp": round(last_sh["canonical_value"] - prev_sh["canonical_value"], 2) if (last_sh and prev_sh) else None,
                "active_vlr_pct": v_list[-1]["canonical_value"] if v_list else None,
                "revision_status": last_s["revision_status"] if last_s else "original",
                "quarantine_reason": last_s.get("quarantine_reason") if last_s else None,
                **({"comparability_note": "; ".join(dict.fromkeys(comp_notes))} if comp_notes else {}),
            }
        )

    sum_shares = sum(latest_shares.values())
    hhi = None
    hhi_note = "Insufficient full-market coverage to compute HHI."
    if 95.0 <= sum_shares <= 101.0:
        hhi = round(sum(s**2 for s in latest_shares.values()), 1)
        hhi_note = (
            f"Computed across full-market TRAI Annexure-II shares summing to {sum_shares:.2f}% "
            "(never over 3-company partial subtotals)."
        )

    # Compare company-reported fundamentals vs TRAI monthly end-of-quarter regulatory stats (bounded to as_of_date)
    telco_kpis = _query_warehouse_kpis(
        ["arpu", "subscribers", "revenue", "ebitda", "capex"],
        ["jio", "airtel", "vi"],
        scopes=["india_mobile", "consolidated_group"],
        as_of_date=as_of_date,
        warehouse_db_path=warehouse_db_path,
    )
    all_breaks = [
        {
            "effective_period": "2025-04",
            "title": "FWA Split in TRAI Reporting",
            "detail": "TRAI separated Fixed Wireless Access (5G FWA & UBR FWA) from Wireless (Mobile) from 2025 onward; Mobile-Only excludes FWA.",
        },
        {
            "effective_period": "2025-12",
            "title": "Airtel +71.72M M2M SIM Consolidation",
            "detail": "Bharti Airtel consolidated ~71.72M M2M cellular connections into Annexure-II reported wireless subscriber counts in Dec 2025; treated as methodology break, not organic consumer growth.",
        },
    ]
    methodology_breaks = [
        mb
        for mb in all_breaks
        if as_of_date is None or _parse_d(mb["effective_period"] + "-01") <= as_of_date
    ]

    return {
        **_provenance_flags(op_rows),
        "national": national,
        "operators": operators_summary,
        "market_concentration": {"hhi_index": hhi, "covered_share_sum_pct": round(sum_shares, 2), "note": hhi_note},
        "histories": histories,
        "operator_share_history": {
            op_id: [{"date": r["observation_date"], "period_id": r["period_id"], "value": r["canonical_value"], "revision_status": r["revision_status"]} for r in rows]
            for op_id, rows in by_op_share.items()
        },
        "company_fundamentals_context": telco_kpis[-36:],
        "methodology_breaks": methodology_breaks,
        "scope_guardrail": (
            "Company-reported ARPU/Revenue/CAPEX (`consolidated_group`/`india_mobile`) and TRAI national sector "
            "GR/AGR/Blended ARPU have distinct accounting scopes and M2M treatments; time-series alignment never implies direct CAPEX->subscriber causality."
        ),
    }
