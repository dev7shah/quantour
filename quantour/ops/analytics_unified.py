"""Cross-source temporal alignment, banking/telecom/macro integrated analytics, and unified event timeline."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from quantour.corporate.service import CorporateService
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER
from quantour.market.service import MarketService
from quantour.ops.concurrency import duckdb_connection
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
)
from quantour.regulatory.service import RegulatoryService


def _parse_iso_date(value: date | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _load_fundamental_series(
    fundamentals_db: Path,
    *,
    industry_id: str,
    company_ids: list[str],
    metric_ids: list[str],
    reporting_scope: str | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Read validated fundamentals strictly adhering to reporting_scope and optional source publication cutoff."""
    if not fundamentals_db.is_file():
        return {"rows": [], "excluded_post_cutoff": 0, "missing_pub_date_rows": 0}

    ph_co = ",".join("?" for _ in company_ids)
    ph_m = ",".join("?" for _ in metric_ids)
    scope_clause = "AND o.scope_group = ?" if reporting_scope else ""
    params: list[Any] = [industry_id, *company_ids, *metric_ids]
    if reporting_scope:
        params.append(reporting_scope)

    with duckdb_connection(fundamentals_db, read_only=True) as conn:
        raw = conn.execute(
            f"""
            SELECT o.company_id, o.period_id, p.period_end_date, o.metric_id,
                   o.reporting_scope, o.canonical_value, o.canonical_unit,
                   s.publication_date, s.source_id, s.title
            FROM observations o
            JOIN reporting_periods p ON o.period_id = p.period_id
            LEFT JOIN sources s ON o.source_id = s.source_id
            WHERE o.industry_id = ?
              AND o.company_id IN ({ph_co})
              AND o.metric_id IN ({ph_m})
              {scope_clause}
              AND o.validation_status = 'valid'
              AND o.canonical_value IS NOT NULL
            ORDER BY p.period_end_date ASC, o.company_id ASC, o.metric_id ASC
            """,
            params,
        ).fetchall()

    kept: list[dict[str, Any]] = []
    excluded_post_cutoff = 0
    missing_pub_date_rows = 0
    for r in raw:
        pub_d = _parse_iso_date(r[7])
        end_d = _parse_iso_date(r[2])
        if as_of_date is not None:
            if pub_d is not None and pub_d > as_of_date:
                excluded_post_cutoff += 1
                continue
            if pub_d is None:
                missing_pub_date_rows += 1
                if end_d is not None and end_d > as_of_date:
                    excluded_post_cutoff += 1
                    continue
        elif pub_d is None:
            missing_pub_date_rows += 1

        kept.append(
            {
                "company_id": r[0],
                "period_id": r[1],
                "period_end_date": end_d.isoformat() if end_d else None,
                "metric_id": r[3],
                "reporting_scope": r[4],
                "canonical_value": float(r[5]),
                "canonical_unit": r[6],
                "publication_date": pub_d.isoformat() if pub_d else None,
                "source_id": r[8],
                "source_title": r[9],
            }
        )
    return {
        "rows": kept,
        "excluded_post_cutoff": excluded_post_cutoff,
        "missing_pub_date_rows": missing_pub_date_rows,
    }


def _safe_pct_return(prices: list[tuple[str, float]]) -> float | None:
    if len(prices) < 2 or prices[0][1] <= 0:
        return None
    return round(((prices[-1][1] / prices[0][1]) - 1.0) * 100.0, 2)


def _candle_points(bars: list[Any]) -> list[tuple[str, float]]:
    pts: list[tuple[str, float]] = []
    ordered = sorted(
        bars,
        key=lambda x: str(x.get("timestamp_utc") if isinstance(x, dict) else getattr(x, "timestamp_utc", "")),
    )
    for b in ordered:
        ts = b.get("timestamp_utc") if isinstance(b, dict) else getattr(b, "timestamp_utc", None)
        cl = b.get("close") if isinstance(b, dict) else getattr(b, "close", None)
        if ts is not None and cl is not None:
            pts.append((str(ts)[:10], float(cl)))
    return pts


