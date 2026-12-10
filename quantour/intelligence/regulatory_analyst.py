"""Deterministic Part 3 Regulatory & Macroeconomic AI Analyst routing."""

from __future__ import annotations

import re
from typing import Any

from quantour.intelligence.rag_grounding import build_claim_citations
from quantour.regulatory.service import RegulatoryService

_REG_QUERY_RE = re.compile(
    r"\b("
    r"usd/inr|eur/inr|gbp/inr|jpy/inr|aed/inr|exchange rate|reference rate|fbil|"
    r"repo rate|sdf|msf|reverse repo|crr|slr|policy corridor|mpc|mpc resolution|policy statement|monetary policy|rbi circular|regulatory document|trai press release|"
    r"system liquidity|net liquidity|laf|vrr|vrrr|wacr|treps|market repo|omo|durable liquidity|"
    r"g-sec|gsec|t-bill|tbill|91-?day|182-?day|364-?day|10y yield|yield curve|"
    r"aggregate deposits|bank credit|non-food credit|scb|scheduled commercial bank|credit-deposit|"
    r"sectoral credit|personal loans|housing loans|nbfc credit|telecom credit|infra credit|"
    r"fx reserves|broad money|m3|reserve money|m0|currency in circulation|"
    r"trai|teledensity|active vlr|vlr|5g fwa|ubr fwa|qpir gross revenue|adjusted gross revenue|regulatory arpu|wireline|mnp|"
    r"cpi|wpi|iip|gdp growth"
    r")\b",
    flags=re.I,
)

_DOC_RAG_EXCLUSION_RE = re.compile(
    r"\b(license\s+fee|press\s+release\s+no\.?|m2m\s+cellular|equity\s+infusion|aditya\s+birla|"
    r"analyst\s+presentation|spectrum\s+availability|agr\s+resolution|agr\s+dues|state\s+about|"
    r"hhi\s+concentration|wireless\s+market\s+share\s+and\s+hhi)\b",
    flags=re.I,
)
_QUARTER_RE = re.compile(r"\b(?:20\d{2}-q[1-4]|q[1-4]\s+fy(?:20)?\d{2})\b", flags=re.I)
_CONCENTRATION_RE = re.compile(r"\b(?:hhi|market\s+concentration|wireless\s+market\s+share)\b", flags=re.I)


def is_regulatory_question(question: str, service: RegulatoryService) -> bool:
    """Detect whether a natural-language question targets Part 3 RBI/TRAI regulatory & macro datasets."""
    if not service.store.exists():
        return False
    q = question or ""
    if _DOC_RAG_EXCLUSION_RE.search(q):
        return False
    # Quarterly concentration uses the core warehouse's coverage and quarantine gates.
    if _QUARTER_RE.search(q) and _CONCENTRATION_RE.search(q):
        return False
    return bool(_REG_QUERY_RE.search(q))


