"""Regulatory & Macroeconomic Intelligence orchestration service for Quantour Part 3."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
import uuid

from quantour.regulatory.analytics import (
    analyze_banking_liquidity,
    analyze_banking_system,
    analyze_fx_reference,
    analyze_gsec_yields,
    analyze_macro_context,
    analyze_monetary_and_reserves,
    analyze_monetary_policy,
    analyze_sectoral_credit,
    analyze_telecom_regulatory,
)
from quantour.regulatory.documents import RegulatoryDocumentManager
from quantour.regulatory.models import (
    RegulatoryFetchResult,
    RegulatoryFreshnessRecord,
    RegulatoryProviderHealth,
)
from quantour.regulatory.providers.rbi import RbiRegulatoryProvider
from quantour.regulatory.providers.trai import TraiRegulatoryProvider
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry
from quantour.regulatory.storage import RegulatoryStore
from quantour.regulatory.temporal import diagnose_missing_dates, resample_series
from quantour.regulatory.validators import validate_regulatory_observations


def _new_run_id(prefix: str = "reg") -> str:
    return f"{prefix}_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"


class RegulatoryService:
    """High-level orchestration layer for RBI & TRAI Regulatory & Macroeconomic Intelligence."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        warehouse_db_path: Path | None = None,
        store: RegulatoryStore | None = None,
        registry: RegulatoryRegistry | None = None,
        market_service: Any | None = None,
        allow_market_cache: bool = True,
        read_only: bool = False,
        rbi_provider: RbiRegulatoryProvider | None = None,
        trai_provider: TraiRegulatoryProvider | None = None,
        docs_dir: Path | None = None,
        index_dir: Path | None = None,
    ) -> None:
        self.read_only = read_only
        self.allow_market_cache = allow_market_cache
        self.warehouse_db_path = warehouse_db_path
        self.registry = registry or get_regulatory_registry()
        self.store = store or RegulatoryStore(db_path=db_path, read_only=read_only, registry=self.registry)
        self._market_service = market_service if allow_market_cache else None
        self.rbi = rbi_provider or RbiRegulatoryProvider(registry=self.registry)
        self.trai = trai_provider or TraiRegulatoryProvider(registry=self.registry)
        self.doc_manager = RegulatoryDocumentManager(self.store, docs_dir=docs_dir, index_dir=index_dir)

    @property
    def market_service(self) -> Any:
        if not self.allow_market_cache:
            return None
        if self._market_service is None:
            try:
                from quantour.market.service import MarketService

                self._market_service = MarketService(read_only=True)
            except Exception:
                return None
        return self._market_service

    def ensure_initialized(self) -> None:
        if self.read_only:
            return
        self.store.ensure_initialized()

    def _commit_fetch_result(
        self,
        res: RegulatoryFetchResult,
        *,
        operation: str,
        started_at: datetime,
    ) -> dict[str, Any]:
        validated_obs, findings = validate_regulatory_observations(res.observations, registry=self.registry)
        obs_stats = self.store.upsert_observations(validated_obs) if validated_obs else {"upserted": 0, "revisions_recorded": 0}
        ev_cnt = self.store.upsert_policy_events(res.policy_events) if res.policy_events else 0
        doc_cnt = self.store.upsert_documents(res.documents) if res.documents else 0

        for idx, f in enumerate(findings[:50]):
            self.store.record_quality_event(
                quality_event_id=f"qe_{started_at.strftime('%Y%m%d%H%M%S')}_{res.category}_{idx}",
                category=str(f.get("category") or res.category),
                provider_id=res.provider_id,
                severity=str(f.get("validation_status") or "needs_review"),
                event_type="validation_finding",
                message=str(f.get("reason") or ""),
                series_id=f.get("series_id"),
                details=f,
            )

        max_obs_d = max((o.observation_date for o in validated_obs if o.validation_status in {"valid", "needs_review"}), default=None)
        status = (
            "failed"
            if (res.failed_datasets and not res.succeeded_datasets and not validated_obs)
            else ("partial" if res.failed_datasets else "completed")
        )
        err_msg = "; ".join(f"{k}: {v}" for k, v in res.dataset_errors.items())[:400] if res.dataset_errors else None

        # Only advance high-water cursor when there were NO failed datasets for this category
        existing_cur = self.store.get_cursor(res.provider_id, res.category)
        if res.failed_datasets:
            cursor_to_save = existing_cur
        else:
            cursor_to_save = max_obs_d

        total_cat = self.store.query_observations(category=res.category, include_quarantined=True, limit=1)[1]
        self.store.update_cursor(
            res.provider_id,
            res.category,
            cursor_date=cursor_to_save,
            records_total=total_cat,
            last_error=err_msg,
        )
        run_id = _new_run_id("reg")
        self.store.record_run(
            run_id=run_id,
            operation=operation,
            provider_id=res.provider_id,
            category=res.category,
            status=status,
            observations_upserted=obs_stats["upserted"],
            revisions_recorded=obs_stats["revisions_recorded"],
            events_upserted=ev_cnt,
            documents_registered=doc_cnt,
            started_at_utc=started_at,
            error_message=err_msg,
            details={
                "succeeded_datasets": sorted(res.succeeded_datasets),
                "failed_datasets": sorted(res.failed_datasets),
                "warnings": res.warnings[:25],
                "requests_made": res.requests_made,
                "validation_findings": len(findings),
            },
        )
        return {
            "run_id": run_id,
            "provider_id": res.provider_id,
            "category": res.category,
            "status": status,
            "observations_upserted": obs_stats["upserted"],
            "revisions_recorded": obs_stats["revisions_recorded"],
            "events_upserted": ev_cnt,
            "documents_registered": doc_cnt,
            "validation_findings": len(findings),
            "warnings": res.warnings,
            "errors": res.dataset_errors,
        }

    # ------------------------------------------------------------------
    # Acquisition & Backfill Workflows (Local CLI / Loopback Only)
    # ------------------------------------------------------------------
    def sync(
        self,
        *,
        categories: list[str] | None = None,
        mode: str = "incremental",
        fx_days_back: int = 120,
        fx_years: int | None = None,
        mmo_months_back: int = 3,
        max_wss_weeks: int = 26,
        banking_years: int | None = None,
        sectoral_years: int | None = None,
        trai_months: int | None = None,
        trai_quarters: int | None = None,
        process_docs: bool = True,
        reference_date: date | None = None,
    ) -> dict[str, Any]:
        self.ensure_initialized()
        cats = set(categories or [
            "fx",
            "monetary_policy",
            "liquidity",
            "yields",
            "banking_system",
            "sectoral_credit",
            "macro_context",
            "telecom_regulatory",
        ])
        runs: list[dict[str, Any]] = []
        end_d = reference_date or date.today()

        if "fx" in cats:
            t0 = datetime.now(UTC)
            eff_fx_days = (int(fx_years) * 365) if fx_years is not None else (365 * 5 if mode == "backfill" else fx_days_back)
            start_fx = end_d - timedelta(days=eff_fx_days)
            res = self.rbi.fetch_fx(start_date=start_fx, end_date=end_d, include_hbs_223=True)
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "monetary_policy" in cats:
            t0 = datetime.now(UTC)
            res = self.rbi.fetch_monetary_policy(max_mpc_docs=24 if mode == "backfill" else 12)
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "liquidity" in cats:
            t0 = datetime.now(UTC)
            res = self.rbi.fetch_liquidity(
                months_back=12 if mode == "backfill" else mmo_months_back,
                max_mmo_releases=120 if mode == "backfill" else 35,
            )
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "yields" in cats:
            t0 = datetime.now(UTC)
            eff_yield_weeks = (int(banking_years) * 52) if banking_years is not None else (104 if mode == "backfill" else max_wss_weeks)
            res = self.rbi.fetch_yields(max_wss_weeks=eff_yield_weeks)
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "banking_system" in cats or "monetary_aggregates" in cats:
            t0 = datetime.now(UTC)
            eff_wss_weeks = (int(banking_years) * 52) if banking_years is not None else (156 if mode == "backfill" else max_wss_weeks)
            res = self.rbi.fetch_banking_and_aggregates(max_wss_weeks=eff_wss_weeks)
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "sectoral_credit" in cats:
            t0 = datetime.now(UTC)
            if sectoral_years is not None:
                yrs = list(range(end_d.year, max(2019, end_d.year - int(sectoral_years)), -1))
            elif mode == "backfill":
                yrs = list(range(end_d.year, max(2019, end_d.year - 6), -1))
            else:
                yrs = [end_d.year, end_d.year - 1]
            res = self.rbi.fetch_sectoral_credit(years=yrs, max_releases_per_year=12 if mode == "backfill" else 4)
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "macro_context" in cats:
            t0 = datetime.now(UTC)
            res = self.rbi.fetch_macro_context()
            runs.append(self._commit_fetch_result(res, operation=mode, started_at=t0))

        if "telecom_regulatory" in cats or "telecom_monthly" in cats:
            t0 = datetime.now(UTC)
            eff_trai_months = int(trai_months) if trai_months is not None else (42 if mode == "backfill" else 12)
            res_m = self.trai.fetch_monthly_subscriptions(target_months=eff_trai_months)
            runs.append(self._commit_fetch_result(res_m, operation=mode, started_at=t0))
        if "telecom_regulatory" in cats or "telecom_quarterly" in cats:
            t1 = datetime.now(UTC)
            eff_trai_quarters = int(trai_quarters) if trai_quarters is not None else (22 if mode == "backfill" else 8)
            res_q = self.trai.fetch_quarterly_qpir(target_quarters=eff_trai_quarters)
            runs.append(self._commit_fetch_result(res_q, operation=mode, started_at=t1))

        doc_summary = None
        if process_docs:
            doc_summary = self.doc_manager.process_and_index(limit=50 if mode == "backfill" else 20, download_missing=True, rebuild_rag=True)

        return {
            "mode": mode,
            "runs": runs,
            "documents": doc_summary,
            "coverage": self.store.coverage_summary(),
        }

    def import_manual(
        self,
        *,
        file_path: Path | None = None,
        payload_text: str | None = None,
        source_url: str = "manual://authorized_regulatory_import",
        provider_id: str = "manual_import",
    ) -> dict[str, Any]:
        self.ensure_initialized()
        t0 = datetime.now(UTC)
        res = self.rbi.import_manual_file(
            file_path=file_path,
            payload_text=payload_text,
            source_url=source_url,
            provider_id=provider_id,
        )
        run = self._commit_fetch_result(res, operation="manual_import", started_at=t0)
        return {"run": run, "coverage": self.store.coverage_summary()}

    # ------------------------------------------------------------------
    # Cadence-Aware Freshness & Provider Health
    # ------------------------------------------------------------------
    def get_freshness(self) -> list[RegulatoryFreshnessRecord]:
        with self.store.read_session():
            summary = self.store.coverage_summary()
            cat_map = {c["category"]: c for c in summary.get("by_category", [])}
            prov_map = {(p["provider_id"], p["category"]): p for p in summary.get("by_provider", [])}
            today = date.today()

            categories_cfg = [
                ("fx", "rbi_fx", "Official FX Reference Rates (FBIL / RBI)", "daily", 4, 8),
                ("monetary_policy", "rbi_policy", "RBI Monetary Policy & MPC Decisions", "event_driven", 75, 130),
                ("liquidity", "rbi_liquidity", "Banking System Liquidity (RBI MMO / LAF)", "daily", 5, 12),
                ("money_market", "rbi_liquidity", "Overnight Money Markets (WACR / TREPS / Repo)", "daily", 5, 12),
                ("yields", "rbi_yields", "G-Sec & T-Bill Benchmark Yields", "weekly", 14, 35),
                ("banking_system", "rbi_wss", "SCB Banking System Deposits & Credit (WSS / HBS)", "fortnightly", 35, 65),
                ("sectoral_credit", "rbi_sectoral", "Sectoral Deployment of Bank Credit (SIBC)", "monthly", 55, 85),
                ("monetary_aggregates", "rbi_wss", "Monetary Aggregates (M0/M3) & FX Reserves", "weekly", 21, 50),
                ("macro_context", "rbi_macro", "CPI, WPI, IIP, GDP & Trade Context (HBS)", "monthly", 180, 380),
                ("telecom_regulatory", "trai_monthly", "TRAI Monthly Telecom Subscribers & QPIR", "monthly", 60, 95),
            ]
            out: list[RegulatoryFreshnessRecord] = []
            for cat, prov, dname, freq, ok_lag, warn_lag in categories_cfg:
                cinfo = cat_map.get(cat, {})
                pinfo = prov_map.get((prov, cat), {})
                latest_d_str = cinfo.get("latest_date")
                latest_d = date.fromisoformat(latest_d_str) if latest_d_str else None
                latest_pub_str = cinfo.get("latest_publication_date")
                latest_pub = date.fromisoformat(latest_pub_str) if latest_pub_str else None
                lag = (today - latest_d).days if latest_d else None
                cnt = int(cinfo.get("observations") or 0)
                if pinfo.get("last_error") and cnt == 0:
                    state = "error"
                elif cnt == 0 or latest_d is None:
                    state = "unavailable"
                elif lag <= ok_lag:
                    state = "recently_updated"
                elif lag <= warn_lag:
                    state = "awaiting_scheduled_publication"
                elif lag <= warn_lag * 2:
                    state = "delayed_publication"
                else:
                    state = "stale"
                out.append(
                    RegulatoryFreshnessRecord(
                        category=cat,
                        provider_id=prov,
                        display_name=dname,
                        latest_observation_date=latest_d,
                        latest_publication_date=latest_pub,
                        expected_publication_frequency=freq,  # type: ignore[arg-type]
                        observed_lag_days=lag,
                        observation_count=cnt,
                        valid_count=int(cinfo.get("valid_count") or 0),
                        quarantined_count=int(cinfo.get("quarantined_count") or 0),
                        freshness_state=state,  # type: ignore[arg-type]
                        note=(
                            f"Latest observation {latest_d_str} ({lag}d ago vs {freq} cadence)."
                            if latest_d_str
                            else "No observations cached yet for this dataset."
                        ),
                    )
                )
            return out

    def get_provider_health(self) -> list[RegulatoryProviderHealth]:
        return [*self.rbi.provider_health(), *self.trai.provider_health()]

    # ------------------------------------------------------------------
    # Query & Analytical Facades (Read-Only Safe in Hosted & Local Modes)
    # ------------------------------------------------------------------
    def get_overview(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            fx = analyze_fx_reference(self.store, base_series="fx_usd_inr_ref", as_of_date=as_of_date, market_service=self.market_service)
            policy = analyze_monetary_policy(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)
            liq = analyze_banking_liquidity(self.store, as_of_date=as_of_date)
            yields = analyze_gsec_yields(self.store, as_of_date=as_of_date)
            banking = analyze_banking_system(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)
            sectoral = analyze_sectoral_credit(self.store, as_of_date=as_of_date)
            reserves = analyze_monetary_and_reserves(self.store, as_of_date=as_of_date)
            telecom = analyze_telecom_regulatory(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)
            synth_domains = [
                name
                for name, part in (
                    ("fx", fx),
                    ("monetary_policy", policy),
                    ("liquidity", liq),
                    ("yields", yields),
                    ("banking_system", banking),
                    ("sectoral_credit", sectoral),
                    ("telecom_regulatory", telecom),
                )
                if part.get("is_synthetic_demo")
            ]
            is_synth = bool(synth_domains)
            return {
                "is_synthetic_demo": is_synth,
                "data_origin": "synthetic_demo" if is_synth else ("official_regulatory_cache" if self.store.exists() else "unavailable"),
                **(
                    {
                        "synthetic_demo_warning": (
                            "SYNTHETIC DEMONSTRATION DATA — NOT OFFICIAL RBI/FBIL/TRAI STATISTICS."
                        )
                    }
                    if is_synth
                    else {}
                ),
                "coverage": self.store.coverage_summary(),
                "freshness": [f.model_dump(mode="json") for f in self.get_freshness()],
                "provider_health": [h.model_dump(mode="json") for h in self.get_provider_health()],
                "headlines": {
                    "usd_inr_ref": fx.get("latest"),
                    "policy_corridor": policy.get("corridor"),
                    "repo_rate": policy.get("latest_rates", {}).get("policy_repo_rate"),
                    "crr_ratio": policy.get("latest_rates", {}).get("crr_ratio"),
                    "net_liquidity": liq.get("headline_liquidity"),
                    "money_market_spreads": liq.get("money_market_spreads"),
                    "yield_benchmarks": yields.get("latest_benchmarks"),
                    "scb_aggregate_deposits": banking.get("latest", {}).get("scb_aggregate_deposits"),
                    "scb_bank_credit": banking.get("latest", {}).get("scb_bank_credit"),
                    "scb_cd_ratio": banking.get("latest", {}).get("scb_cd_ratio"),
                    "fx_reserves_total_usd": reserves.get("latest", {}).get("fx_reserves_total_usd"),
                    "broad_money_m3": reserves.get("latest", {}).get("broad_money_m3"),
                    "sectoral_as_of_date": sectoral.get("as_of_date"),
                    "telecom_total_telephone": telecom.get("national", {}).get("trai_total_telephone_subs"),
                    "telecom_wireless": telecom.get("national", {}).get("trai_wireless_subs"),
                    "telecom_broadband": telecom.get("national", {}).get("trai_broadband_total_subs"),
                    "telecom_active_vlr_pct": telecom.get("national", {}).get("trai_active_vlr_pct"),
                },
            }

    def get_fx_analytics(
        self,
        *,
        series_id: str = "fx_usd_inr_ref",
        start_date: date | None = None,
        end_date: date | None = None,
        as_of_date: date | None = None,
    ) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_fx_reference(
                self.store,
                base_series=series_id,
                start_date=start_date,
                end_date=end_date,
                as_of_date=as_of_date,
                market_service=self.market_service,
            )

    def get_monetary_policy_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_monetary_policy(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)

    def get_liquidity_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_banking_liquidity(self.store, as_of_date=as_of_date)

    def get_yield_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_gsec_yields(self.store, as_of_date=as_of_date)

    def get_banking_system_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_banking_system(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)

    def get_sectoral_credit_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_sectoral_credit(self.store, as_of_date=as_of_date)

    def get_monetary_aggregates_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_monetary_and_reserves(self.store, as_of_date=as_of_date)

    def get_macro_context_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_macro_context(self.store, as_of_date=as_of_date)

    def get_telecom_regulatory_analytics(self, *, as_of_date: date | None = None) -> dict[str, Any]:
        with self.store.read_session():
            return analyze_telecom_regulatory(self.store, as_of_date=as_of_date, warehouse_db_path=self.warehouse_db_path)

    def get_series_observations(
        self,
        *,
        series_id: str,
        target_frequency: str | None = None,
        rate_method: str = "period_end",
        operator_id: str | None = None,
        reporting_scope: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        as_of_date: date | None = None,
        limit: int = 1000,
    ) -> dict[str, Any]:
        spec = self.registry.require(series_id)
        with self.store.read_session():
            rows, total = self.store.query_observations(
                series_id=series_id,
                operator_id=operator_id,
                reporting_scope=reporting_scope,
                start_date=start_date,
                end_date=end_date,
                as_of_date=as_of_date,
                limit=limit,
                ascending=True,
            )
            # Diagnose missing dates and resample across the complete selected window (not truncated by page `limit`).
            diag_rows = rows
            if total > len(rows):
                diag_rows, _ = self.store.query_observations(
                    series_id=series_id,
                    operator_id=operator_id,
                    reporting_scope=reporting_scope,
                    start_date=start_date,
                    end_date=end_date,
                    as_of_date=as_of_date,
                    limit=max(limit, min(total, 50000)),
                    ascending=True,
                )
        resampled = None
        if target_frequency and target_frequency != spec.observation_frequency:
            resampled = resample_series(
                diag_rows,
                series_spec=spec,
                target_frequency=target_frequency,
                rate_method=rate_method,
                as_of_date=as_of_date,
            )
        gap_start = start_date or (date.fromisoformat(str(diag_rows[0]["observation_date"])[:10]) if diag_rows else None)
        gap_end = end_date or (date.fromisoformat(str(diag_rows[-1]["observation_date"])[:10]) if diag_rows else None)
        gaps = diagnose_missing_dates(diag_rows, series_spec=spec, start_date=gap_start, end_date=gap_end) if (diag_rows and gap_start and gap_end) else {}
        return {
            "series": spec.model_dump(mode="json"),
            "total": total,
            "observations": rows,
            "resampled": resampled,
            "gap_diagnostics": gaps,
        }

    def search_documents(
        self,
        query: str,
        *,
        institution: str | None = None,
        document_type: str | None = None,
        period_id: str | None = None,
        top_k: int = 8,
        include_evidence: bool = False,
    ) -> dict[str, Any]:
        return self.doc_manager.search_documents(
            query,
            institution=institution,
            document_type=document_type,
            period_id=period_id,
            top_k=top_k,
            include_evidence=include_evidence,
        )