def analyze_cross_source_banking(
    *,
    fundamentals_db: Path | None = None,
    regulatory_db: Path | None = None,
    market_db: Path | None = None,
    allow_market_cache: bool = False,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Align bank standalone fundamentals with RBI policy rates, liquidity, and system credit context."""
    f_db = fundamentals_db or default_fundamentals_db_path()
    r_db = regulatory_db or default_regulatory_db_path()
    m_db = market_db or default_market_db_path()

    fund = _load_fundamental_series(
        f_db,
        industry_id="banking",
        company_ids=["hdfc", "icici", "axis"],
        metric_ids=[
            "deposits",
            "advances",
            "net_interest_income",
            "net_interest_margin",
            "gross_npa_ratio",
            "roa",
            "crar",
            "cost_to_income_ratio",
        ],
        reporting_scope="banking_standalone",
        as_of_date=as_of_date,
    )

    reg_svc = RegulatoryService(
        db_path=r_db,
        warehouse_db_path=f_db,
        read_only=True,
        allow_market_cache=False,
    )
    reg_ctx: dict[str, Any] = {"available": reg_svc.store.exists()}
    if reg_svc.store.exists():
        bnk = reg_svc.get_banking_system_analytics(as_of_date=as_of_date)
        pol = reg_svc.get_monetary_policy_analytics(as_of_date=as_of_date)
        liq = reg_svc.get_liquidity_analytics(as_of_date=as_of_date)
        sec = reg_svc.get_sectoral_credit_analytics(as_of_date=as_of_date)
        reg_ctx.update(
            {
                "policy_corridor": pol.get("corridor"),
                "system_latest": bnk.get("latest"),
                "covered_3bank_share": bnk.get("covered_3bank_summary"),
                "net_liquidity": liq.get("headline_liquidity"),
                "sectoral_gross_credit": (sec.get("sectors") or [])[:5],
            }
        )

    market_ctx: dict[str, Any] = {"available": False, "restricted_local_only": not allow_market_cache}
    if allow_market_cache and m_db.is_file():
        msvc = MarketService(db_path=m_db, read_only=True)
        end_dt = (
            datetime(as_of_date.year, as_of_date.month, as_of_date.day, 23, 59, 59, tzinfo=timezone.utc)
            if as_of_date
            else datetime.now(timezone.utc)
        )
        start_dt = end_dt - timedelta(days=365)
        perf: dict[str, Any] = {}
        for sym in ("HDFCBANK.NS", "ICICIBANK.NS", "AXISBANK.NS", "^NSEBANK"):
            bars = msvc.store.get_candles(sym, "1d", start_utc=start_dt, end_utc=end_dt, limit=300, include_provisional=False)
            pts = _candle_points(bars)
            perf[sym] = {
                "sessions": len(pts),
                "latest_close": pts[-1][1] if pts else None,
                "latest_date": pts[-1][0] if pts else None,
                "trailing_1y_return_pct": _safe_pct_return(pts),
            }
        market_ctx = {"available": True, "trailing_performance": perf}

    limitations = [
        NON_CAUSAL_DISCLAIMER,
        "Standalone banking fundamentals follow Indian GAAP; covered 3-bank totals represent ~24-25% of Indian SCB deposits, never the full sector.",
    ]
    if fund["missing_pub_date_rows"] > 0:
        limitations.append(
            f"{fund['missing_pub_date_rows']} fundamental rows lack explicit source publication_date; period_end_date acted as fallback boundary."
        )
    return {
        "domain": "cross_source_banking",
        "as_of_date": as_of_date.isoformat() if as_of_date else None,
        "reporting_scope": "banking_standalone",
        "scope_policy": "Strict scope isolation (`banking_standalone` only; consolidated & TRAI/SCB scopes never mixed).",
        "disclaimer": NON_CAUSAL_DISCLAIMER,
        "fundamental_summary": {
            "observation_count": len(fund["rows"]),
            "excluded_post_cutoff": fund["excluded_post_cutoff"],
            "observations": fund["rows"][-42:],
        },
        "regulatory_macro_context": reg_ctx,
        "market_context": market_ctx,
        "limitations": limitations,
    }


def analyze_cross_source_telecom(
    *,
    fundamentals_db: Path | None = None,
    regulatory_db: Path | None = None,
    market_db: Path | None = None,
    allow_market_cache: bool = False,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Align telecom operator fundamentals with TRAI regulatory subscribers and optional stock history."""
    f_db = fundamentals_db or default_fundamentals_db_path()
    r_db = regulatory_db or default_regulatory_db_path()
    m_db = market_db or default_market_db_path()

    fund = _load_fundamental_series(
        f_db,
        industry_id="telecom",
        company_ids=["jio", "airtel", "vi"],
        metric_ids=["revenue", "ebitda", "ebitda_margin", "arpu", "subscribers", "capex"],
        reporting_scope="india_operator_reported",
        as_of_date=as_of_date,
    )

    reg_svc = RegulatoryService(
        db_path=r_db,
        warehouse_db_path=f_db,
        read_only=True,
        allow_market_cache=False,
    )
    reg_ctx: dict[str, Any] = {"available": reg_svc.store.exists()}
    if reg_svc.store.exists():
        tel = reg_svc.get_telecom_regulatory_analytics(as_of_date=as_of_date)
        reg_ctx.update(
            {
                "national": tel.get("national"),
                "operator_comparison": tel.get("operators"),
                "market_concentration": tel.get("concentration"),
                "methodology_breaks": tel.get("methodology_warnings"),
                "corporate_fundamental_alignment": tel.get("corporate_fundamental_integration"),
            }
        )

    market_ctx: dict[str, Any] = {"available": False, "restricted_local_only": not allow_market_cache}
    if allow_market_cache and m_db.is_file():
        msvc = MarketService(db_path=m_db, read_only=True)
        end_dt = (
            datetime(as_of_date.year, as_of_date.month, as_of_date.day, 23, 59, 59, tzinfo=timezone.utc)
            if as_of_date
            else datetime.now(timezone.utc)
        )
        start_dt = end_dt - timedelta(days=365)
        perf: dict[str, Any] = {}
        for sym in ("BHARTIARTL.NS", "RELIANCE.NS", "IDEA.NS", "^NSEI"):
            bars = msvc.store.get_candles(sym, "1d", start_utc=start_dt, end_utc=end_dt, limit=300, include_provisional=False)
            pts = _candle_points(bars)
            perf[sym] = {
                "sessions": len(pts),
                "latest_close": pts[-1][1] if pts else None,
                "latest_date": pts[-1][0] if pts else None,
                "trailing_1y_return_pct": _safe_pct_return(pts),
            }
        market_ctx = {"available": True, "trailing_performance": perf}

    limitations = [
        NON_CAUSAL_DISCLAIMER,
        "Bharti Airtel India-only mobile operations are kept separate from consolidated totals; Jio Platforms fundamentals are mapped cleanly from Reliance Jio Infocomm TRAI regulatory series without conflating M2M vs mobile-only scopes.",
    ]
    return {
        "domain": "cross_source_telecom",
        "as_of_date": as_of_date.isoformat() if as_of_date else None,
        "fundamental_summary": {
            "observation_count": len(fund["rows"]),
            "excluded_post_cutoff": fund["excluded_post_cutoff"],
            "observations": fund["rows"][-36:],
        },
        "trai_regulatory_context": reg_ctx,
        "market_context": market_ctx,
        "limitations": limitations,
    }


def analyze_cross_source_macro_market(
    *,
    regulatory_db: Path | None = None,
    market_db: Path | None = None,
    allow_market_cache: bool = False,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Combine official FBIL/RBI FX, MPC policy corridor, G-Sec yields, and descriptive benchmark correlations."""
    r_db = regulatory_db or default_regulatory_db_path()
    m_db = market_db or default_market_db_path()
    msvc = MarketService(db_path=m_db, read_only=True) if (allow_market_cache and m_db.is_file()) else None
    reg_svc = RegulatoryService(
        db_path=r_db,
        read_only=True,
        allow_market_cache=allow_market_cache,
        market_service=msvc,
    )
    if not reg_svc.store.exists():
        return {"domain": "cross_source_macro_market", "available": False, "limitations": ["Regulatory DB unavailable."]}

    fx = reg_svc.get_fx_analytics(as_of_date=as_of_date)
    pol = reg_svc.get_monetary_policy_analytics(as_of_date=as_of_date)
    ylds = reg_svc.get_yield_analytics(as_of_date=as_of_date)

    idx_perf: dict[str, Any] = {"available": False, "restricted_local_only": not allow_market_cache}
    if msvc is not None:
        end_dt = (
            datetime(as_of_date.year, as_of_date.month, as_of_date.day, 23, 59, 59, tzinfo=timezone.utc)
            if as_of_date
            else datetime.now(timezone.utc)
        )
        start_dt = end_dt - timedelta(days=365)
        tmp: dict[str, Any] = {}
        for sym in ("^NSEI", "^NSEBANK"):
            bars = msvc.store.get_candles(sym, "1d", start_utc=start_dt, end_utc=end_dt, limit=300, include_provisional=False)
            pts = _candle_points(bars)
            tmp[sym] = {"sessions": len(pts), "latest_close": pts[-1][1] if pts else None, "trailing_1y_return_pct": _safe_pct_return(pts)}
        idx_perf = {"available": True, "benchmarks": tmp}

    return {
        "domain": "cross_source_macro_market",
        "as_of_date": as_of_date.isoformat() if as_of_date else None,
        "fx_reference": {
            "latest": fx.get("latest"),
            "benchmark_correlation": fx.get("benchmark_correlation"),
            "mpc_event_windows": fx.get("mpc_event_windows", [])[:8],
            "data_origin": fx.get("data_origin"),
        },
        "monetary_policy": {
            "corridor": pol.get("corridor"),
            "recent_rate_actions": pol.get("events", [])[:8],
        },
        "government_yields": {
            "latest_benchmarks": ylds.get("latest_benchmarks"),
            "spreads": ylds.get("spreads"),
        },
        "market_benchmarks": idx_perf,
        "limitations": [
            NON_CAUSAL_DISCLAIMER,
            "Official FBIL/RBI FX reference rates are kept strictly separate from indicative Yahoo FX quotes.",
        ],
    }


def get_unified_event_timeline(
    *,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
    industry_id: str | None = None,
    company_id: str | None = None,
    source_domain: str | None = None,
    event_type: str | None = None,
    materiality: str | None = None,
    limit: int = 80,
) -> dict[str, Any]:
    """Merge canonical Corporate events/actions and Regulatory MPC/document events chronologically."""
    c_db = corporate_db or default_corporate_db_path()
    r_db = regulatory_db or default_regulatory_db_path()
    effective_end = min(end_date, as_of_date) if (end_date and as_of_date) else (end_date or as_of_date)
    items: list[dict[str, Any]] = []

    if source_domain in {None, "all", "corporate"} and c_db.is_file():
        from quantour.corporate.storage import CorporateStore
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), read_only=True, allow_market_cache=False)
        ev_res = csvc.list_events(
            entity_key=company_id,
            industry=industry_id,
            category=event_type,
            materiality=materiality,
            start_date=start_date,
            end_date=effective_end,
            limit=max(20, min(200, int(limit))),
        )
        for ev in ev_res.get("items", []):
            pub_ts = str(ev.get("publication_timestamp_utc") or "")
            items.append(
                {
                    "timeline_id": ev["event_id"],
                    "domain": "corporate",
                    "entity_or_institution": ev.get("entity_id"),
                    "industry_id": ev.get("industry_id"),
                    "event_type": ev.get("primary_category"),
                    "materiality": ev.get("materiality"),
                    "title": ev.get("canonical_title"),
                    "event_date": pub_ts[:10] or None,
                    "publication_timestamp_utc": pub_ts or None,
                    "source": ", ".join(ev.get("providers") or ["corporate"]),
                    "source_count": ev.get("source_count", 1),
                    "reporting_period": ev.get("reporting_period"),
                    "related_event_id": ev["event_id"],
                }
            )

    if source_domain in {None, "all", "regulatory", "macro"} and r_db.is_file() and company_id is None:
        rsvc = RegulatoryService(db_path=r_db, read_only=True)
        pol_where = ["announcement_date IS NOT NULL"]
        pol_params: list[Any] = []
        if start_date is not None:
            pol_where.append("CAST(announcement_date AS DATE) >= ?")
            pol_params.append(start_date)
        if effective_end is not None:
            pol_where.append("CAST(announcement_date AS DATE) <= ?")
            pol_params.append(effective_end)
        if event_type and event_type != "monetary_policy":
            pol_where.append("event_type = ?")
            pol_params.append(event_type)
        sql_limit = max(100, min(500, int(limit) * 2))
        with duckdb_connection(r_db, read_only=True) as conn:
            pol_rows = conn.execute(
                f"""
                SELECT event_id, event_type, policy_instrument, title, announcement_date,
                       effective_date, new_rate, change_bps, source_institution, source_url
                FROM monetary_policy_events
                WHERE {' AND '.join(pol_where)}
                ORDER BY announcement_date DESC
                LIMIT ?
                """,
                [*pol_params, sql_limit],
            ).fetchall()
        for r in pol_rows:
            ann_d = _parse_iso_date(r[4])
            if ann_d is None:
                continue
            if start_date is not None and ann_d < start_date:
                continue
            if effective_end is not None and ann_d > effective_end:
                continue
            if industry_id and industry_id != "banking":
                continue
            if event_type and event_type not in {str(r[1]), "monetary_policy"}:
                continue
            if materiality and materiality != "high":
                continue
            items.append(
                {
                    "timeline_id": f"reg_pol_{r[0]}",
                    "domain": "regulatory",
                    "entity_or_institution": r[8] or "RBI",
                    "industry_id": "banking",
                    "event_type": r[1] or "monetary_policy",
                    "materiality": "high",
                    "title": f"{r[3]} ({r[2]}: {r[6]}%, {r[7]} bps)" if r[6] is not None else str(r[3]),
                    "event_date": ann_d.isoformat(),
                    "publication_timestamp_utc": f"{ann_d.isoformat()}T10:00:00+05:30",
                    "source": r[8] or "RBI",
                    "source_count": 1,
                    "source_url": r[9],
                    "effective_date": r[5].isoformat() if hasattr(r[5], "isoformat") else r[5],
                }
            )

        doc_where = ["publication_date IS NOT NULL"]
        doc_params: list[Any] = []
        if start_date is not None:
            doc_where.append("CAST(publication_date AS DATE) >= ?")
            doc_params.append(start_date)
        if effective_end is not None:
            doc_where.append("CAST(publication_date AS DATE) <= ?")
            doc_params.append(effective_end)
        if industry_id == "telecom":
            doc_where.append("(LOWER(provider) LIKE '%trai%' OR LOWER(category) LIKE '%telecom%')")
        elif industry_id == "banking":
            doc_where.append("(LOWER(provider) NOT LIKE '%trai%' AND LOWER(category) NOT LIKE '%telecom%')")
        if event_type:
            doc_where.append("document_type = ?")
            doc_params.append(event_type)
        with duckdb_connection(r_db, read_only=True) as conn:
            doc_rows = conn.execute(
                f"""
                SELECT document_id, provider, institution, category, document_type,
                       title, period_id, publication_date, source_url
                FROM regulatory_documents
                WHERE {' AND '.join(doc_where)}
                ORDER BY publication_date DESC
                LIMIT ?
                """,
                [*doc_params, sql_limit],
            ).fetchall()
        for r in doc_rows:
            pub_d = _parse_iso_date(r[7])
            if pub_d is None:
                continue
            if start_date is not None and pub_d < start_date:
                continue
            if effective_end is not None and pub_d > effective_end:
                continue
            ind = "telecom" if "trai" in str(r[1]).lower() or "telecom" in str(r[3]).lower() else "banking"
            if industry_id and industry_id != ind:
                continue
            if event_type and event_type != str(r[4]):
                continue
            items.append(
                {
                    "timeline_id": f"reg_doc_{r[0]}",
                    "domain": "regulatory",
                    "entity_or_institution": r[2],
                    "industry_id": ind,
                    "event_type": r[4] or r[3],
                    "materiality": "medium",
                    "title": r[5],
                    "event_date": pub_d.isoformat(),
                    "publication_timestamp_utc": f"{pub_d.isoformat()}T00:00:00+05:30",
                    "source": r[1],
                    "source_count": 1,
                    "source_url": r[8],
                    "reporting_period": r[6],
                }
            )

    items.sort(key=lambda x: str(x.get("publication_timestamp_utc") or x.get("event_date") or ""), reverse=True)
    bounded = items[: max(1, min(200, int(limit)))]
    return {
        "total": len(bounded),
        "as_of_date": as_of_date.isoformat() if as_of_date else None,
        "pit_cutoff": effective_end.isoformat() if effective_end else None,
        "filters": {
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "industry_id": industry_id,
            "company_id": company_id,
            "source_domain": source_domain or "all",
            "event_type": event_type,
            "materiality": materiality,
        },
        "items": bounded,
    }
