"""Corporate Intelligence report presets (Markdown & JSON) reusing Part 2 analytics and RAG citations."""

from __future__ import annotations

from datetime import UTC, date, datetime
import hashlib
import json
from typing import Any, Literal

from quantour.corporate.documents import search_corporate_and_base_rag
from quantour.corporate.earnings import build_earnings_calendar, build_earnings_digest
from quantour.corporate.event_market import analyze_entity_event_reactions
from quantour.corporate.service import CorporateService
from quantour.market.analytics import NON_ADVICE_DISCLAIMER

CorporateReportType = Literal[
    "corporate_earnings_digest",
    "corporate_action_summary",
    "disclosure_event_timeline_report",
    "company_event_study_summary",
    "disclosure_coverage_and_health_report",
]

CORPORATE_REPORT_TEMPLATES: dict[CorporateReportType, dict[str, Any]] = {
    "corporate_earnings_digest": {
        "report_type": "corporate_earnings_digest",
        "title": "Corporate Earnings Digest",
        "description": "Quarterly release scopes, KPI QoQ/YoY movements, disclosure revisions, RAG commentary, and upcoming calendar.",
        "requires_entity": True,
    },
    "corporate_action_summary": {
        "report_type": "corporate_action_summary",
        "title": "Corporate Action Summary",
        "description": "Dividend timeline, trailing 12M DPS & yield (via MarketService), split/bonus/demerger history, and validation checks.",
        "requires_entity": True,
    },
    "disclosure_event_timeline_report": {
        "report_type": "disclosure_event_timeline_report",
        "title": "Disclosure & Event Timeline Report",
        "description": "Deduplicated canonical event timeline combining exchange filings, official IR, and SEC EDGAR provenance.",
        "requires_entity": False,
    },
    "company_event_study_summary": {
        "report_type": "company_event_study_summary",
        "title": "Company Event-Study Market Summary",
        "description": "Pre/post-disclosure event windows (T0, T+1, T+3, T+5, T+10), relative volume, and benchmark excess returns.",
        "requires_entity": True,
    },
    "disclosure_coverage_and_health_report": {
        "report_type": "disclosure_coverage_and_health_report",
        "title": "Disclosure Coverage & Provider Health Report",
        "description": "Entity disclosure counts, duplicate reconciliation rate, document lifecycle metrics, and transparent provider status (including BSE HTTP 403).",
        "requires_entity": False,
    },
}


def list_corporate_report_templates() -> list[dict[str, Any]]:
    return list(CORPORATE_REPORT_TEMPLATES.values())


