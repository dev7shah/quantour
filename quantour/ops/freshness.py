"""Centralized source-aware freshness engine across Market, Corporate, Regulatory, Fundamental, and RAG stores."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal

from quantour.market.calendar import evaluate_market_session, get_trading_calendar, is_trading_day
from quantour.market.registry import get_instrument_registry
from quantour.ops.concurrency import duckdb_connection
from quantour.ops.jobs import OpsStore
from quantour.ops.paths import (
    default_corporate_db_path,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    default_corporate_index_dir,
)
from quantour.ops.registry import build_provider_catalog

FreshnessState = Literal[
    "streaming",
    "recently_updated",
    "current",
    "delayed",
    "market_closed",
    "awaiting_publication",
    "cached",
    "partially_updated",
    "processing_pending",
    "stale",
    "unavailable",
    "disabled",
    "error",
    "requires_review",
]

DelayCause = Literal[
    "none",
    "source_publication_delay",
    "provider_acquisition_failure",
    "local_processing_delay",
    "validation_or_approval_delay",
    "deployment_snapshot_delay",
]


def _parse_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, 12, 0, tzinfo=timezone.utc)
    raw = str(val).strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        try:
            d = date.fromisoformat(raw[:10])
            return datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc)
        except Exception:
            return None


def compute_unified_freshness(
    *,
    fundamentals_db: Path | None = None,
    market_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    ops_store: OpsStore | None = None,
    now_utc: datetime | None = None,
    is_public_mode: bool = False,
) -> dict[str, Any]:
    """Compute source-cadence-aware freshness and delay root causes for all datasets."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    f_db = fundamentals_db or default_fundamentals_db_path()
    m_db = market_db or default_market_db_path()
    c_db = corporate_db or default_corporate_db_path()
    r_db = regulatory_db or default_regulatory_db_path()
    store = ops_store or OpsStore()
    health_map = store.list_provider_health()
    catalog = build_provider_catalog()
    datasets: list[dict[str, Any]] = []

    # 1. Fundamental Warehouse (quarterly cadence)
    f_entry: dict[str, Any] = {
        "dataset_id": "financial_fundamentals",
        "display_name": "Company Financial Fundamentals",
        "expected_observation_cadence": "quarterly",
        "expected_publication_cadence": "quarterly_post_results",
        "provider_id": "nse_xbrl / sec_edgar / ir_filings",
        "freshness_status": "unavailable",
        "delay_cause": "none",
    }
    if f_db.is_file():
        try:
            with duckdb_connection(f_db, read_only=True) as conn:
                row = conn.execute(
                    """
                    SELECT MAX(ingested_at) AS latest_obs_ts,
                           MAX(p.period_end_date) AS max_period_end,
                           COUNT(*) FILTER (WHERE validation_status = 'valid') AS valid_cnt,
                           COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quar_cnt
                    FROM observations o
                    LEFT JOIN reporting_periods p ON o.period_id = p.period_id
                    """
                ).fetchone()
            latest_obs_dt = _parse_dt(row[1])
            latest_acq_dt = _parse_dt(row[0])
            age_days = round((now - latest_obs_dt).total_seconds() / 86400.0, 2) if latest_obs_dt else None
            quar = int(row[3] or 0)
            status: FreshnessState = "current" if (age_days is not None and age_days <= 165) else "delayed"
            cause: DelayCause = "deployment_snapshot_delay" if (is_public_mode and status != "current") else "none"
            f_entry.update(
                {
                    "latest_observation": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
                    "latest_promotion": latest_acq_dt.isoformat() if latest_acq_dt else None,
                    "age_days": age_days,
                    "valid_records": int(row[2] or 0),
                    "quarantined_records": quar,
                    "freshness_status": status,
                    "delay_cause": cause,
                    "note": "Quarterly filings carry natural reporting lags of 30-75 days after quarter end.",
                }
            )
        except Exception as exc:
            f_entry.update({"freshness_status": "error", "delay_cause": "local_processing_delay", "note": str(exc)})
    datasets.append(f_entry)

    # 2. Market Intraday & EOD (multi-exchange session cadence across watchlist)
    nse_open = evaluate_market_session("nse", now_utc=now).is_open
    mkt_reg = get_instrument_registry()
    watch_cals = sorted({mkt_reg.get(sym).trading_calendar for sym in mkt_reg.symbols(default_watchlist_only=True) if mkt_reg.get(sym) is not None}) or ["nse"]
    open_cals = [cal for cal in watch_cals if evaluate_market_session(cal, now_utc=now).is_open]
    any_open = bool(open_cals)
    m_entry: dict[str, Any] = {
        "dataset_id": "market_intelligence",
        "display_name": "Market Watch Quotes & Candles",
        "expected_observation_cadence": "intraday_1m_and_eod_1d",
        "expected_publication_cadence": "continuous_during_exchange_session",
        "provider_id": "yahoo_finance_market",
        "exchange_session_open": nse_open,
        "any_watchlist_session_open": any_open,
        "open_calendars": open_cals,
        "freshness_status": "unavailable" if not is_public_mode else "disabled",
        "delay_cause": "none",
    }
    if not is_public_mode and m_db.is_file():
        try:
            with duckdb_connection(m_db, read_only=True) as conn:
                row = conn.execute(
                    """
                    SELECT
                        (SELECT MAX(timestamp_utc) FROM market_candles WHERE interval = '1d' AND is_provisional = FALSE) AS max_daily,
                        (SELECT MAX(acquired_at_utc) FROM market_quotes) AS max_quote_fetch,
                        (SELECT COUNT(*) FROM market_candles) AS total_candles,
                        (SELECT COUNT(*) FROM market_provider_status WHERE stream_state = 'connected') AS streaming_cnt
                    """
                ).fetchone()
            max_daily_dt = _parse_dt(row[0])
            max_quote_dt = _parse_dt(row[1])
            streaming_cnt = int(row[3] or 0)
            yh = health_map.get("yahoo_finance_market")
            if yh and yh.get("operational_status") in {"failed", "degraded"} and yh.get("cooldown_until_utc"):
                m_status: FreshnessState = "error" if yh["operational_status"] == "failed" else "delayed"
                m_cause: DelayCause = "provider_acquisition_failure"
            elif streaming_cnt > 0 and any_open:
                m_status, m_cause = "streaming", "none"
            elif max_quote_dt and (now - max_quote_dt).total_seconds() <= 900:
                m_status, m_cause = ("recently_updated" if any_open else "market_closed"), "none"
            elif not any_open and max_daily_dt and (now - max_daily_dt).total_seconds() <= 5 * 86400:
                m_status, m_cause = "market_closed", "none"
            elif max_daily_dt and (now - max_daily_dt).total_seconds() <= 5 * 86400:
                m_status, m_cause = "cached", "none"
            else:
                m_status, m_cause = "stale", "local_processing_delay"
            m_entry.update(
                {
                    "latest_observation": max_daily_dt.isoformat() if max_daily_dt else None,
                    "latest_acquisition": max_quote_dt.isoformat() if max_quote_dt else None,
                    "total_candles": int(row[2] or 0),
                    "freshness_status": m_status,
                    "delay_cause": m_cause,
                }
            )
        except Exception as exc:
            m_entry.update({"freshness_status": "error", "delay_cause": "local_processing_delay", "note": str(exc)})
    datasets.append(m_entry)

    # 3. Corporate Disclosures & Earnings Pipeline
    c_entry: dict[str, Any] = {
        "dataset_id": "corporate_disclosures",
        "display_name": "Corporate Announcements, Actions & Earnings",
        "expected_observation_cadence": "event_driven",
        "expected_publication_cadence": "exchange_and_ir_hours",
        "provider_id": "nse_corporate / official_ir / bse_corporate",
        "freshness_status": "unavailable",
        "delay_cause": "none",
    }
    if c_db.is_file():
        try:
            with duckdb_connection(c_db, read_only=True) as conn:
                row = conn.execute(
                    """
                    SELECT
                        (SELECT MAX(publication_timestamp_utc) FROM corporate_events) AS max_ev,
                        (SELECT COUNT(*) FROM earnings_releases WHERE ingestion_status IN ('pending', 'awaiting_download', 'download_failed')) AS pending_earn,
                        (SELECT COUNT(*) FROM earnings_releases WHERE ingestion_status IN ('staged_needs_review', 'extracted_needs_review', 'restatement_or_conflict_needs_review')) AS review_earn,
                        (SELECT COUNT(*) FROM source_documents WHERE lifecycle_status IN ('download_pending', 'downloaded', 'extracted')) AS pending_docs,
                        (SELECT COUNT(*) FROM corporate_events) AS ev_cnt
                    """
                ).fetchone()
            ev_dt = _parse_dt(row[0])
            pending_earn = int(row[1] or 0)
            review_earn = int(row[2] or 0)
            pending_docs = int(row[3] or 0)
            age_h = round((now - ev_dt).total_seconds() / 3600.0, 2) if ev_dt else None
            if pending_earn > 0 or pending_docs > 0:
                c_status: FreshnessState = "processing_pending"
                c_cause: DelayCause = "local_processing_delay"
            elif age_h is not None and age_h <= 120:
                c_status, c_cause = "current", "none"
            else:
                c_status, c_cause = "stale", ("deployment_snapshot_delay" if is_public_mode else "local_processing_delay")
            c_entry.update(
                {
                    "latest_observation": ev_dt.isoformat() if ev_dt else None,
                    "age_hours": age_h,
                    "total_events": int(row[4] or 0),
                    "pending_earnings": pending_earn,
                    "review_pending_earnings": review_earn,
                    "pending_documents": pending_docs,
                    "freshness_status": c_status,
                    "delay_cause": c_cause,
                }
            )
        except Exception as exc:
            c_entry.update({"freshness_status": "error", "delay_cause": "local_processing_delay", "note": str(exc)})
    datasets.append(c_entry)

    # 4. Regulatory & Macroeconomic datasets (delegate to Part 3 cadence rules when present)
    if r_db.is_file():
        try:
            with duckdb_connection(r_db, read_only=True) as conn:
                rows = conn.execute(
                    """
                    SELECT category, MAX(observation_date) AS max_obs, MAX(publication_date) AS max_pub,
                           MAX(acquired_at_utc) AS max_acq, COUNT(*) AS cnt,
                           COUNT(*) FILTER (WHERE validation_status = 'quarantined') AS quar_cnt
                    FROM regulatory_observations
                    GROUP BY category
                    """
                ).fetchall()
            cadence_thresholds_days = {
                "fx_reference_rates": 5,
                "monetary_policy": 90,
                "banking_liquidity": 14,
                "gsec_yields": 14,
                "banking_system": 28,
                "sectoral_credit": 65,
                "monetary_aggregates": 35,
                "fx_reserves": 21,
                "telecom_monthly": 75,
                "telecom_quarterly": 165,
                "macro_context": 75,
            }
            for row in rows:
                cat = str(row[0])
                max_obs_dt = _parse_dt(row[1])
                max_acq_dt = _parse_dt(row[3])
                age_d = round((now - max_obs_dt).total_seconds() / 86400.0, 2) if max_obs_dt else None
                thresh = cadence_thresholds_days.get(cat, 45)
                if int(row[5] or 0) > 0:
                    r_status: FreshnessState = "requires_review"
                    r_cause: DelayCause = "validation_or_approval_delay"
                elif age_d is not None and age_d <= thresh:
                    r_status, r_cause = "current", "none"
                elif cat == "fx_reference_rates" and not is_trading_day(nse_cal, now.date()):
                    r_status, r_cause = "awaiting_publication", "source_publication_delay"
                else:
                    r_status = "delayed" if (age_d is not None and age_d <= thresh * 2) else "stale"
                    r_cause = "deployment_snapshot_delay" if is_public_mode else "source_publication_delay"
                datasets.append(
                    {
                        "dataset_id": f"regulatory_{cat}",
                        "display_name": f"Regulatory: {cat.replace('_', ' ').title()}",
                        "expected_observation_cadence": cat,
                        "expected_publication_cadence": f"threshold_{thresh}d",
                        "provider_id": "trai" if "telecom" in cat else "rbi",
                        "latest_observation": row[1].isoformat() if hasattr(row[1], "isoformat") else str(row[1]),
                        "latest_publication": row[2].isoformat() if row[2] and hasattr(row[2], "isoformat") else row[2],
                        "latest_acquisition": max_acq_dt.isoformat() if max_acq_dt else None,
                        "age_days": age_d,
                        "record_count": int(row[4] or 0),
                        "quarantined_records": int(row[5] or 0),
                        "freshness_status": r_status,
                        "delay_cause": r_cause,
                    }
                )
        except Exception as exc:
            datasets.append({"dataset_id": "regulatory", "display_name": "Regulatory & Macro", "freshness_status": "error", "delay_cause": "local_processing_delay", "note": str(exc)})

    # 5. Document & RAG Indexes
    for rag_name, rag_dir in (
        ("rag_core", default_rag_index_dir()),
        ("rag_corporate", default_corporate_index_dir()),
        ("rag_regulatory", default_regulatory_index_dir()),
    ):
        man = rag_dir / "manifest.json"
        if man.is_file():
            try:
                m = json.loads(man.read_text(encoding="utf-8"))
                datasets.append(
                    {
                        "dataset_id": rag_name,
                        "display_name": rag_name.replace("_", " ").upper(),
                        "expected_observation_cadence": "incremental_document_updates",
                        "expected_publication_cadence": "on_document_ingestion",
                        "provider_id": "quantour_rag",
                        "latest_acquisition": m.get("built_at"),
                        "chunk_count": int(m.get("chunk_count") or 0),
                        "index_version": m.get("index_version"),
                        "freshness_status": "current",
                        "delay_cause": "none",
                    }
                )
            except Exception as exc:
                datasets.append({"dataset_id": rag_name, "display_name": rag_name, "freshness_status": "error", "delay_cause": "local_processing_delay", "note": str(exc)})
        else:
            datasets.append({"dataset_id": rag_name, "display_name": rag_name, "freshness_status": "unavailable", "delay_cause": "none"})

    # Incorporate blocked/unconfigured providers visibly
    disabled_or_blocked = [
        {"provider_id": pid, "status": entry.health_status, "note": entry.status_note}
        for pid, entry in catalog.items()
        if entry.health_status in {"blocked", "unconfigured", "disabled"}
    ]

    summary_counts: dict[str, int] = {}
    for d in datasets:
        st = str(d.get("freshness_status") or "unavailable")
        summary_counts[st] = summary_counts.get(st, 0) + 1

    return {
        "evaluated_at_utc": now.isoformat(),
        "is_public_mode": is_public_mode,
        "summary_counts": summary_counts,
        "datasets": datasets,
        "provider_constraints": disabled_or_blocked,
    }