def answer_regulatory_question(
    question: str,
    *,
    service: RegulatoryService,
) -> dict[str, Any]:
    """Deterministically route FX, Policy, Liquidity, Yields, Banking, Sectoral, TRAI, and Cross-Source questions."""
    q = (question or "").lower()

    # 0. Qualitative Regulatory RAG Document Search (MPC resolutions, TRAI press releases, RBI circulars)
    if any(k in q for k in ("mpc resolution", "policy statement", "rbi circular", "regulatory document", "trai press release", "what does the mpc")):
        doc_res = service.search_documents(question, top_k=5, include_evidence=True)
        evidence = doc_res.get("retrieved_evidence") or []
        cits = [citation.model_dump() for citation in build_claim_citations(evidence)]
        return {
            "status": "answered" if cits else "abstained",
            "tool_name": "search_regulatory_documents",
            "arguments": {"query": question},
            "wrapped_functions": ["quantour.regulatory.documents.search_documents"],
            "interpretation": (
                f"Found {len(cits)} matching regulatory passages in `regulatory_index`: "
                + ("; ".join(f"[{c['citation_id']}] {c['document_title']} ({c['publication_date'] or 'N/A'})" for c in cits[:3]) if cits else "No passages matched.")
            ),
            "results": cits,
            "citations": cits,
            "retrieved_evidence": [hit.model_dump() for hit in evidence],
            "columns": ["citation_id", "document_title", "publisher", "publication_date", "excerpt"],
            "units": [],
            "methodology": "BM25 search over indexed RBI MPC/bulletin PDFs and TRAI releases treated as untrusted external evidence.",
            "limitations": ["Document text reflects official publications at release date and is non-causal."],
            "diagnostics": [],
        }

    # Cross-source study: Bank NIM / margins / CD ratio vs Policy Repo Rate
    if ("nim" in q or "margin" in q or "hdfc" in q or "icici" in q or "axis" in q) and (
        "repo" in q or "policy" in q or "system" in q or "scb" in q
    ):
        pol = service.get_monetary_policy_analytics()
        bnk = service.get_banking_system_analytics()
        rows = [
            {
                "entity": r["company_id"].upper(),
                "period_id": r["period_id"],
                "standalone_nim_pct": r["canonical_value"],
                "yoy_pct": r["yoy_pct"],
            }
            for r in pol.get("covered_bank_nims", [])[-12:]
        ]
        cor = pol.get("corridor", {})
        return {
            "status": "answered",
            "tool_name": "analyze_monetary_policy_and_banking",
            "arguments": {"policy_repo_pct": cor.get("repo_rate")},
            "wrapped_functions": ["analyze_monetary_policy", "analyze_banking_system"],
            "interpretation": (
                f"Current RBI Policy Repo Rate is {cor.get('repo_rate')}% (SDF {cor.get('sdf_floor_rate')}%, "
                f"MSF {cor.get('msf_ceiling_rate')}%) and SCB system CD ratio is "
                f"{(bnk.get('latest', {}).get('scb_cd_ratio') or {}).get('value')}%. "
                "The table shows recent HDFC/ICICI/Axis standalone Net Interest Margin (NIM) trends alongside policy context."
            ),
            "results": rows,
            "columns": ["entity", "period_id", "standalone_nim_pct", "yoy_pct"],
            "units": ["PERCENT"],
            "methodology": "Descriptive cross-source comparison between RBI effective policy rates and standalone bank NIMs.",
            "limitations": [pol["comparability_note"], bnk["covered_3bank_summary"]["accounting_compatibility_note"]],
            "diagnostics": [],
        }

    # 1. FX Reference Rates
    if any(k in q for k in ("usd/inr", "eur/inr", "gbp/inr", "jpy/inr", "aed/inr", "exchange rate", "reference rate", "fbil")):
        sid = "fx_usd_inr_ref"
        if "eur" in q:
            sid = "fx_eur_inr_ref"
        elif "gbp" in q:
            sid = "fx_gbp_inr_ref"
        elif "jpy" in q or "yen" in q:
            sid = "fx_jpy_inr_ref"
        elif "aed" in q:
            sid = "fx_aed_inr_ref"
        ana = service.get_fx_analytics(series_id=sid)
        lat = ana.get("latest", {})
        return {
            "status": "answered" if lat else "abstained",
            "tool_name": "analyze_fx_reference",
            "arguments": {"series_id": sid},
            "wrapped_functions": ["analyze_fx_reference"],
            "interpretation": (
                f"{ana.get('display_name')}: {lat.get('rate')} {ana.get('canonical_unit')} on {lat.get('date')} "
                f"(1D: {lat.get('daily_change_pct')}%, 1M: {lat.get('monthly_change_pct')}%, YTD: {lat.get('ytd_change_pct')}%, "
                f"Ann Vol: {lat.get('annualized_volatility_pct')}%)."
            ),
            "results": ana.get("series", [])[-15:],
            "columns": ["date", "value"],
            "units": [str(ana.get("canonical_unit"))] if ana.get("canonical_unit") else [],
            "methodology": ana.get("source_attribution"),
            "limitations": [ana.get("direction_note", "")],
            "diagnostics": [],
        }

    # 2. TRAI Telecom Regulatory & Operator/FWA/VLR/QPIR
    if any(k in q for k in ("trai", "vlr", "fwa", "teledensity", "qpir", "agr", "wireline", "mnp", "subscriber")):
        tel = service.get_telecom_regulatory_analytics()
        ops = tel.get("operators", [])
        nat = tel.get("national", {})
        w_tot = (nat.get("trai_wireless_subs") or {}).get("value")
        mob = (nat.get("trai_mobile_only_subs") or {}).get("value")
        bb = (nat.get("trai_broadband_total_subs") or {}).get("value")
        f5g = (nat.get("trai_fwa_5g_subs") or {}).get("value")
        vlr_p = (nat.get("trai_active_vlr_pct") or {}).get("value")
        return {
            "status": "answered" if ops or nat else "abstained",
            "tool_name": "analyze_telecom_regulatory",
            "arguments": {},
            "wrapped_functions": ["analyze_telecom_regulatory"],
            "interpretation": (
                f"TRAI National Regulatory Snapshot: Total Wireless={w_tot}M, Mobile-Only (excl. FWA)={mob}M, "
                f"5G FWA={f5g}M, Total Broadband={bb}M, Overall Peak VLR={vlr_p}%. "
                f"Full-market HHI={tel['market_concentration'].get('hhi_index')}."
            ),
            "results": ops,
            "columns": ["operator_id", "period_id", "wireless_mobile_subs_mn", "mom_net_add_mn", "market_share_pct", "active_vlr_pct", "revision_status"],
            "units": ["MILLION_SUBSCRIBERS", "PERCENT"],
            "methodology": "TRAI Monthly Press Releases & QPIR with strict scope segregation & methodology break tags.",
            "limitations": [tel["scope_guardrail"], *(b["detail"] for b in tel.get("methodology_breaks", []))],
            "diagnostics": [],
        }

    # 3. Liquidity & Money Markets
    if any(k in q for k in ("liquidity", "laf", "vrr", "vrrr", "wacr", "treps", "market repo", "omo")):
        liq = service.get_liquidity_analytics()
        hl = liq.get("headline_liquidity", {})
        sp = liq.get("money_market_spreads", {})
        rows = [
            {"date": r["date"], "net_liquidity_outstanding_cr": r["value"]}
            for r in liq.get("series", {}).get("net_liquidity_outstanding", [])[-15:]
        ]
        return {
            "status": "answered" if hl else "abstained",
            "tool_name": "analyze_banking_liquidity",
            "arguments": {},
            "wrapped_functions": ["analyze_banking_liquidity"],
            "interpretation": (
                f"System Liquidity ({hl.get('as_of_date')}): {hl.get('latest_net_liquidity_cr')} INR Cr "
                f"[{hl.get('regime_label')}]. WACR={sp.get('wacr_pct')}% ({sp.get('wacr_minus_repo_bps')} bps vs Repo), "
                f"TREPS={sp.get('treps_pct')}% ({sp.get('treps_minus_repo_bps')} bps vs Repo)."
            ),
            "results": rows,
            "columns": ["date", "net_liquidity_outstanding_cr"],
            "units": ["INR_CRORE"],
            "methodology": hl.get("sign_convention"),
            "limitations": [liq.get("note", "")],
            "diagnostics": [],
        }

    # 4. G-Sec & T-Bill Yields
    if any(k in q for k in ("g-sec", "gsec", "t-bill", "tbill", "yield", "91", "182", "364", "10y")):
        ylds = service.get_yield_analytics()
        bm = ylds.get("latest_benchmarks", {})
        return {
            "status": "answered" if ylds.get("yield_curve_sgl") else "abstained",
            "tool_name": "analyze_gsec_yields",
            "arguments": {},
            "wrapped_functions": ["analyze_gsec_yields"],
            "interpretation": (
                f"10Y G-Sec Par Yield (FBIL): {(bm.get('gsec_10y_par_yield_fbil') or {}).get('value')}%, "
                f"10Y SGL Yield: {(bm.get('gsec_10y_sgl_yield') or {}).get('value')}%, "
                f"91D Auction Cutoff: {(bm.get('tbill_91d_auction_cutoff') or {}).get('value')}%, "
                f"10Y-91D Steepness: {bm.get('spread_10y_minus_91d_bps')} bps."
            ),
            "results": ylds.get("yield_curve_sgl", []),
            "columns": ["series_id", "label", "maturity_years", "yield_pct", "as_of_date", "reporting_scope"],
            "units": ["PERCENT"],
            "methodology": ylds.get("methodology_note"),
            "limitations": [ylds.get("methodology_note", "")],
            "diagnostics": [],
        }

    # 5. Sectoral Credit
    if any(k in q for k in ("sectoral", "personal loan", "housing loan", "nbfc credit", "telecom credit", "infra credit")):
        sec = service.get_sectoral_credit_analytics()
        return {
            "status": "answered" if sec.get("categories") else "abstained",
            "tool_name": "analyze_sectoral_credit",
            "arguments": {},
            "wrapped_functions": ["analyze_sectoral_credit"],
            "interpretation": (
                f"Non-Food Bank Credit (as of {sec.get('as_of_date')}): ₹{sec.get('non_food_credit_cr')} Crore across "
                f"{len(sec.get('categories', []))} hierarchical sectors without parent/child double counting."
            ),
            "results": sec.get("categories", []),
            "columns": ["series_id", "display_name", "hierarchy_level", "observation_date", "value_cr", "share_of_non_food_credit_pct", "yoy_growth_pct"],
            "units": ["INR_CRORE"],
            "methodology": "RBI SIBC Monthly & HBS Tables 168/169 hierarchical deployment.",
            "limitations": [sec.get("hierarchy_warning", "")],
            "diagnostics": [],
        }

    # 6. Banking System / Monetary Aggregates / Reserves
    if any(k in q for k in ("aggregate deposits", "bank credit", "scb", "scheduled commercial", "credit-deposit", "reserves", "broad money", "m3", "m0", "currency in circulation")):
        bnk = service.get_banking_system_analytics()
        mon = service.get_monetary_and_reserves_analytics() if hasattr(service, "get_monetary_and_reserves_analytics") else service.get_monetary_aggregates_analytics()
        if any(k in q for k in ("reserves", "m3", "broad money", "m0", "currency")):
            rows = [{"series_id": k, **v} for k, v in mon.get("latest", {}).items()]
            return {
                "status": "answered" if rows else "abstained",
                "tool_name": "analyze_monetary_and_reserves",
                "arguments": {},
                "wrapped_functions": ["analyze_monetary_and_reserves"],
                "interpretation": f"Monetary & Reserve Aggregates snapshot across {len(rows)} RBI WSS/HBS indicators.",
                "results": rows,
                "columns": ["series_id", "date", "value", "unit", "yoy_growth_pct"],
                "units": ["INR_CRORE", "USD_MILLION"],
                "methodology": mon.get("note"),
                "limitations": [mon.get("note", "")],
                "diagnostics": [],
            }
        rows = [{"series_id": k, **v} for k, v in bnk.get("latest", {}).items()]
        return {
            "status": "answered" if rows else "abstained",
            "tool_name": "analyze_banking_system",
            "arguments": {},
            "wrapped_functions": ["analyze_banking_system"],
            "interpretation": (
                f"SCB Aggregate Deposits: ₹{(bnk.get('latest', {}).get('scb_aggregate_deposits') or {}).get('value')} Cr "
                f"(YoY {(bnk.get('latest', {}).get('scb_aggregate_deposits') or {}).get('yoy_growth_pct')}%), "
                f"Bank Credit: ₹{(bnk.get('latest', {}).get('scb_bank_credit') or {}).get('value')} Cr, "
                f"CD Ratio: {(bnk.get('latest', {}).get('scb_cd_ratio') or {}).get('value')}%."
            ),
            "results": rows,
            "columns": ["series_id", "date", "value", "unit", "yoy_growth_pct"],
            "units": ["INR_CRORE", "PERCENT"],
            "methodology": "RBI Form-A / WSS / HBS SCB aggregates + standalone covered peer bank comparison.",
            "limitations": [bnk["covered_3bank_summary"]["accounting_compatibility_note"]],
            "diagnostics": [],
        }

    # 7. Default Monetary Policy Corridor / Macro Context fallback
    pol = service.get_monetary_policy_analytics()
    cor = pol.get("corridor", {})
    rows = [{"series_id": k, **v} for k, v in pol.get("latest_rates", {}).items()]
    return {
        "status": "answered" if rows else "abstained",
        "tool_name": "analyze_monetary_policy",
        "arguments": {},
        "wrapped_functions": ["analyze_monetary_policy"],
        "interpretation": (
            f"RBI Monetary Policy Corridor: Policy Repo {cor.get('repo_rate')}%, "
            f"SDF {cor.get('sdf_floor_rate')}%, MSF {cor.get('msf_ceiling_rate')}% "
            f"(Width: {cor.get('corridor_width_bps')} bps)."
        ),
        "results": rows,
        "columns": ["series_id", "effective_date", "value", "last_change_bps", "days_since_effective"],
        "units": ["PERCENT"],
        "methodology": "RBI HBS Table 40 & WSS Table 5 effective-date policy rate history.",
        "limitations": [pol.get("comparability_note", "")],
        "diagnostics": [],
    }
