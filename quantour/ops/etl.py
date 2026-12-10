"""Unified ETL orchestration, incremental document processing, and review queue gates."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from quantour.corporate.documents import CorporateDocumentProcessor
from quantour.corporate.earnings import process_earnings_releases
from quantour.corporate.service import CorporateService
from quantour.corporate.storage import CorporateStore
from quantour.ingestion.licensing import build_public_deployment_bundle
from quantour.ingestion.promotion import approve_observations, promote_observations, recover_pending_promotions, reject_observations
from quantour.ingestion.reconciler import reconcile_staged_observations
from quantour.ingestion.registry import load_ingestion_registry
from quantour.ingestion.staging import IngestionLedger, stage_provider_acquisition
from quantour.market.service import MarketService
from quantour.ops.config import QuantourOpsConfig, load_ops_config
from quantour.ops.http_policy import FailureCategory, classify_failure
from quantour.ops.jobs import LeaseOwnershipError, OpsJobRecord, OpsStore
from quantour.ops.logging_cfg import configure_ops_logger, log_ops_event
from quantour.ops.maintenance import run_retention_maintenance
from quantour.ops.paths import (
    default_corporate_db_path,
    default_corporate_index_dir,
    default_fundamentals_db_path,
    default_market_db_path,
    default_rag_index_dir,
    default_rag_processed_dir,
    default_regulatory_db_path,
    default_regulatory_index_dir,
    default_staging_ledger_path,
    resolve_data_root,
)
from quantour.ops.versioning import publish_aggregate_manifest
from quantour.providers.cache import ProviderCache, ProviderError
from quantour.providers.edgar import EdgarProvider
from quantour.providers.nse import NseXbrlProvider
from quantour.regulatory.service import RegulatoryService


def _safe_service_kwargs() -> dict[str, Path]:
    return {
        "fundamentals_db": default_fundamentals_db_path(),
        "market_db": default_market_db_path(),
        "corporate_db": default_corporate_db_path(),
        "corporate_rag_dir": default_corporate_index_dir(),
        "regulatory_db": default_regulatory_db_path(),
        "regulatory_rag_dir": default_regulatory_index_dir(),
        "rag_index_dir": default_rag_index_dir(),
        "rag_processed_dir": default_rag_processed_dir(),
        "staging_ledger": default_staging_ledger_path(),
    }


def process_pending_documents_unified(
    *,
    limit: int = 10,
    refresh_core_rag: bool = False,
    bm25_only: bool = True,
    offline: bool = False,
    paths: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Process newly discovered/downloaded corporate, earnings, and core documents into searchable RAG."""
    p = paths or _safe_service_kwargs()
    corp_docs: dict[str, Any] = {"status": "skipped", "indexed_chunks": 0}
    earnings_res: dict[str, Any] = {"status": "skipped", "processed": 0}
    if p["corporate_db"].is_file() or not offline:
        corp_svc = CorporateService(
            store=CorporateStore(db_path=p["corporate_db"], read_only=False),
            read_only=False,
            allow_market_cache=False,
        )
        corp_docs = CorporateDocumentProcessor(corp_svc, index_dir=p["corporate_rag_dir"]).process_documents(
            limit=max(1, int(limit)),
            download_missing=not offline,
            rebuild_rag=True,
        )
        earnings_res = process_earnings_releases(
            corp_svc,
            download_xbrl=not offline,
            limit=max(1, int(limit)),
            only_pending=True,
        )

    reg_docs: dict[str, Any] = {"status": "skipped", "indexed_chunks": 0}
    if p["regulatory_db"].is_file():
        reg_svc = RegulatoryService(
            db_path=p["regulatory_db"],
            index_dir=p["regulatory_rag_dir"],
            warehouse_db_path=p["fundamentals_db"],
            read_only=False,
        )
        reg_idx = getattr(reg_svc.doc_manager, "index_dir", p["regulatory_rag_dir"])
        man_p = Path(reg_idx) / "manifest.json"
        if man_p.is_file():
            import json
            m = json.loads(man_p.read_text(encoding="utf-8"))
            reg_docs = {"status": "current", "indexed_chunks": int(m.get("chunk_count") or 0)}

    core_rag: dict[str, Any] = {"status": "unchanged"}
    if refresh_core_rag and p["fundamentals_db"].is_file():
        from quantour.rag.document_processor import process_industry_documents
        from quantour.rag.chunker import ChunkerConfig, chunk_documents, compute_chunk_diff
        from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider, embed_chunks_incremental
        from quantour.rag.index_store import build_and_save_index, load_index

        proc = process_industry_documents(
            industry_id="all",
            db_path=p["fundamentals_db"],
            processed_dir=p["rag_processed_dir"],
            force=False,
        )
        cfg = ChunkerConfig()
        chunks, _ = chunk_documents(proc.documents, config=cfg)
        prev_chunks = []
        if (p["rag_index_dir"] / "manifest.json").is_file():
            prev_loaded = load_index(p["rag_index_dir"], load_vectors=False)
            prev_chunks = prev_loaded.chunks
        diff = compute_chunk_diff(prev_chunks, chunks)
        if diff.added_count > 0 or diff.removed_count > 0 or not (p["rag_index_dir"] / "manifest.json").is_file():
            emb_cfg = EmbeddingConfig(backend="disabled" if bm25_only else "auto", device="cpu")
            emb_prov = build_embedding_provider(emb_cfg)
            vectors = None
            if not bm25_only and emb_prov is not None:
                emb_res = embed_chunks_incremental(chunks, provider=emb_prov, cache_dir=resolve_data_root() / "rag" / "cache")
                vectors = emb_res.vectors
            loaded = build_and_save_index(
                p["rag_index_dir"],
                chunks=chunks,
                vectors=vectors,
                db_path=p["fundamentals_db"],
                embedding_config=emb_cfg,
                chunking_config=cfg,
            )
            core_rag = {
                "status": "rebuilt",
                "added_chunks": diff.added_count,
                "removed_chunks": diff.removed_count,
                "unchanged_chunks": diff.unchanged_count,
                "total_chunks": loaded.manifest.chunk_count,
            }
        else:
            core_rag = {
                "status": "skipped_unchanged",
                "unchanged_chunks": diff.unchanged_count,
                "total_chunks": len(chunks),
            }

    return {
        "corporate_documents": corp_docs,
        "earnings_ingestion": earnings_res,
        "regulatory_documents": reg_docs,
        "core_rag": core_rag,
    }


