"""Corporate Intelligence orchestration service: sync, backfill, dedup, manual import, and query API."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
import uuid

from quantour.corporate.actions import compute_corporate_action_analytics, reconcile_corporate_actions
from quantour.corporate.classifier import DeterministicAnnouncementClassifier
from quantour.corporate.dedup import reconcile_announcements_to_events
from quantour.corporate.models import (
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    EarningsCalendarEventRecord,
    CorporateDocumentRecord,
    CorporateEntitySpec,
    CorporateEventRecord,
    EarningsReleaseRecord,
    ProviderHealthStatus,
)
from quantour.corporate.providers import (
    BseCorporateProvider,
    EdgarCorporateProvider,
    NseCorporateProvider,
    OfficialIrProvider,
    ProviderFetchResult,
    YahooActionsProvider,
)
from quantour.corporate.registry import CorporateRegistry, get_corporate_registry
from quantour.corporate.storage import CorporateStore


def _new_run_id(prefix: str = "corp") -> str:
    return f"{prefix}_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"


class CorporateService:
    """High-level orchestration layer for Corporate Intelligence (Part 2)."""

    def __init__(
        self,
        *,
        store: CorporateStore | None = None,
        registry: CorporateRegistry | None = None,
        market_service: Any | None = None,
        allow_market_cache: bool = True,
        read_only: bool = False,
        nse_provider: NseCorporateProvider | None = None,
        bse_provider: BseCorporateProvider | None = None,
        ir_provider: OfficialIrProvider | None = None,
        edgar_provider: EdgarCorporateProvider | None = None,
        yahoo_provider: YahooActionsProvider | None = None,
    ) -> None:
        self.read_only = read_only
        self.allow_market_cache = allow_market_cache
        self.registry = registry or get_corporate_registry()
        self.store = store or CorporateStore(read_only=read_only)
        self._market_service = market_service if allow_market_cache else None
        self.classifier = DeterministicAnnouncementClassifier(self.registry)

        self.providers = {
            "nse_corporate": nse_provider
            or NseCorporateProvider(self.registry.provider("nse_corporate"), classifier=self.classifier),
            "bse_corporate": bse_provider
            or BseCorporateProvider(
                self.registry.provider("bse_corporate"),
                registry=self.registry,
                classifier=self.classifier,
            ),
            "official_ir": ir_provider
            or OfficialIrProvider(
                self.registry.provider("official_ir"),
                registry=self.registry,
                classifier=self.classifier,
            ),
            "sec_edgar": edgar_provider
            or EdgarCorporateProvider(self.registry.provider("sec_edgar"), classifier=self.classifier),
            "yahoo_actions": yahoo_provider
            or YahooActionsProvider(self.registry.provider("yahoo_actions")),
        }

    @property
    def market_service(self) -> Any:
        if not self.allow_market_cache:
            return None
        if self._market_service is None:
            from quantour.market.service import MarketService

            self._market_service = MarketService(read_only=True)
        return self._market_service

    def ensure_initialized(self) -> None:
        if self.read_only:
            return
        self.store.initialize(self.registry)

    def _resolve_entity(self, entity_key: str) -> CorporateEntitySpec:
        return self.registry.require(entity_key)

    def health_status(self, *, live_probe: bool = True) -> list[ProviderHealthStatus]:
        statuses: list[ProviderHealthStatus] = []
        now = datetime.now(UTC)
        for pid, provider in self.providers.items():
            cfg = self.registry.provider(pid)
            if not cfg.enabled:
                statuses.append(
                    ProviderHealthStatus(
                        provider_id=pid,
                        status="disabled",
                        checked_at_utc=now,
                        message="Provider disabled in providers.yaml",
                        capabilities=cfg.supported_capabilities,
                    )
                )
                continue
            if live_probe:
                statuses.append(provider.health_check())
            else:
                # Non-network capability status summary
                default_status = "blocked_403" if pid == "bse_corporate" else ("unconfigured" if pid == "sec_edgar" else "healthy")
                statuses.append(
                    ProviderHealthStatus(
                        provider_id=pid,
                        status=default_status,  # type: ignore[arg-type]
                        checked_at_utc=now,
                        message=cfg.notes or f"{cfg.display_name} configured ({cfg.license_class}).",
                        capabilities=cfg.supported_capabilities,
                    )
                )
        return statuses

    def _merge_entity_reconciliation(self, entity_id: str) -> tuple[int, int]:
        """Reconcile all stored announcements & actions for one entity atomically."""
        all_anns = self.store.load_all_announcements(entity_id=entity_id)
        updated_anns, events, links = reconcile_announcements_to_events(all_anns)
        if updated_anns:
            self.store.upsert_announcements(updated_anns)
            self.store.replace_entity_events(entity_id, events, links)

        raw_actions = self.store.query_actions(entity_id=entity_id, limit=500)
        reconciled_actions = reconcile_corporate_actions(raw_actions)
        if raw_actions or reconciled_actions:
            self.store.replace_entity_actions(entity_id, reconciled_actions)
            for act in reconciled_actions:
                if act.validation_status in {"warning", "quarantined"}:
                    self.store.record_quality_event(
                        event_id=f"dq_{act.action_id}",
                        entity_id=entity_id,
                        provider=act.primary_provider,
                        severity=act.validation_status,
                        category="corporate_action_validation",
                        message="; ".join(act.validation_notes) or act.original_description,
                        details={"action_id": act.action_id, "action_type": act.action_type},
                    )
        return len(events), len(reconciled_actions)

    def _persist_fetch_result(
        self,
        entity: CorporateEntitySpec,
        res: ProviderFetchResult,
        *,
        to_date_val: date,
        operation: str,
        reconcile_entity: bool = True,
    ) -> dict[str, Any]:
        started = datetime.now(UTC)
        if res.announcements:
            self.store.upsert_announcements(res.announcements)
        if res.actions:
            self.store.upsert_actions(res.actions)
        if res.calendar:
            self.store.upsert_calendar(res.calendar)
        if res.earnings_releases:
            self.store.upsert_earnings_releases(res.earnings_releases)
        if res.documents:
            self.store.upsert_documents(res.documents)

        events_count = 0
        actions_count = len(res.actions)
        if reconcile_entity and (res.announcements or res.actions):
            events_count, actions_count = self._merge_entity_reconciliation(entity.entity_id)

        run_status = "completed"
        err_msg: str | None = None
        if res.health and res.health.status == "blocked_403":
            run_status = "blocked_403"
            err_msg = res.health.message
        elif res.failed_datasets or res.warnings:
            err_parts = [f"{k}: {v}" for k, v in sorted(res.dataset_errors.items())] + list(res.warnings)
            err_msg = " | ".join(dict.fromkeys(err_parts))[:500]
            has_any_data = bool(
                res.announcements or res.actions or res.calendar or res.earnings_releases or res.documents or res.succeeded_datasets
            )
            run_status = "partial" if has_any_data else "failed"

        ann_failed = (
            "announcements" in res.failed_datasets
            or "financial_results" in res.failed_datasets
            or (run_status in {"blocked_403", "failed"})
            or (bool(res.warnings) and "announcements" not in res.succeeded_datasets and res.provider_id in {"nse_corporate", "official_ir", "sec_edgar"})
        )

        if res.health is None or res.health.status != "blocked_403":
            ann_cursor_date = to_date_val if (not ann_failed and ("announcements" in res.succeeded_datasets or run_status == "completed")) else None
            self.store.update_cursor(
                res.provider_id,
                entity.entity_id,
                "announcements",
                cursor_date=ann_cursor_date,
                records_total=len(res.announcements) + len(res.actions),
                last_error=(
                    res.dataset_errors.get("announcements")
                    or res.dataset_errors.get("financial_results")
                    or (err_msg if ann_failed or run_status != "completed" else None)
                ),
            )
            for ds_name in ("financial_results", "actions", "calendar"):
                if ds_name in res.succeeded_datasets or ds_name in res.failed_datasets:
                    ds_ok = ds_name not in res.failed_datasets
                    rec_cnt = (
                        len(res.earnings_releases)
                        if ds_name == "financial_results"
                        else (len(res.actions) if ds_name == "actions" else len(res.calendar))
                    )
                    self.store.update_cursor(
                        res.provider_id,
                        entity.entity_id,
                        ds_name,
                        cursor_date=to_date_val if ds_ok else None,
                        records_total=rec_cnt,
                        last_error=res.dataset_errors.get(ds_name) if not ds_ok else None,
                    )

        if res.failed_datasets:
            self.store.record_quality_event(
                event_id=f"dq_sync_{res.provider_id}_{entity.entity_id}_{to_date_val.isoformat()}",
                entity_id=entity.entity_id,
                provider=res.provider_id,
                severity="warning" if run_status == "partial" else "error",
                category="provider_sync_incomplete",
                message=err_msg or f"Incomplete sync datasets: {sorted(res.failed_datasets)}",
                details={"failed_datasets": sorted(res.failed_datasets), "succeeded_datasets": sorted(res.succeeded_datasets)},
            )

        self.store.record_run(
            run_id=_new_run_id(operation),
            operation=operation,
            provider=res.provider_id,
            entity_id=entity.entity_id,
            status=run_status,
            announcements_discovered=len(res.announcements),
            events_reconciled=events_count,
            actions_upserted=actions_count,
            documents_registered=len(res.documents),
            started_at_utc=started,
            error_message=err_msg,
            details={"warnings": res.warnings, "requests_made": res.requests_made},
        )
        return {
            "provider": res.provider_id,
            "entity_id": entity.entity_id,
            "status": run_status,
            "announcements_discovered": len(res.announcements),
            "events_reconciled": events_count,
            "actions_upserted": actions_count,
            "calendar_events": len(res.calendar),
            "earnings_releases": len(res.earnings_releases),
            "documents_registered": len(res.documents),
            "requests_made": res.requests_made,
            "warnings": res.warnings,
        }

    def sync_entity(
        self,
        entity_key: str,
        *,
        providers: list[str] | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        lookback_days: int = 90,
        overlap_days: int = 7,
        include_annual_reports: bool = True,
        min_annual_report_year: int | None = None,
    ) -> dict[str, Any]:
        """Synchronize corporate disclosures, results, actions, and calendar for one entity."""
        if self.read_only:
            raise PermissionError("Cannot sync corporate disclosures on a read-only CorporateService.")
        self.ensure_initialized()
        entity = self._resolve_entity(entity_key)
        end_d = to_date or date.today()
        chosen = providers or ["nse_corporate", "official_ir", "yahoo_actions", "sec_edgar"]

        provider_reports: list[dict[str, Any]] = []
        for pid in chosen:
            if pid not in self.providers:
                raise ValueError(f"Unknown corporate provider: {pid!r}")
            provider = self.providers[pid]
            if from_date is not None:
                start_d = from_date
            else:
                cursor_d = self.store.get_cursor(pid, entity.entity_id, "announcements")
                start_d = (cursor_d - timedelta(days=overlap_days)) if cursor_d else (end_d - timedelta(days=lookback_days))

            if pid == "nse_corporate":
                assert isinstance(provider, NseCorporateProvider)
                fetch_res = provider.fetch_entity(
                    entity,
                    from_date=start_d,
                    to_date=end_d,
                    include_annual_reports=include_annual_reports,
                    min_annual_report_year=min_annual_report_year,
                )
            else:
                fetch_res = provider.fetch_entity(entity, from_date=start_d, to_date=end_d)

            report = self._persist_fetch_result(
                entity,
                fetch_res,
                to_date_val=end_d,
                operation="incremental_sync",
                reconcile_entity=False,
            )
            provider_reports.append(report)

        events_total, actions_total = self._merge_entity_reconciliation(entity.entity_id)

        earnings_pipeline: dict[str, Any] | None = None
        if not self.read_only:
            try:
                from quantour.corporate.earnings import process_earnings_releases

                earnings_pipeline = process_earnings_releases(
                    self,
                    entity_key=entity.entity_id,
                    download_xbrl=bool(providers is None or "nse_corporate" in (providers or [])),
                    limit=20,
                    only_pending=True,
                )
            except Exception as exc:
                earnings_pipeline = {"error": str(exc)[:200]}

        return {
            "entity_id": entity.entity_id,
            "display_name": entity.display_name,
            "end_date": str(end_d),
            "events_reconciled_total": events_total,
            "actions_total": actions_total,
            "providers": provider_reports,
            "earnings_pipeline": earnings_pipeline,
        }

    def backfill_all(
        self,
        *,
        entity_keys: list[str] | None = None,
        providers: list[str] | None = None,
        lookback_months: int = 24,
        annual_report_years: int = 5,
    ) -> dict[str, Any]:
        """Run resumable multi-entity historical corporate disclosure backfill."""
        if self.read_only:
            raise PermissionError("Cannot run backfill on a read-only CorporateService.")
        self.ensure_initialized()
        entities = [self._resolve_entity(k) for k in entity_keys] if entity_keys else self.registry.entities()
        end_d = date.today()
        start_d = end_d - timedelta(days=lookback_months * 31)
        min_ar_year = end_d.year - annual_report_years

        results: list[dict[str, Any]] = []
        for ent in entities:
            rep = self.sync_entity(
                ent.entity_id,
                providers=providers or ["nse_corporate", "official_ir", "yahoo_actions"],
                from_date=start_d,
                to_date=end_d,
                include_annual_reports=True,
                min_annual_report_year=min_ar_year,
            )
            results.append(rep)

        return {
            "lookback_months": lookback_months,
            "annual_report_years": annual_report_years,
            "from_date": str(start_d),
            "to_date": str(end_d),
            "entities_processed": len(results),
            "results": results,
            "coverage": self.store.coverage_summary(),
        }

    def import_bse_file(
        self,
        path: Path | str,
        *,
        kind: str = "announcements",
        default_entity_key: str | None = None,
    ) -> dict[str, Any]:
        """Import authorized BSE CSV/JSON disclosures or corporate actions into warehouse."""
        if self.read_only:
            raise PermissionError("Cannot import BSE file on a read-only CorporateService.")
        self.ensure_initialized()
        default_entity_id = self._resolve_entity(default_entity_key).entity_id if default_entity_key else None
        bse = self.providers["bse_corporate"]
        assert isinstance(bse, BseCorporateProvider)
        res = bse.import_from_file(Path(path), kind=kind, default_entity_id=default_entity_id)
        return self._persist_imported_batch(res, operation="bse_manual_import")

    def import_bse_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        kind: str = "announcements",
        default_entity_key: str | None = None,
    ) -> dict[str, Any]:
        """Import authorized BSE rows directly from structured API/CLI payload."""
        if self.read_only:
            raise PermissionError("Cannot import BSE rows on a read-only CorporateService.")
        self.ensure_initialized()
        default_entity_id = self._resolve_entity(default_entity_key).entity_id if default_entity_key else None
        bse = self.providers["bse_corporate"]
        assert isinstance(bse, BseCorporateProvider)
        res = (
            bse.import_actions_rows(rows, default_entity_id=default_entity_id)
            if kind == "actions"
            else bse.import_announcements_rows(rows, default_entity_id=default_entity_id)
        )
        return self._persist_imported_batch(res, operation="bse_manual_import")

    def _persist_imported_batch(self, res: ProviderFetchResult, *, operation: str) -> dict[str, Any]:
        touched_entities = {
            *[a.entity_id for a in res.announcements],
            *[a.entity_id for a in res.actions],
            *[d.entity_id for d in res.documents],
        }
        if res.announcements:
            self.store.upsert_announcements(res.announcements)
        if res.actions:
            self.store.upsert_actions(res.actions)
        if res.documents:
            self.store.upsert_documents(res.documents)

        events_reconciled = 0
        actions_total = 0
        for eid in touched_entities:
            ev_cnt, act_cnt = self._merge_entity_reconciliation(eid)
            events_reconciled += ev_cnt
            actions_total += act_cnt

        self.store.record_run(
            run_id=_new_run_id(operation),
            operation=operation,
            provider=res.provider_id,
            entity_id=next(iter(touched_entities), None) if len(touched_entities) == 1 else None,
            status="completed" if not res.warnings else "completed_with_warnings",
            announcements_discovered=len(res.announcements),
            events_reconciled=events_reconciled,
            actions_upserted=actions_total,
            documents_registered=len(res.documents),
            started_at_utc=datetime.now(UTC),
            error_message=" | ".join(res.warnings[:5]) if res.warnings else None,
        )
        return {
            "provider": res.provider_id,
            "entities_updated": sorted(touched_entities),
            "announcements_imported": len(res.announcements),
            "actions_imported": len(res.actions),
            "documents_registered": len(res.documents),
            "events_reconciled": events_reconciled,
            "warnings": res.warnings,
        }

    def register_manual_ir_document(
        self,
        *,
        entity_key: str,
        file_path: Path | str,
        title: str | None = None,
        document_type: str = "financial_results",
        reporting_period: str | None = None,
        reporting_scope: str | None = None,
        publication_date: date | None = None,
        source_url: str | None = None,
    ) -> dict[str, Any]:
        """Register an authorized local IR document into announcements, events, and documents."""
        if self.read_only:
            raise PermissionError("Cannot register IR document on a read-only CorporateService.")
        self.ensure_initialized()
        entity = self._resolve_entity(entity_key)
        ir_prov = self.providers["official_ir"]
        assert isinstance(ir_prov, OfficialIrProvider)
        ann, doc = ir_prov.register_manual_document(
            entity=entity,
            file_path=Path(file_path),
            title=title,
            document_type=document_type,
            reporting_period=reporting_period,
            reporting_scope=reporting_scope,
            publication_date=publication_date,
            source_url=source_url,
        )
        self.store.upsert_announcements([ann])
        self.store.upsert_documents([doc])
        ev_cnt, _ = self._merge_entity_reconciliation(entity.entity_id)
        return {
            "entity_id": entity.entity_id,
            "announcement": ann.model_dump(mode="json"),
            "document": doc.model_dump(mode="json"),
            "events_reconciled": ev_cnt,
        }

    # --- Read / Query APIs ---

    def list_entities(self, *, industry: str | None = None, listed_only: bool = False) -> list[dict[str, Any]]:
        entities = self.registry.entities(industry=industry, listed_only=listed_only)
        summary_by_ent = {row["entity_id"]: row for row in self.store.coverage_summary().get("by_entity", [])}
        quotes: dict[str, Any] = {}
        try:
            if self.allow_market_cache and self.market_service is not None and self.market_service.store.exists():
                syms = [e.market_symbol for e in entities if e.market_symbol]
                quotes = self.market_service.store.get_latest_quotes(syms)
        except Exception:
            quotes = {}

        out: list[dict[str, Any]] = []
        for ent in entities:
            stats = summary_by_ent.get(ent.entity_id, {})
            q = quotes.get(ent.market_symbol) if ent.market_symbol else None
            out.append(
                {
                    **ent.model_dump(mode="json"),
                    "relationships": [r.model_dump(mode="json") for r in self.registry.relationships_for(ent.entity_id)],
                    "counts": {
                        "announcements": stats.get("announcements", 0),
                        "events": stats.get("events", 0),
                        "actions": stats.get("actions", 0),
                        "earnings_releases": stats.get("earnings_releases", 0),
                    },
                    "latest_publication_utc": stats.get("latest_publication_utc"),
                    "market_quote": (
                        {
                            "symbol": ent.market_symbol,
                            "price": q.price,
                            "change_pct": q.change_pct if q.change_pct is not None else q.calculated_change_pct,
                            "as_of_utc": (q.market_time_utc or q.acquired_at_utc).isoformat()
                            if (q.market_time_utc or q.acquired_at_utc)
                            else None,
                            "freshness_state": q.freshness_state,
                        }
                        if q is not None
                        else None
                    ),
                }
            )
        return out

    def get_entity_profile(self, entity_key: str) -> dict[str, Any]:
        ent = self._resolve_entity(entity_key)
        all_rows = self.list_entities()
        base = next((r for r in all_rows if r["entity_id"] == ent.entity_id), ent.model_dump(mode="json"))
        base["identity_revisions"] = [r.model_dump(mode="json") for r in self.registry.identity_revisions_for(ent.entity_id)]
        base["recent_events"] = [e.model_dump(mode="json") for e in self.store.query_events(entity_id=ent.entity_id, limit=15)[0]]
        base["recent_actions"] = [a.model_dump(mode="json") for a in self.store.query_actions(entity_id=ent.entity_id, limit=10)]
        base["upcoming_calendar"] = [c.model_dump(mode="json") for c in self.store.query_calendar(entity_id=ent.entity_id, start_date=date.today(), limit=10)]
        base["recent_earnings_releases"] = [r.model_dump(mode="json") for r in self.store.query_earnings_releases(entity_id=ent.entity_id, limit=12)]
        return base

    def list_announcements(
        self,
        *,
        entity_key: str | None = None,
        industry: str | None = None,
        category: str | None = None,
        provider: str | None = None,
        materiality: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        items, total = self.store.query_announcements(
            entity_id=eid,
            industry=industry,
            category=category,
            provider=provider,
            materiality=materiality,
            start_date=start_date,
            end_date=end_date,
            search=search,
            limit=limit,
            offset=offset,
        )
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [i.model_dump(mode="json") for i in items],
        }

    def list_events(
        self,
        *,
        entity_key: str | None = None,
        industry: str | None = None,
        category: str | None = None,
        provider: str | None = None,
        materiality: str | None = None,
        reporting_period: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        items, total = self.store.query_events(
            entity_id=eid,
            industry=industry,
            category=category,
            provider=provider,
            materiality=materiality,
            reporting_period=reporting_period,
            start_date=start_date,
            end_date=end_date,
            search=search,
            limit=limit,
            offset=offset,
        )
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [i.model_dump(mode="json") for i in items],
        }

    def get_event_detail(self, event_id: str) -> dict[str, Any]:
        detail = self.store.get_event_details(event_id)
        if detail is None:
            raise KeyError(f"Corporate event not found: {event_id}")
        return {
            "event": detail["event"].model_dump(mode="json"),
            "sources": [s.model_dump(mode="json") for s in detail["sources"]],
            "documents": [d.model_dump(mode="json") for d in detail["documents"]],
        }

    def list_actions(
        self,
        *,
        entity_key: str | None = None,
        action_type: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        upcoming_only: bool = False,
        limit: int = 100,
    ) -> list[CorporateActionRecord]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        return self.store.query_actions(
            entity_id=eid,
            action_type=action_type,
            start_date=start_date,
            end_date=end_date,
            upcoming_only=upcoming_only,
            limit=limit,
        )

    def get_action_analytics(self, entity_key: str) -> dict[str, Any]:
        ent = self._resolve_entity(entity_key)
        actions = self.store.query_actions(entity_id=ent.entity_id, limit=500)
        latest_price: float | None = None
        price_as_of: str | None = None
        if ent.market_symbol and self.allow_market_cache and self.market_service is not None:
            try:
                if self.market_service.store.exists():
                    q = self.market_service.store.get_latest_quotes([ent.market_symbol]).get(ent.market_symbol)
                    if q is not None and q.price > 0:
                        latest_price = float(q.price)
                        ts_q = q.market_time_utc or q.acquired_at_utc
                        price_as_of = ts_q.date().isoformat() if ts_q else None
                    if latest_price is None:
                        hist = self.market_service.get_candles(
                            ent.market_symbol,
                            interval="1d",
                            limit=1,
                            include_provisional=False,
                            offline=True,
                        )
                        candles = hist.get("candles") or []
                        if candles:
                            last_bar = candles[-1]
                            close_val = last_bar.get("close") if isinstance(last_bar, dict) else getattr(last_bar, "close", None)
                            ts_val = last_bar.get("timestamp_utc") if isinstance(last_bar, dict) else getattr(last_bar, "timestamp_utc", None)
                            if close_val:
                                latest_price = float(close_val)
                                price_as_of = str(ts_val or "")[:10] or None
            except Exception:
                pass
        res = compute_corporate_action_analytics(
            ent.entity_id,
            actions,
            latest_price=latest_price,
            price_as_of=price_as_of,
        )
        if not self.allow_market_cache and res.get("trailing_dividend_yield_pct") is None:
            res["yield_note"] = "Dividend yield unavailable: local market price cache disabled in public mode or when Market Watch is off."
        return res

    def list_calendar(
        self,
        *,
        entity_key: str | None = None,
        confirmation_status: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        upcoming_only: bool = False,
        limit: int = 100,
    ) -> list[EarningsCalendarEventRecord]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        eff_start = date.today() if upcoming_only and start_date is None else start_date
        return self.store.query_calendar(
            entity_id=eid,
            confirmation_status=confirmation_status,
            start_date=eff_start,
            end_date=end_date,
            limit=limit,
        )

    def list_earnings_releases(
        self,
        *,
        entity_key: str | None = None,
        reporting_period: str | None = None,
        reporting_scope: str | None = None,
        limit: int = 50,
    ) -> list[EarningsReleaseRecord]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        return self.store.query_earnings_releases(
            entity_id=eid,
            reporting_period=reporting_period,
            reporting_scope=reporting_scope,
            limit=limit,
        )

    def list_documents(
        self,
        *,
        entity_key: str | None = None,
        lifecycle_status: str | None = None,
        provider: str | None = None,
        reporting_period: str | None = None,
        document_type: str | None = None,
        limit: int = 100,
    ) -> list[CorporateDocumentRecord]:
        eid = self._resolve_entity(entity_key).entity_id if entity_key else None
        return self.store.query_documents(
            entity_id=eid,
            lifecycle_status=lifecycle_status,
            provider=provider,
            reporting_period=reporting_period,
            document_type=document_type,
            limit=limit,
        )

    def coverage_summary(self) -> dict[str, Any]:
        return self.store.coverage_summary()


_DEFAULT_SERVICE: CorporateService | None = None


def get_corporate_service(*, read_only: bool = False) -> CorporateService:
    global _DEFAULT_SERVICE
    if _DEFAULT_SERVICE is None or _DEFAULT_SERVICE.read_only != read_only:
        _DEFAULT_SERVICE = CorporateService(read_only=read_only)
    return _DEFAULT_SERVICE
