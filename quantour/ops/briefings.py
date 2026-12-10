"""Unified Research Studio briefing layer integrating Core, Corporate, Regulatory, and Cross-Source reports."""

from __future__ import annotations

from datetime import date, datetime, timezone
import html
import json
from pathlib import Path
from typing import Any

from quantour.corporate.earnings import build_earnings_digest
from quantour.corporate.event_market import analyze_entity_event_reactions
from quantour.corporate.reports import generate_corporate_report, list_corporate_report_templates
from quantour.corporate.service import CorporateService
from quantour.corporate.storage import CorporateStore
from quantour.market.service import MarketService
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER
from quantour.ops.analytics_unified import (
    analyze_cross_source_banking,
    analyze_cross_source_macro_market,
    analyze_cross_source_telecom,
    get_unified_event_timeline,
)
from quantour.ops.freshness import compute_unified_freshness
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
)
from quantour.regulatory.reports import REGULATORY_REPORT_SPECS, generate_regulatory_report
from quantour.regulatory.service import RegulatoryService

UNIFIED_BRIEFING_SPECS: list[dict[str, Any]] = [
    {
        "briefing_id": "daily_intelligence_briefing",
        "title": "Daily Intelligence Briefing",
        "domain": "unified",
        "description": "Latest FX/liquidity/policy state, significant corporate disclosures, upcoming actions/earnings, and platform freshness.",
    },
    {
        "briefing_id": "weekly_banking_intelligence",
        "title": "Weekly Banking Intelligence",
        "domain": "banking",
        "description": "HDFC/ICICI/Axis standalone fundamentals alongside RBI policy rates, SCB system deposits/credit, liquidity, and corporate disclosures.",
    },
    {
        "briefing_id": "weekly_telecom_intelligence",
        "title": "Weekly Telecom Intelligence",
        "domain": "telecom",
        "description": "Jio/Airtel/Vi fundamentals alongside TRAI monthly/quarterly subscriber analytics and telecom corporate announcements.",
    },
    {
        "briefing_id": "earnings_intelligence_report",
        "title": "Earnings Intelligence Report",
        "domain": "corporate",
        "description": "Entity-specific earnings digest, QoQ/YoY changes with scope separation, corporate filings, and optional market reaction.",
    },
    {
        "briefing_id": "macroeconomic_briefing",
        "title": "Macroeconomic & Regulatory Briefing",
        "domain": "macro",
        "description": "Official FX reference rates, RBI MPC rate history, LAF/WACR/TREPS liquidity, G-Sec yield spreads, and FX reserves.",
    },
    {
        "briefing_id": "company_research_briefing",
        "title": "Company Research Briefing",
        "domain": "company",
        "description": "360-degree single-company briefing merging fundamentals, corporate events/actions, regulatory context, and data quality.",
    },
]


def list_all_briefing_templates() -> dict[str, Any]:
    """Return all Part 4 unified briefings alongside Part 2 Corporate and Part 3 Regulatory presets."""
    return {
        "unified_briefings": UNIFIED_BRIEFING_SPECS,
        "corporate_reports": list_corporate_report_templates(),
        "regulatory_reports": [{"report_type": k, **v} for k, v in REGULATORY_REPORT_SPECS.items()],
    }


def _briefing_envelope(
    *,
    briefing_id: str,
    title: str,
    analysis_period: str,
    as_of_date: date | None,
    financial_scope: str,
    methodology: str,
    sections: list[dict[str, Any]],
    source_coverage: dict[str, Any],
    citations: list[dict[str, Any]],
    limitations: list[str],
    missing_data_disclosures: list[str],
) -> dict[str, Any]:
    return {
        "briefing_id": briefing_id,
        "title": title,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "analysis_period": analysis_period,
        "data_as_of_date": as_of_date.isoformat() if as_of_date else date.today().isoformat(),
        "financial_scope": financial_scope,
        "methodology": methodology,
        "source_coverage": source_coverage,
        "sections": sections,
        "citations": citations,
        "limitations": [NON_CAUSAL_DISCLAIMER, *limitations],
        "missing_data_disclosures": missing_data_disclosures,
        "deterministic_no_external_llm": True,
    }


