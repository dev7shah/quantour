"""Unified Quantour CLI subcommands for sync, backfill, scheduler, providers, data, documents, jobs, briefings, and doctor."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from quantour.ops.briefings import (
    generate_unified_briefing,
    list_all_briefing_templates,
    render_briefing_html,
    render_briefing_markdown,
)
from quantour.ops.config import OpsProfileName, load_ops_config, write_default_ops_config
from quantour.ops.doctor import run_system_doctor
from quantour.ops.etl import approve_or_reject_review_items, get_pending_review_queue, process_pending_documents_unified
from quantour.ops.freshness import compute_unified_freshness
from quantour.ops.jobs import OpsStore
from quantour.ops.maintenance import (
    create_verified_backup,
    initialize_local_workspace,
    inspect_storage_usage,
    run_retention_maintenance,
    verify_backup,
)
from quantour.ops.registry import build_provider_catalog
from quantour.ops.scheduler import QuantourScheduler, read_scheduler_status, stop_background_scheduler
from quantour.ops.versioning import compute_dataset_versions, publish_aggregate_manifest


def _print_out(payload: Any, *, fmt: str = "json") -> None:
    if fmt == "json":
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        return
    if isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(v, (dict, list)):
                print(f"{k}: {json.dumps(v, ensure_ascii=False, default=str)[:300]}")
            else:
                print(f"{k}: {v}")
    elif isinstance(payload, list):
        for row in payload:
            print(json.dumps(row, ensure_ascii=False, default=str))
    else:
        print(payload)


def add_ops_commands(subparsers: argparse._SubParsersAction[Any]) -> None:
    """Register unified Part 4 operational CLI commands without duplicating legacy subcommands."""

    # 1. quantour sync
    p_sync = subparsers.add_parser("sync", help="Run incremental synchronization across providers or one domain")
    p_sync.add_argument("--all", action="store_true", help="Synchronize all enabled categories cleanly")
    p_sync.add_argument("--category", choices=["all", "market", "corporate", "fundamentals", "regulatory", "documents"], default="all")
    p_sync.add_argument("--provider", default=None, help="Filter by specific provider ID (e.g., rbi, trai, nse_corporate, sec_edgar)")
    p_sync.add_argument("--company", default=None, help="Filter corporate/fundamentals discovery by entity/company ID")
    p_sync.add_argument("--profile", choices=["full", "lightweight", "market_only", "corporate_only", "regulatory_only", "offline"], default=None)
    p_sync.add_argument("--dry-run", action="store_true", help="Plan sync jobs without mutating queue or writing network data")
    p_sync.add_argument("--format", choices=["table", "json"], default="json")

    # 2. quantour backfill
    p_bf = subparsers.add_parser("backfill", help="Run resumable low-priority historical backfill jobs")
    p_bf.add_argument("--category", required=True, choices=["market", "corporate", "fundamentals", "fx", "telecom-subscribers", "trai", "banking", "regulatory"])
    p_bf.add_argument("--years", type=int, default=None, help="Lookback years (market/fx/banking)")
    p_bf.add_argument("--months", type=int, default=None, help="Lookback months (corporate/trai)")
    p_bf.add_argument("--dry-run", action="store_true", help="Submit and dry-run backfill plan")
    p_bf.add_argument("--format", choices=["table", "json"], default="json")

    # 3. quantour scheduler
    p_sch = subparsers.add_parser("scheduler", help="Operate and inspect the independent local acquisition scheduler")
    sch_sub = p_sch.add_subparsers(dest="scheduler_action", required=True)
    sch_run = sch_sub.add_parser("run", help="Run foreground source-aware scheduler loop")
    sch_run.add_argument("--profile", choices=["full", "lightweight", "market_only", "corporate_only", "regulatory_only", "offline"], default=None)
    sch_run.add_argument("--poll-seconds", type=float, default=5.0)
    sch_run.add_argument("--max-ticks", type=int, default=None, help="Optional tick limit before clean exit")
    sch_run.add_argument("--dry-run", action="store_true")
    sch_run.add_argument("--write-config", action="store_true", help="Write default config/quantour.yaml if absent")
    sch_st = sch_sub.add_parser("status", help="Inspect running/last scheduler status & schedules")
    sch_st.add_argument("--format", choices=["table", "json"], default="json")
    sch_stop = sch_sub.add_parser("stop", help="Send clean SIGTERM to a running background scheduler")
    sch_stop.add_argument("--format", choices=["table", "json"], default="json")
    sch_jobs = sch_sub.add_parser("jobs", help="List scheduled recurring tasks and watermarks")
    sch_jobs.add_argument("--format", choices=["table", "json"], default="json")

    # 4. quantour providers
    p_prov = subparsers.add_parser("providers", help="Inspect unified provider catalog and health status")
    prov_sub = p_prov.add_subparsers(dest="providers_action", required=True)
    pl = prov_sub.add_parser("list", help="List all registered providers")
    pl.add_argument("--format", choices=["table", "json"], default="json")
    ph = prov_sub.add_parser("health", help="Inspect provider health, consecutive errors, and cooldowns")
    ph.add_argument("--format", choices=["table", "json"], default="json")
    pi = prov_sub.add_parser("inspect", help="Inspect full specification for one provider ID")
    pi.add_argument("provider_id")
    pi.add_argument("--format", choices=["table", "json"], default="json")

    # 5. quantour data
    p_data = subparsers.add_parser("data", help="Data operations, freshness, versions, reviews, backups, and retention")
    data_sub = p_data.add_subparsers(dest="data_action", required=True)
    for act in ("status", "freshness", "coverage", "validate", "versions", "pending-review", "storage"):
        sp = data_sub.add_parser(act, help=f"Show {act} across Quantour stores")
        sp.add_argument("--format", choices=["table", "json"], default="json")
    d_app = data_sub.add_parser("approve", help="Approve pending staged observations cleanly")
    d_app.add_argument("--staged-id", nargs="*", default=None)
    d_app.add_argument("--batch-id", default=None)
    d_app.add_argument("--promote", action="store_true")
    d_app.add_argument("--reason", default="")
    d_rej = data_sub.add_parser("reject", help="Reject pending staged observations")
    d_rej.add_argument("--staged-id", nargs="*", default=None)
    d_rej.add_argument("--batch-id", default=None)
    d_rej.add_argument("--reason", default="Rejected via CLI")
    d_bak = data_sub.add_parser("backup", help="Create a verified consistent local backup")
    d_bak.add_argument("--out-dir", default=None)
    d_res = data_sub.add_parser("restore-verify", help="Verify backup checksums & integrity (optionally test restore)")
    d_res.add_argument("backup_dir")
    d_res.add_argument("--restore-to", default=None)
    d_cln = data_sub.add_parser("cleanup", help="Inspect or delete expired non-audit temp/log artifacts")
    d_cln.add_argument("--confirm", action="store_true", help="Actually delete expired candidate artifacts")

    # 6. quantour documents
    p_docs = subparsers.add_parser("documents", help="Manage incremental document processing and RAG indexes")
    doc_sub = p_docs.add_subparsers(dest="documents_action", required=True)
    ds = doc_sub.add_parser("status", help="Inspect RAG index manifests and pending corporate documents")
    ds.add_argument("--format", choices=["table", "json"], default="json")
    dp = doc_sub.add_parser("process-pending", help="Extract, chunk, and index newly discovered pending documents")
    dp.add_argument("--limit", type=int, default=10)
    dp.add_argument("--bm25-only", action="store_true", default=True)
    dp.add_argument("--format", choices=["table", "json"], default="json")
    dr = doc_sub.add_parser("refresh-index", help="Run incremental core RAG + corporate document index refresh")
    dr.add_argument("--limit", type=int, default=10)
    dr.add_argument("--bm25-only", action="store_true", default=False)
    dr.add_argument("--format", choices=["table", "json"], default="json")

    # 7. quantour jobs
    p_jobs = subparsers.add_parser("jobs", help="Inspect, retry, or cancel persistent acquisition jobs")
    job_sub = p_jobs.add_subparsers(dest="jobs_action", required=True)
    jl = job_sub.add_parser("list", help="List persisted ops jobs")
    jl.add_argument("--state", default=None)
    jl.add_argument("--limit", type=int, default=50)
    jl.add_argument("--format", choices=["table", "json"], default="json")
    ji = job_sub.add_parser("inspect", help="Inspect one job ID")
    ji.add_argument("job_id")
    jr = job_sub.add_parser("retry", help="Requeue a failed/interrupted/cancelled job")
    jr.add_argument("job_id")
    jc = job_sub.add_parser("cancel", help="Cancel a queued/running job")
    jc.add_argument("job_id")

    # 8. quantour doctor
    p_doc = subparsers.add_parser("doctor", help="Read-only system health, dependency, storage, and configuration audit")
    p_doc.add_argument("--api-url", default=None, help="Optional running API base URL to probe")
    p_doc.add_argument("--format", choices=["table", "json"], default="json")

    # 9. quantour briefing
    p_brf = subparsers.add_parser("briefing", help="Generate unified Part 4 deterministic research studio briefings")
    brf_sub = p_brf.add_subparsers(dest="briefing_action", required=True)
    brf_sub.add_parser("list", help="List all unified, corporate, and regulatory briefing presets")
    bg = brf_sub.add_parser("generate", help="Generate a deterministic evidence-backed briefing")
    bg.add_argument("briefing_id")
    bg.add_argument("--company", default="hdfc")
    bg.add_argument("--as-of", default=None)
    bg.add_argument("--format", choices=["json", "markdown", "html"], default="json")
    bg.add_argument("--out", default=None)

    # 10. quantour init
    p_init = subparsers.add_parser("init", help="Initialize Quantour data workspace, default config, and optional synthetic demo data")
    p_init.add_argument("--data-dir", default=None, help="Target data workspace root (defaults to QUANTOUR_DATA_DIR or ./data)")
    p_init.add_argument("--demo", action="store_true", help="Seed synthetic demo warehouse, regulatory database, and BM25 RAG indexes")
    p_init.add_argument("--profile", choices=["full", "lightweight", "market_only", "corporate_only", "regulatory_only", "offline"], default="lightweight")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config or demo database")
    p_init.add_argument("--format", choices=["table", "json"], default="json")


OPS_COMMAND_NAMES = frozenset({"sync", "backfill", "scheduler", "providers", "data", "documents", "jobs", "doctor", "briefing", "init"})


def handle_ops_command(args: argparse.Namespace) -> int:
    """Execute one Part 4 operational CLI command cleanly."""
    cmd = args.command
    fmt = getattr(args, "format", "json")

    if cmd == "sync":
        prof: OpsProfileName | None = getattr(args, "profile", None)
        cfg = load_ops_config(profile_override=prof)
        is_dry = bool(args.dry_run)
        sch = QuantourScheduler(config=cfg, dry_run=is_dry)
        cat = "all" if getattr(args, "all", False) else args.category
        submitted = sch.enqueue_sync_jobs(category=cat, provider_id=args.provider, company_id=args.company)
        executed = (
            []
            if is_dry
            else sch.run_pending_queue(
                max_jobs=max(10, len(submitted)),
                allowed_job_ids={j.job_id for j in submitted},
            )
        )
        _print_out(
            {
                "dry_run": is_dry,
                "category": cat,
                "submitted": len(submitted),
                "planned_jobs": [j.model_dump(mode="json") for j in submitted] if is_dry else [],
                "executed": [j.model_dump(mode="json") for j in executed],
            },
            fmt=fmt,
        )
        return 0

    if cmd == "backfill":
        cfg = load_ops_config()
        is_dry = bool(args.dry_run)
        sch = QuantourScheduler(config=cfg, dry_run=is_dry)
        job = sch.enqueue_backfill_job(category=args.category, years=args.years, months=args.months)
        done = [] if is_dry else sch.run_pending_queue(max_jobs=2, allowed_job_ids={job.job_id})
        _print_out(
            {"dry_run": is_dry, "submitted_job": job.model_dump(mode="json"), "executed": [j.model_dump(mode="json") for j in done]},
            fmt=fmt,
        )
        return 0

    if cmd == "scheduler":
        act = args.scheduler_action
        if act == "run":
            if getattr(args, "write_config", False):
                write_default_ops_config(profile=args.profile or "lightweight", overwrite=False)
            cfg = load_ops_config(profile_override=getattr(args, "profile", None))
            sch = QuantourScheduler(config=cfg, dry_run=bool(args.dry_run))
            return sch.run_forever(poll_seconds=args.poll_seconds, max_ticks=args.max_ticks)
        if act == "status":
            _print_out(read_scheduler_status(), fmt=fmt)
            return 0
        if act == "stop":
            res = stop_background_scheduler()
            _print_out(res, fmt=fmt)
            return 0 if res.get("stopped") else 1
        if act == "jobs":
            _print_out({"schedules": list(OpsStore().get_schedules().values())}, fmt=fmt)
            return 0

    if cmd == "providers":
        act = args.providers_action
        cat = build_provider_catalog()
        health = OpsStore().list_provider_health()
        if act == "list":
            _print_out({"total": len(cat), "providers": [v.model_dump(mode="json") for v in cat.values()]}, fmt=fmt)
            return 0
        if act == "health":
            rows = []
            for pid, entry in sorted(cat.items()):
                h = health.get(pid, {})
                rows.append(
                    {
                        "provider_id": pid,
                        "domain": entry.domain,
                        "enabled": entry.enabled,
                        "configured_status": entry.health_status,
                        "operational_status": h.get("operational_status") or entry.health_status,
                        "consecutive_failures": h.get("consecutive_failures", 0),
                        "last_success_utc": h.get("last_success_utc"),
                        "cooldown_until_utc": h.get("cooldown_until_utc"),
                        "last_error": h.get("last_error") or entry.status_note,
                    }
                )
            _print_out({"providers": rows}, fmt=fmt)
            return 0
        if act == "inspect":
            entry = cat.get(args.provider_id)
            if entry is None:
                print(json.dumps({"error": f"Unknown provider '{args.provider_id}'"}))
                return 2
            _print_out({"spec": entry.model_dump(mode="json"), "live_health": health.get(args.provider_id)}, fmt=fmt)
            return 0

    if cmd == "data":
        act = args.data_action
        if act == "status":
            _print_out(
                {
                    "freshness": compute_unified_freshness(),
                    "versions": compute_dataset_versions(),
                    "jobs": OpsStore().summary_counts(),
                },
                fmt=fmt,
            )
            return 0
        if act == "freshness":
            _print_out(compute_unified_freshness(), fmt=fmt)
            return 0
        if act == "coverage":
            _print_out(
                {
                    "versions": compute_dataset_versions(),
                    "storage": inspect_storage_usage(),
                },
                fmt=fmt,
            )
            return 0
        if act == "validate":
            manifest = publish_aggregate_manifest()
            _print_out(manifest, fmt=fmt)
            return 0 if not manifest.get("consistency_warnings") else 1
        if act == "versions":
            _print_out(compute_dataset_versions(), fmt=fmt)
            return 0
        if act == "pending-review":
            _print_out(get_pending_review_queue(), fmt=fmt)
            return 0
        if act in {"approve", "reject"}:
            res = approve_or_reject_review_items(
                action=act,
                staged_ids=args.staged_id,
                batch_id=args.batch_id,
                reason=args.reason,
                promote=bool(getattr(args, "promote", False)),
            )
            _print_out(res, fmt="json")
            return 0
        if act == "storage":
            _print_out(inspect_storage_usage(), fmt=fmt)
            return 0
        if act == "backup":
            bdir = Path(args.out_dir) if args.out_dir else None
            _print_out(create_verified_backup(bdir), fmt="json")
            return 0
        if act == "restore-verify":
            rto = Path(args.restore_to) if args.restore_to else None
            res = verify_backup(Path(args.backup_dir), restore_target_dir=rto)
            _print_out(res, fmt="json")
            return 0 if res.get("verified") else 1
        if act == "cleanup":
            res = run_retention_maintenance(confirm=bool(args.confirm))
            _print_out(res, fmt="json")
            return 0

    if cmd == "documents":
        act = args.documents_action
        if act == "status":
            _print_out(
                {
                    "versions": compute_dataset_versions()["components"],
                    "freshness": compute_unified_freshness(),
                },
                fmt=fmt,
            )
            return 0
        if act == "process-pending":
            res = process_pending_documents_unified(limit=args.limit, refresh_core_rag=False, bm25_only=bool(args.bm25_only))
            _print_out(res, fmt=fmt)
            return 0
        if act == "refresh-index":
            res = process_pending_documents_unified(limit=args.limit, refresh_core_rag=True, bm25_only=bool(args.bm25_only))
            _print_out(res, fmt=fmt)
            return 0

    if cmd == "jobs":
        act = args.jobs_action
        store = OpsStore()
        if act == "list":
            jobs = store.list_jobs(state=args.state, limit=args.limit)
            _print_out({"total": len(jobs), "jobs": [j.model_dump(mode="json") for j in jobs]}, fmt=fmt)
            return 0
        if act == "inspect":
            j = store.get_job(args.job_id)
            if j is None:
                print(json.dumps({"error": f"Unknown job '{args.job_id}'"}))
                return 2
            _print_out(j.model_dump(mode="json"), fmt="json")
            return 0
        if act == "retry":
            _print_out(store.retry_job(args.job_id).model_dump(mode="json"), fmt="json")
            return 0
        if act == "cancel":
            _print_out(store.cancel_job(args.job_id).model_dump(mode="json"), fmt="json")
            return 0

    if cmd == "doctor":
        rep = run_system_doctor(api_base_url=args.api_url)
        _print_out(rep, fmt=fmt)
        return 0 if rep["overall_status"] != "fail" else 1

    if cmd == "briefing":
        act = args.briefing_action
        if act == "list":
            _print_out(list_all_briefing_templates(), fmt="json")
            return 0
        if act == "generate":
            as_of = date.fromisoformat(args.as_of) if args.as_of else None
            brf = generate_unified_briefing(args.briefing_id, company_id=args.company, as_of_date=as_of, allow_market_cache=True)
            if args.format == "markdown":
                text = render_briefing_markdown(brf)
            elif args.format == "html":
                text = render_briefing_html(brf)
            else:
                text = json.dumps(brf, indent=2, ensure_ascii=False, default=str)
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
            print(text)
            return 0

    if cmd == "init":
        init_res = initialize_local_workspace(
            data_dir=Path(args.data_dir) if args.data_dir else None,
            demo=bool(args.demo),
            profile=args.profile,
            force=bool(args.force),
        )
        _print_out(init_res, fmt=fmt)
        return 0

    return 1