def get_pending_review_queue(
    *,
    staging_ledger: Path | None = None,
    corporate_db: Path | None = None,
    regulatory_db: Path | None = None,
) -> dict[str, Any]:
    """Aggregate candidate observations and disclosures requiring explicit human review."""
    from quantour.ops.paths import default_staging_ledger_path
    ledger_p = staging_ledger or default_staging_ledger_path()
    staged_pending: list[dict[str, Any]] = []
    if ledger_p.is_file():
        ledger = IngestionLedger(ledger_p)
        staged_pending = ledger.fetch_observations(
            approval_status="pending",
            promotion_status="unpromoted",
            include_blocked=True,
        )[:100]

    c_db = corporate_db or default_corporate_db_path()
    corp_pending: list[dict[str, Any]] = []
    if c_db.is_file():
        c_svc = CorporateService(store=CorporateStore(db_path=c_db, read_only=True), read_only=True, allow_market_cache=False)
        for rel in c_svc.store.query_earnings_releases(only_pending=False, limit=150):
            if rel.ingestion_status in {
                "pending",
                "awaiting_download",
                "download_failed",
                "staged_needs_review",
                "extracted_needs_review",
                "restatement_or_conflict_needs_review",
            }:
                corp_pending.append(rel.model_dump(mode="json"))

    r_db = regulatory_db or default_regulatory_db_path()
    reg_pending: list[dict[str, Any]] = []
    if r_db.is_file():
        r_svc = RegulatoryService(db_path=r_db, read_only=True)
        obs_rows, _ = r_svc.store.query_observations(include_quarantined=True, limit=200)
        reg_pending = [r for r in obs_rows if r.get("validation_status") in {"quarantined", "needs_review"}]

    return {
        "total_pending_review": len(staged_pending) + len(corp_pending) + len(reg_pending),
        "fundamentals_staged_pending": len(staged_pending),
        "fundamentals_items": staged_pending[:50],
        "corporate_review_count": len(corp_pending),
        "corporate_items": corp_pending[:50],
        "regulatory_quarantined_count": len(reg_pending),
        "regulatory_items": reg_pending[:50],
    }


def complete_resolved_fundamentals_jobs(
    store: OpsStore,
    *,
    ledger: IngestionLedger | None = None,
    actor: str = "scheduler",
) -> None:
    """Release filing jobs after all of their staged candidates have been reviewed."""
    jobs = store.list_jobs(state="requires_review", job_type="fundamentals_filing_sync", limit=None)
    if not jobs:
        return
    default_ledger = default_staging_ledger_path().resolve()
    if ledger is None:
        if not default_ledger.is_file():
            return
        ledger = IngestionLedger(default_ledger)
    review_counts = ledger.review_counts_by_batch()
    for job in jobs:
        if not job.outputs_persisted:
            continue
        batches = job.cursor_json.get("review_batch_ids")
        if batches is None:
            # Older jobs waited on the entire default ledger.
            if ledger.db_path.resolve() != default_ledger or any(review_counts.values()):
                continue
        elif not all(review_counts.get(batch_id) == 0 for batch_id in batches):
            # A missing batch may belong to a different staging ledger.
            continue
        store.transition_state(
            job.job_id,
            "completed",
            actor=actor,
            expected_state="requires_review",
            validation_verified=True,
            record_counts={**job.record_counts, "pending_review_total": 0},
        )


