"""Command-line runner for Quantour Phase 1 & Phase 2 pipeline.

Usage:
    quantour ingest --industry telecom
    quantour ingest --industry telecom --offline
    quantour quality-report --industry telecom
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import logging
from pathlib import Path
import sys

import pandas as pd

from quantour.analytics.engine import compute_peer_ranking
from quantour.analytics.quality_report import generate_data_quality_report
from quantour.core.database import QuantourDatabase
from quantour.core.ingestion import (
    DocumentDownloader,
    extract_pdf_to_staging,
    write_manifest_files,
)
from quantour.core.normalization import deduplicate_and_reconcile
from quantour.core.sql_queries import DEFAULT_DB_PATH, query_observation_audit
from quantour.core.validation import partition_observations, validate_observations
from quantour.industries.registry import get_adapter
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    benchmark_arpu,
    compute_hhi_concentration,
    decompose_revenue_growth,
)
from quantour.intelligence.insights import generate_telecom_insights

DEFAULT_TABLE_KEYWORDS = [
    "arpu",
    "ebitda",
    "capex",
    "market share",
    "mobile services india",
    "jio platforms",
    "operational highlights",
    "performance at a glance",
    "wireless subscribers",
    "profit & loss",
    "key performance indicators",
]


def _export_processed_csvs(db: QuantourDatabase, processed_dir: Path, industry_id: str) -> None:
    """Export cleaned/valid and quarantined slices to CSV alongside DuckDB."""
    processed_dir.mkdir(parents=True, exist_ok=True)
    valid_df = db.query_df(
        "SELECT * FROM v_valid_observations WHERE industry_id = ? "
        "ORDER BY company_id, reporting_scope, metric_id, period_id",
        [industry_id],
    )
    quarantined_df = db.query_df(
        "SELECT * FROM v_quarantined_observations WHERE industry_id = ? "
        "ORDER BY company_id, reporting_scope, metric_id, period_id",
        [industry_id],
    )
    valid_df.to_csv(processed_dir / f"{industry_id}_cleaned_observations.csv", index=False)
    quarantined_df.to_csv(processed_dir / f"{industry_id}_quarantined_observations.csv", index=False)


def run_quality_report(
    industry_id: str,
    *,
    data_dir: Path = Path("data"),
    docs_dir: Path = Path("docs"),
) -> Path:
    """Regenerate the Markdown Data Quality Report from DuckDB."""
    adapter = get_adapter(industry_id)
    db_path = data_dir / "processed" / "quantour.duckdb"
    return generate_data_quality_report(
        db_path,
        docs_dir / "data_quality_report.md",
        companies=[c.company_id for c in adapter.get_companies()],
        periods=[p.period_id for p in adapter.get_periods()],
        metrics=[m.metric_id for m in adapter.get_metrics()],
    )


def run_ingestion(
    industry_id: str,
    *,
    data_dir: Path = Path("data"),
    docs_dir: Path = Path("docs"),
    offline: bool = False,
    force_download: bool = False,
    force_stage: bool = False,
) -> int:
    """Execute the end-to-end Phase 1 & Phase 2 pipeline for an industry."""
    adapter = get_adapter(industry_id)
    raw_dir = data_dir / "raw"
    staging_dir = data_dir / "staging" / industry_id
    processed_dir = data_dir / "processed"
    db_path = processed_dir / "quantour.duckdb"

    industry = adapter.get_industry()
    companies = adapter.get_companies()
    periods = adapter.get_periods()
    metrics = adapter.get_metrics()
    sources = adapter.get_sources()

    downloader = DocumentDownloader(raw_dir)
    download_records = downloader.download_all(
        sources, force=force_download, offline=offline
    )
    write_manifest_files(sources, download_records, raw_dir)

    for src in sources:
        rec = download_records.get(src.source_id)
        if rec and rec.local_path and rec.download_status in {"downloaded", "cached"}:
            extract_pdf_to_staging(
                rec.local_path,
                src.source_id,
                staging_dir,
                sha256_checksum=rec.sha256_checksum,
                extract_tables=True,
                table_keywords=DEFAULT_TABLE_KEYWORDS,
                force=force_stage,
            )

    raw_observations = adapter.extract_observations(sources, download_records, staging_dir)

    rank_fn = getattr(adapter, "source_rank", None)
    reconciled_obs, quarantined_dups, dedup_issues = deduplicate_and_reconcile(
        raw_observations, source_rank_fn=rank_fn
    )

    scope_groups = adapter.get_scope_groups() if hasattr(adapter, "get_scope_groups") else None
    val_issues = validate_observations(
        reconciled_obs,
        metrics,
        companies=companies,
        periods=periods,
        sources=sources,
        valid_scope_groups=scope_groups,
    )
    valid_obs, flagged_quarantined, missing_obs = partition_observations(
        reconciled_obs, val_issues
    )

    all_issues = dedup_issues + val_issues
    persisted_obs = valid_obs + flagged_quarantined + missing_obs + quarantined_dups

    with QuantourDatabase(db_path) as db:
        db.initialize_schema()
        db.upsert_industries([industry])
        db.upsert_companies(companies)
        db.upsert_periods(periods)
        db.upsert_metrics(metrics)
        db.upsert_sources(sources, download_records)
        db.replace_industry_observations(industry.industry_id, persisted_obs)
        db.replace_validation_issues(all_issues)
        _export_processed_csvs(db, processed_dir, industry.industry_id)

    report_path = run_quality_report(industry_id, data_dir=data_dir, docs_dir=docs_dir)

    severity_counts = Counter(i.severity for i in all_issues)
    val_status_counts = Counter(o.validation_status for o in persisted_obs)
    print(
        f"Quantour pipeline complete for '{industry_id}': "
        f"{len(sources)} sources, {len(persisted_obs)} observations "
        f"(valid={val_status_counts['valid']}, quarantined={val_status_counts['quarantined']}, "
        f"missing={val_status_counts['missing']}), "
        f"validation(ERROR={severity_counts['ERROR']}, WARNING={severity_counts['WARNING']}, INFO={severity_counts['INFO']})."
    )
    print(f"DuckDB database written to {db_path}")
    print(f"Data quality report written to {report_path}")
    return 1 if severity_counts["ERROR"] > 0 else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quantour", description="Quantour Industry Intelligence CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_cmd = subparsers.add_parser("ingest", help="Run ingestion, cleaning, profiling, and validation")
    ingest_cmd.add_argument("--industry", default="telecom", help="Industry adapter ID")
    ingest_cmd.add_argument("--data-dir", default="data", help="Root data directory")
    ingest_cmd.add_argument("--docs-dir", default="docs", help="Documentation output directory")
    ingest_cmd.add_argument("--offline", action="store_true", help="Use cached raw PDFs only")
    ingest_cmd.add_argument("--force-download", action="store_true", help="Re-download PDFs")
    ingest_cmd.add_argument("--force-stage", action="store_true", help="Re-extract staging JSONs")
    ingest_cmd.add_argument("--verbose", action="store_true", help="Enable INFO logging")

    qr_cmd = subparsers.add_parser("quality-report", help="Generate Markdown data quality report from DuckDB")
    qr_cmd.add_argument("--industry", default="telecom", help="Industry adapter ID")
    qr_cmd.add_argument("--data-dir", default="data", help="Root data directory")
    qr_cmd.add_argument("--docs-dir", default="docs", help="Documentation output directory")

    an_cmd = subparsers.add_parser("analyze", help="Run read-only analytical benchmarks and models")
    an_cmd.add_argument("--industry", default="telecom", help="Industry adapter ID")
    an_cmd.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    an_cmd.add_argument("--period", default="2026-Q3", help="Target reporting period for peer snapshot")
    an_cmd.add_argument("--scope-group", default="india_operator_reported",
                        help="Reporting scope group for company analyses. HHI covers the full TRAI wireless market.")
    an_cmd.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    in_cmd = subparsers.add_parser("insights", help="Generate deterministic, evidence-backed insights (read-only)")
    in_cmd.add_argument("--industry", default="telecom", help="Industry adapter ID")
    in_cmd.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    in_cmd.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.command == "ingest":
        return run_ingestion(
            args.industry,
            data_dir=Path(args.data_dir),
            docs_dir=Path(args.docs_dir),
            offline=args.offline,
            force_download=args.force_download,
            force_stage=args.force_stage,
        )
    if args.command == "quality-report":
        out = run_quality_report(
            args.industry,
            data_dir=Path(args.data_dir),
            docs_dir=Path(args.docs_dir),
        )
        print(f"Data quality report written to {out}")
        return 0
    if args.command == "analyze":
        if args.industry != "telecom":
            get_adapter(args.industry)
        db_p = Path(args.db_path)
        arpu = benchmark_arpu(period_id=args.period, scope_group=args.scope_group, db_path=db_p)
        rev_ranks = [
            r.to_dict()
            for r in compute_peer_ranking(
                metric_id="revenue",
                period_id=args.period,
                scope_group=args.scope_group,
                db_path=db_p,
                industry_id=args.industry,
            )
        ]
        hhi = [h.to_dict() for h in compute_hhi_concentration(period_id=args.period, db_path=db_p)]
        capex = [
            c.to_dict() for c in analyze_capex_intensity(
                period_id=args.period, scope_group=args.scope_group, db_path=db_p
            )
        ]
        start_period = "2025-Q2"
        revenues = query_observation_audit(
            db_path=db_p, industry_id=args.industry, metric_id="revenue",
            scope_group=args.scope_group, period_id=[start_period, args.period],
        )
        targets = revenues[["company_id", "reporting_scope"]].drop_duplicates()
        decomp = [
            decompose_revenue_growth(
                company_id=comp,
                reporting_scope=scope,
                scope_group=args.scope_group,
                start_period_id=start_period,
                end_period_id=args.period,
                db_path=db_p,
            ).to_dict()
            for comp, scope in targets.itertuples(index=False, name=None)
        ]
        payload = {
            "industry": args.industry,
            "period": args.period,
            "scope_group": args.scope_group,
            "arpu_benchmark": arpu,
            "revenue_rankings": rev_ranks,
            "hhi_concentration": hhi,
            "capex_intensity": capex,
            "capex_intensity_ok": [c for c in capex if c["status"] == "ok"],
            "revenue_decomposition": decomp,
        }
        if args.format == "json":
            print(json.dumps(payload, indent=2))
        else:
            print(f"Quantour Read-Only Analytics ({args.industry}, period={args.period}, scope_group={args.scope_group})")
            print("\n[Revenue Rankings]")
            for r in rev_ranks:
                print(f"  #{r['rank']} {r['company_id']} ({r['reporting_scope']}): {r['value']:.1f} {r['unit']} (vs mean {r['delta_vs_peer_mean']:+.1f})")
            print("\n[TRAI HHI Concentration (full wireless market)]")
            for h in hhi:
                print(f"  {h['period']}: status={h['status']} HHI=[{h['hhi_lower_bound']}, {h['hhi_upper_bound']}] covered={h['covered_share_sum']}%")
            print(f"\n[Revenue Growth Decomposition {start_period} -> {args.period}]")
            for d in decomp:
                print(f"  {d['company_id']}.{d['reporting_scope']}: status={d['status']} dRep={d['reported_revenue_change']} dMod={d['model_revenue_change']} (Sub={d['subscriber_effect']}, ARPU={d['arpu_effect']}, Inter={d['interaction_effect']})")
        return 0
    if args.command == "insights":
        if args.industry != "telecom":
            get_adapter(args.industry)
        insights = generate_telecom_insights(db_path=Path(args.db_path))
        if args.format == "json":
            print(json.dumps([ins.to_dict() for ins in insights], indent=2))
        else:
            print(f"Generated {len(insights)} deterministic evidence-backed insights for '{args.industry}':\n")
            for idx, ins in enumerate(insights, start=1):
                src_list = sorted({f"{s.source_id}:p.{s.page_number}" for s in ins.sources})
                print(f"{idx}. [{ins.rule_id}] {ins.headline}")
                print(f"   Observation: {ins.business_observation}")
                print(f"   Period: {ins.period_range} | Scope: {ins.reporting_scope} ({ins.scope_group})")
                print(f"   Sources ({len(src_list)}): {', '.join(src_list[:6])}")
                print(f"   Caveat: {ins.non_causal_note}\n")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
