"""CLI commands for universal ingestion staging, reconciliation, approval, and promotion."""

from __future__ import annotations

import argparse
import dataclasses
from datetime import date
import json
import os
from pathlib import Path
import sys
from typing import Any

from quantour.ingestion.licensing import (
    audit_repository_licensing,
    build_public_deployment_bundle,
    build_public_snapshot,
    serialize_audit_report,
)
from quantour.ingestion.promotion import (
    approve_observations,
    promote_observations,
    recover_pending_promotions,
    reject_observations,
)
from quantour.ingestion.reconciler import reconcile_staged_observations
from quantour.ingestion.registry import load_ingestion_registry
from quantour.ingestion.staging import DEFAULT_LEDGER_PATH, IngestionLedger, stage_provider_acquisition
from quantour.providers.cache import ProviderCache, ProviderError
from quantour.providers.edgar import EdgarProvider
from quantour.providers.nse import NseXbrlProvider
from quantour.providers.yahoo import YahooFinanceProvider

INGESTION_COMMANDS = {
    "stage-provider",
    "reconcile-staged",
    "pending-observations",
    "approve-observations",
    "reject-observations",
    "promote-observations",
    "recover-promotions",
    "build-public-snapshot",
    "build-public-bundle",
    "ingestion-status",
    "audit-licensing",
}


def _emit(payload: Any, fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(payload, indent=2, default=str))
    elif isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(v, (list, tuple)) and len(v) > 8:
                print(f"{k}: [{len(v)} items; pass --format json for full details]")
            else:
                print(f"{k}: {v}")
    else:
        print(payload)