def generate_unified_briefing(
    briefing_id: str,
    *,
    company_id: str = "hdfc",
    as_of_date: date | None = None,
    allow_market_cache: bool = False,
    fundamentals_db: Path | None = None,
    market_db: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
    is_public_mode: bool = False,
) -> dict[str, Any]:
    """Generate a deterministic, evidence-backed briefing across Quantour domains."""
    f_db = fundamentals_db or default_fundamentals_db_path()
    m_db = market_db or default_market_db_path()
    c_db = corporate_db or default_corporate_db_path()
    r_db = regulatory_db or default_regulatory_db_path()

    # Delegate cleanly if caller requests a Part 2 corporate preset or Part 3 regulatory preset directly
    corp_ids = {t["report_type"] for t in list_corporate_report_templates()}
    reg_ids = set(REGULATORY_REPORT_SPECS.keys())
    if briefing_id in corp_ids:
        mkt_svc = MarketService(db_path=m_db, read_only=True) if (allow_market_cache and m_db.is_file()) else None
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), market_service=mkt_svc, read_only=True, allow_market_cache=allow_market_cache)
        rep = generate_corporate_report(csvc, report_type=briefing_id, entity_key=company_id)  # type: ignore[arg-type]
        return _briefing_envelope(
            briefing_id=briefing_id,
            title=str(rep.get("title") or briefing_id),
            analysis_period="trailing_disclosures",
            as_of_date=as_of_date,
            financial_scope="entity_corporate_disclosures",
            methodology=str(rep.get("methodology") or "Deterministic corporate disclosure synthesis."),
            sections=[{"heading": "Corporate Report Data", "data": rep}],
            source_coverage={"corporate_events_db": csvc.store.exists()},
            citations=[],
            limitations=list(rep.get("limitations") or []),
            missing_data_disclosures=[] if csvc.store.exists() else ["Corporate warehouse unavailable."],
        )
    if briefing_id in reg_ids:
        mkt_svc = MarketService(db_path=m_db, read_only=True) if (allow_market_cache and m_db.is_file()) else None
        rsvc = RegulatoryService(db_path=r_db, warehouse_db_path=f_db, read_only=True, allow_market_cache=allow_market_cache, market_service=mkt_svc)
        rep = generate_regulatory_report(rsvc, briefing_id, format="json")
        return _briefing_envelope(
            briefing_id=briefing_id,
            title=str(rep.get("title") or briefing_id),
            analysis_period=rep.get("analysis_period") or "latest_verified",
            as_of_date=as_of_date,
            financial_scope="official_regulatory_series",
            methodology=str(rep.get("methodology") or "Deterministic regulatory report."),
            sections=[{"heading": "Regulatory Findings", "data": rep}],
            source_coverage={"regulatory_db": rsvc.store.exists()},
            citations=[],
            limitations=list(rep.get("limitations") or []),
            missing_data_disclosures=[] if rsvc.store.exists() else ["Regulatory warehouse unavailable."],
        )

    fresh = compute_unified_freshness(
        fundamentals_db=f_db,
        market_db=m_db,
        corporate_db=c_db,
        regulatory_db=r_db,
        is_public_mode=is_public_mode,
    )
    timeline = get_unified_event_timeline(corporate_db=c_db, regulatory_db=r_db, as_of_date=as_of_date, limit=25)
    missing: list[str] = [
        f"{d['display_name']} is {d['freshness_status']}"
        for d in fresh["datasets"]
        if d.get("freshness_status") in {"unavailable", "error", "stale"}
    ]

    if briefing_id == "daily_intelligence_briefing":
        macro = analyze_cross_source_macro_market(
            regulatory_db=r_db, market_db=m_db, allow_market_cache=allow_market_cache, as_of_date=as_of_date
        )
        return _briefing_envelope(
            briefing_id=briefing_id,
            title="Daily Intelligence Briefing",
            analysis_period="latest_session_and_disclosures",
            as_of_date=as_of_date,
            financial_scope="multi_domain_unmodified_source_scopes",
            methodology="Deterministic aggregation of official RBI macro indicators, canonical corporate events, and platform freshness.",
            sections=[
                {"heading": "Macro & Market Snapshot", "data": macro},
                {"heading": "Latest Canonical Corporate & Policy Events", "data": timeline["items"][:15]},
                {"heading": "Dataset Freshness Status", "data": fresh["summary_counts"]},
            ],
            source_coverage={"datasets_evaluated": len(fresh["datasets"]), "timeline_events": timeline["total"]},
            citations=[],
            limitations=["Public hosted mode omits restricted Yahoo local market prices." if not allow_market_cache else "Local cached market data included."],
            missing_data_disclosures=missing,
        )

    if briefing_id == "weekly_banking_intelligence":
        bnk = analyze_cross_source_banking(
            fundamentals_db=f_db, regulatory_db=r_db, market_db=m_db, allow_market_cache=allow_market_cache, as_of_date=as_of_date
        )
        bnk_timeline = get_unified_event_timeline(
            corporate_db=c_db, regulatory_db=r_db, as_of_date=as_of_date, industry_id="banking", limit=20
        )
        return _briefing_envelope(
            briefing_id=briefing_id,
            title="Weekly Banking Intelligence",
            analysis_period="latest_quarter_and_weekly_rbi",
            as_of_date=as_of_date,
            financial_scope="standalone_banking_plus_scb_system",
            methodology="Aligned HDFC/ICICI/Axis Indian GAAP standalone KPIs against RBI WSS SCB system aggregates and policy corridor.",
            sections=[
                {"heading": "Banking Fundamentals & RBI System Context", "data": bnk},
                {"heading": "Recent Banking Disclosures & MPC Actions", "data": bnk_timeline["items"][:15]},
            ],
            source_coverage={"fundamental_observations": bnk["fundamental_summary"]["observation_count"], "events": bnk_timeline["total"]},
            citations=[],
            limitations=bnk["limitations"],
            missing_data_disclosures=missing,
        )

    if briefing_id == "weekly_telecom_intelligence":
        tel = analyze_cross_source_telecom(
            fundamentals_db=f_db, regulatory_db=r_db, market_db=m_db, allow_market_cache=allow_market_cache, as_of_date=as_of_date
        )
        tel_timeline = get_unified_event_timeline(
            corporate_db=c_db, regulatory_db=r_db, as_of_date=as_of_date, industry_id="telecom", limit=20
        )
        return _briefing_envelope(
            briefing_id=briefing_id,
            title="Weekly Telecom Intelligence",
            analysis_period="latest_quarter_and_trai_monthly",
            as_of_date=as_of_date,
            financial_scope="operator_fundamentals_plus_trai_scopes",
            methodology="Aligned Jio/Airtel/Vi fundamentals against TRAI monthly wireless, mobile-only, VLR, and QPIR statistics.",
            sections=[
                {"heading": "Telecom Fundamentals & TRAI Market Structure", "data": tel},
                {"heading": "Recent Telecom Disclosures & TRAI Publications", "data": tel_timeline["items"][:15]},
            ],
            source_coverage={"fundamental_observations": tel["fundamental_summary"]["observation_count"], "events": tel_timeline["total"]},
            citations=[],
            limitations=tel["limitations"],
            missing_data_disclosures=missing,
        )

    if briefing_id == "earnings_intelligence_report":
        mkt_svc = MarketService(db_path=m_db, read_only=True) if (allow_market_cache and m_db.is_file()) else None
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), market_service=mkt_svc, read_only=True, allow_market_cache=allow_market_cache)
        digest = build_earnings_digest(csvc, company_id, fundamental_db_path=f_db) if csvc.store.exists() else {}
        reactions = analyze_entity_event_reactions(csvc, company_id, category="financial_results", limit=10) if csvc.store.exists() else {}
        if as_of_date is not None:
            cutoff_iso = as_of_date.isoformat()
            if isinstance(digest, dict) and isinstance(digest.get("releases"), list):
                digest["releases"] = [r for r in digest["releases"] if not r.get("publication_date") or str(r["publication_date"])[:10] <= cutoff_iso]
            if isinstance(reactions, dict) and isinstance(reactions.get("events"), list):
                reactions["events"] = [e for e in reactions["events"] if not e.get("effective_session_date") or str(e["effective_session_date"])[:10] <= cutoff_iso]
        return _briefing_envelope(
            briefing_id=briefing_id,
            title=f"Earnings Intelligence Report — {company_id.upper()}",
            analysis_period="latest_earnings_cycles",
            as_of_date=as_of_date,
            financial_scope="standalone_and_consolidated_separated",
            methodology="Earnings release digest preserving standalone vs consolidated perimeters paired with session-aligned event windows.",
            sections=[
                {"heading": "Earnings Digest & Scope Metrics", "data": digest},
                {"heading": "Event-Window Market Reactions", "data": reactions},
            ],
            source_coverage={"corporate_db": csvc.store.exists()},
            citations=[],
            limitations=["Standalone and consolidated perimeters are never merged.", *(["Market closes excluded outside local mode."] if not allow_market_cache else [])],
            missing_data_disclosures=missing,
        )

    if briefing_id == "macroeconomic_briefing":
        macro = analyze_cross_source_macro_market(
            regulatory_db=r_db, market_db=m_db, allow_market_cache=allow_market_cache, as_of_date=as_of_date
        )
        rsvc = RegulatoryService(db_path=r_db, warehouse_db_path=f_db, read_only=True)
        liq = rsvc.get_liquidity_analytics(as_of_date=as_of_date) if rsvc.store.exists() else {}
        reserves = rsvc.get_monetary_aggregates_analytics(as_of_date=as_of_date) if rsvc.store.exists() else {}
        return _briefing_envelope(
            briefing_id=briefing_id,
            title="Macroeconomic & Monetary Briefing",
            analysis_period="latest_official_releases",
            as_of_date=as_of_date,
            financial_scope="rbi_fbil_official_series",
            methodology="Deterministic FX, MPC policy rate corridor, LAF/WACR liquidity, G-Sec yield curve, and reserve aggregates.",
            sections=[
                {"heading": "FX, Policy Corridor & Yields", "data": macro},
                {"heading": "System Liquidity", "data": liq},
                {"heading": "Monetary Aggregates & FX Reserves", "data": reserves},
            ],
            source_coverage={"regulatory_db": rsvc.store.exists()},
            citations=[],
            limitations=macro.get("limitations") or [],
            missing_data_disclosures=missing,
        )

    if briefing_id == "company_research_briefing":
        mkt_svc = MarketService(db_path=m_db, read_only=True) if (allow_market_cache and m_db.is_file()) else None
        csvc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), market_service=mkt_svc, read_only=True, allow_market_cache=allow_market_cache)
        co_tl = get_unified_event_timeline(corporate_db=c_db, as_of_date=as_of_date, company_id=company_id, limit=15)
        acts = csvc.get_action_analytics(company_id) if csvc.store.exists() else {}
        digest = build_earnings_digest(csvc, company_id, fundamental_db_path=f_db) if csvc.store.exists() else {}
        if as_of_date is not None:
            cutoff_iso = as_of_date.isoformat()
            if isinstance(digest, dict) and isinstance(digest.get("releases"), list):
                digest["releases"] = [r for r in digest["releases"] if not r.get("publication_date") or str(r["publication_date"])[:10] <= cutoff_iso]
            if isinstance(acts, dict) and isinstance(acts.get("actions"), list):
                acts["actions"] = [a for a in acts["actions"] if not a.get("ex_date") or str(a["ex_date"])[:10] <= cutoff_iso]
        return _briefing_envelope(
            briefing_id=briefing_id,
            title=f"Company Research Briefing — {company_id.upper()}",
            analysis_period="multi_period_audit",
            as_of_date=as_of_date,
            financial_scope="company_specific_verified_scopes",
            methodology="Combines company earnings digest, corporate actions analytics, canonical disclosure timeline, and quality diagnostics.",
            sections=[
                {"heading": "Earnings Digest", "data": digest},
                {"heading": "Corporate Actions & Dividend Analytics", "data": acts},
                {"heading": "Recent Disclosures", "data": co_tl["items"][:12]},
            ],
            source_coverage={"corporate_db": csvc.store.exists(), "events": co_tl["total"]},
            citations=[],
            limitations=["Company fundamentals remain strictly bounded by disclosure perimeter and accounting standard."],
            missing_data_disclosures=missing,
        )

    raise ValueError(f"Unsupported briefing_id '{briefing_id}'.")


