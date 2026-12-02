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

    rag_build = subparsers.add_parser("build-rag-index", help="Run offline PDF processing, chunking, embeddings, and FAISS/BM25 index build")
    rag_build.add_argument("--industry", default="telecom", help="Industry adapter ID")
    rag_build.add_argument("--data-dir", default="data", help="Root data directory")
    rag_build.add_argument("--model-id", default="BAAI/bge-small-en-v1.5", help="Sentence Transformers model identifier")
    rag_build.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"], help="Embedding device")
    rag_build.add_argument("--batch-size", type=int, default=32, help="Batch size for embedding generation")
    rag_build.add_argument("--bm25-only", action="store_true", help="Build lexical BM25 index without dense vector embeddings")
    rag_build.add_argument("--force", action="store_true", help="Reprocess PDFs even when checksum cache matches")
    rag_build.add_argument("--verbose", action="store_true", help="Enable INFO logging")

    rag_st = subparsers.add_parser("rag-status", help="Inspect persisted RAG index manifest, checksums, and dataset compatibility")
    rag_st.add_argument("--data-dir", default="data", help="Root data directory")
    rag_st.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    rag_st.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    rag_ev = subparsers.add_parser("rag-eval", help="Run preliminary retrieval evaluation comparing BM25, Vector, and Hybrid RRF")
    rag_ev.add_argument("--data-dir", default="data", help="Root data directory")
    rag_ev.add_argument("--top-k", type=int, default=5, help="Cutoff K for Recall@K / Precision@K / MRR")
    rag_ev.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    b_bench = subparsers.add_parser("build-benchmark", help="Build and validate the Phase 7 golden benchmark dataset against DuckDB & RAG chunks")
    b_bench.add_argument("--output", default="tests/data/golden_benchmark_v1.json", help="Output JSON path")
    b_bench.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    b_bench.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    eval_cmd = subparsers.add_parser("evaluate", help="Run Phase 7 AI comparative evaluation suite and persist sanitized results")
    eval_cmd.add_argument("--benchmark", default="tests/data/golden_benchmark_v1.json", help="Golden benchmark JSON path")
    eval_cmd.add_argument("--output", default="data/evaluation/phase7_benchmark_results.json", help="Persisted results artifact path")
    eval_cmd.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    eval_cmd.add_argument("--split", choices=["all", "dev", "heldout"], default="all", help="Benchmark split filter")
    eval_cmd.add_argument("--systems", nargs="*", default=None, help="Optional subset of system IDs to evaluate")
    eval_cmd.add_argument("--device", default="cpu", choices=["auto", "cpu", "cuda"], help="Embedding device for RAG systems")
    eval_cmd.add_argument("--no-judge", action="store_true", help="Skip optional supplementary LLM-as-a-Judge pass")
    eval_cmd.add_argument("--include-live-llm", action="store_true", help="Allow live external Gemini/Groq calls when credentials are set")
    eval_cmd.add_argument("--format", choices=["table", "json"], default="table", help="Output format")

    gen_rep = subparsers.add_parser("generate-report", help="Generate and verify a Phase 8 automated research briefing")
    gen_rep.add_argument("--industry", default="telecom", help="Industry adapter ID")
    gen_rep.add_argument(
        "--type",
        dest="report_type",
        default="quarterly_industry_benchmark",
        choices=[
            "quarterly_industry_benchmark",
            "company_intelligence_briefing",
            "competitive_benchmarking_report",
            "data_integrity_coverage_report",
        ],
        help="Report template type",
    )
    gen_rep.add_argument("--companies", nargs="*", default=None, help="Target company IDs (default per template)")
    gen_rep.add_argument("--period", default="2026-Q3", help="Target reporting period ID")
    gen_rep.add_argument("--comparison-period", default="2026-Q2", help="Baseline comparison period ID")
    gen_rep.add_argument("--scope-group", default="india_operator_reported", help="Primary reporting scope_group")
    gen_rep.add_argument("--depth", choices=["executive", "standard", "deep_dive"], default="standard", help="Research depth")
    gen_rep.add_argument("--synthesis-mode", choices=["deterministic", "ai_assisted"], default="deterministic", help="Synthesis mode")
    gen_rep.add_argument("--no-rag", action="store_true", help="Skip RAG qualitative evidence retrieval")
    gen_rep.add_argument(
        "--retrieval-mode",
        choices=["auto", "hybrid", "bm25_only"],
        default="auto",
        help="RAG retrieval backend mode",
    )
    gen_rep.add_argument("--device", default="cpu", choices=["auto", "cpu", "cuda"], help="Embedding device for RAG")
    gen_rep.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to read-only DuckDB database")
    gen_rep.add_argument("--data-dir", default="data", help="Root data directory")
    gen_rep.add_argument("--json-out", default=None, help="Output JSON artifact path")
    gen_rep.add_argument("--markdown-out", default=None, help="Output Markdown export path")
    gen_rep.add_argument("--html-out", default=None, help="Output standalone HTML export path")
    gen_rep.add_argument("--csv-dir", default=None, help="Output directory for supporting table CSV files")
    gen_rep.add_argument("--format", choices=["summary", "json"], default="summary", help="Stdout format")

    val_rep = subparsers.add_parser("validate-report", help="Run independent claim, unit, scope, and citation audit on a saved report JSON")
    val_rep.add_argument("artifact_json", help="Path to saved ReportArtifact JSON file")
    val_rep.add_argument("--format", choices=["summary", "json"], default="summary", help="Stdout format")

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
    if args.command == "build-rag-index":
        from quantour.rag.chunker import ChunkerConfig, chunk_documents
        from quantour.rag.document_processor import process_corpus
        from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider, embed_chunks_incremental
        from quantour.rag.index_store import build_and_save_index

        root = Path(args.data_dir)
        docs, report = process_corpus(
            industry_id=args.industry,
            raw_dir=root / "raw",
            staging_dir=root / "staging",
            processed_dir=root / "rag" / "processed",
            force=args.force,
        )
        cfg = ChunkerConfig()
        chunks = chunk_documents(docs, config=cfg)
        vectors = None
        provider = None
        emb_stats: dict[str, object] = {"mode": "bm25_only"}
        if not args.bm25_only:
            provider = build_embedding_provider(
                EmbeddingConfig(
                    backend="sentence_transformers",
                    model_id=args.model_id,
                    device=args.device,
                    batch_size=args.batch_size,
                )
            )
            slug = args.model_id.lower().replace("/", "_").replace("-", "_").replace(".", "_")
            vectors, emb_stats = embed_chunks_incremental(
                chunks, provider, root / "rag" / "cache" / slug
            )
        loaded = build_and_save_index(
            root / "rag" / "index",
            chunks,
            vectors=vectors,
            provider=provider,
            chunking_config=cfg,
            inaccessible_sources=report.inaccessible_source_ids,
            db_path=root / "processed" / "quantour.duckdb",
        )
        print(
            f"RAG index built at {root / 'rag' / 'index'}: "
            f"version={loaded.manifest.index_version}, chunks={loaded.manifest.chunk_count}, "
            f"sources={loaded.manifest.source_count}, inaccessible={loaded.manifest.inaccessible_sources}, "
            f"vector_ready={loaded.vector_ready}, emb_stats={emb_stats}"
        )
        return 0
    if args.command == "rag-status":
        from quantour.rag.index_store import check_compatibility

        root = Path(args.data_dir)
        compat = check_compatibility(root / "rag" / "index", db_path=Path(args.db_path))
        if args.format == "json":
            print(compat.model_dump_json(indent=2))
        else:
            print(
                f"RAG Index Status: compatible={compat.compatible} exists={compat.index_exists} "
                f"checksum={compat.checksum_verified} vector={compat.vector_index_ready} bm25={compat.bm25_ready}"
            )
            print(
                f"  index_version={compat.index_version} dataset_match={compat.dataset_version_match} "
                f"(index={compat.index_dataset_version}, live={compat.live_dataset_version}) model={compat.embedding_model_id}"
            )
            if compat.warnings:
                print(f"  warnings={compat.warnings}")
            if compat.errors:
                print(f"  errors={compat.errors}")
        return 0 if compat.compatible else 1
    if args.command == "rag-eval":
        from quantour.rag.evaluation import run_retrieval_evaluation

        root = Path(args.data_dir)
        report = run_retrieval_evaluation(
            index_dir=root / "rag" / "index",
            db_path=root / "processed" / "quantour.duckdb",
            top_k=args.top_k,
        )
        if args.format == "json":
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(f"Quantour Phase 6 Retrieval Evaluation ({report.total_queries} queries, top_k={report.top_k})")
            for mode_name, summary in report.mode_metrics.items():
                print(
                    f"  {mode_name:12s} | Recall@{report.top_k}={summary['recall_at_k']:.3f} | "
                    f"Precision@{report.top_k}={summary['precision_at_k']:.3f} | MRR={summary['mrr']:.3f} | "
                    f"Abstention={summary['abstention_accuracy']:.3f} | MeanMs={summary['mean_latency_ms']:.2f}"
                )
        return 0
    if args.command == "build-benchmark":
        from quantour.evaluation.benchmark_builder import build_and_verify_golden_benchmark

        ds = build_and_verify_golden_benchmark(
            output_path=Path(args.output),
            db_path=Path(args.db_path),
        )
        if args.format == "json":
            print(ds.model_dump_json(indent=2))
        else:
            print(
                f"Built & verified Golden Benchmark v{ds.benchmark_version}: "
                f"total={ds.total_cases} splits={ds.split_counts} leakage_disjoint={ds.leakage_groups_disjoint} -> {args.output}"
            )
        return 0
    if args.command == "evaluate":
        from quantour.evaluation.runner import run_phase7_evaluation

        bundle = run_phase7_evaluation(
            benchmark_path=Path(args.benchmark),
            output_path=Path(args.output),
            db_path=Path(args.db_path),
            systems=args.systems,
            split=args.split,
            include_judge=not args.no_judge,
            include_live_llm=args.include_live_llm,
            embedding_device=args.device,
        )
        if args.format == "json":
            print(bundle.model_dump_json(indent=2))
        else:
            print(
                f"Quantour Phase 7 Experiment {bundle.experiment_id} ({bundle.total_benchmark_cases} cases, split={bundle.split_filter})"
            )
            for run in bundle.runs:
                print(
                    f"  {run.system_id:20s} | Pass={run.overall_pass_rate:.3f} "
                    f"(dev={run.dev_pass_rate if run.dev_pass_rate is not None else '-'}, "
                    f"ho={run.heldout_pass_rate if run.heldout_pass_rate is not None else '-'}) | "
                    f"Num={run.numerical_correctness if run.numerical_correctness is not None else '-'} | "
                    f"F1={run.confusion_matrix.f1_score:.3f} | MeanMs={run.latency_stats_ms.get('mean_ms', 0):.2f} | "
                    f"[{run.provider_kind}]"
                )
            print(f"Failure records: {len(bundle.failures)} | Judge sample: {len(bundle.judge_sample)} | Written: {args.output}")
        return 0
    if args.command == "generate-report":
        from quantour.reports import (
            ReportConfig,
            generate_research_report,
            get_report_template,
            write_report_exports,
        )

        tmpl = get_report_template(args.report_type)
        root = Path(args.data_dir)
        cfg = ReportConfig(
            industry_id=args.industry,
            report_type=args.report_type,
            company_ids=args.companies if args.companies else list(tmpl.default_companies),
            reporting_period=args.period,
            comparison_period=args.comparison_period,
            reporting_scope=args.scope_group,
            research_depth=args.depth,
            synthesis_mode=args.synthesis_mode,
            include_rag_evidence=not args.no_rag,
        )
        artifact = generate_research_report(
            cfg,
            db_path=Path(args.db_path),
            rag_index_dir=root / "rag" / "index",
            rag_processed_dir=root / "rag" / "processed",
            rag_retrieval_mode=args.retrieval_mode,
            rag_embedding_device=args.device,
        )
        written = write_report_exports(
            artifact,
            json_path=args.json_out,
            markdown_path=args.markdown_out,
            html_path=args.html_out,
            csv_dir=args.csv_dir,
        )
        if args.format == "json":
            print(artifact.model_dump_json(indent=2))
        else:
            val = artifact.validation
            print(
                f"Quantour Phase 8 Report {artifact.report_id} ({artifact.report_type}, {artifact.config.reporting_period})\n"
                f"  Title: {artifact.report_title}\n"
                f"  Validation: passed={val.validation_passed} state={val.review_state} "
                f"claims={val.verified_claims_count}/{val.total_claims_checked} "
                f"numeric={val.numeric_checks_passed}/{val.numeric_checks_total} "
                f"citations={val.citation_checks_valid}/{val.citation_checks_total}\n"
                f"  Material Changes: {len(artifact.material_changes)} | Sections: {len(artifact.sections)} | "
                f"Sources: {len(artifact.source_references)} | Hash: {artifact.content_sha256[:16]}"
            )
            if written:
                print(f"  Written: {written}")
        return 0 if artifact.validation.validation_passed else 1
    if args.command == "validate-report":
        from quantour.reports import ReportArtifact, verify_report_artifact

        raw_path = Path(args.artifact_json)
        art = ReportArtifact.model_validate_json(raw_path.read_text(encoding="utf-8"))
        audited = verify_report_artifact(art)
        if args.format == "json":
            print(audited.validation.model_dump_json(indent=2))
        else:
            v = audited.validation
            print(
                f"Validation for {audited.report_id}: passed={v.validation_passed} state={v.review_state} "
                f"claims={v.verified_claims_count}/{v.total_claims_checked} findings={len(v.findings)}"
            )
            for f in v.findings:
                print(f"  - [{f.severity}] {f.code} ({f.section_key}): {f.message}")
        return 0 if audited.validation.validation_passed else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