def add_ingestion_commands(subparsers: argparse._SubParsersAction) -> None:
    """Register Phase 9.6 universal ingestion, reconciliation, and licensing CLI commands."""
    st = subparsers.add_parser(
        "stage-provider",
        help="Stage, normalise, and validate provider facts incrementally (never writes warehouse)",
    )
    st.add_argument("--provider", required=True, choices=["edgar", "nse", "yahoo"], help="Provider adapter name")
    st.add_argument("--company", required=True, help="Configured company_id, ticker, or CIK (e.g. aapl, hdfc)")
    st.add_argument("--dataset", help="Dataset identifier (EDGAR facts or Yahoo income, balance, cashflow)")
    st.add_argument("--concept", default=None, help="Optional concept/XBRL tag filter")
    catalog = st.add_mutually_exclusive_group()
    catalog.add_argument("--catalog", type=Path, help="Local catalog CSV for NSE discovery")
    catalog.add_argument("--authorized-catalog-url", help="Authorized HTTPS NSE-format CSV delivery feed")
    st.add_argument("--filing-xml", default=None, help="Specific XBRL XML path for NSE facts extraction")
    st.add_argument("--period-end", type=date.fromisoformat, help="Reporting date of the NSE filing")
    st.add_argument("--scope", choices=["standalone", "consolidated"], help="Accounting scope of the NSE filing")
    st.add_argument("--filing-url", help="Select an NSE filing revision by its catalog URL")
    st.add_argument("--since", type=date.fromisoformat, help="Optional YYYY-MM-DD lower bound on fact period end")
    access = st.add_mutually_exclusive_group()
    access.add_argument("--offline", action="store_true", help="Replay strictly from local provider_cache")
    access.add_argument("--refresh", action="store_true", help="Check the source for a new snapshot")
    st.add_argument("--cache-dir", default="data/provider_cache", help="Provider cache directory")
    st.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH), help="Staging ledger SQLite path")
    st.add_argument("--company-registry", default=None, help="Optional custom company_registry.yaml path")
    st.add_argument("--mapping-registry", default=None, help="Optional custom metric_mappings.yaml path")
    st.add_argument("--dry-run", action="store_true", help="Preview normalisation and validation without writing staging")
    st.add_argument("--format", choices=["table", "json"], default="table")

    rec = subparsers.add_parser(
        "reconcile-staged",
        help="Reconcile staged valid candidates across sources and warehouse baselines",
    )
    rec.add_argument("--company", default=None, help="Optional company_id filter")
    rec.add_argument("--target-db", default=None, help="Optional warehouse DuckDB path to compare baselines against")
    rec.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH), help="Staging ledger SQLite path")
    rec.add_argument("--company-registry", default=None)
    rec.add_argument("--mapping-registry", default=None)
    rec.add_argument("--allow-internal-restricted", action="store_true", help="Allow internal non-Yahoo exchange filings")
    rec.add_argument("--dry-run", action="store_true")
    rec.add_argument("--format", choices=["table", "json"], default="table")

    pend = subparsers.add_parser(
        "pending-observations",
        help="Inspect staged, reconciled, blocked, or approval-pending observations",
    )
    pend.add_argument("--company", default=None)
    pend.add_argument("--approval-status", default=None, choices=["pending", "approved", "rejected", "not_eligible"])
    pend.add_argument("--limit", type=int, default=20)
    pend.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    pend.add_argument("--format", choices=["table", "json"], default="table")

    app = subparsers.add_parser(
        "approve-observations",
        help="Explicitly authorize reconciled staged observations prior to promotion",
    )
    app.add_argument("--company", default=None)
    app.add_argument("--approver", required=True, help="Reviewer / operator identifier")
    app.add_argument("--note", default="Approved after reconciliation")
    app.add_argument("--staged-id", action="append", default=None)
    app.add_argument("--allow-restatement", action="store_true")
    app.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    app.add_argument("--format", choices=["table", "json"], default="table")

    rej = subparsers.add_parser("reject-observations", help="Reject staged observations with reason")
    rej.add_argument("--company", default=None)
    rej.add_argument("--reviewer", required=True)
    rej.add_argument("--reason", required=True)
    rej.add_argument("--staged-id", action="append", default=None)
    rej.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    rej.add_argument("--format", choices=["table", "json"], default="table")

    promo = subparsers.add_parser(
        "promote-observations",
        help="Transactionally & idempotently promote ONLY approved observations into target DuckDB",
    )
    promo.add_argument("--target-db", required=True, help="Target analytical DuckDB file path")
    promo.add_argument("--company", default=None)
    promo.add_argument("--operator", default="quantour_cli")
    promo.add_argument("--allow-restatement", action="store_true")
    promo.add_argument("--dry-run", action="store_true", help="Preview warehouse diff without mutating DuckDB")
    promo.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    promo.add_argument("--company-registry", default=None)
    promo.add_argument("--mapping-registry", default=None)
    promo.add_argument("--format", choices=["table", "json"], default="table")

    st_cmd = subparsers.add_parser("ingestion-status", help="Inspect snapshots, staging counts, and promotion audit history")
    st_cmd.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    st_cmd.add_argument("--format", choices=["table", "json"], default="table")

    lic = subparsers.add_parser("audit-licensing", help="Audit repository data artifacts and cache exclusion rules")
    lic.add_argument("--repo-root", default=".")
    lic.add_argument("--format", choices=["table", "json"], default="table")

    recov = subparsers.add_parser("recover-promotions", help="Recover interrupted post-commit warehouse promotions into SQLite ledger")
    recov.add_argument("--target-db", default=None)
    recov.add_argument("--ledger-db", default=str(DEFAULT_LEDGER_PATH))
    recov.add_argument("--format", choices=["table", "json"], default="table")

    pub = subparsers.add_parser(
        "build-public-snapshot",
        help="Build fail-closed public DuckDB snapshot containing only rows with verified redistribution rights",
    )
    pub.add_argument("--source-db", required=True)
    pub.add_argument("--output-db", required=True)
    pub.add_argument("--manifest", default=None)
    pub.add_argument(
        "--policy",
        choices=["owner_full_data", "strict_licensing"],
        default=None,
        help="Deployment policy (defaults to QUANTOUR_DEPLOYMENT_POLICY or owner_full_data).",
    )
    pub.add_argument("--fail-if-empty", action="store_true")
    pub.add_argument("--format", choices=["table", "json"], default="table")

    bnd = subparsers.add_parser(
        "build-public-bundle",
        help="Build public deployment bundle across DuckDB, BM25 RAG index, Part 3 regulatory cache, RBI workbooks, reports, eval, and static fallback",
    )
    bnd.add_argument("--source-db", required=True)
    bnd.add_argument("--output-dir", required=True)
    bnd.add_argument("--regulatory-db", default="data/provider_cache/regulatory_intelligence.duckdb")
    bnd.add_argument("--regulatory-rag-dir", default="data/rag/regulatory_index")
    bnd.add_argument("--corporate-db", default="data/provider_cache/corporate_intelligence.duckdb")
    bnd.add_argument("--static-overview-out", default=None)
    bnd.add_argument(
        "--policy",
        choices=["owner_full_data", "strict_licensing"],
        default=None,
        help="Deployment policy (defaults to QUANTOUR_DEPLOYMENT_POLICY or owner_full_data).",
    )
    bnd.add_argument("--synthetic-demo-if-empty", action="store_true")
    bnd.add_argument("--fail-if-empty", action="store_true")
    bnd.add_argument("--format", choices=["table", "json"], default="table")