def approve_or_reject_review_items(
    *,
    action: str,
    staged_ids: list[str] | None = None,
    batch_id: str | None = None,
    reviewer: str = "local_operator",
    reason: str = "",
    promote: bool = False,
    staging_ledger: Path | None = None,
    fundamentals_db: Path | None = None,
) -> dict[str, Any]:
    """Approve/reject staged fundamental candidates cleanly using the Part 0 promotion gate."""
    from quantour.ops.paths import default_staging_ledger_path
    ledger_p = staging_ledger or default_staging_ledger_path()
    f_db = fundamentals_db or default_fundamentals_db_path()
    if not ledger_p.is_file():
        return {"status": "no_ledger", "updated": 0}
    ledger = IngestionLedger(ledger_p)
    if batch_id and not staged_ids:
        with ledger.connect() as conn:
            staged_ids = [
                r["staged_id"]
                for r in conn.execute("SELECT staged_id FROM staged_observations WHERE batch_id = ?", [batch_id]).fetchall()
            ]
    if action == "approve":
        res = approve_observations(
            ledger,
            staged_ids=staged_ids,
            approver=reviewer,
            note=reason or "Approved via Part 4 ops workflow",
            deployment_policy="owner_full_data",
        )
        promo = None
        if promote:
            pres = promote_observations(
                ledger,
                target_db_path=f_db,
                operator=reviewer,
                deployment_policy="owner_full_data",
            )
            promo = {"inserted_count": pres.inserted_count, "updated_restatement_count": pres.updated_restatement_count, "blocked_count": pres.blocked_count}
            if pres.inserted_count > 0 or pres.updated_restatement_count > 0:
                OpsStore().submit_job(
                    job_type="rag_index_refresh",
                    provider_id="quantour_rag",
                    priority=25,
                    idempotency_key=f"post_promote_rag:{pres.audit_id}",
                )
                publish_aggregate_manifest(fundamentals_db=f_db)
        result = {"status": "approved", "approved_count": res.approved_count, "ineligible_count": res.ineligible_count, "promotion": promo}
    elif action == "reject":
        res = reject_observations(
            ledger,
            staged_ids=staged_ids,
            reviewer=reviewer,
            reason=reason or "Rejected via Part 4 ops workflow",
        )
        result = {"status": "rejected", "rejected_count": res.rejected_count}
    else:
        raise ValueError(f"Unsupported review action '{action}'.")
    complete_resolved_fundamentals_jobs(OpsStore(), ledger=ledger, actor=reviewer)
    return result


def _run_fundamentals_filing_sync(
    job: OpsJobRecord,
    *,
    cfg: QuantourOpsConfig,
    paths: dict[str, Path],
) -> tuple[dict[str, int], list[str], list[str], list[str]]:
    """Discover, validate, and stage new NSE XBRL and SEC EDGAR fundamentals without auto-promoting."""
    pid = job.provider_id
    if pid == "nse_xbrl":
        pid = "nse_corporate"
    ledger = IngestionLedger(paths["staging_ledger"])
    reg = load_ingestion_registry()
    cache = ProviderCache(resolve_data_root() / "provider_cache")
    counts: dict[str, int] = {
        "filings_discovered": 0,
        "staged_valid": 0,
        "staged_quarantined": 0,
        "reconciled_matches": 0,
        "restatements": 0,
        "conflicts": 0,
    }
    artifacts: list[str] = [paths["staging_ledger"].name]
    errors: list[str] = []
    batch_ids: set[str] = set()

    if pid in {"nse_corporate", "multi"}:
        if paths["corporate_db"].is_file() or job.targets:
            csvc = CorporateService(
                store=CorporateStore(db_path=paths["corporate_db"], read_only=False),
                read_only=False,
                allow_market_cache=False,
            )
            earn_res = process_earnings_releases(
                csvc,
                download_xbrl=(False if cfg.profile == "offline" else bool(job.payload.get("download_xbrl", True))),
                limit=int(job.payload.get("limit") or cfg.doc_processing_batch_limit),
                only_pending=True,
                stage_to_ledger=True,
                ledger_db_path=paths["staging_ledger"],
                target_db_path=paths["fundamentals_db"],
            )
            batch_ids.update(earn_res.get("staging_batch_ids") or [])
            counts["filings_discovered"] += len(batch_ids)
            counts["staged_valid"] += int(earn_res.get("staged_valid") or 0)
            counts["reconciled_matches"] += int(earn_res.get("reconciled_matches") or 0)
            download_failures = int((earn_res.get("statuses") or {}).get("download_failed") or 0)
            if download_failures:
                errors.append(f"nse_corporate download_failed={download_failures}")

        # Also check configured authorized NSE XBRL manifest / catalog if local XMLs are referenced
        cat_arg = job.payload.get("authorized_catalog_url") or job.payload.get("catalog")
        manifest_default = resolve_data_root() / "raw" / "source_manifest.csv"
        cat_source = cat_arg or (manifest_default if manifest_default.is_file() else None)
        if cat_source is not None:
            nse_prov = NseXbrlProvider(cache)
            targets = job.targets or [
                cid for cid, c in reg.companies.items() if "nse" in c.supported_providers
            ]
            for cid in targets:
                comp = reg.companies.get(cid)
                if comp is None or "nse" not in comp.supported_providers:
                    continue
                symbol = comp.ticker if str(cat_source).startswith("https://") else comp.company_id
                try:
                    disc = nse_prov.discover(cat_source, symbol, offline=bool(job.payload.get("offline", True)))
                    if not disc.records and symbol != comp.ticker:
                        disc = nse_prov.discover(cat_source, comp.ticker, offline=bool(job.payload.get("offline", True)))
                except (ProviderError, ValueError) as exc:
                    errors.append(f"{comp.company_id}: {exc}")
                    continue
                for filing in disc.records:
                    lp = filing.get("local_path")
                    if not lp or not Path(lp).is_file():
                        continue
                    try:
                        acq = nse_prov.facts(filing, path=Path(lp), offline=True)
                    except (ProviderError, ValueError) as exc:
                        errors.append(f"{comp.company_id} XBRL parse: {exc}")
                        continue
                    st = stage_provider_acquisition(
                        ledger,
                        acq,
                        reg,
                        company_identifier=comp.company_id,
                        source_key=f"nse:{comp.company_id}:{filing['filing_url']}",
                    )
                    batch_ids.add(st.batch_id)
                    counts["filings_discovered"] += 1
                    counts["staged_valid"] += int(st.valid_count)
                    counts["staged_quarantined"] += int(st.quarantined_count)

    if pid in {"sec_edgar", "multi"}:
        sec_ua = os.environ.get("QUANTOUR_SEC_USER_AGENT", "").strip()
        # Allow live EDGAR when configured with contact email, otherwise replay cached files offline
        use_offline = bool(job.payload.get("offline", "@" not in sec_ua))
        edgar = EdgarProvider(cache, user_agent=sec_ua or "QuantourLocal/0.1 (local@example.com)")
        targets = job.targets or [
            cid for cid, c in reg.companies.items() if "edgar" in c.supported_providers and c.cik
        ]
        for cid in targets:
            comp = reg.companies.get(cid)
            if comp is None or "edgar" not in comp.supported_providers or not comp.cik:
                continue
            try:
                acq = edgar.facts(comp.cik, offline=use_offline)
            except (ProviderError, ValueError, RuntimeError) as exc:
                errors.append(f"{comp.company_id}: {exc}")
                continue
            st = stage_provider_acquisition(
                ledger,
                acq,
                reg,
                company_identifier=comp.company_id,
                source_key=f"edgar:{comp.company_id}:facts:all",
            )
            batch_ids.add(st.batch_id)
            counts["filings_discovered"] += 1
            counts["staged_valid"] += int(st.valid_count)
            counts["staged_quarantined"] += int(st.quarantined_count)

    # Reconcile all staged batches against current warehouse without bypassing approval
    rec = reconcile_staged_observations(
        ledger,
        reg,
        target_db_path=paths["fundamentals_db"] if paths["fundamentals_db"].is_file() else None,
        allow_restricted_internal=True,
    )
    counts["reconciled_matches"] += int(rec.reconciled_matches)
    counts["restatements"] += int(rec.restatements_detected)
    counts["conflicts"] += int(rec.quarantined_conflicts)

    review_counts = ledger.review_counts_by_batch()
    review_batches = sorted(batch_id for batch_id in batch_ids if review_counts.get(batch_id))
    counts["pending_review_total"] = sum(review_counts[batch_id] for batch_id in review_batches)
    return counts, artifacts, review_batches, errors


