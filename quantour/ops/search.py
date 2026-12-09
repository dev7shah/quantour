"""Unified cross-domain search and explicit financial/regulatory entity disambiguation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from quantour.corporate.service import CorporateService
from quantour.industries.registry import get_adapter, list_supported_industries
from quantour.market.registry import get_instrument_registry
from quantour.ops.concurrency import duckdb_connection
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
)
from quantour.rag.index_store import load_index
from quantour.regulatory.registry import get_regulatory_registry


_WORKSPACES = [
    {"id": "overview", "title": "Overview Dashboard", "route": "/", "keywords": "overview dashboard summary telecom banking"},
    {"id": "markets", "title": "Market Watch", "route": "/markets", "keywords": "markets stocks live quotes candles indicators yfinance"},
    {"id": "corporate", "title": "Corporate Intelligence", "route": "/corporate", "keywords": "corporate announcements earnings actions dividends splits"},
    {"id": "macro", "title": "Macro & RBI", "route": "/macro", "keywords": "macro rbi fx exchange rate repo liquidity yields reserves"},
    {"id": "regulatory", "title": "Banking & TRAI Regulatory", "route": "/regulatory", "keywords": "regulatory trai banking system sectoral credit subscribers"},
    {"id": "companies", "title": "Companies", "route": "/companies", "keywords": "companies financials fundamentals jio airtel vi hdfc icici axis"},
    {"id": "benchmarking", "title": "Peer Comparison", "route": "/benchmarking", "keywords": "benchmarking peers matrix compare scope"},
    {"id": "analyst", "title": "AI Analyst", "route": "/analyst", "keywords": "ai analyst rag question sql research"},
    {"id": "reports", "title": "Research Studio", "route": "/reports", "keywords": "reports briefings weekly daily macro earnings"},
    {"id": "operations", "title": "Data Operations", "route": "/operations", "keywords": "operations providers jobs scheduler freshness sync backfill backup"},
]


def detect_disambiguations(query: str) -> list[dict[str, Any]]:
    """Identify ambiguous corporate, instrument, scope, or benchmark terms cleanly."""
    q = (query or "").lower()
    alerts: list[dict[str, Any]] = []
    if any(k in q for k in ("jio", "reliance", "ril", "rjil")):
        alerts.append(
            {
                "topic": "Reliance / Jio Entity Boundaries",
                "message": (
                    "Reliance Group spans distinct entities: 'Reliance Industries Limited (RELIANCE.NS)' is the listed parent conglomerate, "
                    "'Jio Platforms Limited (jio)' is the consolidated digital/fundamentals reporting entity, and 'Reliance Jio Infocomm (rjil)' is the TRAI/operational telecom licensee."
                ),
                "candidates": ["reliance (parent equity)", "jio (Jio Platforms fundamentals)", "rjil (Reliance Jio Infocomm TRAI)"],
            }
        )
    if any(k in q for k in ("deposit", "credit", "advances", "banking")):
        alerts.append(
            {
                "topic": "System Banking vs Individual Bank Figures",
                "message": (
                    "RBI Weekly Statistical Supplement aggregates (SCB aggregate deposits / bank credit) cover all Scheduled Commercial Banks, "
                    "whereas Quantour banking fundamentals cover HDFC Bank, ICICI Bank, and Axis Bank (~24-25% of system deposits) under Indian GAAP standalone/consolidated scopes."
                ),
                "candidates": ["scb_aggregate_deposits (RBI system)", "hdfc / icici / axis deposits (covered banks)"],
            }
        )
    if any(k in q for k in ("subscriber", "wireless", "mobile")):
        alerts.append(
            {
                "topic": "TRAI vs Operator Subscriber Scopes",
                "message": (
                    "TRAI distinguishes Total Wireless (including FWA & M2M) from Mobile-Only subscribers and Active VLR subscribers; "
                    "never equate mobile-only counts with total wireless or company-reported revenue-earning subscriber bases."
                ),
                "candidates": ["trai_wireless_subs", "trai_mobile_only_subs", "trai_active_vlr_pct", "company fundamentals subscribers"],
            }
        )
    if any(k in q for k in ("fx", "usd", "inr", "exchange", "rupee", "dollar")):
        alerts.append(
            {
                "topic": "Official FBIL/RBI Reference Rate vs Indicative FX Quotes",
                "message": (
                    "Official daily FBIL reference rates (archived via RBI) are legally distinct from indicative intraday Yahoo Finance USDINR=X market quotes."
                ),
                "candidates": ["fx_usd_inr_ref (Official FBIL/RBI)", "USDINR=X (Indicative Market Quote, local only)"],
            }
        )
    return alerts


def unified_search(
    query: str,
    *,
    limit_per_group: int = 8,
    allow_market_discovery: bool = True,
    fundamentals_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    rag_core_dir: Path | None = None,
    rag_corp_dir: Path | None = None,
    rag_reg_dir: Path | None = None,
) -> dict[str, Any]:
    """Search across entities, instruments, metrics, regulatory series, corporate events, documents, and workspaces."""
    q = str(query or "").strip()
    if len(q) < 1:
        raise ValueError("Search query must not be empty.")
    ql = q.lower()
    cap = max(1, min(25, int(limit_per_group)))

    results: dict[str, list[dict[str, Any]]] = {
        "companies_and_entities": [],
        "instruments": [],
        "metrics": [],
        "regulatory_series": [],
        "corporate_events": [],
        "documents": [],
        "workspaces": [],
    }

    # 1. Companies & Corporate Entities
    f_db = fundamentals_db or default_fundamentals_db_path()
    c_db = corporate_db or default_corporate_db_path()
    seen_co: set[str] = set()
    if f_db.is_file():
        with duckdb_connection(f_db, read_only=True) as conn:
            for row in conn.execute("SELECT company_id, company_name, legal_entity_name, industry_id, ticker FROM companies").fetchall():
                hay = " ".join(str(x or "") for x in row).lower()
                if ql in hay:
                    seen_co.add(str(row[0]))
                    results["companies_and_entities"].append(
                        {
                            "id": row[0],
                            "name": row[1],
                            "legal_name": row[2],
                            "industry_id": row[3],
                            "symbol": row[4],
                            "source_domain": "fundamentals",
                        }
                    )
    if c_db.is_file():
        from quantour.corporate.storage import CorporateStore
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), read_only=True, allow_market_cache=False)
        for ent in csvc.registry.entities():
            eid = ent.entity_id
            hay = f"{eid} {ent.display_name} {ent.legal_name} {ent.nse_symbol or ''} {ent.entity_kind}".lower()
            if ql in hay and len(results["companies_and_entities"]) < cap:
                if eid in seen_co:
                    continue
                results["companies_and_entities"].append(
                    {
                        "id": eid,
                        "name": ent.display_name,
                        "legal_name": ent.legal_name,
                        "industry_id": ent.industry,
                        "symbol": ent.nse_symbol,
                        "entity_kind": ent.entity_kind,
                        "source_domain": "corporate_registry",
                    }
                )

    # 2. Instruments
    if allow_market_discovery:
        for spec in get_instrument_registry().all():
            hay = f"{spec.symbol} {spec.display_name} {spec.instrument_id} {spec.group} {spec.exchange}".lower()
            if ql in hay:
                results["instruments"].append(
                    {
                        "symbol": spec.symbol,
                        "instrument_id": spec.instrument_id,
                        "display_name": spec.display_name,
                        "group": spec.group,
                        "exchange": spec.exchange,
                    }
                )
                if len(results["instruments"]) >= cap:
                    break

    # 3. Canonical Financial Metrics
    for ind in list_supported_industries():
        for m in get_adapter(ind).get_metrics():
            hay = f"{m.metric_id} {m.metric_name} {m.category} {m.comparability_notes or ''} {ind}".lower()
            if ql in hay:
                results["metrics"].append(
                    {
                        "metric_id": m.metric_id,
                        "display_name": m.metric_name,
                        "category": m.category,
                        "industry_id": ind,
                        "canonical_unit": m.canonical_unit,
                    }
                )
                if len(results["metrics"]) >= cap:
                    break

    # 4. Regulatory Series (113 registered RBI/TRAI series)
    reg_reg = get_regulatory_registry()
    for spec in reg_reg.list_series():
        hay = f"{spec.series_id} {spec.official_series_id} {spec.display_name} {spec.category} {spec.institution} {spec.description}".lower()
        if ql in hay:
            results["regulatory_series"].append(
                {
                    "series_id": spec.series_id,
                    "display_name": spec.display_name,
                    "category": spec.category,
                    "institution": spec.institution,
                    "observation_frequency": spec.observation_frequency,
                    "canonical_unit": spec.canonical_unit,
                }
            )
            if len(results["regulatory_series"]) >= cap:
                break

    # 5. Corporate Events & Actions
    if c_db.is_file():
        from quantour.corporate.storage import CorporateStore
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), read_only=True, allow_market_cache=False)
        ev_res = csvc.list_events(search=q, limit=cap)
        results["corporate_events"] = [
            {
                "event_id": ev["event_id"],
                "entity_id": ev.get("entity_id"),
                "category": ev.get("primary_category"),
                "title": ev.get("canonical_title"),
                "publication_timestamp_utc": ev.get("publication_timestamp_utc"),
                "materiality": ev.get("materiality"),
            }
            for ev in ev_res.get("items", [])[:cap]
        ]

    # 6. Documents across Core + Corporate + Regulatory BM25 indexes (lightweight zero-ML search)
    toks = [t for t in ql.replace("/", " ").split() if len(t) >= 2]
    for store_label, idx_dir in (
        ("core_filings", rag_core_dir or default_rag_index_dir()),
        ("corporate_disclosures", rag_corp_dir or default_corporate_index_dir()),
        ("regulatory_publications", rag_reg_dir or default_regulatory_index_dir()),
    ):
        man = idx_dir / "manifest.json"
        if not man.is_file() or not toks:
            continue
        try:
            loaded = load_index(idx_dir, load_vectors=False)
            scores = loaded.bm25.get_scores(toks)
            ranked = sorted(
                ((float(s), idx) for idx, s in enumerate(scores) if s > 0),
                key=lambda x: x[0],
                reverse=True,
            )[: max(2, cap // 2)]
            for sc, idx in ranked:
                chk = loaded.chunks[idx]
                results["documents"].append(
                    {
                        "index_domain": store_label,
                        "chunk_id": chk.chunk_id,
                        "source_id": chk.source_id,
                        "title": chk.document_title,
                        "entity": chk.company_name,
                        "publication_date": chk.publication_date,
                        "reporting_period": chk.reporting_period,
                        "score": round(sc, 4),
                        "snippet": chk.text[:220],
                    }
                )
        except Exception:
            pass
    results["documents"] = sorted(results["documents"], key=lambda x: x["score"], reverse=True)[:cap]

    # 7. Workspaces
    for w in _WORKSPACES:
        if ql in f"{w['title']} {w['keywords']}".lower():
            results["workspaces"].append(w)

    return {
        "query": q,
        "total_matches": sum(len(v) for v in results.values()),
        "disambiguations": detect_disambiguations(q),
        "results": results,
    }
