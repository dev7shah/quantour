"""CLI subcommands (`quantour regulatory ...`) for Part 3 Regulatory & Macroeconomic Intelligence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from quantour.regulatory.reports import REGULATORY_REPORT_SPECS, generate_regulatory_report
from quantour.regulatory.service import RegulatoryService


def add_regulatory_command(subparsers: argparse._SubParsersAction[Any]) -> None:
    """Register `quantour regulatory <action>` CLI commands."""
    reg = subparsers.add_parser("regulatory", help="Part 3 Regulatory & Macroeconomic Intelligence (RBI & TRAI)")
    sub = reg.add_subparsers(dest="reg_action", required=True)

    sync_p = sub.add_parser("sync", help="Run incremental acquisition for RBI / TRAI datasets")
    sync_p.add_argument("--categories", nargs="*", default=None, help="Subset of categories (fx, monetary_policy, liquidity, yields, banking_system, sectoral_credit, macro_context, telecom_regulatory)")
    sync_p.add_argument("--no-docs", action="store_true", help="Skip regulatory PDF download & BM25 indexing")
    sync_p.add_argument("--format", choices=["summary", "json"], default="summary")

    bf_p = sub.add_parser("backfill", help="Run multi-year historical backfill across official RBI (>=5y) and TRAI (>=36m) sources")
    bf_p.add_argument("--categories", nargs="*", default=None, help="Subset of categories to backfill")
    bf_p.add_argument("--no-docs", action="store_true", help="Skip regulatory PDF download & BM25 indexing")
    bf_p.add_argument("--format", choices=["summary", "json"], default="summary")

    st_p = sub.add_parser("status", help="Inspect Regulatory DuckDB counts, provider health, and dataset freshness")
    st_p.add_argument("--format", choices=["table", "json"], default="table")

    fx_p = sub.add_parser("fx", help="Show official FBIL/RBI FX reference rate analytics")
    fx_p.add_argument("--series", default="fx_usd_inr_ref")
    fx_p.add_argument("--format", choices=["summary", "json"], default="summary")

    pol_p = sub.add_parser("policy", help="Show RBI Monetary Policy corridor and MPC event timeline")
    pol_p.add_argument("--format", choices=["summary", "json"], default="summary")

    liq_p = sub.add_parser("liquidity", help="Show RBI banking system liquidity and overnight rate spreads")
    liq_p.add_argument("--format", choices=["summary", "json"], default="summary")

    yld_p = sub.add_parser("yields", help="Show RBI G-Sec SGL yield curve, 10Y par yield, and T-Bill cutoffs")
    yld_p.add_argument("--format", choices=["summary", "json"], default="summary")

    bnk_p = sub.add_parser("banking", help="Show SCB banking system deposits, credit, CD ratio, and covered bank comparison")
    bnk_p.add_argument("--format", choices=["summary", "json"], default="summary")

    sec_p = sub.add_parser("sectoral", help="Show sectoral deployment of bank credit breakdown")
    sec_p.add_argument("--format", choices=["summary", "json"], default="summary")

    tel_p = sub.add_parser("telecom", help="Show TRAI monthly subscriber & quarterly QPIR regulatory intelligence")
    tel_p.add_argument("--format", choices=["summary", "json"], default="summary")

    docs_p = sub.add_parser("search-docs", help="Search indexed RBI MPC and TRAI regulatory documents")
    docs_p.add_argument("query", help="Search query")
    docs_p.add_argument("--institution", default=None)
    docs_p.add_argument("--top-k", type=int, default=6)
    docs_p.add_argument("--format", choices=["summary", "json"], default="summary")

    imp_p = sub.add_parser("import", help="Import authorized CSV/JSON regulatory or FBIL reference file")
    imp_p.add_argument("file_path", type=Path)
    imp_p.add_argument("--provider", default="manual_import")
    imp_p.add_argument("--source-url", default="manual://authorized_rbi_fbil_import")
    imp_p.add_argument("--format", choices=["summary", "json"], default="summary")

    rep_p = sub.add_parser("report", help="Generate deterministic regulatory/macro intelligence report")
    rep_p.add_argument("report_type", choices=sorted(REGULATORY_REPORT_SPECS))
    rep_p.add_argument("--output", type=Path, default=None, help="Optional Markdown output path")
    rep_p.add_argument("--format", choices=["markdown", "json"], default="markdown")


def run_regulatory_command(args: argparse.Namespace) -> int:
    action = args.reg_action
    read_only = action not in {"sync", "backfill", "import"}
    svc = RegulatoryService(read_only=read_only)

    if action in {"sync", "backfill"}:
        out = svc.sync(
            categories=args.categories,
            mode="backfill" if action == "backfill" else "incremental",
            process_docs=not args.no_docs,
        )
        if args.format == "json":
            print(json.dumps(out, indent=2, default=str))
        else:
            cnt = out["coverage"]["counts"]
            print(
                f"Regulatory {action} complete: {cnt['observations_total']} observations "
                f"({cnt['observations_valid']} valid, {cnt['observations_quarantined']} quarantined), "
                f"{cnt['policy_events']} policy events, {cnt['documents']} docs."
            )
            for r in out["runs"]:
                print(f"  - {r['provider_id']}/{r['category']}: {r['status']} (+{r['observations_upserted']} obs)")
        return 0

    if action == "status":
        cov = svc.store.coverage_summary()
        fresh = [f.model_dump(mode="json") for f in svc.get_freshness()]
        health = [h.model_dump(mode="json") for h in svc.get_provider_health()]
        payload = {"coverage": cov, "freshness": fresh, "provider_health": health}
        if args.format == "json":
            print(json.dumps(payload, indent=2, default=str))
        else:
            cnt = cov["counts"]
            print(f"Regulatory DuckDB ({cov['db_path']}) | Series={cnt['series_registered']} | Obs={cnt['observations_total']} | Events={cnt['policy_events']} | Docs={cnt['documents']}")
            for f in fresh:
                print(f"  {f['category']:20s} | {f['freshness_state']:28s} | latest={f['latest_observation_date']} | obs={f['observation_count']}")
        return 0

    if action == "import":
        res = svc.import_manual(file_path=args.file_path, source_url=args.source_url, provider_id=args.provider)
        print(json.dumps(res, indent=2, default=str))
        return 0

    if action == "report":
        rep = generate_regulatory_report(svc, args.report_type, format=args.format)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rep["markdown"], encoding="utf-8")
        if args.format == "json":
            print(json.dumps(rep, indent=2, default=str))
        else:
            print(rep["markdown"])
        return 0

    dispatch = {
        "fx": lambda: svc.get_fx_analytics(series_id=getattr(args, "series", "fx_usd_inr_ref")),
        "policy": svc.get_monetary_policy_analytics,
        "liquidity": svc.get_liquidity_analytics,
        "yields": svc.get_yield_analytics,
        "banking": svc.get_banking_system_analytics,
        "sectoral": svc.get_sectoral_credit_analytics,
        "telecom": svc.get_telecom_regulatory_analytics,
        "search-docs": lambda: svc.search_documents(args.query, institution=args.institution, top_k=args.top_k),
    }
    data = dispatch[action]()
    print(json.dumps(data, indent=2, default=str))
    return 0
