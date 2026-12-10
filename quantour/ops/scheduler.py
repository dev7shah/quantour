"""Lightweight local-first source-aware acquisition scheduler with lease & misfire recovery."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import time
from typing import Any
import uuid
from zoneinfo import ZoneInfo

from quantour.market.calendar import evaluate_market_session
from quantour.market.registry import get_instrument_registry
from quantour.ops.concurrency import atomic_write_bytes, is_process_alive, scheduler_single_instance_lock
from quantour.ops.config import QuantourOpsConfig, load_ops_config
from quantour.ops.etl import complete_resolved_fundamentals_jobs, execute_ops_job
from quantour.ops.jobs import OpsJobRecord, OpsStore
from quantour.ops.logging_cfg import configure_ops_logger, log_ops_event
from quantour.ops.paths import default_ops_db_path, resolve_data_root
from quantour.ops.registry import build_provider_catalog


def scheduler_state_file(ops_db_path: Path | None = None) -> Path:
    db = (ops_db_path or default_ops_db_path()).expanduser().resolve()
    return db.parent / "scheduler_state.json"


def scheduler_lock_file(ops_db_path: Path | None = None) -> Path:
    db = (ops_db_path or default_ops_db_path()).expanduser().resolve()
    return db.parent / "scheduler.lock"


def read_scheduler_status(ops_db_path: Path | None = None) -> dict[str, Any]:
    """Return current or last known background scheduler status and active jobs."""
    st_path = scheduler_state_file(ops_db_path)
    state_payload: dict[str, Any] = {"running": False, "pid": None}
    if st_path.is_file():
        try:
            data = json.loads(st_path.read_text(encoding="utf-8"))
            pid = data.get("pid")
            alive = is_process_alive(pid) if isinstance(pid, int) and pid > 0 else False
            state_payload = {**data, "running": alive and not data.get("stopped_cleanly", False)}
        except Exception:
            pass
    store = OpsStore(ops_db_path)
    return {
        "scheduler": state_payload,
        "schedules": list(store.get_schedules().values()),
        "jobs_summary": store.summary_counts(),
    }


def stop_background_scheduler(ops_db_path: Path | None = None) -> dict[str, Any]:
    """Request clean SIGTERM shutdown for an independently running local scheduler process."""
    st_path = scheduler_state_file(ops_db_path)
    if not st_path.is_file():
        return {"stopped": False, "reason": "No scheduler_state.json found."}
    data = json.loads(st_path.read_text(encoding="utf-8"))
    pid = data.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        return {"stopped": False, "reason": "Invalid PID in scheduler_state.json."}
    try:
        os.kill(pid, signal.SIGTERM)
        return {"stopped": True, "pid": pid, "signal": "SIGTERM"}
    except ProcessLookupError:
        return {"stopped": False, "reason": f"Scheduler PID {pid} is not running."}


class QuantourScheduler:
    """Source-aware local scheduler operating independently of Web, Terminal, and MCP."""

    def __init__(
        self,
        *,
        config: QuantourOpsConfig | None = None,
        ops_store: OpsStore | None = None,
        dry_run: bool = False,
    ) -> None:
        self.config = config or load_ops_config()
        self.store = ops_store or OpsStore()
        self.dry_run = dry_run
        self.lease_owner = f"scheduler_{os.getpid()}"
        self.logger = configure_ops_logger()
        self._stop_requested = False

    def request_stop(self) -> None:
        self._stop_requested = True

    def _source_schedule_specs(self, now_utc: datetime) -> list[dict[str, Any]]:
        """Derive source-aware intervals honoring per-exchange session hours and enabled categories."""
        cfg = self.config
        catalog = build_provider_catalog(cfg)
        ist_hour = now_utc.astimezone(ZoneInfo(cfg.timezone)).hour

        specs: list[dict[str, Any]] = []
        if "market" in cfg.enabled_categories and (ent_mkt := catalog.get("yahoo_finance_market")) and ent_mkt.enabled:
            mkt_reg = get_instrument_registry()
            by_calendar: dict[str, list[str]] = {}
            for raw_sym in cfg.watchlist_symbols:
                spec_inst = mkt_reg.get(raw_sym)
                cal_id = spec_inst.trading_calendar if spec_inst is not None else "nse"
                by_calendar.setdefault(cal_id, []).append(spec_inst.symbol if spec_inst is not None else raw_sym)

            if not by_calendar:
                by_calendar["nse"] = list(cfg.watchlist_symbols)

            for cal_id, syms in by_calendar.items():
                sess = evaluate_market_session(cal_id, now_utc=now_utc)
                is_nse = cal_id == "nse"
                suffix = "" if is_nse else f"_{cal_id}"
                prio_offset = 0 if is_nse else 1
                if sess.is_open:
                    specs.append(
                        {
                            "schedule_id": f"sched_market_quotes{suffix}",
                            "job_type": "market_quote_refresh",
                            "provider_id": "yahoo_finance_market",
                            "interval_seconds": cfg.intervals.market_quote_open_seconds,
                            "priority": cfg.incremental_queue_priority + prio_offset,
                            "targets": syms,
                            "payload": {"reason": "trading_session_open", "trading_calendar": cal_id},
                        }
                    )
                    specs.append(
                        {
                            "schedule_id": f"sched_market_candles{suffix}",
                            "job_type": "market_candle_sync",
                            "provider_id": "yahoo_finance_market",
                            "interval_seconds": cfg.intervals.market_candle_open_seconds,
                            "priority": cfg.incremental_queue_priority + 2 + prio_offset,
                            "targets": syms,
                            "payload": {"intervals": ["5m", "1d"], "reason": "trading_session_open", "trading_calendar": cal_id},
                        }
                    )
                else:
                    specs.append(
                        {
                            "schedule_id": f"sched_market_eod_close{suffix}",
                            "job_type": "market_candle_sync",
                            "provider_id": "yahoo_finance_market",
                            "interval_seconds": cfg.intervals.market_eod_close_seconds,
                            "priority": cfg.incremental_queue_priority + 10 + prio_offset,
                            "targets": syms,
                            "payload": {
                                "intervals": ["1d", "1wk", "1mo"],
                                "reason": f"outside_session_reconcile:{sess.state}",
                                "trading_calendar": cal_id,
                            },
                        }
                    )

        if "corporate" in cfg.enabled_categories:
            corp_iv = (
                cfg.intervals.corporate_open_seconds
                if 8 <= ist_hour <= 21
                else cfg.intervals.corporate_offhours_seconds
            )
            if (ent_nse := catalog.get("nse_corporate")) and ent_nse.enabled:
                specs.append(
                    {
                        "schedule_id": "sched_corporate_nse",
                        "job_type": "corporate_announcement_discovery",
                        "provider_id": "nse_corporate",
                        "interval_seconds": corp_iv,
                        "priority": cfg.incremental_queue_priority + 5,
                        "targets": cfg.tracked_companies,
                        "chain_documents": "documents" in cfg.enabled_categories,
                    }
                )
            if (ent_ir := catalog.get("official_ir")) and ent_ir.enabled:
                specs.append(
                    {
                        "schedule_id": "sched_corporate_ir",
                        "job_type": "investor_relations_sync",
                        "provider_id": "official_ir",
                        "interval_seconds": max(corp_iv * 2, 3600),
                        "priority": cfg.incremental_queue_priority + 8,
                        "targets": cfg.tracked_companies,
                        "chain_documents": "documents" in cfg.enabled_categories,
                    }
                )
            if (ent_ya := catalog.get("yahoo_actions")) and ent_ya.enabled:
                specs.append(
                    {
                        "schedule_id": "sched_corporate_actions",
                        "job_type": "corporate_action_discovery",
                        "provider_id": "yahoo_actions",
                        "interval_seconds": cfg.intervals.corporate_actions_seconds,
                        "priority": cfg.incremental_queue_priority + 12,
                        "targets": cfg.tracked_companies,
                    }
                )

        if "fundamentals" in cfg.enabled_categories:
            if (ent_nse := catalog.get("nse_corporate")) and ent_nse.enabled:
                specs.append(
                    {
                        "schedule_id": "sched_fundamentals_nse_xbrl",
                        "job_type": "fundamentals_filing_sync",
                        "provider_id": "nse_corporate",
                        "interval_seconds": max(cfg.intervals.corporate_open_seconds * 2, 1800),
                        "priority": cfg.incremental_queue_priority + 7,
                        "targets": cfg.tracked_companies,
                    }
                )
            if (ent_edgar := catalog.get("sec_edgar")) and ent_edgar.enabled:
                specs.append(
                    {
                        "schedule_id": "sched_fundamentals_sec_edgar",
                        "job_type": "fundamentals_filing_sync",
                        "provider_id": "sec_edgar",
                        "interval_seconds": cfg.intervals.corporate_actions_seconds,
                        "priority": cfg.incremental_queue_priority + 9,
                        "targets": [],
                    }
                )

        if "regulatory" in cfg.enabled_categories:
            reg_specs = [
                ("sched_reg_fx", "fx_reference_sync", "rbi_fx", cfg.intervals.regulatory_fx_seconds),
                ("sched_reg_policy", "monetary_policy_sync", "rbi_policy", cfg.intervals.regulatory_weekly_seconds),
                ("sched_reg_liquidity", "banking_liquidity_sync", "rbi_liquidity", cfg.intervals.regulatory_liquidity_seconds),
                ("sched_reg_yields", "government_yield_sync", "rbi_yields", cfg.intervals.regulatory_liquidity_seconds),
                ("sched_reg_banking", "banking_system_sync", "rbi_banking", cfg.intervals.regulatory_weekly_seconds),
                ("sched_reg_sectoral", "sectoral_credit_sync", "rbi_sectoral", cfg.intervals.regulatory_monthly_seconds),
                ("sched_reg_macro", "macro_context_sync", "rbi_macro", cfg.intervals.regulatory_weekly_seconds),
                ("sched_trai_monthly", "trai_monthly_sync", "trai_monthly", cfg.intervals.regulatory_monthly_seconds),
                ("sched_trai_qpir", "trai_quarterly_sync", "trai_qpir", cfg.intervals.regulatory_monthly_seconds),
            ]
            for sid, jtype, pid, iv in reg_specs:
                if (rent := catalog.get(pid)) and rent.enabled:
                    specs.append(
                        {
                            "schedule_id": sid,
                            "job_type": jtype,
                            "provider_id": pid,
                            "interval_seconds": iv,
                            "priority": cfg.incremental_queue_priority + 15,
                            "targets": [],
                        }
                    )

        if "analytics" in cfg.enabled_categories:
            specs.append(
                {
                    "schedule_id": "sched_analytical_manifest",
                    "job_type": "analytical_refresh",
                    "provider_id": "quantour_ops",
                    "interval_seconds": cfg.intervals.freshness_audit_seconds,
                    "priority": cfg.incremental_queue_priority + 20,
                    "targets": [],
                }
            )
        return specs

    def _plan_or_submit_job(
        self,
        *,
        job_type: str,
        provider_id: str,
        targets: list[str] | None = None,
        priority: int = 50,
        scheduled_at_utc: str | None = None,
        max_attempts: int = 3,
        dependency_job_ids: list[str] | None = None,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> OpsJobRecord:
        if self.dry_run:
            now = datetime.now(timezone.utc).isoformat()
            return OpsJobRecord(
                job_id=f"dryrun_{uuid.uuid4().hex[:12]}",
                job_type=job_type,  # type: ignore[arg-type]
                provider_id=provider_id,
                targets=list(targets or []),
                priority=priority,
                scheduled_at_utc=scheduled_at_utc or now,
                state="waiting_for_dependency" if dependency_job_ids else "queued",
                max_attempts=max_attempts,
                dependency_job_ids=list(dependency_job_ids or []),
                payload=dict(payload or {}),
                idempotency_key=idempotency_key,
                created_at_utc=now,
                updated_at_utc=now,
            )
        return self.store.submit_job(
            job_type=job_type,  # type: ignore[arg-type]
            provider_id=provider_id,
            targets=targets,
            priority=priority,
            scheduled_at_utc=scheduled_at_utc,
            max_attempts=max_attempts,
            dependency_job_ids=dependency_job_ids,
            payload=payload,
            idempotency_key=idempotency_key,
        )

    def _allowed_execution_filters(self) -> tuple[set[str], set[str]]:
        """Derive job-type and provider allowlists from active config & profile."""
        cfg = self.config
        cat_to_jobs: dict[str, set[str]] = {
            "market": {"market_quote_refresh", "market_candle_sync", "market_historical_backfill", "market_stream"},
            "corporate": {"corporate_announcement_discovery", "corporate_action_discovery", "earnings_release_discovery", "investor_relations_sync"},
            "fundamentals": {"fundamentals_filing_sync", "financial_observation_validation", "financial_reconciliation", "financial_promotion"},
            "regulatory": {
                "fx_reference_sync",
                "monetary_policy_sync",
                "banking_liquidity_sync",
                "government_yield_sync",
                "banking_system_sync",
                "sectoral_credit_sync",
                "monetary_aggregate_sync",
                "macro_context_sync",
                "trai_monthly_sync",
                "trai_quarterly_sync",
            },
            "documents": {"financial_document_download", "financial_document_extraction", "document_chunking", "rag_index_refresh"},
            "analytics": {"analytical_refresh", "cache_maintenance"},
            "bundles": {"dataset_bundle_generation"},
        }
        allowed_jobs: set[str] = set()
        for cat in cfg.enabled_categories:
            allowed_jobs |= cat_to_jobs.get(cat, set())
        allowed_providers = (set(cfg.enabled_providers) - set(cfg.disabled_providers)) | {"quantour_ops", "quantour_rag"}
        if cfg.profile == "offline":
            offline_safe_jobs = {
                "document_chunking",
                "rag_index_refresh",
                "financial_observation_validation",
                "financial_reconciliation",
                "financial_promotion",
                "analytical_refresh",
                "dataset_bundle_generation",
                "cache_maintenance",
            }
            allowed_jobs &= offline_safe_jobs
            allowed_providers &= {"manual_regulatory_import", "quantour_ops", "quantour_rag"}
        return allowed_jobs, allowed_providers

    def evaluate_schedules_once(self, now_utc: datetime | None = None) -> list[OpsJobRecord]:
        """Inspect persistent watermarks, recover missed windows, and enqueue due jobs."""
        now = now_utc or datetime.now(timezone.utc)
        existing = self.store.get_schedules()
        enqueued: list[OpsJobRecord] = []

        active_specs = self._source_schedule_specs(now)
        active_ids = {s["schedule_id"] for s in active_specs}

        for spec in active_specs:
            sid = spec["schedule_id"]
            iv = int(spec["interval_seconds"])
            prev = existing.get(sid)
            due = False
            misfired = 0
            if prev is None or not prev.get("next_run_utc"):
                due = True
            else:
                next_dt = datetime.fromisoformat(str(prev["next_run_utc"]))
                if next_dt.tzinfo is None:
                    next_dt = next_dt.replace(tzinfo=timezone.utc)
                if now >= next_dt:
                    due = True
                    if (now - next_dt).total_seconds() > iv * 1.5:
                        misfired = 1

            next_run = (now + timedelta(seconds=iv)).isoformat()
            if due:
                job = self._plan_or_submit_job(
                    job_type=spec["job_type"],
                    provider_id=spec["provider_id"],
                    targets=spec.get("targets"),
                    priority=int(spec["priority"]),
                    scheduled_at_utc=now.isoformat(),
                    max_attempts=self.config.max_attempts,
                    payload=spec.get("payload") or {},
                    idempotency_key=f"sched:{sid}",
                )
                enqueued.append(job)
                if spec.get("chain_documents"):
                    doc_job = self._plan_or_submit_job(
                        job_type="financial_document_extraction",
                        provider_id="quantour_rag",
                        priority=int(spec["priority"]) + 5,
                        dependency_job_ids=[job.job_id],
                        payload={"allow_partial_deps": True},
                        idempotency_key=f"docchain:{job.job_id}",
                    )
                    enqueued.append(doc_job)
                if not self.dry_run:
                    self.store.upsert_schedule(
                        schedule_id=sid,
                        job_type=spec["job_type"],
                        provider_id=spec["provider_id"],
                        interval_seconds=iv,
                        enabled=True,
                        last_scheduled_utc=now.isoformat(),
                        last_job_id=job.job_id,
                        last_status="enqueued",
                        next_run_utc=next_run,
                        misfire_increment=misfired,
                    )
            elif not self.dry_run and prev is not None and (int(prev.get("interval_seconds", iv)) != iv or not prev.get("enabled", True)):
                self.store.upsert_schedule(
                    schedule_id=sid,
                    job_type=spec["job_type"],
                    provider_id=spec["provider_id"],
                    interval_seconds=iv,
                    enabled=True,
                    next_run_utc=prev["next_run_utc"],
                )
        if not self.dry_run:
            for sid, prev in existing.items():
                if sid.startswith("sched_market_") and sid not in active_ids and prev.get("enabled", True):
                    self.store.upsert_schedule(
                        schedule_id=sid,
                        job_type=str(prev["job_type"]),
                        provider_id=str(prev["provider_id"]),
                        interval_seconds=int(prev["interval_seconds"]),
                        enabled=False,
                        next_run_utc=prev.get("next_run_utc"),
                        last_status="session_inactive",
                    )
        return enqueued

    def enqueue_sync_jobs(
        self,
        *,
        category: str = "all",
        provider_id: str | None = None,
        company_id: str | None = None,
    ) -> list[OpsJobRecord]:
        """Submit explicit one-shot incremental sync jobs respecting category/provider filters."""
        cfg = self.config
        catalog = build_provider_catalog(cfg)
        now = datetime.now(timezone.utc).isoformat()
        targets_co = [company_id] if company_id else list(cfg.tracked_companies)
        jobs: list[OpsJobRecord] = []

        if (category in {"all", "market"}) and (provider_id in {None, "yahoo_finance_market"}) and (mkt_e := catalog.get("yahoo_finance_market")) and mkt_e.enabled:
            jobs.append(
                self._plan_or_submit_job(
                    job_type="market_candle_sync",
                    provider_id="yahoo_finance_market",
                    targets=list(cfg.watchlist_symbols),
                    priority=cfg.incremental_queue_priority,
                    scheduled_at_utc=now,
                    payload={"intervals": ["5m", "1d"]},
                )
            )
        if category in {"all", "corporate"}:
            if provider_id is None:
                corp_provs = ["nse_corporate", "official_ir", "yahoo_actions"]
            elif provider_id in {"nse_corporate", "official_ir", "yahoo_actions"}:
                corp_provs = [provider_id]
            elif category == "corporate" and provider_id == "sec_edgar":
                corp_provs = ["sec_edgar"]
            else:
                corp_provs = []
            for cpid in corp_provs:
                cent = catalog.get(cpid)
                if cent is None or not cent.enabled:
                    continue
                jtype = "corporate_action_discovery" if cpid == "yahoo_actions" else (
                    "investor_relations_sync" if cpid == "official_ir" else "corporate_announcement_discovery"
                )
                j = self._plan_or_submit_job(
                    job_type=jtype,
                    provider_id=cpid,
                    targets=targets_co,
                    priority=cfg.incremental_queue_priority + 2,
                    scheduled_at_utc=now,
                )
                jobs.append(j)
        if category in {"all", "fundamentals"}:
            fund_provs: list[str]
            if provider_id is None:
                fund_provs = ["nse_corporate", "sec_edgar"]
            elif provider_id in {"nse_xbrl", "nse_corporate"}:
                fund_provs = ["nse_corporate"]
            elif provider_id == "sec_edgar":
                fund_provs = ["sec_edgar"]
            else:
                fund_provs = []
            for fpid in fund_provs:
                fent = catalog.get(fpid)
                if fent is None or not fent.enabled:
                    continue
                jobs.append(
                    self._plan_or_submit_job(
                        job_type="fundamentals_filing_sync",
                        provider_id=fpid,
                        targets=[company_id] if company_id else ([] if fpid == "sec_edgar" else targets_co),
                        priority=cfg.incremental_queue_priority + 4,
                        scheduled_at_utc=now,
                    )
                )
        if category in {"all", "regulatory"}:
            reg_pairs = [
                ("fx_reference_sync", "rbi_fx"),
                ("monetary_policy_sync", "rbi_policy"),
                ("banking_liquidity_sync", "rbi_liquidity"),
                ("government_yield_sync", "rbi_yields"),
                ("banking_system_sync", "rbi_banking"),
                ("sectoral_credit_sync", "rbi_sectoral"),
                ("macro_context_sync", "rbi_macro"),
                ("trai_monthly_sync", "trai_monthly"),
                ("trai_quarterly_sync", "trai_qpir"),
            ]
            for jtype, rpid in reg_pairs:
                if provider_id and provider_id not in {rpid, "rbi", "trai"}:
                    continue
                if provider_id == "rbi" and not rpid.startswith("rbi_"):
                    continue
                if provider_id == "trai" and not rpid.startswith("trai_"):
                    continue
                if (rent := catalog.get(rpid)) is None or not rent.enabled:
                    continue
                jobs.append(
                    self._plan_or_submit_job(
                        job_type=jtype,
                        provider_id=rpid,
                        priority=cfg.incremental_queue_priority + 5,
                        scheduled_at_utc=now,
                    )
                )
        if category in {"all", "documents"} and provider_id is None:
            deps = [j.job_id for j in jobs if j.job_type in {"corporate_announcement_discovery", "investor_relations_sync"}]
            jobs.append(
                self._plan_or_submit_job(
                    job_type="financial_document_extraction",
                    provider_id="quantour_rag",
                    priority=cfg.incremental_queue_priority + 8,
                    scheduled_at_utc=now,
                    dependency_job_ids=deps,
                    payload={"allow_partial_deps": True},
                )
            )
        if jobs and provider_id is None and "analytics" in cfg.enabled_categories:
            jobs.append(
                self._plan_or_submit_job(
                    job_type="analytical_refresh",
                    provider_id="quantour_ops",
                    priority=cfg.incremental_queue_priority + 15,
                    scheduled_at_utc=now,
                    dependency_job_ids=[j.job_id for j in jobs],
                    payload={"allow_partial_deps": True},
                )
            )
        return jobs

    def enqueue_backfill_job(
        self,
        *,
        category: str,
        years: int | None = None,
        months: int | None = None,
    ) -> OpsJobRecord:
        """Submit a lower-priority resumable historical backfill job honoring requested windows."""
        now = datetime.now(timezone.utc).isoformat()
        cat = category.lower().strip()
        if cat == "market":
            return self._plan_or_submit_job(
                job_type="market_historical_backfill",
                provider_id="yahoo_finance_market",
                targets=list(self.config.watchlist_symbols),
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload={"years": years if years is not None else self.config.backfill_windows.market_years, "intervals": ["1d", "1wk", "1mo"]},
            )
        if cat == "corporate":
            return self._plan_or_submit_job(
                job_type="corporate_announcement_discovery",
                provider_id="nse_corporate",
                targets=list(self.config.tracked_companies),
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload={"backfill_months": months if months is not None else self.config.backfill_windows.corporate_months},
            )
        if cat == "fundamentals":
            return self._plan_or_submit_job(
                job_type="fundamentals_filing_sync",
                provider_id="nse_corporate",
                targets=list(self.config.tracked_companies),
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload={"backfill_months": months if months is not None else self.config.backfill_windows.corporate_months},
            )
        if cat == "fx":
            return self._plan_or_submit_job(
                job_type="fx_reference_sync",
                provider_id="rbi_fx",
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload={"backfill": True, "fx_years": years if years is not None else self.config.backfill_windows.fx_years},
            )
        if cat in {"telecom-subscribers", "trai", "telecom"}:
            return self._plan_or_submit_job(
                job_type="trai_monthly_sync",
                provider_id="trai_monthly",
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload={"backfill": True, "trai_months": months if months is not None else self.config.backfill_windows.telecom_months},
            )
        if cat in {"banking", "regulatory"}:
            eff_years = years if years is not None else 5
            payload: dict[str, Any] = {
                "backfill": True,
                "banking_years": eff_years,
                "sectoral_years": eff_years,
            }
            if cat == "regulatory":
                payload["fx_years"] = years if years is not None else self.config.backfill_windows.fx_years
                payload["trai_months"] = months if months is not None else self.config.backfill_windows.telecom_months
                targets = ["fx", "monetary_policy", "liquidity", "yields", "banking_system", "sectoral_credit", "macro_context", "telecom_regulatory"]
            else:
                targets = ["banking_system"]
            return self._plan_or_submit_job(
                job_type="banking_system_sync",
                provider_id="rbi_banking",
                targets=targets,
                priority=self.config.backfill_queue_priority,
                scheduled_at_utc=now,
                payload=payload,
            )
        raise ValueError(f"Unsupported backfill category '{category}'.")

    def run_pending_queue(self, *, max_jobs: int = 20, allowed_job_ids: set[str] | None = None) -> list[OpsJobRecord]:
        """Drain currently runnable queued jobs using work-stealing completion loops."""
        if self.dry_run:
            return []
        self.store.recover_stale_jobs()
        complete_resolved_fundamentals_jobs(self.store)
        allowed_jobs, allowed_providers = self._allowed_execution_filters()
        executed: list[OpsJobRecord] = []
        max_w = max(1, int(self.config.max_concurrent_jobs))
        in_flight: dict[Future[OpsJobRecord], OpsJobRecord] = {}
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            while (len(executed) + len(in_flight)) < max_jobs or in_flight:
                while not self._stop_requested and len(in_flight) < max_w and (len(executed) + len(in_flight)) < max_jobs:
                    leased = self.store.acquire_next_runnable_job(
                        lease_owner=self.lease_owner,
                        lease_seconds=180,
                        per_provider_limit=self.config.per_provider_concurrency,
                        allowed_job_types=allowed_jobs,
                        allowed_providers=allowed_providers,
                        allowed_job_ids=allowed_job_ids,
                    )
                    if leased is None:
                        break
                    fut = pool.submit(
                        execute_ops_job,
                        leased,
                        config=self.config,
                        ops_store=self.store,
                        dry_run=False,
                        logger=self.logger,
                    )
                    in_flight[fut] = leased
                if not in_flight:
                    break
                done_futs, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                for dfut in done_futs:
                    in_flight.pop(dfut, None)
                    res_job = dfut.result()
                    executed.append(res_job)
                    if res_job.idempotency_key and res_job.idempotency_key.startswith("sched:"):
                        sid = res_job.idempotency_key.split(":", 1)[1]
                        self.store.record_schedule_run_outcome(
                            sid,
                            last_status=res_job.state,
                            last_run_utc=res_job.ended_at_utc or res_job.updated_at_utc,
                            last_job_id=res_job.job_id,
                        )
        return executed

    def _write_state_file(self, *, stopped_cleanly: bool = False) -> None:
        p = scheduler_state_file(self.store.db_path)
        payload = {
            "pid": os.getpid(),
            "profile": self.config.profile,
            "timezone": self.config.timezone,
            "dry_run": self.dry_run,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "stopped_cleanly": stopped_cleanly,
        }
        atomic_write_bytes(p, json.dumps(payload, indent=2).encode("utf-8"))

    def run_forever(self, *, poll_seconds: float = 5.0, max_ticks: int | None = None) -> int:
        """Run source-aware continuous acquisition loop under single-instance OS lock."""
        from contextlib import nullcontext

        lock_ctx = nullcontext() if self.dry_run else scheduler_single_instance_lock(scheduler_lock_file(self.store.db_path))
        with lock_ctx:
            if not self.dry_run:
                self.store.recover_stale_jobs()

            def _handle_sig(_signum: int, _frame: Any) -> None:
                self.request_stop()

            try:
                signal.signal(signal.SIGTERM, _handle_sig)
                signal.signal(signal.SIGINT, _handle_sig)
            except Exception:
                pass

            log_ops_event(
                self.logger,
                component="ops.scheduler",
                event_type="started",
                message=f"Scheduler started (profile={self.config.profile}, dry_run={self.dry_run})",
            )
            ticks = 0
            try:
                while not self._stop_requested:
                    if not self.dry_run:
                        self._write_state_file(stopped_cleanly=False)
                    self.evaluate_schedules_once()
                    self.run_pending_queue(max_jobs=16)
                    ticks += 1
                    if max_ticks is not None and ticks >= max_ticks:
                        break
                    for _ in range(max(1, int(poll_seconds * 2))):
                        if self._stop_requested:
                            break
                        time.sleep(0.5)
            finally:
                if not self.dry_run:
                    self._write_state_file(stopped_cleanly=True)
                log_ops_event(self.logger, component="ops.scheduler", event_type="stopped", message="Scheduler stopped cleanly")
        return 0