def execute_ops_job(
    job: OpsJobRecord,
    *,
    config: QuantourOpsConfig | None = None,
    ops_store: OpsStore | None = None,
    dry_run: bool = False,
    paths: dict[str, Path] | None = None,
    logger: logging.Logger | None = None,
    lease_seconds: int = 180,
) -> OpsJobRecord:
    """Execute one leased job end-to-end with lease renewal, cancellation guard, and validation."""
    cfg = config or load_ops_config()
    store = ops_store or OpsStore()
    p = paths or _safe_service_kwargs()
    log = logger or configure_ops_logger()
    t0 = time.perf_counter()

    # Never mutate real queued or running DB jobs during dry runs.
    if dry_run:
        log_ops_event(
            log,
            component="ops.etl",
            event_type="job_dry_run_skipped",
            message=f"Dry-run mode skipped mutating execution for job {job.job_id}",
            provider=job.provider_id,
            job_id=job.job_id,
        )
        return store.get_job(job.job_id) or job

    expected_owner = job.lease_owner
    counts: dict[str, int] = {}
    artifacts: list[str] = []
    cursor: dict[str, Any] = dict(job.cursor_json)

    def _safe_transition(new_state: str, **kwargs: Any) -> OpsJobRecord:
        try:
            return store.transition_state(
                job.job_id,
                new_state,  # type: ignore[arg-type]
                expected_lease_owner=expected_owner,
                **kwargs,
            )
        except LeaseOwnershipError as exc:
            log_ops_event(
                log,
                component="ops.etl",
                event_type="lease_lost",
                message=str(exc),
                level=logging.WARNING,
                provider=job.provider_id,
                job_id=job.job_id,
            )
            return store.get_job(job.job_id) or job

    def _abort_reason() -> str | None:
        return store.check_lease_and_cancellation(job.job_id, lease_owner=expected_owner)

    def _finish_failed(exc: BaseException | str, *, http_status: int | None = None, partial: bool = False) -> OpsJobRecord:
        abort = _abort_reason()
        if abort == "lease_lost":
            return store.get_job(job.job_id) or job
        if abort == "cancelled":
            return _safe_transition("cancelled", error_message="Job cancelled during execution.")

        err_str = str(exc)
        cat: FailureCategory = classify_failure(
            http_status=http_status,
            exception=exc if isinstance(exc, BaseException) else None,
            message=err_str,
        )
        dur = round(time.perf_counter() - t0, 3)
        store.record_provider_outcome(
            provider_id=job.provider_id,
            success=False,
            latency_ms=dur * 1000.0,
            http_status=http_status,
            error_category=cat,
            error_message=err_str[:500],
            cooldown_seconds=cfg.cooldown_seconds,
        )
        log_ops_event(
            log,
            component="ops.etl",
            event_type="job_failed",
            message=err_str,
            level=logging.WARNING,
            provider=job.provider_id,
            job_id=job.job_id,
            duration_seconds=dur,
            error_category=cat,
        )
        if partial:
            return _safe_transition(
                "partially_successful",
                outputs_persisted=True,
                validation_verified=True,
                record_counts=counts,
                output_artifacts=artifacts,
                cursor=cursor,
                error_category=cat,
                error_message=err_str[:500],
            )
        if job.attempt_count < job.max_attempts and cat not in {"auth_required", "access_restricted", "schema_changed"}:
            delay_s = min(600.0, job.retry_base_seconds * (2 ** max(0, job.attempt_count - 1)))
            next_iso = (datetime.now(timezone.utc) + timedelta(seconds=delay_s)).isoformat()
            nxt_state = "rate_limited" if cat == "rate_limited" else "retrying"
            return _safe_transition(
                nxt_state,
                error_category=cat,
                error_message=err_str[:500],
                scheduled_at_utc=next_iso,
            )
        return _safe_transition(
            "failed",
            error_category=cat,
            error_message=err_str[:500],
        )

    abort_before = _abort_reason()
    if abort_before == "lease_lost":
        return store.get_job(job.job_id) or job
    if abort_before == "cancelled":
        return _safe_transition("cancelled", error_message="Job cancelled before execution.")

    # Renew active execution lease periodically while blocking network/parsing work runs.
    hb_stop = threading.Event()
    lease_lost_flag = threading.Event()

    def _heartbeat_loop() -> None:
        interval = max(1.0, min(20.0, float(lease_seconds) / 3.0))
        while not hb_stop.wait(interval):
            if expected_owner is not None:
                ok = store.heartbeat_job(job.job_id, lease_owner=expected_owner, lease_seconds=lease_seconds)
                if not ok:
                    lease_lost_flag.set()
                    break

    hb_thread: threading.Thread | None = None
    if expected_owner is not None:
        hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
        hb_thread.start()

    try:
        jtype = job.job_type
        review_needed = False

        if jtype in {"market_quote_refresh", "market_candle_sync", "market_historical_backfill"}:
            if cfg.profile == "offline" or job.provider_id in cfg.disabled_providers:
                return _finish_failed(f"Provider '{job.provider_id}' blocked under profile '{cfg.profile}'.")
            msvc = MarketService(db_path=p["market_db"], read_only=False)
            artifacts.append(p["market_db"].name)
            syms = job.targets or msvc.get_watchlist_symbols() or list(cfg.watchlist_symbols)
            if jtype == "market_quote_refresh":
                qres = msvc.refresh_quotes(symbols=syms, force=True)
                q_written = int(qres.get("fetched_count") or qres.get("quotes_written") or 0)
                counts["quotes_written"] = q_written
                q_errs = qres.get("errors") or {}
                if qres.get("rate_limited"):
                    return _finish_failed("Yahoo Finance quote refresh rate limited (HTTP 429).", http_status=429, partial=(q_written > 0))
                if q_errs and q_written == 0:
                    return _finish_failed(f"Yahoo Finance quote refresh failed: {q_errs}")
            elif jtype == "market_candle_sync":
                qres = msvc.refresh_quotes(symbols=syms, force=True)
                q_written = int(qres.get("fetched_count") or qres.get("quotes_written") or 0)
                counts["quotes_written"] = q_written
                q_errs = qres.get("errors") or {}
                if qres.get("rate_limited") and q_written == 0:
                    return _finish_failed("Yahoo Finance candle sync rate limited on quote step (HTTP 429).", http_status=429)
                ivs = list(job.payload.get("intervals") or ["5m", "1d"])
                c_total = 0
                c_failures = 0
                c_rate_limited = bool(qres.get("rate_limited"))
                last_warn = ""
                for sym in syms:
                    if lease_lost_flag.is_set() or _abort_reason() is not None:
                        break
                    for iv in ivs:
                        cres = msvc.get_candles(sym, interval=iv, offline=False, refresh=True)
                        src_status = str(cres.get("status") or "")
                        warn_txt = str(cres.get("warning") or "")
                        if warn_txt and ("rate limit" in warn_txt.lower() or "429" in warn_txt):
                            c_rate_limited = True
                        if src_status in {"unavailable", "stale"} and (warn_txt or src_status == "unavailable"):
                            c_failures += 1
                            last_warn = warn_txt or f"Candle fetch status={src_status} for {sym}/{iv}"
                        c_total += int(cres.get("bars_written") or 0)
                counts["candles_written"] = c_total
                if c_rate_limited or c_failures:
                    return _finish_failed(
                        last_warn or "Yahoo Finance candle sync failed across symbols.",
                        http_status=429 if c_rate_limited else None,
                        partial=(c_total > 0 or q_written > 0),
                    )
                if q_errs and c_total == 0:
                    return _finish_failed(f"Yahoo Finance market sync failed: {q_errs}")
            elif jtype == "market_historical_backfill":
                years = int(job.payload.get("years") or cfg.backfill_windows.market_years)
                ivs = list(job.payload.get("intervals") or ["1d", "1wk", "1mo"])
                start_utc = datetime.now(timezone.utc) - timedelta(days=365 * years)
                bres = msvc.backfill_history(symbols=syms, intervals=ivs, start_utc=start_utc)
                bars_written = int(bres.get("bars_written") or bres.get("candles_written") or 0)
                counts["candles_written"] = bars_written
                b_status = str(bres.get("status") or "ok")
                if b_status == "rate_limited":
                    return _finish_failed("Yahoo Finance historical backfill rate limited (HTTP 429).", http_status=429, partial=(bars_written > 0))
                if bres.get("errors") and bars_written == 0:
                    return _finish_failed(f"Yahoo Finance historical backfill failed: {bres.get('errors')}")

        elif jtype in {"corporate_announcement_discovery", "corporate_action_discovery", "earnings_release_discovery", "investor_relations_sync"}:
            if cfg.profile == "offline" or job.provider_id in cfg.disabled_providers:
                return _finish_failed(f"Provider '{job.provider_id}' blocked under profile '{cfg.profile}'.")
            csvc = CorporateService(
                store=CorporateStore(db_path=p["corporate_db"], read_only=False),
                read_only=False,
                allow_market_cache=False,
            )
            entities = job.targets or list(cfg.tracked_companies)
            raw_pid = job.provider_id
            mapped_pid = "yahoo_actions" if raw_pid == "yahoo_finance_actions" else raw_pid
            provs = [mapped_pid] if mapped_pid not in {"corporate_all", "multi"} else None
            if job.payload.get("backfill_months"):
                out = csvc.backfill_all(
                    entity_keys=entities,
                    providers=provs,
                    lookback_months=int(job.payload["backfill_months"]),
                )
                counts["entities_processed"] = int(out.get("entities_processed") or 0)
            else:
                ann_cnt = 0
                ev_cnt = 0
                act_cnt = 0
                failed_cnt = 0
                for eid in entities:
                    if lease_lost_flag.is_set() or _abort_reason() is not None:
                        break
                    rep = csvc.sync_entity(
                        eid,
                        providers=provs,
                        lookback_days=int(job.payload.get("lookback_days") or 21),
                    )
                    ev_cnt += int(rep.get("events_reconciled_total") or 0)
                    act_cnt += int(rep.get("actions_total") or 0)
                    for pr in rep.get("providers") or []:
                        ann_cnt += int(pr.get("announcements_upserted") or 0)
                        if pr.get("status") == "failed":
                            failed_cnt += 1
                counts["announcements"] = ann_cnt
                counts["events"] = ev_cnt
                counts["actions"] = act_cnt
                if failed_cnt > 0 and ann_cnt == 0 and ev_cnt == 0:
                    return _finish_failed(f"All corporate provider sync attempts failed for {job.provider_id}.")
            artifacts.append(p["corporate_db"].name)

        elif jtype == "fundamentals_filing_sync":
            is_offline = cfg.profile == "offline" or bool(job.payload.get("offline"))
            job_eff = job.model_copy(update={"payload": {**job.payload, "offline": is_offline}})
            f_counts, f_artifacts, review_batches, f_errors = _run_fundamentals_filing_sync(job_eff, cfg=cfg, paths=p)
            counts.update(f_counts)
            artifacts.extend(f_artifacts)
            review_needed = bool(review_batches) and not cfg.auto_promote_fundamentals
            cursor["review_batch_ids"] = review_batches
            if f_errors:
                return _finish_failed(
                    "; ".join(f_errors[:5]),
                    partial=(counts.get("filings_discovered", 0) > 0),
                )

        elif jtype in {"financial_document_download", "financial_document_extraction", "document_chunking", "rag_index_refresh"}:
            is_offline = cfg.profile == "offline" or bool(job.payload.get("offline"))
            if jtype == "financial_document_download" and is_offline:
                return _finish_failed("Network document downloads blocked under offline profile.")
            doc_out = process_pending_documents_unified(
                limit=int(job.payload.get("limit") or cfg.doc_processing_batch_limit),
                refresh_core_rag=(jtype == "rag_index_refresh"),
                bm25_only=(cfg.rag_refresh_mode == "bm25_only"),
                offline=is_offline,
                paths=p,
            )
            corp_docs = doc_out.get("corporate_documents") or {}
            corp_rag = corp_docs.get("rag") or {}
            earnings_res = doc_out.get("earnings_ingestion") or {}
            core_rag = doc_out.get("core_rag") or {}
            counts["corporate_indexed_chunks"] = int(
                corp_rag.get("new_chunks_added")
                or corp_rag.get("total_corporate_chunks")
                or corp_docs.get("indexed_chunks")
                or corp_docs.get("indexed")
                or 0
            )
            counts["corporate_extracted_documents"] = int(corp_docs.get("extracted_documents") or 0)
            counts["corporate_failed_documents"] = int(corp_docs.get("failed_documents") or 0)
            counts["earnings_staged"] = int(earnings_res.get("staged") or earnings_res.get("processed") or 0)
            counts["core_rag_chunks"] = int(core_rag.get("total_chunks") or 0)
            artifacts.extend([p["corporate_rag_dir"].name, p["rag_index_dir"].name])

            doc_errors: list[str] = []
            if corp_rag.get("error"):
                doc_errors.append(str(corp_rag["error"]))
            if corp_docs.get("error"):
                doc_errors.append(str(corp_docs["error"]))
            if earnings_res.get("error"):
                doc_errors.append(f"earnings_ingestion: {earnings_res['error']}")
            if core_rag.get("error"):
                doc_errors.append(f"core_rag: {core_rag['error']}")
            if (
                int(corp_docs.get("failed_documents") or 0) > 0
                and counts["corporate_extracted_documents"] == 0
                and not corp_rag.get("index_updated")
            ):
                doc_errors.append(f"corporate_documents failed ({corp_docs['failed_documents']} failed)")
            if doc_errors:
                partial_ok = bool(
                    (corp_rag.get("index_updated") and counts["corporate_extracted_documents"] > 0)
                    or core_rag.get("status") == "rebuilt"
                )
                return _finish_failed("; ".join(doc_errors[:4]), partial=partial_ok)

        elif jtype in {"financial_observation_validation", "financial_reconciliation", "financial_promotion"}:
            ledger_p = p["staging_ledger"]
            if ledger_p.is_file():
                ledger = IngestionLedger(ledger_p)
                rec = recover_pending_promotions(ledger, target_db_path=p["fundamentals_db"])
                counts["recovered_promotions"] = len(rec)
                if jtype == "financial_reconciliation":
                    reg = load_ingestion_registry()
                    r_res = reconcile_staged_observations(
                        ledger,
                        reg,
                        target_db_path=p["fundamentals_db"] if p["fundamentals_db"].is_file() else None,
                        allow_restricted_internal=True,
                    )
                    counts["reconciled_matches"] = int(r_res.reconciled_matches)
                    counts["conflicts"] = int(r_res.quarantined_conflicts)
                if jtype == "financial_promotion":
                    # Enforce manual approval boundary: promote ONLY already-approved observations
                    if cfg.auto_promote_fundamentals:
                        pres = promote_observations(ledger, target_db_path=p["fundamentals_db"], operator="scheduler")
                        counts["inserted"] = int(pres.inserted_count)
                        counts["restatements"] = int(pres.updated_restatement_count)
                        counts["blocked"] = int(pres.blocked_count)
                        if pres.inserted_count > 0 or pres.updated_restatement_count > 0:
                            store.submit_job(
                                job_type="rag_index_refresh",
                                provider_id="quantour_rag",
                                priority=cfg.incremental_queue_priority + 5,
                                idempotency_key=f"post_promote_rag:{pres.audit_id}",
                            )
                            publish_aggregate_manifest(
                                ops_store=store,
                                fundamentals_db=p["fundamentals_db"],
                                market_db=p["market_db"],
                                corporate_db=p["corporate_db"],
                                regulatory_db=p["regulatory_db"],
                                rag_core_dir=p["rag_index_dir"],
                                rag_corporate_dir=p["corporate_rag_dir"],
                                rag_regulatory_dir=p["regulatory_rag_dir"],
                            )
                        if pres.blocked_count > 0:
                            review_needed = True
                    else:
                        q = get_pending_review_queue(staging_ledger=ledger_p, corporate_db=p["corporate_db"], regulatory_db=p["regulatory_db"])
                        counts["pending_review"] = int(q["total_pending_review"])
                        review_needed = counts["pending_review"] > 0
            artifacts.append(p["fundamentals_db"].name)

        elif jtype in {
            "fx_reference_sync", "monetary_policy_sync", "banking_liquidity_sync",
            "government_yield_sync", "banking_system_sync", "sectoral_credit_sync",
            "monetary_aggregate_sync", "macro_context_sync", "trai_monthly_sync", "trai_quarterly_sync",
        }:
            if cfg.profile == "offline" or job.provider_id in cfg.disabled_providers:
                return _finish_failed(f"Provider '{job.provider_id}' blocked under profile '{cfg.profile}'.")
            rsvc = RegulatoryService(
                db_path=p["regulatory_db"],
                index_dir=p["regulatory_rag_dir"],
                warehouse_db_path=p["fundamentals_db"],
                read_only=False,
            )
            cat_map = {
                "fx_reference_sync": ["fx"],
                "monetary_policy_sync": ["monetary_policy"],
                "banking_liquidity_sync": ["liquidity"],
                "government_yield_sync": ["yields"],
                "banking_system_sync": ["banking_system"],
                "sectoral_credit_sync": ["sectoral_credit"],
                "monetary_aggregate_sync": ["monetary_aggregates"],
                "macro_context_sync": ["macro_context"],
                "trai_monthly_sync": ["telecom_monthly"],
                "trai_quarterly_sync": ["telecom_quarterly"],
            }
            cats = list(job.targets or cat_map[jtype])
            if jtype == "monetary_aggregate_sync" and job.provider_id == "rbi_macro" and not job.targets:
                # Honor jobs enqueued before the macro context type was introduced.
                cats = cat_map["macro_context_sync"]
            is_backfill = bool(job.payload.get("backfill"))
            out = rsvc.sync(
                categories=cats,
                mode="backfill" if is_backfill else "incremental",
                fx_years=job.payload.get("fx_years"),
                banking_years=job.payload.get("banking_years"),
                sectoral_years=job.payload.get("sectoral_years"),
                trai_months=job.payload.get("trai_months"),
                trai_quarters=job.payload.get("trai_quarters"),
            )
            runs = out.get("runs") or []
            failed_runs = [r for r in runs if r.get("status") == "failed"]
            partial_runs = [r for r in runs if r.get("status") == "partial"]
            ok_runs = [r for r in runs if r.get("status") == "completed"]
            counts["observations"] = sum(int(r.get("observations_upserted") or 0) for r in runs)
            counts["documents"] = sum(int(r.get("documents_registered") or 0) for r in runs)
            artifacts.append(p["regulatory_db"].name)
            if failed_runs and not ok_runs and not partial_runs:
                return _finish_failed(f"Regulatory sync failed for {cats}: {[r.get('error_message') for r in failed_runs]}")
            if failed_runs or partial_runs:
                errs = [str(r.get("error_message") or r.get("category")) for r in (*failed_runs, *partial_runs)]
                return _finish_failed(f"Partial regulatory sync failure for {cats}: {errs}", partial=True)

        elif jtype == "analytical_refresh":
            manifest = publish_aggregate_manifest(
                ops_store=store,
                fundamentals_db=p["fundamentals_db"],
                market_db=p["market_db"],
                corporate_db=p["corporate_db"],
                regulatory_db=p["regulatory_db"],
                rag_core_dir=p["rag_index_dir"],
                rag_corporate_dir=p["corporate_rag_dir"],
                rag_regulatory_dir=p["regulatory_rag_dir"],
            )
            counts["manifest_components"] = len(manifest.get("components", {}))
            artifacts.append(str(manifest.get("manifest_id")))

        elif jtype == "dataset_bundle_generation":
            out_dir = Path(job.payload.get("output_dir") or (resolve_data_root() / "public_bundle"))
            res = build_public_deployment_bundle(
                p["fundamentals_db"],
                out_dir,
                source_regulatory_db_path=p["regulatory_db"],
                source_regulatory_rag_dir=p["regulatory_rag_dir"],
                deployment_policy=str(job.payload.get("policy") or "owner_full_data"),
                include_synthetic_demo_if_empty=bool(job.payload.get("synthetic_demo_if_empty", False)),
            )
            counts["exported_observations"] = int(res.exported_observations)
            counts["regulatory_observations"] = int(res.regulatory_observations_included)
            artifacts.append(res.manifest_path)

        elif jtype == "cache_maintenance":
            mres = run_retention_maintenance(config=cfg, confirm=bool(job.payload.get("confirm", False)))
            counts["candidate_files"] = int(mres["candidate_count"])
            counts["deleted_files"] = int(mres["deleted_count"])

        abort_after = _abort_reason()
        if lease_lost_flag.is_set() or abort_after == "lease_lost":
            return store.get_job(job.job_id) or job
        if abort_after == "cancelled":
            return _safe_transition("cancelled", outputs_persisted=False, validation_verified=False, error_message="Job cancelled before completion.")

        dur = round(time.perf_counter() - t0, 3)
        target_state = "requires_review" if review_needed else "completed"
        updated = store.transition_state(
            job.job_id,
            target_state,  # type: ignore[arg-type]
            expected_lease_owner=expected_owner,
            outputs_persisted=True,
            validation_verified=not review_needed,
            record_counts=counts,
            output_artifacts=artifacts,
            cursor=cursor,
        )
        if updated.state == "requires_review" and jtype == "fundamentals_filing_sync":
            # A review decision may have been recorded while the filing job was still running.
            complete_resolved_fundamentals_jobs(store, ledger=IngestionLedger(p["staging_ledger"]))
            updated = store.get_job(job.job_id) or updated
        if updated.state in {"completed", "requires_review"}:
            store.record_provider_outcome(
                provider_id=job.provider_id,
                success=True,
                latency_ms=dur * 1000.0,
                records_delta=sum(v for v in counts.values() if isinstance(v, int)),
                cooldown_seconds=cfg.cooldown_seconds,
            )
            log_ops_event(
                log,
                component="ops.etl",
                event_type="job_completed" if updated.state == "completed" else "job_requires_review",
                message=f"Job {job.job_type} transitioned to {updated.state}",
                provider=job.provider_id,
                job_id=job.job_id,
                duration_seconds=dur,
                records_processed=sum(v for v in counts.values() if isinstance(v, int)),
            )
        return updated
    except LeaseOwnershipError as exc:
        log_ops_event(
            log,
            component="ops.etl",
            event_type="lease_lost",
            message=str(exc),
            level=logging.WARNING,
            provider=job.provider_id,
            job_id=job.job_id,
        )
        return store.get_job(job.job_id) or job
    except Exception as exc:
        return _finish_failed(exc)
    finally:
        hb_stop.set()
        if hb_thread is not None and hb_thread.is_alive():
            hb_thread.join(timeout=0.5)
