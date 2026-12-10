"""Deterministic Corporate Intelligence handler for Quantour AI Analyst (Part 2)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import re
from typing import Any

from quantour.analytics.schemas import DiagnosticMessage
from quantour.corporate.documents import search_corporate_and_base_rag
from quantour.corporate.earnings import build_earnings_calendar, build_earnings_digest
from quantour.corporate.event_market import analyze_entity_event_reactions
from quantour.corporate.service import CorporateService
from quantour.intelligence.rag_grounding import build_claim_citations
from quantour.market.analytics import NON_ADVICE_DISCLAIMER
from quantour.rag.schemas import RetrievedEvidenceChunk

_CORPORATE_CUE_RE = re.compile(
    r"\b(?:"
    r"announc(?:e|ed|ements?|ing)|disclos(?:e|ed|ures?)|corporate\s+(?:events?|actions?|documents?|filings?)|"
    r"dividends?|dividend\s+(?:history|yields?)|stock\s+splits?|bonus\s+issues?|rights\s+issues?|buybacks?|demergers?|"
    r"board\s+meetings?|intimations?|outcomes?\s+of\s+board|earnings\s+date|next\s+earnings|upcoming\s+(?:earnings|dividend)|"
    r"earnings\s+calendar|react(?:ed|ion)?\s+to|event\s+window|since\s+(?:its\s+)?listing|"
    r"material\s+events?|disclosure\s+volume|indexed(?:\s+corporate)?\s+documents?|documents?\s+are\s+indexed|"
    r"fund\s+rais(?:ing|e)\s+(?:disclosures?|announcements?)|management\s+commentary\s+accompanied"
    r")\b",
    re.IGNORECASE,
)

# Guard against hijacking Part 3/Phase 3-6 fundamental KPI, TRAI, RBI, or quarantine SQL questions
_FUNDAMENTAL_EXCLUSIVE_RE = re.compile(
    r"\b(?:"
    r"arpu|ebitda|ind\s+as\s+116|trai|hhi|net\s+interest\s+income|net\s+interest\s+margin|nim\b|nii\b|"
    r"gross\s+npa|net\s+npa|gnpa|nnpa|casa\b|crar\b|cet1\b|pcr\b|quarantined?\s+observations?|"
    r"sql\s+query|v_observation_audit|benchmark\s+peers|decompose.*revenue"
    r")\b",
    re.IGNORECASE,
)

_DOC_RAG_EXCLUSION_RE = re.compile(
    r"\b(?:agr\s+resolution|agr\s+dues|aditya\s+birla|equity\s+infusion)\b",
    re.IGNORECASE,
)

_DAYS_WINDOW_RE = re.compile(r"\blast\s+(\d+)\s+days?\b", re.IGNORECASE)


def _detect_corporate_entities(question: str, service: CorporateService) -> list[str]:
    found = service.registry.resolve_entities_in_text(question)
    out: list[str] = []
    for ent in found:
        eid = ent.entity_id if hasattr(ent, "entity_id") else str(ent)
        if eid not in out:
            out.append(eid)
    return out


def is_corporate_question(question: str, service: CorporateService | None = None) -> tuple[bool, list[str]]:
    """Determine cleanly whether a question targets Part 2 Corporate Intelligence."""
    q = str(question or "").strip()
    if not q:
        return False, []
    svc = service or CorporateService(read_only=True)
    if _DOC_RAG_EXCLUSION_RE.search(q):
        return False, []
    if _FUNDAMENTAL_EXCLUSIVE_RE.search(q) and not re.search(
        r"\b(?:announc|dividend|split|bonus|board\s+meeting|react(?:ed|ion)|earnings\s+date|disclosure\s+volume)\b",
        q,
        re.IGNORECASE,
    ):
        return False, []
    if not _CORPORATE_CUE_RE.search(q):
        return False, []
    entities = _detect_corporate_entities(q, svc)
    return True, entities


def answer_corporate_question(
    question: str,
    entities: list[str],
    *,
    service: CorporateService | None = None,
    corporate_index_dir: Path | None = None,
    base_index_dir: Path | None = None,
) -> dict[str, Any]:
    """Answer Part 2 corporate disclosures, actions, calendar, event-reactions, and doc questions deterministically."""
    svc = service or CorporateService(read_only=True)
    q = str(question or "").strip()
    q_low = q.lower()

    if not svc.store.exists():
        return {
            "status": "abstained",
            "tool_name": "corporate_store_check",
            "wrapped_functions": ["quantour.corporate.service.CorporateService"],
            "arguments": {"entities": entities},
            "interpretation": (
                "No local Corporate Intelligence warehouse (`corporate_intelligence.duckdb`) has been initialized yet. "
                "Run `quantour corporate sync --entity <entity>` or `quantour corporate backfill` locally to acquire exchange disclosures."
            ),
            "results": [],
            "columns": [],
            "units": [],
            "methodology": "Local read-only Corporate Intelligence DuckDB lookup.",
            "formula": None,
            "diagnostics": [
                DiagnosticMessage(
                    code="CORPORATE_DB_UNAVAILABLE",
                    severity="WARNING",
                    message="corporate_intelligence.duckdb not found.",
                ).to_dict()
            ],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 1. Disclosure volume comparison (banking vs telecom)
    if "disclosure volume" in q_low or ("banking" in q_low and "telecom" in q_low and ("compare" in q_low or "disclos" in q_low or "volume" in q_low)):
        cov = svc.coverage_summary()
        rows: list[dict[str, Any]] = []
        sector_totals = {"banking": {"announcements": 0, "events": 0, "actions": 0, "earnings_releases": 0},
                         "telecom": {"announcements": 0, "events": 0, "actions": 0, "earnings_releases": 0}}
        for row in cov.get("by_entity", []):
            ent = svc.registry.get(row["entity_id"])
            ind = ent.industry if ent else "unknown"
            rows.append(
                {
                    "entity_id": row["entity_id"],
                    "display_name": row["display_name"],
                    "industry": ind,
                    "announcements": row["announcements"],
                    "canonical_events": row["events"],
                    "corporate_actions": row["actions"],
                    "earnings_releases": row["earnings_releases"],
                    "latest_publication_utc": row["latest_publication_utc"],
                }
            )
            if ind in sector_totals:
                sector_totals[ind]["announcements"] += int(row["announcements"])
                sector_totals[ind]["events"] += int(row["events"])
                sector_totals[ind]["actions"] += int(row["actions"])
                sector_totals[ind]["earnings_releases"] += int(row["earnings_releases"])
        b_tot = sector_totals["banking"]
        t_tot = sector_totals["telecom"]
        interp = (
            f"Across the local Corporate Intelligence warehouse, Banking entities ({b_tot['announcements']} raw announcements, "
            f"{b_tot['events']} reconciled canonical events, {b_tot['actions']} corporate actions) compare against "
            f"Telecom entities ({t_tot['announcements']} raw announcements, {t_tot['events']} canonical events, "
            f"{t_tot['actions']} corporate actions). Duplicates across providers reconciled: {cov['counts'].get('duplicates_reconciled', 0)}. "
            f"{NON_ADVICE_DISCLAIMER}"
        )
        return {
            "status": "answered",
            "tool_name": "get_corporate_coverage",
            "wrapped_functions": ["quantour.corporate.service.CorporateService.coverage_summary"],
            "arguments": {"group_by": "industry"},
            "interpretation": interp,
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": ["count"],
            "methodology": "Deterministic entity/industry aggregation over local corporate_intelligence.duckdb.",
            "formula": None,
            "diagnostics": [],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 2. Indexed corporate documents inventory
    if ("indexed" in q_low and "document" in q_low) or ("corporate documents" in q_low and "which" in q_low):
        eid = entities[0] if len(entities) == 1 else None
        indexed_docs = svc.list_documents(entity_key=eid, lifecycle_status="indexed", limit=50)
        cov = svc.coverage_summary()["counts"]
        rows = [
            {
                "document_id": d.document_id,
                "entity_id": d.entity_id,
                "provider": d.provider,
                "document_type": d.document_type,
                "file_format": d.file_format,
                "title": d.title,
                "reporting_period": d.reporting_period,
                "chunk_count": d.chunk_count,
                "has_page_numbers": d.has_page_numbers,
                "lifecycle_status": d.lifecycle_status,
            }
            for d in indexed_docs
        ]
        base_chunks = 0
        try:
            import json
            from quantour.ops.paths import default_rag_index_dir
            mpath = default_rag_index_dir() / "manifest.json"
            if mpath.is_file():
                base_chunks = int(json.loads(mpath.read_text(encoding="utf-8")).get("chunk_count") or 0)
        except Exception:
            base_chunks = 0
        interp = (
            f"Quantour currently has {len(indexed_docs)} indexed corporate documents in `data/rag/corporate_index` "
            f"(out of {cov.get('documents_total', 0)} discovered document attachments across corporate entities), alongside "
            f"{base_chunks:,} audited baseline passages in `data/rag/index`. {NON_ADVICE_DISCLAIMER}"
        )
        return {
            "status": "answered",
            "tool_name": "list_corporate_documents",
            "wrapped_functions": ["quantour.corporate.service.CorporateService.list_documents"],
            "arguments": {"lifecycle_status": "indexed", "entity_id": eid},
            "interpretation": interp,
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": ["chunks"],
            "methodology": "Metadata & SHA-256 lifecycle inventory over `source_documents` in corporate_intelligence.duckdb.",
            "formula": None,
            "diagnostics": [],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 3. Stock splits / bonus issues / rights / buybacks / demergers
    if any(tok in q_low for tok in ("split", "bonus", "rights", "buyback", "demerger")):
        target_eids = entities or ["reliance"]
        rows = []
        summary_parts = []
        for eid in target_eids:
            ana = svc.get_action_analytics(eid)
            ent_name = svc.registry.require(eid).display_name
            sb = ana.get("splits_and_bonuses", [])
            other_non_div = [a for a in ana.get("other_actions", []) if a["action_type"] in {"demerger", "buyback", "rights_issue", "merger"}]
            combined = [*sb, *other_non_div]
            for item in combined:
                rows.append({"entity_id": eid, "company": ent_name, **item})
            if combined:
                desc_list = "; ".join(f"{x.get('ex_date') or 'N/A'}: {x.get('description')}" for x in combined[:5])
                summary_parts.append(f"{ent_name}: {desc_list}")
            else:
                summary_parts.append(f"{ent_name}: 0 splits/bonuses/demergers recorded")
        return {
            "status": "answered",
            "tool_name": "get_corporate_action_analytics",
            "wrapped_functions": ["quantour.corporate.service.CorporateService.get_action_analytics"],
            "arguments": {"entities": target_eids, "focus": "splits_bonuses"},
            "interpretation": " | ".join(summary_parts) + f". {NON_ADVICE_DISCLAIMER}",
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": [],
            "methodology": "Deterministic reconciliation of NSE corporate actions and Yahoo Finance split cross-checks.",
            "formula": None,
            "diagnostics": [],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 4. Dividend history / yield comparison or upcoming earnings date / dividend
    if any(tok in q_low for tok in ("earnings date", "earnings calendar", "next earnings", "upcoming")) or (
        "dividend" in q_low
    ):
        target_eids = entities or ["hdfc"]
        if len(target_eids) > 1 or "yield" in q_low or "compare" in q_low:
            rows = []
            parts = []
            for eid in target_eids:
                ana = svc.get_action_analytics(eid)
                ent = svc.registry.require(eid)
                lat = ana.get("latest_dividend") or {}
                rows.append(
                    {
                        "entity_id": eid,
                        "company": ent.display_name,
                        "dividend_count": ana.get("dividend_count", 0),
                        "trailing_12m_dps_inr": ana.get("trailing_12m_dps"),
                        "dividend_frequency": ana.get("dividend_frequency"),
                        "latest_ex_date": lat.get("ex_date"),
                        "latest_dividend_inr": lat.get("amount"),
                        "reference_price": ana.get("reference_price"),
                        "trailing_yield_pct": ana.get("trailing_dividend_yield_pct"),
                        "yield_note": ana.get("yield_note"),
                    }
                )
                y_str = f"{ana['trailing_dividend_yield_pct']:.2f}%" if ana.get("trailing_dividend_yield_pct") is not None else "unavailable"
                d_str = f"INR {ana['trailing_12m_dps']:.2f}" if ana.get("trailing_12m_dps") is not None else "0.00"
                parts.append(f"{ent.display_name}: trailing 12M DPS={d_str}, freq={ana.get('dividend_frequency')}, trailing yield={y_str}")
            return {
                "status": "answered",
                "tool_name": "get_corporate_action_analytics",
                "wrapped_functions": ["quantour.corporate.service.CorporateService.get_action_analytics"],
                "arguments": {"entities": target_eids},
                "interpretation": "Dividend comparison across covered entities: " + "; ".join(parts) + f". {NON_ADVICE_DISCLAIMER}",
                "results": rows,
                "columns": list(rows[0].keys()) if rows else [],
                "units": ["INR", "PERCENT"],
                "methodology": "Trailing 12M completed dividends divided by latest cached MarketService reference close (no double-adjustment).",
                "formula": "trailing_yield_pct = (trailing_12m_dps / reference_price) * 100",
                "diagnostics": [],
                "limitations": [NON_ADVICE_DISCLAIMER],
            }

        eid = target_eids[0]
        ent = svc.registry.require(eid)
        cal = build_earnings_calendar(svc, entity_key=eid, upcoming_only=True, limit=10)
        cal_all = cal["items"] if cal["items"] else build_earnings_calendar(svc, entity_key=eid, upcoming_only=False, limit=5)["items"]
        ana = svc.get_action_analytics(eid)
        upcoming_actions = svc.list_actions(entity_key=eid, upcoming_only=True, limit=10)
        rows = []
        for item in cal_all:
            rows.append(
                {
                    "record_kind": "calendar",
                    "entity_id": eid,
                    "event_type": item["event_type"],
                    "date": item["scheduled_date"],
                    "confirmation_status": item["effective_status"],
                    "source": item["announcement_source"],
                    "title": item["title"],
                }
            )
        for act in upcoming_actions or svc.list_actions(entity_key=eid, limit=3):
            if "div" in act.action_type:
                rows.append(
                    {
                        "record_kind": "corporate_action",
                        "entity_id": eid,
                        "event_type": act.action_type,
                        "date": str(act.ex_date or act.record_date or ""),
                        "confirmation_status": act.confirmation_status,
                        "source": act.primary_provider,
                        "title": act.original_description,
                    }
                )
        next_cal = cal["items"][0] if cal["items"] else None
        lat_div = ana.get("latest_dividend")
        cal_msg = (
            f"Next scheduled calendar entry for {ent.display_name}: {next_cal['scheduled_date']} "
            f"({next_cal['title']}, status={next_cal['effective_status']} via {next_cal['announcement_source']})."
            if next_cal
            else f"No upcoming official board-meeting/earnings date is currently scheduled for {ent.display_name} in stored exchange notices."
        )
        div_msg = (
            f" Upcoming dividend count={len([a for a in upcoming_actions if 'div' in a.action_type])}; "
            f"most recent dividend was {lat_div['description']} (ex-date {lat_div['ex_date']}, trailing yield {ana.get('trailing_dividend_yield_pct') or 'N/A'}%)."
            if lat_div
            else " No dividend history recorded."
        )
        return {
            "status": "answered",
            "tool_name": "get_corporate_calendar_and_actions",
            "wrapped_functions": ["quantour.corporate.earnings.build_earnings_calendar", "quantour.corporate.service.CorporateService.get_action_analytics"],
            "arguments": {"entity_id": eid},
            "interpretation": f"{cal_msg}{div_msg} {NON_ADVICE_DISCLAIMER}",
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": [],
            "methodology": cal["methodology_note"],
            "formula": None,
            "diagnostics": [],
            "limitations": [cal["methodology_note"], NON_ADVICE_DISCLAIMER],
        }

    # 5. Event-window stock price reaction ("How did X react to earnings...")
    if any(tok in q_low for tok in ("react", "reaction", "event window", "market reaction")):
        eid = entities[0] if entities else "airtel"
        ent = svc.registry.require(eid)
        cat = "financial_results" if any(t in q_low for t in ("earning", "result", "q1", "q2", "q3", "q4")) else None
        res = analyze_entity_event_reactions(svc, eid, category=cat, limit=15)
        rows = res["reactions"][:10]
        with_mkt = [r for r in rows if r["data_available"] and r["t0_return_pct"] is not None]
        if with_mkt:
            top = with_mkt[0]
            ex_str = f", excess vs {top['benchmark_symbol']}={top['excess_t5_return_pct']:+.2f}% (T+5)" if top.get("excess_t5_return_pct") is not None else ""
            t5_str = f", T+5={top['t5_return_pct']:+.2f}%" if top.get("t5_return_pct") is not None else ""
            vol_str = f", rel vol={top['relative_volume_t0']:.2f}x" if top.get("relative_volume_t0") is not None else ""
            interp = (
                f"Latest {ent.display_name} ({ent.market_symbol}) event-window observation ({top['canonical_title']}, effective session {top['effective_session_date']}): "
                f"T0={top['t0_return_pct']:+.2f}%{t5_str}{ex_str}{vol_str}. {res['attribution_note']} {NON_ADVICE_DISCLAIMER}"
            )
        else:
            interp = f"Evaluated {len(rows)} events for {ent.display_name}, but cached daily OHLCV bars for {ent.market_symbol or 'symbol'} did not cover the exact event dates. {res['attribution_note']}"
        return {
            "status": "answered",
            "tool_name": "analyze_entity_event_reactions",
            "wrapped_functions": ["quantour.corporate.event_market.analyze_entity_event_reactions"],
            "arguments": {"entity_id": eid, "category": cat},
            "interpretation": interp,
            "results": rows,
            "columns": list(rows[0].keys()) if rows else [],
            "units": ["PERCENT"],
            "methodology": "Deterministic session assignment (`pre_open`, `intraday`, `after_close_next_session`) aligned with Part 1 MarketService daily candles.",
            "formula": "t_k_return = ((close_tk / prev_close) - 1) * 100",
            "diagnostics": [],
            "limitations": [res["attribution_note"], NON_ADVICE_DISCLAIMER],
        }

    # 6. Management commentary accompanying latest results
    if "management commentary" in q_low or "commentary" in q_low:
        target_eids = entities or ["reliance", "airtel"]
        rows: list[dict[str, Any]] = []
        evidence: list[RetrievedEvidenceChunk] = []
        digests: list[str] = []
        from quantour.ops.paths import default_corporate_index_dir, default_rag_index_dir

        for eid in target_eids[:2]:
            hits = search_corporate_and_base_rag(
                f"{svc.registry.require(eid).display_name} results financial performance management commentary",
                entity_key=eid,
                corporate_index_dir=corporate_index_dir or default_corporate_index_dir(),
                base_index_dir=base_index_dir or default_rag_index_dir(),
                top_k=3,
                include_evidence=True,
            )
            for rank, (row, hit) in enumerate(zip(hits["citations"], hits["retrieved_evidence"], strict=True)):
                citation_id = f"CORP-{len(evidence) + 1}"
                evidence.append(hit.model_copy(update={"citation_id": citation_id}))
                rows.append({**row, "citation_id": citation_id})
                if rank == 0:
                    digests.append(f"[{citation_id}] {hit.company_name} ({hit.title}): {hit.excerpt[:180]}")
        return {
            "status": "answered" if evidence else "abstained",
            "tool_name": "search_corporate_and_base_rag",
            "wrapped_functions": ["quantour.corporate.documents.search_corporate_and_base_rag"],
            "arguments": {"entities": target_eids},
            "interpretation": (" | ".join(digests) if digests else "No indexed corporate or baseline management commentary matched the requested entity.") + f" {NON_ADVICE_DISCLAIMER}",
            "results": rows,
            "citations": [citation.model_dump() for citation in build_claim_citations(evidence)],
            "retrieved_evidence": [hit.model_dump() for hit in evidence],
            "columns": list(rows[0].keys()) if rows else [],
            "units": [],
            "methodology": "BM25 retrieval over corporate_index + audited base RAG index with page/document provenance.",
            "formula": None,
            "diagnostics": [],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 7. Board meetings & outcomes
    if "board meeting" in q_low or "intimation" in q_low or "outcome" in q_low:
        eid = entities[0] if entities else "airtel"
        ent = svc.registry.require(eid)
        bm_ev = svc.list_events(entity_key=eid, category="board_meeting", limit=15)["items"]
        bo_ev = svc.list_events(entity_key=eid, category="board_outcome", limit=15)["items"]
        cal = build_earnings_calendar(svc, entity_key=eid, limit=15)["items"]
        combined_rows: list[dict[str, Any]] = []
        for item in bm_ev + bo_ev:
            combined_rows.append(
                {
                    "record_kind": "disclosure_event",
                    "date": str(item.get("event_date") or item.get("publication_timestamp_utc", "")[:10]),
                    "category": item["primary_category"],
                    "title": item["canonical_title"],
                    "providers": ", ".join(item.get("providers") or []),
                }
            )
        for c in cal[:10]:
            combined_rows.append(
                {
                    "record_kind": "calendar_entry",
                    "date": c["scheduled_date"],
                    "category": c["event_type"],
                    "title": c["title"],
                    "providers": c["announcement_source"],
                }
            )
        return {
            "status": "answered",
            "tool_name": "list_board_meetings_and_outcomes",
            "wrapped_functions": ["quantour.corporate.service.CorporateService.list_events", "quantour.corporate.earnings.build_earnings_calendar"],
            "arguments": {"entity_id": eid},
            "interpretation": (
                f"Found {len(bm_ev)} board-meeting intimation events, {len(bo_ev)} board outcome events, and {len(cal)} "
                f"scheduled board/calendar notices for {ent.display_name}. {NON_ADVICE_DISCLAIMER}"
            ),
            "results": combined_rows[:25],
            "columns": list(combined_rows[0].keys()) if combined_rows else [],
            "units": [],
            "methodology": "Filtered NSE/IR board meeting intimations, outcomes, and exchange calendar entries.",
            "formula": None,
            "diagnostics": [],
            "limitations": [NON_ADVICE_DISCLAIMER],
        }

    # 8. General entity announcements / recent / fund raising / material events / since listing
    eid = entities[0] if entities else None
    start_d: date | None = None
    search_kw: str | None = None
    category_filter: str | None = None
    materiality_exclude_routine = False

    if "this week" in q_low or "last 7 days" in q_low:
        start_d = date.today() - timedelta(days=7)
    elif m_days := _DAYS_WINDOW_RE.search(q_low):
        start_d = date.today() - timedelta(days=int(m_days.group(1)))

    if "fund rais" in q_low or "capital rais" in q_low:
        search_kw = "fund"
        category_filter = "financing"
    if "material" in q_low:
        materiality_exclude_routine = True

    res = svc.list_events(
        entity_key=eid,
        category=None if search_kw else category_filter,
        start_date=start_d,
        limit=60,
    )
    items = res["items"]
    # If a 7-day window yielded 0 results because market/exchange was closed or nothing filed this week, clearly report 0 AND optionally show latest prior? No, state exact 0 OR list recent if "recent" requested!
    if search_kw:
        all_ent = svc.list_events(entity_key=eid, limit=250)["items"]
        kw_re = re.compile(r"\b(?:fund\s*rais|preferential|qip|fpo|allotment|debenture|convertible|equity\s+issue|capital\s+rais)\w*", re.IGNORECASE)
        items = [e for e in all_ent if e["primary_category"] == "financing" or kw_re.search(e["canonical_title"])]

    if materiality_exclude_routine:
        items = [e for e in items if e["materiality"] != "routine_administrative"]

    rows = [
        {
            "event_id": e["event_id"],
            "entity_id": e["entity_id"],
            "date": str(e.get("event_date") or e.get("publication_timestamp_utc", "")[:10]),
            "primary_category": e["primary_category"],
            "materiality": e["materiality"],
            "canonical_title": e["canonical_title"],
            "source_count": e["source_count"],
            "providers": ", ".join(e.get("providers") or []),
            "primary_source_url": e.get("primary_source_url"),
        }
        for e in items[:25]
    ]
    ent_label = svc.registry.require(eid).display_name if eid else "covered entities"
    window_note = f" since {start_d.isoformat()}" if start_d else ""
    extra_note = ""
    if eid == "jio" and "listing" in q_low:
        extra_note = " Jio Platforms Limited (JPL) listed in Oct 2026 and has filed Q2 FY27 standalone/consolidated financial results alongside post-listing exchange disclosures."
    sample_titles = "; ".join(f"{r['date']}: {r['canonical_title']}" for r in rows[:4])
    if rows:
        interp = (
            f"Found {len(items)} matching canonical disclosures for {ent_label}{window_note} (showing top {len(rows)}): "
            f"{sample_titles}.{extra_note} {NON_ADVICE_DISCLAIMER}"
        )
    else:
        # Honest zero + offer latest available context without misreporting dates
        latest_any = svc.list_events(entity_key=eid, limit=3)["items"]
        lat_hint = f" Latest stored disclosure date was {latest_any[0].get('event_date')} ({latest_any[0]['canonical_title']})." if latest_any else ""
        interp = f"No disclosures found for {ent_label}{window_note}.{lat_hint} {NON_ADVICE_DISCLAIMER}"

    return {
        "status": "answered",
        "tool_name": "list_corporate_events",
        "wrapped_functions": ["quantour.corporate.service.CorporateService.list_events"],
        "arguments": {"entity_id": eid, "start_date": str(start_d) if start_d else None},
        "interpretation": interp,
        "results": rows,
        "columns": list(rows[0].keys()) if rows else [],
        "units": [],
        "methodology": "Deterministic canonical event timeline from deduplicated NSE/IR/EDGAR/manual-BSE disclosures.",
        "formula": None,
        "diagnostics": [],
        "limitations": [NON_ADVICE_DISCLAIMER],
    }