def _load_reg(args: argparse.Namespace):
    kwargs: dict[str, Path] = {}
    if getattr(args, "company_registry", None):
        kwargs["company_registry_path"] = Path(args.company_registry)
    if getattr(args, "mapping_registry", None):
        kwargs["metric_mappings_path"] = Path(args.mapping_registry)
    return load_ingestion_registry(**kwargs)


def handle_ingestion_command(args: argparse.Namespace) -> int:
    try:
        return _run_ingestion_command(args)
    except (ProviderError, KeyError, ValueError, OSError) as exc:
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        return 1


def _run_ingestion_command(args: argparse.Namespace) -> int:
    cmd = args.command
    if cmd == "stage-provider":
        registry = _load_reg(args)
        company_cfg = registry.get_company(args.company)
        if args.provider not in company_cfg.supported_providers:
            raise ValueError(f"{args.provider} is not configured for {company_cfg.company_id}.")
        cache = ProviderCache(Path(args.cache_dir))
        options = {"offline": args.offline, "refresh": args.refresh}
        catalog_artifacts = ()

        if args.provider == "edgar":
            if not company_cfg.cik:
                raise ValueError(f"Company {company_cfg.company_id!r} has no configured SEC CIK.")
            if args.dataset not in {None, "facts"}:
                raise ValueError("EDGAR staging accepts Company Facts. Use acquire for Submissions.")
            prov = EdgarProvider(cache, user_agent=os.environ.get("QUANTOUR_SEC_USER_AGENT"))
            acq = prov.facts(company_cfg.cik, concept=args.concept, **options)
            source_key = f"edgar:{company_cfg.company_id}:facts:{args.concept or 'all'}"
        elif args.provider == "nse":
            prov = NseXbrlProvider(cache)
            catalog = args.authorized_catalog_url or args.catalog or Path("data/raw/source_manifest.csv")
            symbol = company_cfg.ticker if args.authorized_catalog_url else company_cfg.company_id
            cat = prov.discover(catalog, symbol, start=args.period_end, end=args.period_end, **options)
            if not cat.records and symbol != company_cfg.ticker:
                cat = prov.discover(catalog, company_cfg.ticker, start=args.period_end, end=args.period_end,
                                    offline=args.offline)
            catalog_artifacts = cat.artifacts
            xml_path = Path(args.filing_xml) if args.filing_xml else None
            matches = [row for row in cat.records
                       if (not args.scope or row["scope"] == args.scope)
                       and (not args.filing_url or row["filing_url"] == args.filing_url)]
            if xml_path is not None and len(matches) > 1:
                matches = [row for row in matches if row.get("local_path")
                           and Path(row["local_path"]).name == xml_path.name]
            if len(matches) != 1:
                raise ValueError(f"Found {len(matches)} matching NSE filings. Select one with --period-end, --scope or --filing-url.")
            filing = matches[0]
            if xml_path is None and filing.get("local_path") and not args.authorized_catalog_url:
                xml_path = Path(filing["local_path"])
            if xml_path is None:
                raise ValueError("Supply --filing-xml with a locally obtained copy of the selected NSE filing.")
            acq = prov.facts(filing, path=xml_path, concept=args.concept, **options)
            source_key = f"nse:{company_cfg.company_id}:{filing['filing_url']}"
        else:
            prov = YahooFinanceProvider(cache)
            dataset = args.dataset or "income"
            if dataset not in {"income", "balance", "cashflow"}:
                raise ValueError("Yahoo staging accepts income, balance or cashflow. Use acquire for market data.")
            ticker = company_cfg.ticker
            if company_cfg.exchange == "NSE" and "." not in ticker:
                ticker += ".NS"
            acq = prov.acquire(ticker, dataset, **options)
            source_key = f"yahoo:{company_cfg.company_id}:{dataset}"

        res = stage_provider_acquisition(
            IngestionLedger(Path(args.ledger_db)),
            acq,
            registry,
            company_identifier=company_cfg.company_id,
            source_key=source_key,
            since_period_end=args.since.isoformat() if args.since else None,
            dry_run=args.dry_run,
        )
        payload = dataclasses.asdict(res)
        payload["cache_status"] = [artifact.cache_status for artifact in (*catalog_artifacts, *acq.artifacts)]
        payload["warnings"] = [artifact.warning for artifact in (*catalog_artifacts, *acq.artifacts) if artifact.warning]
        _emit(payload, args.format)
        return 0

    if cmd == "reconcile-staged":
        registry = _load_reg(args)
        ledger = IngestionLedger(Path(args.ledger_db))
        target_p = Path(args.target_db) if args.target_db else None
        res = reconcile_staged_observations(
            ledger,
            registry,
            company_id=args.company,
            target_db_path=target_p,
            allow_restricted_internal=args.allow_internal_restricted,
            dry_run=args.dry_run,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    if cmd == "pending-observations":
        ledger = IngestionLedger(Path(args.ledger_db))
        rows = ledger.fetch_observations(company_id=args.company, approval_status=args.approval_status)
        if args.format == "json":
            _emit(rows[: args.limit], "json")
        else:
            print(f"Found {len(rows)} matching staged observation(s); showing up to {args.limit}:")
            for r in rows[: args.limit]:
                print(
                    f"  {r['staged_id']} | {r['company_id']} {r['period_id']} {r['metric_id']} "
                    f"[{r['reporting_scope']}] val={r['canonical_value']} {r['canonical_unit']} "
                    f"norm={r['normalisation_status']} val={r['validation_status']} "
                    f"rec={r['reconciliation_status']} app={r['approval_status']} promo={r['promotion_status']}"
                )
        return 0

    if cmd == "approve-observations":
        ledger = IngestionLedger(Path(args.ledger_db))
        res = approve_observations(
            ledger,
            company_id=args.company,
            staged_ids=args.staged_id,
            approver=args.approver,
            note=args.note,
            allow_restatement=args.allow_restatement,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    if cmd == "reject-observations":
        ledger = IngestionLedger(Path(args.ledger_db))
        res = reject_observations(
            ledger,
            company_id=args.company,
            staged_ids=args.staged_id,
            reviewer=args.reviewer,
            reason=args.reason,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    if cmd == "promote-observations":
        registry = _load_reg(args)
        ledger = IngestionLedger(Path(args.ledger_db))
        res = promote_observations(
            ledger,
            registry,
            target_db_path=Path(args.target_db),
            company_id=args.company,
            dry_run=args.dry_run,
            operator=args.operator,
            allow_restatement=args.allow_restatement,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    if cmd == "ingestion-status":
        ledger = IngestionLedger(Path(args.ledger_db))
        _emit(ledger.fetch_status_summary(), args.format)
        return 0

    if cmd == "audit-licensing":
        report = audit_repository_licensing(Path(args.repo_root))
        _emit(serialize_audit_report(report), args.format)
        return 0

    if cmd == "recover-promotions":
        ledger = IngestionLedger(Path(args.ledger_db))
        res = recover_pending_promotions(
            ledger, target_db_path=Path(args.target_db) if args.target_db else None
        )
        _emit({"recovered": res, "count": len(res)}, args.format)
        return 0

    if cmd == "build-public-snapshot":
        res = build_public_snapshot(
            Path(args.source_db),
            Path(args.output_db),
            manifest_path=Path(args.manifest) if args.manifest else None,
            fail_if_empty=args.fail_if_empty,
            deployment_policy=args.policy,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    if cmd == "build-public-bundle":
        res = build_public_deployment_bundle(
            Path(args.source_db),
            Path(args.output_dir),
            source_regulatory_db_path=Path(args.regulatory_db) if args.regulatory_db else None,
            source_regulatory_rag_dir=Path(args.regulatory_rag_dir) if args.regulatory_rag_dir else None,
            source_corporate_db_path=Path(args.corporate_db) if args.corporate_db else None,
            static_overview_out=Path(args.static_overview_out) if args.static_overview_out else None,
            include_synthetic_demo_if_empty=args.synthetic_demo_if_empty,
            fail_if_empty=args.fail_if_empty,
            deployment_policy=args.policy,
        )
        _emit(dataclasses.asdict(res), args.format)
        return 0

    raise ValueError(f"Unknown ingestion command: {cmd}")