def render_briefing_markdown(briefing: dict[str, Any]) -> str:
    """Render any unified Research Studio briefing into clean Markdown."""
    lines = [
        f"# {briefing['title']}",
        "",
        f"- **Briefing ID**: `{briefing['briefing_id']}`",
        f"- **Generated At**: {briefing['generated_at_utc']}",
        f"- **Data As-Of**: {briefing['data_as_of_date']}",
        f"- **Financial Scope**: `{briefing['financial_scope']}`",
        f"- **Methodology**: {briefing['methodology']}",
        "",
    ]
    for sec in briefing.get("sections", []):
        lines.append(f"## {sec['heading']}")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(sec["data"], indent=2, default=str)[:4500])
        lines.append("```")
        lines.append("")
    lines.append("## Limitations & Missing Data")
    for lim in briefing.get("limitations", []):
        lines.append(f"- {lim}")
    for md in briefing.get("missing_data_disclosures", []):
        lines.append(f"- Missing/Delayed: {md}")
    return "\n".join(lines)


def render_briefing_html(briefing: dict[str, Any]) -> str:
    """Render any unified Research Studio briefing into standalone HTML."""
    secs_html = "\n".join(
        f"<section><h2>{html.escape(str(sec['heading']))}</h2><pre>{html.escape(json.dumps(sec['data'], indent=2, default=str)[:5000])}</pre></section>"
        for sec in briefing.get("sections", [])
    )
    lims = "".join(f"<li>{html.escape(str(x))}</li>" for x in briefing.get("limitations", []))
    return (
        "<!doctype html><html><head><meta charset='utf-8'/>"
        f"<title>{html.escape(str(briefing['title']))}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#0f172a}"
        "pre{background:#f8fafc;border:1px solid #e2e8f0;padding:1rem;border-radius:8px;overflow:auto;font-size:12px}</style>"
        f"</head><body><h1>{html.escape(str(briefing['title']))}</h1>"
        f"<p><strong>As of:</strong> {html.escape(str(briefing['data_as_of_date']))} · "
        f"<strong>Scope:</strong> {html.escape(str(briefing['financial_scope']))}</p>"
        f"<p>{html.escape(str(briefing['methodology']))}</p>"
        f"{secs_html}<h2>Limitations</h2><ul>{lims}</ul></body></html>"
    )
