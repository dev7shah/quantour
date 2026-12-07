"""Telecom-specific financial models built over Quantour's read-only analytics core.

Implements scope-isolated Indian telecom KPI benchmarking:
- ARPU benchmarking & subscriber-weighted averages
- Subscriber & revenue growth (QoQ, YoY, CAGR sufficiency)
- Post-Ind AS 116 EBITDA margin vs. Pre-Ind AS 116 Cash EBITDA wedge reconciliation
- CAPEX intensity (`capex / revenue * 100`) preserving unreported-capex gaps
- TRAI wireless market share & Herfindahl-Hirschman Index (HHI) with strict
  quarantine and market-coverage gates
- Discrete revenue growth decomposition into Subscriber, ARPU, and Interaction effects,
  explicitly separating model-estimated subscriber revenue from actual reported revenue.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
import re
from typing import Any, TypeVar

import pandas as pd

from quantour.analytics.engine import (
    compute_cagr,
    compute_growth_rates,
    compute_indexed_trend,
    compute_peer_aggregate,
    compute_peer_ranking,
)
from quantour.analytics.guards import (
    _infer_currency_from_unit,
    enforce_aggregation_rule,
    validate_comparability,
)
from quantour.analytics.schemas import (
    AnalyticsResult,
    DiagnosticMessage,
    GrowthObservation,
    HHIResult,
    IndexedPoint,
    TelecomDecompositionResult,
    merge_source_refs,
    source_refs_from_df,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    DEFAULT_DB_PATH,
    DbHandleOrPath,
    FilterValue,
    execute_readonly_sql,
    open_analytics_db,
    query_observation_audit,
    query_source_provenance,
    query_valid_observations,
)

TELECOM_INDUSTRY_ID = "telecom"
_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_T = TypeVar("_T")


def _parse_period_seq(period_id: Any) -> int | None:
    if period_id is None:
        return None
    match = _QUARTER_RE.match(str(period_id).strip())
    if not match:
        return None
    return int(match.group(1)) * 4 + int(match.group(2))


def _period_sort_key(period_id: Any) -> tuple[int, int]:
    if period_id is None:
        return (0, 0)
    match = _QUARTER_RE.match(str(period_id).strip())
    if not match:
        return (0, 0)
    return (int(match.group(1)), int(match.group(2)))


def _with_ro_db(
    db: DbHandleOrPath,
    db_path: str | Path,
    fn: Callable[[QuantourDatabase], _T],
) -> _T:
    if isinstance(db, QuantourDatabase):
        if not db.read_only:
            raise PermissionError(
                "Telecom analytics require a QuantourDatabase opened with read_only=True."
            )
        return fn(db)
    target_path = db if db is not None else db_path
    with open_analytics_db(target_path) as ro_db:
        return fn(ro_db)


def _first_cell_meta(df: pd.DataFrame, col: str, default: str = "") -> str:
    if df.empty or col not in df.columns:
        return default
    vals = [str(v).strip() for v in df[col].dropna().tolist() if str(v).strip()]
    return vals[0] if vals else default


def _query_enriched_observation_audit(ro_db: QuantourDatabase, **kwargs: Any) -> pd.DataFrame:
    """Load `v_observation_audit` enriched with `v_source_provenance` and currency metadata."""
    audit_df = query_observation_audit(
        db=ro_db,
        industry_id=TELECOM_INDUSTRY_ID,
        **kwargs,
    )
    if audit_df.empty:
        return audit_df

    prov_df = query_source_provenance(db=ro_db, industry_id=TELECOM_INDUSTRY_ID)
    if not prov_df.empty:
        prov_cols = [
            col
            for col in ("source_id", "publisher", "publication_date", "sha256_checksum", "landing_page_url")
            if col in prov_df.columns and (col == "source_id" or col not in audit_df.columns)
        ]
        if len(prov_cols) > 1:
            audit_df = audit_df.merge(
                prov_df[prov_cols].drop_duplicates(subset=["source_id"]),
                on="source_id",
                how="left",
            )

    if "default_currency" not in audit_df.columns:
        ind_df = execute_readonly_sql(
            "SELECT default_currency FROM industries WHERE industry_id = ?",
            [TELECOM_INDUSTRY_ID],
            db=ro_db,
        )
        fallback_curr = _first_cell_meta(ind_df, "default_currency", "INR")
        if "canonical_unit" in audit_df.columns:
            audit_df["default_currency"] = audit_df["canonical_unit"].map(
                lambda u: _infer_currency_from_unit(u) or fallback_curr
            )
        else:
            audit_df["default_currency"] = fallback_curr

    return audit_df


def _trai_structural_break_diagnostics(
    ro_db: QuantourDatabase,
) -> dict[str, list[dict[str, Any]]]:
    """Identify quarantined TRAI structural breaks (e.g., Airtel Dec-2025 +71.72M M2M shift)."""
    q_df = query_observation_audit(
        db=ro_db,
        industry_id=TELECOM_INDUSTRY_ID,
        reporting_scope="trai_wireless_total",
        scope_group="trai_regulatory_wireless",
        validation_status="quarantined",
    )
    if q_df.empty:
        return {}

    breaks_by_company: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    for _, row in q_df.iterrows():
        reason = "" if pd.isna(row.get("review_reason")) else str(row.get("review_reason"))
        reason_l = reason.lower()
        if "structural break" not in reason_l and "m2m" not in reason_l:
            continue
        comp = str(row["company_id"])
        pid = str(row["period_id"])
        if (comp, pid) in seen:
            continue
        seen.add((comp, pid))
        breaks_by_company.setdefault(comp, []).append(
            {
                "period_id": pid,
                "period_seq": _parse_period_seq(pid),
                "review_reason": reason,
            }
        )

    for comp in breaks_by_company:
        breaks_by_company[comp].sort(key=lambda item: item["period_seq"] or 0)
    return breaks_by_company


def _structural_break_diag(
    company_id: str,
    period_id: str,
    brk: dict[str, Any],
    *,
    comparison_label: str,
) -> DiagnosticMessage:
    return DiagnosticMessage(
        code="STRUCTURAL_BREAK_CAVEAT",
        severity="WARNING",
        message=(
            f"TRAI wireless series for {company_id} at {period_id} ({comparison_label}) "
            f"reflects/spans quarantined structural break in {brk['period_id']}: {brk['review_reason']}"
        ),
        details={
            "company_id": company_id,
            "period_id": period_id,
            "break_period": brk["period_id"],
            "review_reason": brk["review_reason"],
        },
    )


def _dedup_diagnostics(diags: list[DiagnosticMessage]) -> list[DiagnosticMessage]:
    seen: set[tuple[str, str, str]] = set()
    out: list[DiagnosticMessage] = []
    for d in diags:
        key = (d.code, d.severity, d.message)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def benchmark_arpu(
    *,
    period_id: str,
    scope_group: str | None = "india_operator_reported",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Benchmark monthly ARPU across peers within a single comparable `scope_group`."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        rankings = compute_peer_ranking(
            metric_id="arpu",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            raise_on_incompatible=raise_on_incompatible,
        )
        weight_metric: str | None = None
        if scope_group in {"india_operator_reported", "jpl_digital_consolidated", "trai_regulatory_wireless"}:
            subs_df = query_valid_observations(
                db=ro_db,
                industry_id=TELECOM_INDUSTRY_ID,
                metric_id="subscribers",
                period_id=period_id,
                scope_group=scope_group,
                company_id=company_id,
            )
            if not subs_df.empty:
                weight_metric = "subscribers"

        aggregate = compute_peer_aggregate(
            metric_id="arpu",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            weight_metric_id=weight_metric,
            include_sum=False,
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            raise_on_incompatible=raise_on_incompatible,
        )

        audit_df = _query_enriched_observation_audit(
            ro_db,
            metric_id="arpu",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
        )
        extra_diags: list[DiagnosticMessage] = []
        if not audit_df.empty:
            non_valid = audit_df[audit_df["validation_status"] != "valid"]
            for _, row in non_valid.iterrows():
                comp = str(row["company_id"])
                r_scope = str(row["reporting_scope"])
                null_type = (
                    str(row["null_reason_type"])
                    if pd.notna(row.get("null_reason_type")) and str(row["null_reason_type"]).strip()
                    else str(row["validation_status"])
                )
                reason = (
                    str(row["review_reason"])
                    if pd.notna(row.get("review_reason")) and str(row["review_reason"]).strip()
                    else "Observation unavailable for ARPU benchmarking."
                )
                if null_type == "not_applicable":
                    extra_diags.append(
                        DiagnosticMessage(
                            code="INCOMPATIBLE_SCOPE",
                            severity="INFO",
                            message=f"{comp}.{r_scope} ARPU is not_applicable in {period_id}: {reason}",
                            details={
                                "company_id": comp,
                                "reporting_scope": r_scope,
                                "null_reason_type": "not_applicable",
                                "review_reason": reason,
                            },
                        )
                    )
                else:
                    extra_diags.append(
                        DiagnosticMessage(
                            code="MISSING_PERIOD",
                            severity="INFO",
                            message=f"{comp}.{r_scope} ARPU unavailable ({null_type}) in {period_id}: {reason}",
                            details={
                                "company_id": comp,
                                "reporting_scope": r_scope,
                                "null_reason_type": null_type,
                            },
                        )
                    )

        ranked_companies = {r.company_id for r in rankings}
        if (
            scope_group == "india_operator_reported"
            and (company_id is None or (isinstance(company_id, str) and company_id == "jio"))
            and "jio" not in ranked_companies
        ):
            extra_diags.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_SCOPE",
                    severity="INFO",
                    message=(
                        "Reliance Jio does not disclose ARPU in rjil_standalone (india_operator_reported); "
                        "Jio ARPU is reported under digital_services_jpl (jpl_digital_consolidated)."
                    ),
                    details={"company_id": "jio", "available_scope_group": "jpl_digital_consolidated"},
                )
            )

        all_diags = _dedup_diagnostics(list(aggregate.diagnostics) + extra_diags)
        agg_dict = aggregate.to_dict()
        agg_dict["diagnostics"] = [d.to_dict() for d in all_diags]

        all_sources = merge_source_refs(
            *(r.sources for r in rankings),
            aggregate.sources,
            source_refs_from_df(audit_df),
        )
        status = (
            "blocked"
            if (aggregate.status == "blocked" or any(r.status == "blocked" for r in rankings))
            else aggregate.status
        )
        limitations = list(aggregate.limitations)
        limitations.append(
            "Bharti Airtel global consolidated_group ARPU is structurally N/A (multi-currency); "
            "Reliance Jio discloses ARPU at Jio Platforms consolidated level (digital_services_jpl) "
            "rather than rjil_standalone."
        )
        return {
            "period": period_id,
            "scope_group": scope_group or aggregate.scope_group,
            "status": status,
            "unit": aggregate.unit,
            "currency": aggregate.currency,
            "formula": aggregate.formula,
            "rankings": [r.to_dict() for r in rankings],
            "aggregate": agg_dict,
            "sources": [s.to_dict() for s in all_sources],
            "diagnostics": [d.to_dict() for d in all_diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_subscriber_growth(
    *,
    scope_group: str = "india_operator_reported",
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze QoQ/YoY subscriber trends and indexed trajectories inside one `scope_group`."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        growth = compute_growth_rates(
            metric_id="subscribers",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )
        indexed = compute_indexed_trend(
            metric_id="subscribers",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )

        limitations: list[str] = []
        trai_groups = {"trai_regulatory_wireless", "trai_regulatory_mobile", "trai_regulatory_rural_wireless"}
        is_trai_scope = scope_group in trai_groups or any(g.scope_group in trai_groups for g in growth)
        if is_trai_scope:
            breaks = _trai_structural_break_diagnostics(ro_db)
            if breaks:
                updated_growth: list[GrowthObservation] = []
                for g in growth:
                    comp_breaks = breaks.get(g.company_id, [])
                    added_diags: list[DiagnosticMessage] = []
                    added_lims: list[str] = []
                    for brk in comp_breaks:
                        b_seq = brk["period_seq"]
                        if b_seq is not None and g.period_seq > b_seq:
                            p4_seq = _parse_period_seq(g.prev_4q_period)
                            crosses_yoy = p4_seq is not None and p4_seq < b_seq
                            label = (
                                f"YoY {g.prev_4q_period}->{g.period} spans {brk['period_id']} break"
                                if crosses_yoy
                                else f"post-{brk['period_id']} break"
                            )
                            added_diags.append(
                                _structural_break_diag(
                                    g.company_id, g.period, brk, comparison_label=label
                                )
                            )
                            added_lims.append(
                                f"Post-{brk['period_id']} subscriber series reflects TRAI M2M consolidation break."
                            )
                    if added_diags:
                        updated_growth.append(
                            replace(
                                g,
                                diagnostics=_dedup_diagnostics(list(g.diagnostics) + added_diags),
                                limitations=list(dict.fromkeys([*g.limitations, *added_lims])),
                            )
                        )
                    else:
                        updated_growth.append(g)
                growth = updated_growth

                updated_indexed: list[IndexedPoint] = []
                for pt in indexed:
                    comp_breaks = breaks.get(pt.company_id, [])
                    pt_seq = _parse_period_seq(pt.period)
                    base_seq = _parse_period_seq(pt.base_period)
                    added_diags = []
                    added_lims = []
                    for brk in comp_breaks:
                        b_seq = brk["period_seq"]
                        if (
                            b_seq is not None
                            and pt_seq is not None
                            and pt_seq > b_seq
                            and (base_seq is None or base_seq < b_seq)
                        ):
                            added_diags.append(
                                _structural_break_diag(
                                    pt.company_id,
                                    pt.period,
                                    brk,
                                    comparison_label=f"base {pt.base_period}->{pt.period}",
                                )
                            )
                            added_lims.append(
                                f"Indexed trajectory from {pt.base_period} spans {brk['period_id']} M2M structural break."
                            )
                    if added_diags:
                        updated_indexed.append(
                            replace(
                                pt,
                                diagnostics=_dedup_diagnostics(list(pt.diagnostics) + added_diags),
                                limitations=list(dict.fromkeys([*pt.limitations, *added_lims])),
                            )
                        )
                    else:
                        updated_indexed.append(pt)
                indexed = updated_indexed

                limitations.append(
                    "TRAI Dec-2025 (2025-Q4) Airtel +71.72M M2M consolidation is quarantined; "
                    "post-2025-Q4 YoY and indexed levels carry STRUCTURAL_BREAK_CAVEAT warnings."
                )

        if not limitations:
            limitations.append(
                "Subscriber definitions are strictly isolated by scope_group "
                "(operator reported vs. TRAI regulatory wireless vs. JPL consolidated)."
            )

        return {
            "metric_id": "subscribers",
            "scope_group": scope_group,
            "growth_series": [g.to_dict() for g in growth],
            "indexed_series": [i.to_dict() for i in indexed],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_revenue_growth(
    *,
    scope_group: str = "india_operator_reported",
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    min_cagr_periods: int = 8,
    min_cagr_years: float = 2.0,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze India telecom operating revenue growth (QoQ, YoY, indexed, and gated CAGR)."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        growth = compute_growth_rates(
            metric_id="revenue",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )
        indexed = compute_indexed_trend(
            metric_id="revenue",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )
        series_keys = sorted({(g.company_id, g.reporting_scope) for g in growth})
        cagr_results = [
            compute_cagr(
                company_id=comp,
                metric_id="revenue",
                reporting_scope=scope,
                scope_group=scope_group,
                min_periods=min_cagr_periods,
                min_years=min_cagr_years,
                db=ro_db,
                industry_id=TELECOM_INDUSTRY_ID,
            ).to_dict()
            for comp, scope in series_keys
        ]
        limitations = [
            f"CAGR is gated at min_periods={min_cagr_periods} and min_years={min_cagr_years:.2f} "
            "by default to prevent short-horizon extrapolation unless explicitly overridden."
        ]
        return {
            "metric_id": "revenue",
            "scope_group": scope_group,
            "growth_series": [g.to_dict() for g in growth],
            "indexed_series": [i.to_dict() for i in indexed],
            "cagr": cagr_results,
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_ebitda_margin(
    *,
    period_id: str | None = None,
    scope_group: str = "india_operator_reported",
    company_id: FilterValue = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze EBITDA margin time series, peer benchmarks, and revenue-weighted aggregates."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        growth = compute_growth_rates(
            metric_id="ebitda_margin",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            scope_group=scope_group,
        )
        if period_id is not None:
            growth = [g for g in growth if g.period == period_id]
            target_periods = [period_id]
        else:
            target_periods = sorted({g.period for g in growth}, key=_period_sort_key)

        rev_df = (
            query_valid_observations(
                db=ro_db,
                industry_id=TELECOM_INDUSTRY_ID,
                metric_id="revenue",
                period_id=target_periods,
                scope_group=scope_group,
                company_id=company_id,
            )
            if target_periods
            else pd.DataFrame()
        )
        audit_df = (
            _query_enriched_observation_audit(
                ro_db,
                metric_id="ebitda_margin",
                period_id=target_periods,
                scope_group=scope_group,
                company_id=company_id,
            )
            if target_periods
            else pd.DataFrame()
        )

        peer_aggregates: list[dict[str, Any]] = []
        for pid in target_periods:
            has_rev = not rev_df[rev_df["period_id"] == pid].empty if not rev_df.empty else False
            weight_metric = "revenue" if has_rev else None
            agg = compute_peer_aggregate(
                metric_id="ebitda_margin",
                period_id=pid,
                scope_group=scope_group,
                company_id=company_id,
                weight_metric_id=weight_metric,
                include_sum=False,
                db=ro_db,
                industry_id=TELECOM_INDUSTRY_ID,
            )
            extra_diags: list[DiagnosticMessage] = []
            if not audit_df.empty:
                p_audit = audit_df[audit_df["period_id"] == pid]
                valid_pairs = {
                    (str(r["company_id"]), str(r["reporting_scope"]))
                    for _, r in p_audit[p_audit["validation_status"] == "valid"].iterrows()
                }
                for _, row in p_audit[p_audit["validation_status"] != "valid"].iterrows():
                    pair = (str(row["company_id"]), str(row["reporting_scope"]))
                    if pair in valid_pairs:
                        continue
                    null_type = (
                        str(row["null_reason_type"])
                        if pd.notna(row.get("null_reason_type")) and str(row["null_reason_type"]).strip()
                        else str(row["validation_status"])
                    )
                    reason = (
                        str(row["review_reason"])
                        if pd.notna(row.get("review_reason")) and str(row["review_reason"]).strip()
                        else "EBITDA margin observation omitted."
                    )
                    extra_diags.append(
                        DiagnosticMessage(
                            code="MISSING_PERIOD",
                            severity="INFO",
                            message=(
                                f"Peer {pair[0]}.{pair[1]} omitted from {pid} EBITDA margin aggregate "
                                f"({null_type}): {reason}"
                            ),
                            details={
                                "company_id": pair[0],
                                "reporting_scope": pair[1],
                                "null_reason_type": null_type,
                            },
                        )
                    )
            agg_dict = agg.to_dict()
            if extra_diags:
                merged_diags = _dedup_diagnostics(list(agg.diagnostics) + extra_diags)
                agg_dict["diagnostics"] = [d.to_dict() for d in merged_diags]
            peer_aggregates.append(agg_dict)

        rankings = (
            [
                r.to_dict()
                for r in compute_peer_ranking(
                    metric_id="ebitda_margin",
                    period_id=period_id,
                    scope_group=scope_group,
                    company_id=company_id,
                    db=ro_db,
                    industry_id=TELECOM_INDUSTRY_ID,
                )
            ]
            if period_id is not None
            else []
        )
        limitations = [
            "Post-Ind AS 116 and Pre-Ind AS 116 Cash EBITDA margins are strictly isolated by scope_group."
        ]
        if scope_group == "pre_indas116_cash":
            limitations.append(
                "Pre-Ind AS 116 Cash EBITDA scope contains no matching Cash Revenue series; unweighted peer summary is returned."
            )
        return {
            "metric_id": "ebitda_margin",
            "scope_group": scope_group,
            "growth_series": [g.to_dict() for g in growth],
            "peer_aggregates_by_period": peer_aggregates,
            "rankings": rankings,
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def compare_indas116_vs_cash_ebitda(
    *,
    company_id: str = "vi",
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[AnalyticsResult]:
    """Quantify Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA margin wedge without mixing scopes."""
    formula = "accounting_margin_wedge_pp = post_indas116_margin - pre_indas116_cash_margin"

    def _run(ro_db: QuantourDatabase) -> list[AnalyticsResult]:
        df_indas = query_valid_observations(
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            metric_id=["ebitda", "ebitda_margin"],
            scope_group="india_operator_reported",
        )
        df_cash = query_valid_observations(
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            company_id=company_id,
            metric_id=["ebitda", "ebitda_margin"],
            scope_group="pre_indas116_cash",
        )

        ind_scope = _first_cell_meta(df_indas, "reporting_scope", f"{company_id}_india_reported")
        cash_scope = _first_cell_meta(df_cash, "reporting_scope", "cash_ebitda_pre_indas116")
        pair_scope = f"{ind_scope} vs {cash_scope}"
        currency = _first_cell_meta(df_indas, "default_currency", "") or _first_cell_meta(
            df_cash, "default_currency", "INR"
        )
        all_srcs = merge_source_refs(source_refs_from_df(df_indas), source_refs_from_df(df_cash))

        if df_indas.empty or df_cash.empty:
            return [
                AnalyticsResult(
                    metric_id="ebitda_margin",
                    operation="indas116_cash_reconciliation",
                    status="insufficient_data",
                    value=None,
                    unit="PERCENT",
                    currency=currency,
                    period="",
                    reporting_scope=pair_scope,
                    scope_group="reconciliation_only",
                    formula=formula,
                    sources=all_srcs,
                    diagnostics=[
                        DiagnosticMessage(
                            code="INSUFFICIENT_DATA",
                            severity="WARNING",
                            message=f"Both Post-Ind AS 116 and Pre-Ind AS 116 series are required for '{company_id}'.",
                        )
                    ],
                )
            ]

        comp_diags: list[DiagnosticMessage] = []
        for label, slice_df in (("post_indas116", df_indas), ("pre_indas116_cash", df_cash)):
            for m_id in ("ebitda", "ebitda_margin"):
                m_df = slice_df[slice_df["metric_id"] == m_id]
                if m_df.empty:
                    continue
                comp_diags.extend(
                    validate_comparability(
                        m_df,
                        require_single_metric=True,
                        require_single_unit=True,
                        require_single_currency=True,
                        require_single_scope_group=True,
                        require_single_reporting_scope=True,
                        raise_on_incompatible=False,
                    )
                )
                if m_df.duplicated(subset=["period_id"]).any():
                    dup_pids = sorted(
                        m_df[m_df.duplicated(subset=["period_id"], keep=False)]["period_id"]
                        .astype(str)
                        .unique()
                        .tolist()
                    )
                    comp_diags.append(
                        DiagnosticMessage(
                            code="DUPLICATE_PERIOD",
                            severity="ERROR",
                            message=f"Duplicate periods in {label}.{m_id} for '{company_id}': {dup_pids}.",
                            details={"duplicate_periods": dup_pids},
                        )
                    )

        if (
            _first_cell_meta(df_indas, "default_currency", "INR")
            != _first_cell_meta(df_cash, "default_currency", "INR")
        ):
            comp_diags.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_CURRENCY",
                    severity="ERROR",
                    message="Post-Ind AS 116 and Pre-Ind AS 116 series have mismatched currencies.",
                )
            )

        for m_id in ("ebitda", "ebitda_margin"):
            ind_units = {
                str(u).strip().upper()
                for u in df_indas[df_indas["metric_id"] == m_id]["canonical_unit"].dropna().unique()
            }
            cash_units = {
                str(u).strip().upper()
                for u in df_cash[df_cash["metric_id"] == m_id]["canonical_unit"].dropna().unique()
            }
            combined_units = sorted(ind_units | cash_units)
            if len(combined_units) > 1 or (m_id == "ebitda" and combined_units and combined_units != ["INR_CRORE"]):
                comp_diags.append(
                    DiagnosticMessage(
                        code="INCOMPATIBLE_UNIT",
                        severity="ERROR",
                        message=(
                            f"Post-Ind AS 116 and Pre-Ind AS 116 '{m_id}' series have incompatible units: "
                            f"{combined_units}."
                        ),
                        details={"metric_id": m_id, "units": combined_units},
                    )
                )

        if any(d.severity == "ERROR" for d in comp_diags):
            return [
                AnalyticsResult(
                    metric_id="ebitda_margin",
                    operation="indas116_cash_reconciliation",
                    status="blocked",
                    value=None,
                    unit="PERCENT",
                    currency=currency,
                    period="",
                    reporting_scope=pair_scope,
                    scope_group="reconciliation_only",
                    formula=formula,
                    sources=all_srcs,
                    diagnostics=_dedup_diagnostics(comp_diags),
                )
            ]

        periods = sorted(
            set(df_indas["period_id"].unique()).intersection(set(df_cash["period_id"].unique())),
            key=_period_sort_key,
        )
        results: list[AnalyticsResult] = []
        for pid in periods:
            ind_m = df_indas[(df_indas["period_id"] == pid) & (df_indas["metric_id"] == "ebitda_margin")]
            cash_m = df_cash[(df_cash["period_id"] == pid) & (df_cash["metric_id"] == "ebitda_margin")]
            ind_e = df_indas[(df_indas["period_id"] == pid) & (df_indas["metric_id"] == "ebitda")]
            cash_e = df_cash[(df_cash["period_id"] == pid) & (df_cash["metric_id"] == "ebitda")]
            if ind_m.empty or cash_m.empty or ind_e.empty or cash_e.empty:
                continue

            m_post = float(ind_m.iloc[0]["canonical_value"])
            m_pre = float(cash_m.iloc[0]["canonical_value"])
            e_post = float(ind_e.iloc[0]["canonical_value"])
            e_pre = float(cash_e.iloc[0]["canonical_value"])
            wedge_pp = m_post - m_pre
            implied_lease_inr_cr = e_post - e_pre
            srcs = merge_source_refs(
                source_refs_from_df(ind_m),
                source_refs_from_df(cash_m),
                source_refs_from_df(ind_e),
                source_refs_from_df(cash_e),
            )
            results.append(
                AnalyticsResult(
                    metric_id="ebitda_margin",
                    operation="indas116_cash_reconciliation",
                    status="ok",
                    value={
                        "company_id": company_id,
                        "post_indas116_ebitda_cr": round(e_post, 2),
                        "pre_indas116_cash_ebitda_cr": round(e_pre, 2),
                        "implied_lease_adjustment_cr": round(implied_lease_inr_cr, 2),
                        "post_indas116_margin_pct": round(m_post, 2),
                        "pre_indas116_cash_margin_pct": round(m_pre, 2),
                        "accounting_margin_wedge_pp": round(wedge_pp, 2),
                    },
                    unit="PERCENT",
                    currency=currency,
                    period=pid,
                    reporting_scope=pair_scope,
                    scope_group="reconciliation_only",
                    formula=formula,
                    sources=srcs,
                    diagnostics=[],
                    limitations=[
                        "Reconciliation pair only: Post-Ind AS 116 and Pre-Ind AS 116 scopes are incompatible for pooled rankings."
                    ],
                )
            )

        if not results:
            return [
                AnalyticsResult(
                    metric_id="ebitda_margin",
                    operation="indas116_cash_reconciliation",
                    status="insufficient_data",
                    value=None,
                    unit="PERCENT",
                    currency=currency,
                    period="",
                    reporting_scope=pair_scope,
                    scope_group="reconciliation_only",
                    formula=formula,
                    sources=all_srcs,
                    diagnostics=[
                        DiagnosticMessage(
                            code="INSUFFICIENT_DATA",
                            severity="WARNING",
                            message=(
                                f"Overlapping periods for '{company_id}' lack a complete 4-metric "
                                "(post/pre EBITDA and margin) reconciliation pair."
                            ),
                        )
                    ],
                )
            ]
        return results

    return _with_ro_db(db, db_path, _run)


def analyze_capex_intensity(
    *,
    scope_group: str = "india_operator_reported",
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[AnalyticsResult]:
    """Compute `CAPEX Intensity (%) = (CAPEX / Revenue) * 100` cleanly preserving unreported gaps."""
    formula = "capex_intensity_pct = (capex_cr / operating_revenue_cr) * 100.0"

    def _run(ro_db: QuantourDatabase) -> list[AnalyticsResult]:
        audit_df = _query_enriched_observation_audit(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            metric_id=["capex", "revenue"],
            scope_group=scope_group,
        )
        if audit_df.empty:
            return []

        results: list[AnalyticsResult] = []
        keys_df = audit_df[["company_id", "reporting_scope", "scope_group", "period_id"]].drop_duplicates().copy()
        keys_df["_p_sort"] = keys_df["period_id"].map(_period_sort_key)
        keys_df = keys_df.sort_values(["company_id", "reporting_scope", "_p_sort", "period_id"])

        for _, key in keys_df.iterrows():
            comp = str(key["company_id"])
            scope = str(key["reporting_scope"])
            s_group = str(key["scope_group"])
            pid = str(key["period_id"])

            cell = audit_df[
                (audit_df["company_id"] == comp)
                & (audit_df["reporting_scope"] == scope)
                & (audit_df["period_id"] == pid)
            ]
            rev_valid = cell[
                (cell["metric_id"] == "revenue")
                & (cell["validation_status"] == "valid")
                & (cell["canonical_value"].notna())
            ]
            rev_other = cell[cell["metric_id"] == "revenue"]
            cap_valid = cell[
                (cell["metric_id"] == "capex")
                & (cell["validation_status"] == "valid")
                & (cell["canonical_value"].notna())
            ]
            cap_other = cell[cell["metric_id"] == "capex"]
            currency = _first_cell_meta(cell, "default_currency", "INR")

            if len(rev_valid) > 1 or len(cap_valid) > 1:
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="blocked",
                        value=None,
                        unit="PERCENT",
                        currency=currency,
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=source_refs_from_df(cell),
                        diagnostics=[
                            DiagnosticMessage(
                                code="DUPLICATE_PERIOD",
                                severity="ERROR",
                                message=f"Duplicate valid CAPEX or Revenue rows for {comp}.{scope} in {pid}.",
                            )
                        ],
                    )
                )
                continue

            if rev_valid.empty or cap_valid.empty:
                rev_quarantined = rev_valid.empty and (rev_other["validation_status"] == "quarantined").any()
                cap_quarantined = cap_valid.empty and (cap_other["validation_status"] == "quarantined").any()
                is_quarantined = rev_quarantined or cap_quarantined

                reasons: list[str] = []
                for missing_label, sub_df, is_valid_empty in (
                    ("capex", cap_other, cap_valid.empty),
                    ("revenue", rev_other, rev_valid.empty),
                ):
                    if not is_valid_empty or sub_df.empty:
                        continue
                    r_vals = [
                        str(r).strip()
                        for r in sub_df["review_reason"].dropna().tolist()
                        if str(r).strip()
                    ]
                    if r_vals:
                        reasons.append(f"{missing_label}: {r_vals[0]}")
                reason_text = (
                    "; ".join(reasons)
                    if reasons
                    else "CAPEX or Revenue observation missing/not valid in matching reporting_scope."
                )

                diag_code = "QUARANTINED_DATA_EXCLUDED" if is_quarantined else "MISSING_PERIOD"
                diag_sev = "WARNING" if is_quarantined else "INFO"
                srcs = source_refs_from_df(pd.concat([rev_other, cap_other], ignore_index=True))
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="insufficient_data",
                        value=None,
                        unit="PERCENT",
                        currency=currency,
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=srcs,
                        diagnostics=[
                            DiagnosticMessage(
                                code=diag_code,
                                severity=diag_sev,
                                message=f"CAPEX intensity unavailable for {comp}.{scope} in {pid}: {reason_text}",
                            )
                        ],
                        limitations=["Unreported quarterly CAPEX is preserved as NULL, never zero-filled."],
                    )
                )
                continue

            cap_row = cap_valid.iloc[0]
            rev_row = rev_valid.iloc[0]
            cap_unit = str(cap_row["canonical_unit"])
            rev_unit = str(rev_row["canonical_unit"])
            cap_curr = str(cap_row["default_currency"])
            rev_curr = str(rev_row["default_currency"])
            srcs = merge_source_refs(source_refs_from_df(rev_valid), source_refs_from_df(cap_valid))

            if cap_curr != rev_curr:
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="blocked",
                        value=None,
                        unit="PERCENT",
                        currency=f"{cap_curr}, {rev_curr}",
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=srcs,
                        diagnostics=[
                            DiagnosticMessage(
                                code="INCOMPATIBLE_CURRENCY",
                                severity="ERROR",
                                message=(
                                    f"Cannot divide CAPEX ({cap_curr}) by Revenue ({rev_curr}) "
                                    f"for {comp}.{scope} in {pid}."
                                ),
                            )
                        ],
                    )
                )
                continue

            if cap_unit != rev_unit:
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="blocked",
                        value=None,
                        unit="PERCENT",
                        currency=rev_curr,
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=srcs,
                        diagnostics=[
                            DiagnosticMessage(
                                code="INCOMPATIBLE_UNIT",
                                severity="ERROR",
                                message=(
                                    f"Cannot compute CAPEX intensity across mismatched units "
                                    f"(capex={cap_unit}, revenue={rev_unit}) for {comp}.{scope} in {pid}."
                                ),
                            )
                        ],
                    )
                )
                continue

            rev_val = float(rev_row["canonical_value"])
            cap_val = float(cap_row["canonical_value"])
            if rev_val <= 0.0:
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="blocked",
                        value=None,
                        unit="PERCENT",
                        currency=rev_curr,
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=srcs,
                        diagnostics=[
                            DiagnosticMessage(
                                code="ZERO_DENOMINATOR" if rev_val == 0.0 else "NEGATIVE_BASE",
                                severity="WARNING",
                                message=f"Revenue ({rev_val}) is non-positive for {comp}.{scope} in {pid}.",
                            )
                        ],
                    )
                )
                continue

            if cap_val < 0.0:
                results.append(
                    AnalyticsResult(
                        metric_id="capex_intensity",
                        operation="capex_intensity",
                        status="blocked",
                        value=None,
                        unit="PERCENT",
                        currency=rev_curr,
                        period=pid,
                        reporting_scope=scope,
                        scope_group=s_group,
                        formula=formula,
                        sources=srcs,
                        diagnostics=[
                            DiagnosticMessage(
                                code="NEGATIVE_BASE",
                                severity="WARNING",
                                message=f"CAPEX ({cap_val}) is negative for {comp}.{scope} in {pid}; intensity ratio suppressed.",
                            )
                        ],
                    )
                )
                continue

            intensity = (cap_val / rev_val) * 100.0
            results.append(
                AnalyticsResult(
                    metric_id="capex_intensity",
                    operation="capex_intensity",
                    status="ok",
                    value={
                        "company_id": comp,
                        "capex_cr": cap_val,
                        "revenue_cr": rev_val,
                        "capex_intensity_pct": round(intensity, 4),
                    },
                    unit="PERCENT",
                    currency=rev_curr,
                    period=pid,
                    reporting_scope=scope,
                    scope_group=s_group,
                    formula=formula,
                    sources=srcs,
                    limitations=[
                        "Quarterly CAPEX intensity varies significantly due to spectrum/5G rollout timing."
                    ],
                )
            )
        return results

    return _with_ro_db(db, db_path, _run)


def _hhi_band(hhi_val: float) -> str:
    if hhi_val > 2500.0:
        return "Highly Concentrated (> 2,500)"
    if hhi_val >= 1500.0:
        return "Moderately Concentrated (1,500 - 2,500)"
    return "Unconcentrated (< 1,500)"


def compute_hhi_concentration(
    *,
    period_id: str | None = None,
    min_covered_share: float = 80.0,
    require_zero_quarantined: bool = True,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[HHIResult]:
    """Compute TRAI wireless HHI concentration strictly gated against quarantine and incomplete coverage.

    Uses TRAI full-market share denominators (`0-100` scale -> HHI `0-10,000`),
    never normalizing the top-3 covered operators to 100%. Rejects quarters containing
    unresolved quarantines unless explicitly overridden. A quarterly TRAI row
    resolves the provisional monthly estimate for that same operator and quarter.
    """
    formula = (
        "HHI_lower = sum_{i in valid} (share_i^2); "
        "HHI_upper = HHI_lower + (100 - sum_valid_share)^2 (shares on 0-100 regulatory TRAI base)"
    )

    def _run(ro_db: QuantourDatabase) -> list[HHIResult]:
        audit_df = _query_enriched_observation_audit(
            ro_db,
            metric_id="market_share",
            reporting_scope="trai_wireless_total",
            scope_group="trai_regulatory_wireless",
            period_id=period_id,
        )
        if audit_df.empty:
            return []

        breaks = _trai_structural_break_diagnostics(ro_db)
        periods = sorted(audit_df["period_id"].unique(), key=_period_sort_key)
        out: list[HHIResult] = []

        for pid in periods:
            p_df = audit_df[audit_df["period_id"] == pid]
            valid_df = p_df[(p_df["validation_status"] == "valid") & (p_df["canonical_value"].notna())]
            quarantined_df = p_df[p_df["validation_status"] == "quarantined"]
            final_operators = valid_df.loc[valid_df["source_id"].str.startswith("trai_qpir_", na=False), "company_id"]
            quarantined_df = quarantined_df[~(
                quarantined_df["source_id"].str.startswith("trai_sub_pr_", na=False)
                & quarantined_df["company_id"].isin(final_operators)
            )]
            currency = _first_cell_meta(p_df, "default_currency", "INR")

            dup_companies = (
                sorted(
                    valid_df[valid_df.duplicated(subset=["company_id"], keep=False)]["company_id"]
                    .astype(str)
                    .unique()
                    .tolist()
                )
                if not valid_df.empty
                else []
            )
            raw_values = valid_df["canonical_value"].astype(float).tolist() if not valid_df.empty else []
            shares = {
                str(r["company_id"]): float(r["canonical_value"])
                for _, r in valid_df.sort_values("canonical_value", ascending=False).iterrows()
            }
            covered_sum = sum(raw_values)
            uncovered = max(0.0, 100.0 - covered_sum)
            q_cnt = len(quarantined_df)
            v_cnt = len(valid_df)

            share_diags = enforce_aggregation_rule(
                "share_percent",
                "peer_sum",
                canonical_unit="PERCENT",
                values=raw_values,
                raise_on_violation=False,
            )

            gate_diags: list[DiagnosticMessage] = []
            if dup_companies:
                gate_diags.append(
                    DiagnosticMessage(
                        code="DUPLICATE_PERIOD",
                        severity="ERROR",
                        message=(
                            f"HHI blocked for {pid}: duplicate valid market_share observations "
                            f"for operator(s) {dup_companies}."
                        ),
                        details={"duplicate_companies": dup_companies, "period_id": pid},
                    )
                )
            if require_zero_quarantined and q_cnt > 0:
                q_companies = sorted(quarantined_df["company_id"].unique().tolist())
                gate_diags.append(
                    DiagnosticMessage(
                        code="QUARANTINED_DATA_EXCLUDED",
                        severity="WARNING",
                        message=(
                            f"HHI blocked for {pid}: {q_cnt} quarantined operator share observation(s) "
                            f"({q_companies}); regulatory market share series requires resolution first."
                        ),
                        details={"quarantined_companies": q_companies, "quarantined_count": q_cnt},
                    )
                )
            if covered_sum < min_covered_share:
                gate_diags.append(
                    DiagnosticMessage(
                        code="INSUFFICIENT_COVERAGE",
                        severity="WARNING",
                        message=(
                            f"HHI blocked for {pid}: valid covered share {covered_sum:.2f}% is below "
                            f"required {min_covered_share:.1f}% threshold."
                        ),
                        details={
                            "covered_share_sum": round(covered_sum, 4),
                            "min_covered_share": min_covered_share,
                        },
                    )
                )

            share_errors = [d for d in share_diags if d.severity == "ERROR"]
            all_blocking_diags = _dedup_diagnostics(gate_diags + share_errors)

            if all_blocking_diags:
                out.append(
                    HHIResult(
                        period=pid,
                        reporting_scope="trai_wireless_total",
                        scope_group="trai_regulatory_wireless",
                        unit="HHI_POINTS_0_10000",
                        currency=currency,
                        hhi_lower_bound=None,
                        hhi_upper_bound=None,
                        covered_share_sum=round(covered_sum, 4),
                        uncovered_share=round(uncovered, 4),
                        valid_operator_count=v_cnt,
                        quarantined_operator_count=q_cnt,
                        operator_shares=shares,
                        concentration_band="Blocked / Insufficient Clean Coverage",
                        is_partial_market=True,
                        formula=formula,
                        status="insufficient_data",
                        sources=source_refs_from_df(p_df),
                        diagnostics=all_blocking_diags,
                        limitations=[
                            "Uses published full-market shares and rejects unresolved TRAI breaks or invalid shares."
                        ],
                    )
                )
                continue

            hhi_diags = list(share_diags)
            limitations = [
                f"Partial market coverage ({covered_sum:.2f}% across Jio, Airtel, Vi; residual {uncovered:.2f}% mainly BSNL/MTNL). "
                "HHI lower bound excludes residual tail squares; upper bound places 100% of residual in a single hypothetical firm.",
                "The concentration band classifies the lower bound using the historical 2010 U.S. DOJ/FTC Horizontal Merger Guidelines (§5.3).",
            ]
            pid_seq = _parse_period_seq(pid)
            if pid_seq is not None and breaks:
                for comp in sorted(shares.keys()):
                    for brk in breaks.get(comp, []):
                        b_seq = brk["period_seq"]
                        if b_seq is not None and pid_seq > b_seq:
                            hhi_diags.append(
                                _structural_break_diag(
                                    comp, pid, brk, comparison_label=f"post-{brk['period_id']} HHI level"
                                )
                            )
                            limitations.append(
                                f"Post-{brk['period_id']} HHI reflects {comp}'s M2M consolidation shift in TRAI wireless definitions; not trend-comparable to pre-{brk['period_id']} quarters."
                            )

            hhi_lower = sum(s * s for s in shares.values())
            hhi_upper = hhi_lower + (uncovered * uncovered)
            out.append(
                HHIResult(
                    period=pid,
                    reporting_scope="trai_wireless_total",
                    scope_group="trai_regulatory_wireless",
                    unit="HHI_POINTS_0_10000",
                    currency=currency,
                    hhi_lower_bound=round(hhi_lower, 2),
                    hhi_upper_bound=round(hhi_upper, 2),
                    covered_share_sum=round(covered_sum, 4),
                    uncovered_share=round(uncovered, 4),
                    valid_operator_count=v_cnt,
                    quarantined_operator_count=q_cnt,
                    operator_shares=shares,
                    concentration_band=_hhi_band(hhi_lower),
                    is_partial_market=(uncovered > 1e-4),
                    formula=formula,
                    status="ok",
                    sources=source_refs_from_df(valid_df),
                    diagnostics=_dedup_diagnostics(hhi_diags),
                    limitations=list(dict.fromkeys(limitations)),
                )
            )
        return out

    return _with_ro_db(db, db_path, _run)


def analyze_market_share(
    *,
    period_id: str | None = None,
    min_covered_share: float = 80.0,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze TRAI wireless subscriber market shares alongside gated HHI concentration."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        audit_df = _query_enriched_observation_audit(
            ro_db,
            metric_id="market_share",
            reporting_scope="trai_wireless_total",
            scope_group="trai_regulatory_wireless",
            period_id=period_id,
        )
        hhi = compute_hhi_concentration(
            period_id=period_id,
            min_covered_share=min_covered_share,
            db=ro_db,
        )
        growth = compute_growth_rates(
            metric_id="market_share",
            db=ro_db,
            industry_id=TELECOM_INDUSTRY_ID,
            reporting_scope="trai_wireless_total",
            scope_group="trai_regulatory_wireless",
        )
        breaks = _trai_structural_break_diagnostics(ro_db)
        if breaks:
            annotated: list[GrowthObservation] = []
            for g in growth:
                added_diags: list[DiagnosticMessage] = []
                added_lims: list[str] = []
                for brk in breaks.get(g.company_id, []):
                    b_seq = brk["period_seq"]
                    if b_seq is not None and g.period_seq > b_seq:
                        p4_seq = _parse_period_seq(g.prev_4q_period)
                        label = (
                            f"YoY {g.prev_4q_period}->{g.period} spans {brk['period_id']} break"
                            if (p4_seq is not None and p4_seq < b_seq)
                            else f"post-{brk['period_id']} break"
                        )
                        added_diags.append(
                            _structural_break_diag(
                                g.company_id, g.period, brk, comparison_label=label
                            )
                        )
                        added_lims.append(
                            f"Market share reflects {g.company_id}'s post-{brk['period_id']} M2M consolidation shift."
                        )
                if added_diags:
                    annotated.append(
                        replace(
                            g,
                            diagnostics=_dedup_diagnostics(list(g.diagnostics) + added_diags),
                            limitations=list(dict.fromkeys([*g.limitations, *added_lims])),
                        )
                    )
                else:
                    annotated.append(g)
            growth = annotated

        if period_id is not None:
            growth = [g for g in growth if g.period == period_id]

        limitations = [
            "TRAI market shares use full-market wireless subscriber totals (top-3 covered ~92.2%–92.8%); never re-normalized to 100%.",
            "Dec-2025 (2025-Q4) Airtel +71.72M M2M consolidation is quarantined; post-2025-Q4 share levels and YoY shifts carry STRUCTURAL_BREAK_CAVEAT.",
            "TRAI quarterly reports govern national market shares. Earlier subscription-release estimates are retained for audit.",
        ]
        return {
            "metric_id": "market_share",
            "scope_group": "trai_regulatory_wireless",
            "growth_series": [g.to_dict() for g in growth],
            "hhi_concentration": [h.to_dict() for h in hhi],
            "quarantined_records": (
                audit_df[audit_df["validation_status"] == "quarantined"][
                    ["company_id", "period_id", "canonical_value", "source_id", "review_reason"]
                ].to_dict(orient="records")
                if not audit_df.empty
                else []
            ),
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def decompose_revenue_growth(
    *,
    company_id: str,
    reporting_scope: str,
    start_period_id: str,
    end_period_id: str,
    scope_group: str | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> TelecomDecompositionResult:
    """Decompose quarterly subscriber revenue growth into Subscriber, ARPU, and Interaction effects.

    Model formula (INR Crore per quarter):
        Model_Revenue(t) = Subscribers_M(t) * ARPU_INR_month(t) * 3.0 / 10.0
        Delta_Model_Revenue = Subscriber_Effect + ARPU_Effect + Interaction_Effect
            Subscriber_Effect  = (Subs_1 - Subs_0) * ARPU_0 * 0.3
            ARPU_Effect        = Subs_0 * (ARPU_1 - ARPU_0) * 0.3
            Interaction_Effect = (Subs_1 - Subs_0) * (ARPU_1 - ARPU_0) * 0.3
        Residual_vs_Reported   = (Reported_Rev_1 - Reported_Rev_0) - Delta_Model_Revenue

    Strictly requires `revenue`, `arpu`, and `subscribers` in the exact same
    `(company_id, reporting_scope, period_id)` for both endpoints. Never mixes
    `rjil_standalone` revenue with `digital_services_jpl` ARPU/subscribers.
    """
    formula = (
        "Model_Rev = Subscribers_M * ARPU_INR * 0.3; "
        "Sub_Effect = dSubs * ARPU_0 * 0.3; ARPU_Effect = Subs_0 * dARPU * 0.3; "
        "Interaction_Effect = dSubs * dARPU * 0.3; Residual = dReported_Rev - dModel_Rev"
    )

    def _run(ro_db: QuantourDatabase) -> TelecomDecompositionResult:
        audit_df = _query_enriched_observation_audit(
            ro_db,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            period_id=[start_period_id, end_period_id],
            metric_id=["revenue", "arpu", "subscribers"],
        )
        s_group = _first_cell_meta(audit_df, "scope_group", scope_group or "")
        currency = _first_cell_meta(audit_df, "default_currency", "INR")
        valid_slice = (
            audit_df[audit_df["validation_status"] == "valid"]
            if not audit_df.empty
            else audit_df
        )
        srcs = source_refs_from_df(valid_slice if not valid_slice.empty else audit_df)

        def _empty_result(
            *,
            status: str,
            diagnostics: list[DiagnosticMessage],
            limitations: list[str],
            result_currency: str = currency,
        ) -> TelecomDecompositionResult:
            return TelecomDecompositionResult(
                company_id=company_id,
                reporting_scope=reporting_scope,
                scope_group=s_group,
                start_period=start_period_id,
                end_period=end_period_id,
                start_subscribers_m=None,
                end_subscribers_m=None,
                start_arpu_inr=None,
                end_arpu_inr=None,
                start_reported_revenue=None,
                end_reported_revenue=None,
                reported_revenue_change=None,
                start_model_revenue=None,
                end_model_revenue=None,
                model_revenue_change=None,
                subscriber_effect=None,
                arpu_effect=None,
                interaction_effect=None,
                unexplained_residual=None,
                model_to_reported_ratio_start=None,
                model_to_reported_ratio_end=None,
                unit="INR_CRORE",
                currency=result_currency,
                formula=formula,
                status=status,  # type: ignore[arg-type]
                sources=srcs,
                diagnostics=diagnostics,
                limitations=limitations,
            )

        if start_period_id == end_period_id:
            return _empty_result(
                status="blocked",
                diagnostics=[
                    DiagnosticMessage(
                        code="INVALID_PERIOD_RANGE",
                        severity="ERROR",
                        message=(
                            f"Invalid decomposition period range '{start_period_id}..{end_period_id}': "
                            "end_period_id must be strictly after start_period_id."
                        ),
                        details={"start_period_id": start_period_id, "end_period_id": end_period_id},
                    )
                ],
                limitations=["Period ordering check rejected zero-span decomposition range."],
            )

        start_seq = _parse_period_seq(start_period_id)
        end_seq = _parse_period_seq(end_period_id)
        if start_seq is None or end_seq is None:
            p_df = execute_readonly_sql(
                "SELECT period_id, period_start_date FROM reporting_periods WHERE period_id IN (?, ?)",
                [start_period_id, end_period_id],
                db=ro_db,
            )
            if not p_df.empty and len(p_df) == 2:
                p_map = {str(r["period_id"]): r["period_start_date"] for _, r in p_df.iterrows()}
                if end_period_id in p_map and start_period_id in p_map and p_map[end_period_id] <= p_map[start_period_id]:
                    return _empty_result(
                        status="blocked",
                        diagnostics=[
                            DiagnosticMessage(
                                code="INVALID_PERIOD_RANGE",
                                severity="ERROR",
                                message=(
                                    f"Invalid decomposition period range '{start_period_id}..{end_period_id}': "
                                    "end_period_id must be strictly after start_period_id."
                                ),
                                details={"start_period_id": start_period_id, "end_period_id": end_period_id},
                            )
                        ],
                        limitations=["Period ordering check rejected reversed or zero-span decomposition range."],
                    )
        elif end_seq <= start_seq:
            return _empty_result(
                status="blocked",
                diagnostics=[
                    DiagnosticMessage(
                        code="INVALID_PERIOD_RANGE",
                        severity="ERROR",
                        message=(
                            f"Invalid decomposition period range '{start_period_id}..{end_period_id}': "
                            "end_period_id must be strictly after start_period_id."
                        ),
                        details={
                            "start_period_id": start_period_id,
                            "end_period_id": end_period_id,
                            "start_seq": start_seq,
                            "end_seq": end_seq,
                        },
                    )
                ],
                limitations=["Period ordering check rejected reversed or zero-span decomposition range."],
            )

        req_metrics = ("revenue", "arpu", "subscribers")
        missing_or_blocked: list[DiagnosticMessage] = []
        valid_map: dict[tuple[str, str], pd.Series] = {}

        for pid in (start_period_id, end_period_id):
            for mid in req_metrics:
                cell = (
                    audit_df[(audit_df["period_id"] == pid) & (audit_df["metric_id"] == mid)]
                    if not audit_df.empty
                    else pd.DataFrame()
                )
                valid_rows = (
                    cell[(cell["validation_status"] == "valid") & (cell["canonical_value"].notna())]
                    if not cell.empty
                    else pd.DataFrame()
                )
                if len(valid_rows) > 1:
                    missing_or_blocked.append(
                        DiagnosticMessage(
                            code="DUPLICATE_PERIOD",
                            severity="ERROR",
                            message=(
                                f"Cannot decompose {company_id}.{reporting_scope}: duplicate valid "
                                f"observations for '{mid}' in {pid}."
                            ),
                            details={"company_id": company_id, "reporting_scope": reporting_scope, "metric_id": mid, "period_id": pid},
                        )
                    )
                elif len(valid_rows) == 1:
                    valid_map[(pid, mid)] = valid_rows.iloc[0]
                elif not cell.empty:
                    row0 = cell.iloc[0]
                    has_quarantined = (cell["validation_status"] == "quarantined").any()
                    reason = str(row0["review_reason"]) if pd.notna(row0.get("review_reason")) else ""
                    null_type = str(row0["null_reason_type"]) if pd.notna(row0.get("null_reason_type")) else ""
                    if has_quarantined:
                        code = "QUARANTINED_DATA_EXCLUDED"
                    elif null_type == "not_applicable":
                        code = "INCOMPATIBLE_SCOPE"
                    else:
                        code = "MISSING_PERIOD"
                    missing_or_blocked.append(
                        DiagnosticMessage(
                            code=code,
                            severity="WARNING",
                            message=(
                                f"Cannot decompose {company_id}.{reporting_scope}: metric '{mid}' in {pid} "
                                f"is not validly available ({null_type or row0['validation_status']}: {reason})."
                            ),
                        )
                    )
                else:
                    missing_or_blocked.append(
                        DiagnosticMessage(
                            code="INSUFFICIENT_COVERAGE",
                            severity="WARNING",
                            message=(
                                f"Cannot decompose {company_id}.{reporting_scope}: metric '{mid}' in {pid} "
                                "is absent in this reporting_scope (Quantour blocks cross-scope mixing such as "
                                "rjil_standalone revenue with digital_services_jpl ARPU/subscribers)."
                            ),
                        )
                    )

        if missing_or_blocked or len(valid_map) < 6:
            has_block = any(
                d.code in {"INCOMPATIBLE_SCOPE", "DUPLICATE_PERIOD"} or d.severity == "ERROR"
                for d in missing_or_blocked
            )
            return _empty_result(
                status="blocked" if has_block else "insufficient_data",
                diagnostics=missing_or_blocked,
                limitations=[
                    "Strict same-scope gate prevented silent mixing of mismatched entities or missing KPIs."
                ],
            )

        expected_units = {
            "revenue": "INR_CRORE",
            "arpu": "INR_PER_USER_MONTH",
            "subscribers": "MILLION_SUBSCRIBERS",
        }
        compat_diags: list[DiagnosticMessage] = []
        distinct_scopes = sorted({str(r["scope_group"]) for r in valid_map.values()})
        distinct_currs = sorted({str(r["default_currency"]) for r in valid_map.values()})
        if len(distinct_scopes) > 1:
            compat_diags.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_SCOPE",
                    severity="ERROR",
                    message=f"Incompatible scope_groups in decomposition slice: {distinct_scopes}.",
                )
            )
        if len(distinct_currs) > 1 or distinct_currs != ["INR"]:
            compat_diags.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_CURRENCY",
                    severity="ERROR",
                    message=f"Telecom revenue decomposition requires INR currency; found {distinct_currs}.",
                )
            )
        for (pid, mid), row in valid_map.items():
            actual_unit = str(row["canonical_unit"])
            if actual_unit != expected_units[mid]:
                compat_diags.append(
                    DiagnosticMessage(
                        code="INCOMPATIBLE_UNIT",
                        severity="ERROR",
                        message=(
                            f"Metric '{mid}' in {pid} has canonical_unit='{actual_unit}', "
                            f"expected '{expected_units[mid]}' for Subscribers * ARPU * 0.3 decomposition."
                        ),
                    )
                )

        if compat_diags:
            return _empty_result(
                status="blocked",
                diagnostics=compat_diags,
                limitations=["Unit, currency, and scope comparability check blocked invalid decomposition inputs."],
                result_currency=", ".join(distinct_currs) if distinct_currs else currency,
            )

        s0 = float(valid_map[(start_period_id, "subscribers")]["canonical_value"])
        s1 = float(valid_map[(end_period_id, "subscribers")]["canonical_value"])
        a0 = float(valid_map[(start_period_id, "arpu")]["canonical_value"])
        a1 = float(valid_map[(end_period_id, "arpu")]["canonical_value"])
        r0 = float(valid_map[(start_period_id, "revenue")]["canonical_value"])
        r1 = float(valid_map[(end_period_id, "revenue")]["canonical_value"])

        model_r0 = s0 * a0 * 0.3
        model_r1 = s1 * a1 * 0.3
        d_subs = s1 - s0
        d_arpu = a1 - a0

        sub_eff = d_subs * a0 * 0.3
        arpu_eff = s0 * d_arpu * 0.3
        inter_eff = d_subs * d_arpu * 0.3
        d_model = model_r1 - model_r0
        d_rep = r1 - r0
        residual = d_rep - d_model

        ratio_diags: list[DiagnosticMessage] = []
        for label, r_val in (("start", r0), ("end", r1)):
            if r_val == 0.0:
                ratio_diags.append(
                    DiagnosticMessage(
                        code="ZERO_DENOMINATOR",
                        severity="WARNING",
                        message=f"Reported revenue at {label} period is zero; model_to_reported_ratio_{label} is NULL.",
                    )
                )
            elif r_val < 0.0:
                ratio_diags.append(
                    DiagnosticMessage(
                        code="NEGATIVE_BASE",
                        severity="WARNING",
                        message=f"Reported revenue at {label} period ({r_val}) is negative; model_to_reported_ratio_{label} is suppressed.",
                    )
                )

        m2r0 = (model_r0 / r0) * 100.0 if r0 > 0 else None
        m2r1 = (model_r1 / r1) * 100.0 if r1 > 0 else None

        limitations = [
            "Model-estimated subscriber revenue uses EoP Subscribers * Reported ARPU * 3 / 10 (INR Cr) and is explicitly distinct from actual GAAP Operating Revenue.",
            "Unexplained residual captures enterprise/FTTH/DTH/interconnect/digital services revenue plus EoP vs. average-quarter subscriber timing.",
        ]
        if reporting_scope == "digital_services_jpl":
            limitations.append(
                "Jio Platforms Limited (digital_services_jpl) includes non-connectivity digital apps & platform revenue (~11% wedge vs. pure subscriber ARPU model)."
            )

        return TelecomDecompositionResult(
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=s_group,
            start_period=start_period_id,
            end_period=end_period_id,
            start_subscribers_m=s0,
            end_subscribers_m=s1,
            start_arpu_inr=a0,
            end_arpu_inr=a1,
            start_reported_revenue=r0,
            end_reported_revenue=r1,
            reported_revenue_change=d_rep,
            start_model_revenue=model_r0,
            end_model_revenue=model_r1,
            model_revenue_change=d_model,
            subscriber_effect=sub_eff,
            arpu_effect=arpu_eff,
            interaction_effect=inter_eff,
            unexplained_residual=residual,
            model_to_reported_ratio_start=m2r0,
            model_to_reported_ratio_end=m2r1,
            unit="INR_CRORE",
            currency=currency,
            formula=formula,
            status="ok",
            sources=srcs,
            diagnostics=ratio_diags,
            limitations=limitations,
        )

    return _with_ro_db(db, db_path, _run)
