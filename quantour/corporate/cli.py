"""CLI subcommands for `quantour corporate ...` (Part 2 Corporate Intelligence)."""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
from typing import Any

from quantour.corporate.documents import CorporateDocumentProcessor, search_corporate_and_base_rag
from quantour.corporate.earnings import build_earnings_calendar, build_earnings_digest, process_earnings_releases
from quantour.corporate.event_market import analyze_entity_event_reactions
from quantour.corporate.reports import CORPORATE_REPORT_TEMPLATES, generate_corporate_report
from quantour.corporate.service import CorporateService


def _emit(payload: Any, fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
        return
    if isinstance(payload, dict):
        if "markdown" in payload and len(payload) <= 12:
            print(payload["markdown"])
            return
        for k, v in payload.items():
            if isinstance(v, list):
                print(f"{k}: [{len(v)} items]")
                for item in v[:8]:
                    print("  -", item if not isinstance(item, dict) else json.dumps(item, default=str)[:160])
            else:
                print(f"{k}: {v}")
    else:
        print(payload)


def add_corporate_command(subparsers: argparse._SubParsersAction) -> None:
    corp = subparsers.add_parser("corporate", help="Quantour Part 2 Corporate Intelligence commands")
    sub = corp.add_subparsers(dest="corporate_action", required=True)

    p_init = sub.add_parser("init", help="Initialize Corporate DuckDB tables and entity registry")
    p_init.add_argument("--format", choices=["table", "json"], default="table")

    p_entities = sub.add_parser("entities", help="List covered corporate entities and relationships")
    p_entities.add_argument("--industry", default=None)
    p_entities.add_argument("--format", choices=["table", "json"], default="table")

    p_sync = sub.add_parser("sync", help="Incremental corporate disclosure sync for entity/entities")
    p_sync.add_argument("--entity", required=True, help="Entity ID, ticker, ISIN, or alias (or 'all')")
    p_sync.add_argument("--providers", default=None, help="Comma-separated providers (default: nse_corporate,official_ir,yahoo_actions)")
    p_sync.add_argument("--lookback-days", type=int, default=90)
    p_sync.add_argument("--format", choices=["table", "json"], default="table")

    p_backfill = sub.add_parser("backfill", help="Historical corporate disclosure backfill")
    p_backfill.add_argument("--entities", default=None, help="Comma-separated entity keys (defaults to all)")
    p_backfill.add_argument("--lookback-months", type=int, default=24)
    p_backfill.add_argument("--annual-report-years", type=int, default=5)
    p_backfill.add_argument("--format", choices=["table", "json"], default="table")

    p_events = sub.add_parser("events", help="List canonical corporate events")
    p_events.add_argument("--entity", default=None)
    p_events.add_argument("--category", default=None)
    p_events.add_argument("--limit", type=int, default=20)
    p_events.add_argument("--format", choices=["table", "json"], default="table")

    p_cal = sub.add_parser("calendar", help="View unified earnings & board-meeting calendar")
    p_cal.add_argument("--entity", default=None)
    p_cal.add_argument("--upcoming-only", action="store_true")
    p_cal.add_argument("--limit", type=int, default=30)
    p_cal.add_argument("--format", choices=["table", "json"], default="table")

    p_act = sub.add_parser("actions", help="Inspect corporate action analytics (dividends, splits, bonuses)")
    p_act.add_argument("--entity", required=True)
    p_act.add_argument("--format", choices=["table", "json"], default="table")

    p_digest = sub.add_parser("earnings-digest", help="Generate earnings digest with QoQ/YoY KPI deltas & citations")
    p_digest.add_argument("--entity", required=True)
    p_digest.add_argument("--scope", default=None)
    p_digest.add_argument("--format", choices=["table", "json"], default="table")

    p_react = sub.add_parser("event-study", help="Compute event-window market reactions reusing Part 1 MarketService")
    p_react.add_argument("--entity", required=True)
    p_react.add_argument("--category", default=None)
    p_react.add_argument("--limit", type=int, default=15)
    p_react.add_argument("--format", choices=["table", "json"], default="table")

    p_docs = sub.add_parser("process-docs", help="Download, checksum-verify, extract, and index corporate docs into RAG")
    p_docs.add_argument("--entity", default=None)
    p_docs.add_argument("--limit", type=int, default=10)
    p_docs.add_argument("--no-download", action="store_true")
    p_docs.add_argument("--format", choices=["table", "json"], default="table")

    p_er = sub.add_parser("process-earnings", help="Process pending earnings releases & stage XBRL filings into IngestionLedger")
    p_er.add_argument("--entity", default=None)
    p_er.add_argument("--limit", type=int, default=120)
    p_er.add_argument("--all", action="store_true", help="Re-evaluate non-pending releases as well")
    p_er.add_argument("--no-download", action="store_true")
    p_er.add_argument("--format", choices=["table", "json"], default="table")

    p_search = sub.add_parser("search", help="Search corporate & baseline RAG indexes")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--entity", default=None)
    p_search.add_argument("--top-k", type=int, default=6)
    p_search.add_argument("--format", choices=["table", "json"], default="table")

    p_bse = sub.add_parser("import-bse", help="Import authorized BSE disclosure or corporate-action CSV/JSON file")
    p_bse.add_argument("--file", required=True, type=Path)
    p_bse.add_argument("--kind", choices=["announcements", "actions"], default="announcements")
    p_bse.add_argument("--default-entity", default=None)
    p_bse.add_argument("--format", choices=["table", "json"], default="table")

    p_reg = sub.add_parser("register-ir", help="Register local authorized Investor Relations document file")
    p_reg.add_argument("--entity", required=True)
    p_reg.add_argument("--file", required=True, type=Path)
    p_reg.add_argument("--title", default=None)
    p_reg.add_argument("--doc-type", default="financial_results")
    p_reg.add_argument("--period", default=None)
    p_reg.add_argument("--scope", default=None)
    p_reg.add_argument("--format", choices=["table", "json"], default="table")

    p_rpt = sub.add_parser("report", help="Generate corporate intelligence report in Markdown or JSON")
    p_rpt.add_argument("--type", required=True, choices=list(CORPORATE_REPORT_TEMPLATES.keys()))
    p_rpt.add_argument("--entity", default=None)
    p_rpt.add_argument("--scope", default=None)
    p_rpt.add_argument("--limit", type=int, default=20)
    p_rpt.add_argument("--out", type=Path, default=None)
    p_rpt.add_argument("--format", choices=["table", "json"], default="table")

    p_st = sub.add_parser("status", help="Inspect provider health, BSE 403 block status, and warehouse counts")
    p_st.add_argument("--live-probe", action="store_true")
    p_st.add_argument("--format", choices=["table", "json"], default="table")


def run_corporate_command(args: argparse.Namespace) -> int:
    act = args.corporate_action
    read_only = act in {"entities", "events", "calendar", "actions", "earnings-digest", "event-study", "search", "report", "status"}
    svc = CorporateService(read_only=read_only)

    if act == "init":
        svc.ensure_initialized()
        _emit({"initialized": True, "coverage": svc.coverage_summary()}, args.format)
        return 0
    if act == "entities":
        _emit({"items": svc.list_entities(industry=args.industry)}, args.format)
        return 0
    if act == "sync":
        provs = [p.strip() for p in args.providers.split(",") if p.strip()] if args.providers else None
        if args.entity.lower() == "all":
            res = svc.backfill_all(lookback_months=max(1, args.lookback_days // 30), providers=provs)
        else:
            res = svc.sync_entity(args.entity, providers=provs, lookback_days=args.lookback_days)
        _emit(res, args.format)
        return 0
    if act == "backfill":
        ents = [e.strip() for e in args.entities.split(",") if e.strip()] if args.entities else None
        res = svc.backfill_all(entity_keys=ents, lookback_months=args.lookback_months, annual_report_years=args.annual_report_years)
        _emit(res, args.format)
        return 0
    if act == "events":
        _emit(svc.list_events(entity_key=args.entity, category=args.category, limit=args.limit), args.format)
        return 0
    if act == "calendar":
        _emit(build_earnings_calendar(svc, entity_key=args.entity, upcoming_only=args.upcoming_only, limit=args.limit), args.format)
        return 0
    if act == "actions":
        _emit(svc.get_action_analytics(args.entity), args.format)
        return 0
    if act == "earnings-digest":
        _emit(build_earnings_digest(svc, args.entity, reporting_scope=args.scope), args.format)
        return 0
    if act == "event-study":
        _emit(analyze_entity_event_reactions(svc, args.entity, category=args.category, limit=args.limit), args.format)
        return 0
    if act == "process-docs":
        proc = CorporateDocumentProcessor(svc)
        _emit(proc.process_documents(entity_key=args.entity, limit=args.limit, download_missing=not args.no_download, rebuild_rag=True), args.format)
        return 0
    if act == "process-earnings":
        _emit(
            process_earnings_releases(
                svc,
                entity_key=args.entity,
                download_xbrl=not args.no_download,
                limit=args.limit,
                only_pending=not args.all,
            ),
            args.format,
        )
        return 0
    if act == "search":
        _emit(search_corporate_and_base_rag(args.query, entity_key=args.entity, top_k=args.top_k), args.format)
        return 0
    if act == "import-bse":
        _emit(svc.import_bse_file(args.file, kind=args.kind, default_entity_key=args.default_entity), args.format)
        return 0
    if act == "register-ir":
        _emit(svc.register_manual_ir_document(entity_key=args.entity, file_path=args.file, title=args.title, document_type=args.doc_type, reporting_period=args.period, reporting_scope=args.scope), args.format)
        return 0
    if act == "report":
        rpt = generate_corporate_report(svc, report_type=args.type, entity_key=args.entity, reporting_scope=args.scope, limit=args.limit)
        if args.out:
            args.out.write_text(json.dumps(rpt, indent=2, default=str) if args.format == "json" else rpt["markdown"], encoding="utf-8")
        _emit(rpt, args.format)
        return 0
    if act == "status":
        _emit(
            {
                "providers": [p.model_dump(mode="json") for p in svc.health_status(live_probe=args.live_probe)],
                "coverage": svc.coverage_summary(),
            },
            args.format,
        )
        return 0
    return 1