def generate_corporate_report(
    service: CorporateService,
    *,
    report_type: CorporateReportType,
    entity_key: str | None = None,
    reporting_scope: str | None = None,
    limit: int = 25,
    fundamental_db_path: Path | None = None,
    corporate_index_dir: Path | None = None,
    base_index_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a structured, traceable corporate research report in Markdown and JSON."""
    if report_type not in CORPORATE_REPORT_TEMPLATES:
        raise ValueError(f"Unsupported corporate report type: {report_type!r}")
    meta = CORPORATE_REPORT_TEMPLATES[report_type]
    if meta["requires_entity"] and not entity_key:
        raise ValueError(f"Report type '{report_type}' requires an entity_id / entity_key.")

    ent = service.registry.require(entity_key) if entity_key else None
    gen_at = datetime.now(UTC).isoformat()
    sections: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    limitations = [NON_ADVICE_DISCLAIMER]

    if report_type == "corporate_earnings_digest":
        assert ent is not None
        digest = build_earnings_digest(
            service,
            ent.entity_id,
            reporting_scope=reporting_scope,
            fundamental_db_path=fundamental_db_path,
            corporate_index_dir=corporate_index_dir,
            base_index_dir=base_index_dir,
        )
        if digest.get("entity_note"):
            limitations.append(digest["entity_note"])
        citations = digest.get("evidence_citations", [])
        sections.append({"heading": "Release Scope Coverage", "data": digest["latest_releases"]})
        sections.append({"heading": "Quantitative KPI Deltas", "data": digest["kpi_changes"]})
        sections.append({"heading": "Significant Disclosures & Revisions", "data": digest["significant_recent_disclosures"]})
        sections.append({"heading": "Upcoming Earnings Calendar", "data": digest["calendar"]})
        title = f"{meta['title']}: {ent.display_name}"
        md_lines = [
            f"# {title}",
            f"_Generated at {gen_at} | Accounting standard: {ent.accounting_standard}_",
            "",
            "## Key Financial KPI Movements",
        ]
        if digest["kpi_changes"]:
            md_lines.append("| Metric | Period | Value | Unit | Scope | QoQ % | YoY % |")
            md_lines.append("| --- | --- | ---: | --- | --- | ---: | ---: |")
            for k in digest["kpi_changes"]:
                qoq_s = f"{k['qoq_change_pct']:+.2f}%" if k["qoq_change_pct"] is not None else "—"
                yoy_s = f"{k['yoy_change_pct']:+.2f}%" if k["yoy_change_pct"] is not None else "—"
                md_lines.append(
                    f"| {k['metric_id']} | {k['latest_period']} | {k['latest_value']} | {k['unit']} | {k['reporting_scope']} | {qoq_s} | {yoy_s} |"
                )
        else:
            md_lines.append("No fundamental quarterly timeseries rows mapped directly for this entity.")
        md_lines.extend(["", "## Significant Recent Disclosures"])
        for ev in digest["significant_recent_disclosures"][:10]:
            md_lines.append(f"- **{ev['date']}** [{ev['category']}] {ev['title']}")

    elif report_type == "corporate_action_summary":
        assert ent is not None
        ana = service.get_action_analytics(ent.entity_id)
        limitations.append(ana["yield_note"])
        sections.append({"heading": "Summary & Yield", "data": {k: v for k, v in ana.items() if k not in {"dividend_timeline", "splits_and_bonuses", "other_actions"}}})
        sections.append({"heading": "Dividend Timeline", "data": ana["dividend_timeline"][:limit]})
        sections.append({"heading": "Splits, Bonuses & Capital Actions", "data": [*ana["splits_and_bonuses"], *ana["other_actions"]][:limit]})
        title = f"{meta['title']}: {ent.display_name}"
        md_lines = [
            f"# {title}",
            f"_Generated at {gen_at}_",
            "",
            f"- **Dividend Count**: {ana['dividend_count']}",
            f"- **Trailing 12M DPS**: {ana['trailing_12m_dps']} {ana['dividend_currency'] or ''}",
            f"- **Frequency**: {ana['dividend_frequency']}",
            f"- **Trailing Yield**: {ana['trailing_dividend_yield_pct']}% (ref close={ana['reference_price']})",
            "",
            "## Dividend Timeline",
        ]
        for d in ana["dividend_timeline"][:15]:
            md_lines.append(f"- **{d['ex_date']}**: {d['description']} (`{d['provider']}`, status=`{d['validation_status']}`)")
        if ana["splits_and_bonuses"]:
            md_lines.extend(["", "## Splits & Bonuses"])
            for s in ana["splits_and_bonuses"]:
                md_lines.append(f"- **{s['ex_date']}**: {s['description']}")

    elif report_type == "disclosure_event_timeline_report":
        res = service.list_events(entity_key=ent.entity_id if ent else None, limit=limit)
        items = res["items"]
        if ent is not None:
            citations = search_corporate_and_base_rag(
                f"{ent.display_name} corporate disclosures",
                entity_key=ent.entity_id,
                top_k=3,
                corporate_index_dir=corporate_index_dir,
                base_index_dir=base_index_dir,
            ).get("citations", [])
        sections.append({"heading": "Canonical Events Timeline", "data": items})
        title = f"{meta['title']}: {ent.display_name if ent else 'All Covered Entities'}"
        md_lines = [
            f"# {title}",
            f"_Generated at {gen_at} | Total matching events: {res['total']}_",
            "",
            "| Date | Entity | Category | Materiality | Title | Sources |",
            "| --- | --- | --- | --- | --- | ---: |",
        ]
        for ev in items:
            md_lines.append(
                f"| {ev.get('event_date') or ev['publication_timestamp_utc'][:10]} | {ev['entity_id']} | {ev['primary_category']} | {ev['materiality']} | {ev['canonical_title'][:70]} | {ev['source_count']} |"
            )

    elif report_type == "company_event_study_summary":
        assert ent is not None
        study = analyze_entity_event_reactions(service, ent.entity_id, limit=limit)
        limitations.append(study["attribution_note"])
        sections.append({"heading": "Event-Window Study", "data": study["reactions"]})
        title = f"{meta['title']}: {ent.display_name}"
        md_lines = [
            f"# {title}",
            f"_Generated at {gen_at} | Market symbol: {study['market_symbol']} | Benchmark: {study['benchmark_symbol']}_",
            f"_Note: {study['attribution_note']}_",
            "",
            "| Effective Date | Category | Title | T0 % | T+1 % | T+5 % | Excess T+5 % | Rel Vol |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for r in study["reactions"][:20]:
            f_pct = lambda v: f"{v:+.2f}%" if v is not None else "—"
            f_vol = lambda v: f"{v:.2f}x" if v is not None else "—"
            md_lines.append(
                f"| {r['effective_session_date']} | {r['primary_category']} | {r['canonical_title'][:48]} | "
                f"{f_pct(r['t0_return_pct'])} | {f_pct(r['t1_return_pct'])} | {f_pct(r['t5_return_pct'])} | "
                f"{f_pct(r['excess_t5_return_pct'])} | {f_vol(r['relative_volume_t0'])} |"
            )

    else:  # disclosure_coverage_and_health_report
        cov = service.coverage_summary()
        prov_health = [p.model_dump(mode="json") for p in service.health_status(live_probe=False)]
        q_events = service.store.query_quality_events(limit=25)
        sections.append({"heading": "Coverage Counts", "data": cov})
        sections.append({"heading": "Provider Capabilities & Health", "data": prov_health})
        sections.append({"heading": "Quality & Block Diagnostics", "data": q_events})
        title = meta["title"]
        md_lines = [
            f"# {title}",
            f"_Generated at {gen_at}_",
            "",
            "## Summary Counts",
        ]
        for k, v in cov.get("counts", {}).items():
            md_lines.append(f"- **{k}**: {v}")
        md_lines.extend(["", "## Provider Statuses"])
        for p in prov_health:
            md_lines.append(f"- **{p['provider_id']}**: `{p['status']}` — {p['message']}")
        md_lines.extend(["", "## Entity Breakdown"])
        for row in cov.get("by_entity", []):
            md_lines.append(
                f"- **{row['display_name']}** (`{row['nse_symbol'] or 'unlisted'}`): "
                f"{row['announcements']} announcements, {row['events']} canonical events, {row['actions']} actions, {row['earnings_releases']} releases"
            )

    md_lines.extend(["", "---", "## Methodology & Disclaimers", *[f"- {lim}" for lim in limitations]])
    markdown = "\n".join(md_lines)
    digest_sha = hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:16]
    return {
        "report_id": f"crpt_{report_type}_{ent.entity_id if ent else 'all'}_{digest_sha[:8]}",
        "report_type": report_type,
        "title": title,
        "entity_id": ent.entity_id if ent else None,
        "generated_at_utc": gen_at,
        "content_sha256": digest_sha,
        "sections": sections,
        "citations": citations,
        "limitations": limitations,
        "markdown": markdown,
    }
