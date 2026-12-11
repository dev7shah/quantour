"""Banking vertical domain analytics built on Quantour's reusable core engine."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

import pandas as pd

from quantour.analytics.engine import (
    compute_growth_series,
    compute_indexed_trend,
    compute_peer_aggregates,
    compute_peer_ranking,
    get_comparable_scopes,
    get_coverage_diagnostics,
    get_kpi_summary,
    get_peer_benchmark_summary,
)
from quantour.analytics.schemas import (
    DiagnosticMessage,
    SourceReference,
    extract_source_references,
    merge_source_refs,
    source_refs_from_df,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    DEFAULT_DB_PATH,
    open_analytics_db,
    query_observation_audit,
    query_source_provenance,
    query_valid_observations,
)
from quantour.industries.banking.extractor import PERIOD_BOUNDS, extract_rbi_scb_benchmarks

BANKING_INDUSTRY_ID = "banking"
FilterValue = str | Sequence[str] | None
_T = TypeVar("_T")

_PERIOD_ORDER = list(PERIOD_BOUNDS.keys())
_COVERED_PEER_DISCLOSURE = (
    "Covered private-sector peer totals reflect HDFC Bank, ICICI Bank, and Axis Bank only "
    "(~24-25% of Indian Scheduled Commercial Bank deposits) and MUST NOT be presented as Indian banking-sector totals."
)


def _period_sort_key(period_id: Any) -> tuple[int, int]:
    text = str(period_id or "")
    try:
        year_s, q_s = text.split("-Q")
        return int(year_s), int(q_s)
    except ValueError:
        return (9999, 99)


def _with_ro_db(
    db: QuantourDatabase | str | Path | None,
    db_path: str | Path,
    fn: Callable[[QuantourDatabase], _T],
) -> _T:
    if isinstance(db, QuantourDatabase):
        return fn(db)
    resolved = db if isinstance(db, (str, Path)) else db_path
    with open_analytics_db(resolved) as ro_db:
        return fn(ro_db)


def _dedup_diagnostics(diags: list[DiagnosticMessage]) -> list[DiagnosticMessage]:
    seen: set[tuple[str, str, str]] = set()
    out: list[DiagnosticMessage] = []
    for d in diags:
        key = (d.code, d.severity, d.message)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _collect_sources(
    ro_db: QuantourDatabase,
    *,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    extra_refs: list[SourceReference] | None = None,
    audit_df: pd.DataFrame | None = None,
) -> list[SourceReference]:
    prov_df = query_source_provenance(
        db=ro_db,
        industry_id=BANKING_INDUSTRY_ID,
        company_id=company_id,
        period_id=period_id,
    )
    refs = extract_source_references(prov_df)
    from_audit = source_refs_from_df(audit_df) if audit_df is not None and not audit_df.empty else []
    return merge_source_refs(refs, from_audit, extra_refs or [])


def _audit_non_valid_diagnostics(
    audit_df: pd.DataFrame,
    *,
    metric_label: str,
) -> list[DiagnosticMessage]:
    diags: list[DiagnosticMessage] = []
    if audit_df.empty or "validation_status" not in audit_df.columns:
        return diags
    non_valid = audit_df[audit_df["validation_status"] != "valid"]
    for _, row in non_valid.iterrows():
        comp = str(row.get("company_id", ""))
        r_scope = str(row.get("reporting_scope", ""))
        pid = str(row.get("period_id", ""))
        status = str(row.get("validation_status", ""))
        null_type = (
            str(row["null_reason_type"])
            if pd.notna(row.get("null_reason_type")) and str(row["null_reason_type"]).strip()
            else status
        )
        reason = (
            str(row["review_reason"])
            if pd.notna(row.get("review_reason")) and str(row["review_reason"]).strip()
            else f"{metric_label} excluded/unavailable ({status})."
        )
        code = "INCOMPATIBLE_SCOPE" if null_type == "not_applicable" else "MISSING_PERIOD"
        diags.append(
            DiagnosticMessage(
                code=code,
                severity="INFO" if status == "missing" else "WARNING",
                message=f"{comp}.{r_scope} {metric_label} in {pid} ({status}/{null_type}): {reason}",
                details={
                    "company_id": comp,
                    "reporting_scope": r_scope,
                    "period_id": pid,
                    "validation_status": status,
                    "null_reason_type": null_type,
                    "review_reason": reason,
                },
            )
        )
    return _dedup_diagnostics(diags)


def _metric_block(
    ro_db: QuantourDatabase,
    *,
    metric_id: str,
    metric_label: str,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    higher_is_better: bool = True,
    weight_metric_id: str | None = None,
    include_sum: bool = False,
    include_indexed: bool = False,
    raise_on_incompatible: bool = True,
) -> tuple[dict[str, Any], list[SourceReference], list[DiagnosticMessage]]:
    metric_df = query_valid_observations(
        db=ro_db,
        industry_id=BANKING_INDUSTRY_ID,
        metric_id=metric_id,
        scope_group=scope_group,
        company_id=company_id,
    )
    growth = compute_growth_series(
        metric_id=metric_id,
        observations_df=metric_df,
        db=ro_db,
        industry_id=BANKING_INDUSTRY_ID,
        company_id=company_id,
        scope_group=scope_group,
        raise_on_incompatible=raise_on_incompatible,
    )
    if period_id is not None:
        growth_filtered = [g for g in growth if g.period == period_id]
        target_periods = [period_id]
    else:
        growth_filtered = growth
        target_periods = sorted({g.period for g in growth}, key=_period_sort_key)

    indexed = (
        compute_indexed_trend(
            metric_id=metric_id,
            observations_df=metric_df,
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            company_id=company_id,
            scope_group=scope_group,
            raise_on_incompatible=raise_on_incompatible,
        )
        if include_indexed
        else []
    )
    if period_id is not None and indexed:
        indexed = [pt for pt in indexed if pt.period == period_id]

    weight_df = (
        query_valid_observations(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            metric_id=weight_metric_id,
            period_id=target_periods,
            scope_group=scope_group,
            company_id=company_id,
        )
        if weight_metric_id and target_periods
        else pd.DataFrame()
    )
    audit_df = (
        query_observation_audit(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            metric_id=metric_id,
            period_id=target_periods if target_periods else None,
            scope_group=scope_group,
            company_id=company_id,
        )
        if target_periods
        else pd.DataFrame()
    )

    peer_aggregates: list[dict[str, Any]] = []
    rankings_by_period: dict[str, list[dict[str, Any]]] = {}
    all_refs: list[SourceReference] = []
    extra_diags = _audit_non_valid_diagnostics(audit_df, metric_label=metric_label)

    for pid in target_periods:
        pid_df = metric_df[metric_df["period_id"] == pid] if not metric_df.empty else metric_df
        ranks = compute_peer_ranking(
            metric_id=metric_id,
            period_id=pid,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=higher_is_better,
            observations_df=pid_df,
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            raise_on_incompatible=raise_on_incompatible,
        )
        rankings_by_period[pid] = [r.to_dict() for r in ranks]
        for r in ranks:
            all_refs.extend(r.sources)
            extra_diags.extend(r.diagnostics)

        ranked_companies = {r.company_id for r in ranks}
        resolved_weight: str | None = None
        pid_weight_df: pd.DataFrame | None = None
        if weight_metric_id and not weight_df.empty and ranked_companies:
            p_w = weight_df[weight_df["period_id"] == pid]
            w_companies = {str(c) for c in p_w["company_id"].tolist()}
            if ranked_companies.issubset(w_companies):
                resolved_weight = weight_metric_id
                pid_weight_df = p_w

        agg = compute_peer_aggregates(
            metric_id=metric_id,
            period_id=pid,
            scope_group=scope_group,
            company_id=company_id,
            weight_metric_id=resolved_weight,
            include_sum=include_sum,
            observations_df=pid_df,
            weights_df=pid_weight_df,
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            raise_on_incompatible=raise_on_incompatible,
        )
        peer_aggregates.append(agg.to_dict())
        all_refs.extend(agg.sources)
        extra_diags.extend(agg.diagnostics)

    for g in growth_filtered:
        all_refs.extend(g.sources)
        extra_diags.extend(g.diagnostics)
    for pt in indexed:
        all_refs.extend(pt.sources)

    return (
        {
            "metric_id": metric_id,
            "growth_series": [g.to_dict() for g in growth_filtered],
            "indexed_series": [pt.to_dict() for pt in indexed],
            "peer_rankings": rankings_by_period,
            "peer_aggregates": peer_aggregates,
        },
        all_refs,
        _dedup_diagnostics(extra_diags),
    )


def analyze_nii_and_nim(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze Net Interest Income (NII), interest spreads, and Net Interest Margin (NIM)."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        nii_block, nii_refs, nii_diags = _metric_block(
            ro_db,
            metric_id="net_interest_income",
            metric_label="NII",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            include_indexed=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        nim_block, nim_refs, nim_diags = _metric_block(
            ro_db,
            metric_id="net_interest_margin",
            metric_label="NIM",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id=None,
            include_sum=False,
            include_indexed=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        int_inc_block, ii_refs, ii_diags = _metric_block(
            ro_db,
            metric_id="interest_income",
            metric_label="Interest Income",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        int_exp_block, ie_refs, ie_diags = _metric_block(
            ro_db,
            metric_id="interest_expense",
            metric_label="Interest Expense",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )

        # Pair NII growth vs NIM bps change per (company_id, period)
        nim_index = {
            (row["company_id"], row["period"]): row for row in nim_block["growth_series"]
        }
        margin_volume_divergence: list[dict[str, Any]] = []
        for nii_row in nii_block["growth_series"]:
            key = (nii_row["company_id"], nii_row["period"])
            nim_row = nim_index.get(key)
            if not nim_row:
                continue
            nii_qoq_pct = nii_row.get("qoq_pct")
            nim_qoq_bps = nim_row.get("qoq_bps_change")
            nii_yoy_pct = nii_row.get("yoy_pct")
            nim_yoy_bps = nim_row.get("yoy_bps_change")
            margin_volume_divergence.append(
                {
                    "company_id": nii_row["company_id"],
                    "period": nii_row["period"],
                    "reporting_scope": nii_row["reporting_scope"],
                    "nii_inr_cr": nii_row.get("value"),
                    "nii_qoq_pct": nii_qoq_pct,
                    "nii_yoy_pct": nii_yoy_pct,
                    "nim_pct": nim_row.get("value"),
                    "nim_qoq_bps": nim_qoq_bps,
                    "nim_yoy_bps": nim_yoy_bps,
                    "nii_up_nim_down_qoq": (
                        nii_qoq_pct is not None
                        and nim_qoq_bps is not None
                        and nii_qoq_pct > 0
                        and nim_qoq_bps < 0
                    ),
                    "nii_up_nim_down_yoy": (
                        nii_yoy_pct is not None
                        and nim_yoy_bps is not None
                        and nii_yoy_pct > 0
                        and nim_yoy_bps < 0
                    ),
                }
            )

        diags = _dedup_diagnostics(nii_diags + nim_diags + ii_diags + ie_diags)
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=nii_refs + nim_refs + ii_refs + ie_refs,
        )
        limitations = [
            "NIM is sourced strictly from bank-reported quarterly annualised disclosures rather than approximated from closing assets.",
            "HDFC Bank reports NIM on total earning assets (~3.4%-3.5%); ICICI Bank NIM includes interest on income-tax refunds where disclosed; "
            "Axis Bank reports domestic & global blended annualised NIM.",
            "Consolidated NIM is generally not disclosed in quarterly IR headlines and is retained as explicitly missing without proxy derivation.",
            _COVERED_PEER_DISCLOSURE,
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if (nii_block["growth_series"] or nim_block["growth_series"]) else "insufficient_data",
            "net_interest_income": nii_block,
            "net_interest_margin": nim_block,
            "interest_income": int_inc_block,
            "interest_expense": int_exp_block,
            "margin_volume_divergence": margin_volume_divergence,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_deposits_and_advances(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze Net Advances and Total Deposits growth, CD ratio shifts, and loan-vs-deposit divergence."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        dep_block, dep_refs, dep_diags = _metric_block(
            ro_db,
            metric_id="deposits",
            metric_label="Total Deposits",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            include_indexed=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        adv_block, adv_refs, adv_diags = _metric_block(
            ro_db,
            metric_id="advances",
            metric_label="Net Advances",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            include_indexed=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        cd_block, cd_refs, cd_diags = _metric_block(
            ro_db,
            metric_id="credit_to_deposit_ratio",
            metric_label="Credit-to-Deposit Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            weight_metric_id="deposits",
            include_sum=False,
            include_indexed=False,
            raise_on_incompatible=raise_on_incompatible,
        )

        dep_map = {(r["company_id"], r["period"]): r for r in dep_block["growth_series"]}
        cd_map = {(r["company_id"], r["period"]): r for r in cd_block["growth_series"]}
        loan_vs_deposit: list[dict[str, Any]] = []
        for adv_row in adv_block["growth_series"]:
            key = (adv_row["company_id"], adv_row["period"])
            dep_row = dep_map.get(key)
            cd_row = cd_map.get(key)
            if not dep_row:
                continue
            adv_qoq = adv_row.get("qoq_pct")
            dep_qoq = dep_row.get("qoq_pct")
            adv_yoy = adv_row.get("yoy_pct")
            dep_yoy = dep_row.get("yoy_pct")
            loan_vs_deposit.append(
                {
                    "company_id": adv_row["company_id"],
                    "period": adv_row["period"],
                    "reporting_scope": adv_row["reporting_scope"],
                    "advances_inr_cr": adv_row.get("value"),
                    "deposits_inr_cr": dep_row.get("value"),
                    "cd_ratio_pct": cd_row.get("value") if cd_row else None,
                    "cd_ratio_qoq_bps": cd_row.get("qoq_bps_change") if cd_row else None,
                    "advances_qoq_pct": adv_qoq,
                    "deposits_qoq_pct": dep_qoq,
                    "loan_minus_deposit_qoq_pp": (
                        round(adv_qoq - dep_qoq, 2)
                        if adv_qoq is not None and dep_qoq is not None
                        else None
                    ),
                    "advances_yoy_pct": adv_yoy,
                    "deposits_yoy_pct": dep_yoy,
                    "loan_minus_deposit_yoy_pp": (
                        round(adv_yoy - dep_yoy, 2)
                        if adv_yoy is not None and dep_yoy is not None
                        else None
                    ),
                }
            )

        diags = _dedup_diagnostics(dep_diags + adv_diags + cd_diags)
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=dep_refs + adv_refs + cd_refs,
        )
        limitations = [
            "Advances strictly reflect Period-End Net Advances (RBI Balance Sheet Schedule 9, net of specific loan-loss provisions), never gross advances.",
            "Deposits, Net Advances, and Total Assets are point-in-time stock metrics and are NEVER summed across quarters.",
            "Covered peer CD Ratio weighted aggregate uses Period-End Deposits as the explicit exact denominator (sum(Net Advances) / sum(Deposits)).",
            _COVERED_PEER_DISCLOSURE,
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if (dep_block["growth_series"] or adv_block["growth_series"]) else "insufficient_data",
            "deposits": dep_block,
            "advances": adv_block,
            "credit_to_deposit_ratio": cd_block,
            "loan_vs_deposit_comparison": loan_vs_deposit,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_funding_and_casa(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze funding structure, CASA share dynamics, and Credit-to-Deposit funding strain."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        casa_block, casa_refs, casa_diags = _metric_block(
            ro_db,
            metric_id="casa_ratio",
            metric_label="CASA Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id=None,
            include_sum=False,
            include_indexed=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        cd_block, cd_refs, cd_diags = _metric_block(
            ro_db,
            metric_id="credit_to_deposit_ratio",
            metric_label="Credit-to-Deposit Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            weight_metric_id="deposits",
            include_sum=False,
            include_indexed=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        dep_block, dep_refs, dep_diags = _metric_block(
            ro_db,
            metric_id="deposits",
            metric_label="Total Deposits",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )

        methodology_diag = DiagnosticMessage(
            code="METHODOLOGY_NOTE",
            severity="INFO",
            message=(
                "HDFC Bank and Axis Bank headline Period-End (MEB) CASA ratios, whereas ICICI Bank headlines "
                "Quarterly Average Balance (QAB) CASA ratio. Cross-bank levels reflect distinct averaging bases."
            ),
            details={"hdfc_basis": "period_end_meb", "axis_basis": "period_end_meb", "icici_basis": "quarterly_average_qab"},
        )
        diags = _dedup_diagnostics(casa_diags + cd_diags + dep_diags + [methodology_diag])
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=casa_refs + cd_refs + dep_refs,
        )
        limitations = [
            "CASA Ratio definitions differ across peers: HDFC Bank & Axis Bank report period-end MEB CASA while ICICI Bank headlines quarterly average (QAB) CASA.",
            "Because underlying Current Account + Savings Account deposit components are not stored separately for QAB vs MEB, peer CASA mean is an unweighted peer dispersion statistic.",
            "HDFC Bank post-HDFC-Ltd merger carries inherited wholesale/term borrowings causing structurally elevated CD Ratio (~96%-99%) vs peers.",
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if casa_block["growth_series"] else "insufficient_data",
            "casa_ratio": casa_block,
            "credit_to_deposit_ratio": cd_block,
            "deposits": dep_block,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_asset_quality_trend(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze Gross NPA quantum, GNPA%, NNPA%, and Specific Provision Coverage Ratio (PCR)."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        gnpa_ratio_block, gnr_refs, gnr_diags = _metric_block(
            ro_db,
            metric_id="gross_npa_ratio",
            metric_label="Gross NPA Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            weight_metric_id=None,
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        nnpa_ratio_block, nnr_refs, nnr_diags = _metric_block(
            ro_db,
            metric_id="net_npa_ratio",
            metric_label="Net NPA Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            weight_metric_id="advances",
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        gnpa_amt_block, gna_refs, gna_diags = _metric_block(
            ro_db,
            metric_id="gross_npa",
            metric_label="Gross NPA (INR Cr)",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        pcr_block, pcr_refs, pcr_diags = _metric_block(
            ro_db,
            metric_id="provision_coverage_ratio",
            metric_label="Provision Coverage Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id=None,
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )

        diags = _dedup_diagnostics(gnr_diags + nnr_diags + gna_diags + pcr_diags)
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=gnr_refs + nnr_refs + gna_refs + pcr_refs,
        )
        limitations = [
            "Specific Provision Coverage Ratio (PCR) excludes technical write-offs across HDFC Bank, ICICI Bank, and Axis Bank headline disclosures.",
            "Lower GNPA% and NNPA% rank #1 (higher_is_better=False), whereas higher Specific PCR% ranks #1.",
            "Gross NPA Ratio uses bank-reported Gross Advances as its denominator (which differs from Balance Sheet Net Advances); therefore GNPA% uses unweighted peer statistics.",
            "Under SEBI Reg 33 consolidated XBRL filings, bank NPA ratios are primarily regulated/disclosed at standalone bank level and retained as not_applicable where undisclosed.",
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if gnpa_ratio_block["growth_series"] else "insufficient_data",
            "gross_npa_ratio": gnpa_ratio_block,
            "net_npa_ratio": nnpa_ratio_block,
            "gross_npa": gnpa_amt_block,
            "provision_coverage_ratio": pcr_block,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_profitability_and_efficiency(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze Operating Income, Operating Profit (PPOP), PAT, Cost-to-Income, and annualised ROA."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        pat_block, pat_refs, pat_diags = _metric_block(
            ro_db,
            metric_id="profit_after_tax",
            metric_label="Profit After Tax",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            include_indexed=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        ppop_block, ppop_refs, ppop_diags = _metric_block(
            ro_db,
            metric_id="operating_profit",
            metric_label="Operating Profit (PPOP)",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        opinc_block, oi_refs, oi_diags = _metric_block(
            ro_db,
            metric_id="operating_income",
            metric_label="Operating Income",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            include_sum=True,
            raise_on_incompatible=raise_on_incompatible,
        )
        cti_block, cti_refs, cti_diags = _metric_block(
            ro_db,
            metric_id="cost_to_income_ratio",
            metric_label="Cost-to-Income Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=False,
            weight_metric_id="operating_income",
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        roa_block, roa_refs, roa_diags = _metric_block(
            ro_db,
            metric_id="roa",
            metric_label="Return on Assets (Annualised)",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id="total_assets",
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )

        # Explicitly inspect isolated non-annualised HDFC XBRL ROA scope for transparency
        hdfc_non_ann = query_observation_audit(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            company_id="hdfc",
            metric_id="roa",
            scope_group="hdfc_non_annualised_roa",
        )
        non_ann_diag: list[DiagnosticMessage] = []
        if not hdfc_non_ann.empty:
            non_ann_diag.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_SCOPE",
                    severity="WARNING",
                    message=(
                        "HDFC Bank SEBI Reg 33 XBRL reports non-annualised quarterly ROA (~0.45%-0.49%) which is "
                        "quarantined under hdfc_non_annualised_roa and excluded from banking_standalone annualised ROA comparison against ICICI and Axis."
                    ),
                    details={"quarantined_company": "hdfc", "isolated_scope_group": "hdfc_non_annualised_roa"},
                )
            )

        diags = _dedup_diagnostics(pat_diags + ppop_diags + oi_diags + cti_diags + roa_diags + non_ann_diag)
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=pat_refs + ppop_refs + oi_refs + cti_refs + roa_refs,
        )
        limitations = [
            "HDFC Bank SEBI Reg 33 XBRL reports non-annualised quarterly ROA (~0.45%-0.49%); it is isolated from annualised ICICI & Axis ROA (~1.3%-2.5%) to prevent distorted benchmarking.",
            "Lower Cost-to-Income Ratio indicates higher operating efficiency (higher_is_better=False).",
            "Axis Bank Cost-to-Income ratio reflects Operating Expenses / Operating Income per quarterly investor disclosures.",
            _COVERED_PEER_DISCLOSURE,
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if (pat_block["growth_series"] or cti_block["growth_series"]) else "insufficient_data",
            "profit_after_tax": pat_block,
            "operating_profit": ppop_block,
            "operating_income": opinc_block,
            "cost_to_income_ratio": cti_block,
            "roa": roa_block,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def analyze_capital_adequacy(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raise_on_incompatible: bool = True,
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Analyze Basel III CRAR, CET1 capital ratios, and headroom above RBI minimums."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        crar_block, crar_refs, crar_diags = _metric_block(
            ro_db,
            metric_id="crar",
            metric_label="Capital Adequacy Ratio (CRAR)",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id=None,
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )
        cet1_block, cet1_refs, cet1_diags = _metric_block(
            ro_db,
            metric_id="cet1_ratio",
            metric_label="CET1 Ratio",
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
            higher_is_better=True,
            weight_metric_id=None,
            include_sum=False,
            raise_on_incompatible=raise_on_incompatible,
        )

        # Compute Basel III base regulatory headroom (11.50% CRAR incl. CCB, 8.00% CET1 incl. CCB; D-SIB noted)
        cet1_idx = {(r["company_id"], r["period"]): r for r in cet1_block["growth_series"]}
        regulatory_headroom: list[dict[str, Any]] = []
        for crar_row in crar_block["growth_series"]:
            cid = crar_row["company_id"]
            pid = crar_row["period"]
            crar_val = crar_row.get("value")
            cet1_row = cet1_idx.get((cid, pid))
            cet1_val = cet1_row.get("value") if cet1_row else None
            regulatory_headroom.append(
                {
                    "company_id": cid,
                    "period": pid,
                    "reporting_scope": crar_row["reporting_scope"],
                    "crar_pct": crar_val,
                    "crar_qoq_bps": crar_row.get("qoq_bps_change"),
                    "cet1_pct": cet1_val,
                    "cet1_qoq_bps": cet1_row.get("qoq_bps_change") if cet1_row else None,
                    "headroom_above_11_5_crar_bps": round((crar_val - 11.5) * 100.0, 1) if crar_val is not None else None,
                    "headroom_above_8_0_cet1_bps": round((cet1_val - 8.0) * 100.0, 1) if cet1_val is not None else None,
                }
            )

        diags = _dedup_diagnostics(crar_diags + cet1_diags)
        sources = _collect_sources(
            ro_db,
            company_id=company_id,
            period_id=period_id,
            extra_refs=crar_refs + cet1_refs,
        )
        limitations = [
            "Headroom is measured against baseline RBI Basel III minimums including Capital Conservation Buffer (11.50% CRAR, 8.00% CET1); "
            "HDFC Bank and ICICI Bank additionally carry Domestic Systemically Important Bank (D-SIB) surcharges.",
            "HDFC Bank SEBI Reg 33 XBRL maps Total CRAR into its CET1 field; CRAR and CET1 values are sourced directly from official HDFC Bank Press Releases.",
            "ICICI Bank Performance Reviews include interim un-audited profits across all quarters, maintaining consistent Basel III comparability vs ex-profit XBRL interim rows.",
            "Risk-Weighted Assets (RWA) are omitted as a core time series because consistent standalone quarterly RWA is not symmetrically disclosed; therefore unweighted peer statistics are shown.",
        ]
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if (crar_block["growth_series"] or cet1_block["growth_series"]) else "insufficient_data",
            "crar": crar_block,
            "cet1_ratio": cet1_block,
            "regulatory_headroom": regulatory_headroom,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in diags],
            "limitations": limitations,
        }

    return _with_ro_db(db, db_path, _run)


def compute_banking_sector_context(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    raw_dir: str | Path = Path("data/raw"),
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Compare covered 3-bank standalone deposits & credit against RBI WSS Scheduled Commercial Bank system totals."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        if scope_group != "banking_standalone":
            diag = DiagnosticMessage(
                code="INCOMPATIBLE_SCOPE",
                severity="WARNING",
                message=(
                    f"RBI Scheduled Commercial Bank (SCB) Table 4 sector share comparison is defined strictly for "
                    f"scope_group='banking_standalone' (domestic Indian bank entities) and blocks consolidated "
                    f"scope_group='{scope_group}' (which includes NBFC, insurance, and overseas subsidiaries)."
                ),
            )
            return {
                "scope_group": scope_group,
                "period_id": period_id or "ALL_PERIODS",
                "status": "blocked",
                "sector_context": [],
                "sources": [],
                "diagnostics": [diag.to_dict()],
                "limitations": [
                    _COVERED_PEER_DISCLOSURE,
                    f"Sector share comparison is restricted to 'banking_standalone': '{scope_group}' consolidated group deposits and advances are not comparable to RBI domestic SCB system totals.",
                ],
            }

        rbi_df = extract_rbi_scb_benchmarks(raw_dir=raw_dir) if ro_db.allow_local_sources else pd.DataFrame()
        dep_df = query_valid_observations(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            metric_id="deposits",
            period_id=period_id,
            scope_group=scope_group,
        )
        adv_df = query_valid_observations(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            metric_id="advances",
            period_id=period_id,
            scope_group=scope_group,
        )

        target_periods = (
            [period_id]
            if period_id is not None
            else sorted(
                set(dep_df["period_id"].astype(str).tolist() if not dep_df.empty else [])
                | set(rbi_df["period_id"].astype(str).tolist() if not rbi_df.empty else []),
                key=_period_sort_key,
            )
        )

        rbi_by_period = (
            {str(r["period_id"]): r for _, r in rbi_df.iterrows()} if not rbi_df.empty else {}
        )
        rows: list[dict[str, Any]] = []
        diags: list[DiagnosticMessage] = []

        for pid in target_periods:
            p_dep = dep_df[dep_df["period_id"] == pid] if not dep_df.empty else pd.DataFrame()
            p_adv = adv_df[adv_df["period_id"] == pid] if not adv_df.empty else pd.DataFrame()
            covered_dep = float(p_dep["canonical_value"].sum()) if len(p_dep) == 3 else None
            covered_adv = float(p_adv["canonical_value"].sum()) if len(p_adv) == 3 else None
            covered_cd = (
                round((covered_adv / covered_dep) * 100.0, 2)
                if covered_dep and covered_adv is not None
                else None
            )
            rbi_row = rbi_by_period.get(pid)
            scb_dep = (
                float(rbi_row["scb_aggregate_deposits_cr"])
                if rbi_row is not None and pd.notna(rbi_row.get("scb_aggregate_deposits_cr"))
                else None
            )
            scb_credit = (
                float(rbi_row["scb_bank_credit_cr"])
                if rbi_row is not None and pd.notna(rbi_row.get("scb_bank_credit_cr"))
                else None
            )
            scb_cd = (
                float(rbi_row["scb_cd_ratio_pct"])
                if rbi_row is not None and pd.notna(rbi_row.get("scb_cd_ratio_pct"))
                else None
            )

            if len(p_dep) < 3 or len(p_adv) < 3:
                diags.append(
                    DiagnosticMessage(
                        code="INSUFFICIENT_COVERAGE",
                        severity="WARNING",
                        message=(
                            f"Covered 3-bank total suppressed in {pid}: found {len(p_dep)}/3 deposits and "
                            f"{len(p_adv)}/3 advances rows."
                        ),
                    )
                )

            rows.append(
                {
                    "period_id": pid,
                    "covered_banks_count": int(min(len(p_dep), len(p_adv))),
                    "covered_3bank_deposits_cr": round(covered_dep, 2) if covered_dep is not None else None,
                    "covered_3bank_advances_cr": round(covered_adv, 2) if covered_adv is not None else None,
                    "covered_3bank_cd_ratio_pct": covered_cd,
                    "rbi_wss_source_id": str(rbi_row["source_id"]) if rbi_row is not None else None,
                    "rbi_wss_as_on": str(rbi_row["reporting_date"]) if rbi_row is not None else None,
                    "scb_aggregate_deposits_cr": round(scb_dep, 2) if scb_dep is not None else None,
                    "scb_bank_credit_cr": round(scb_credit, 2) if scb_credit is not None else None,
                    "scb_cd_ratio_pct": scb_cd,
                    "covered_share_of_scb_deposits_pct": (
                        round((covered_dep / scb_dep) * 100.0, 2)
                        if covered_dep is not None and scb_dep
                        else None
                    ),
                    "covered_share_of_scb_credit_pct": (
                        round((covered_adv / scb_credit) * 100.0, 2)
                        if covered_adv is not None and scb_credit
                        else None
                    ),
                }
            )

        sources = _collect_sources(ro_db, period_id=period_id)
        return {
            "scope_group": scope_group,
            "period_id": period_id or "ALL_PERIODS",
            "status": "ok" if rows else "insufficient_data",
            "sector_context": rows,
            "sources": [s.to_dict() for s in sources],
            "diagnostics": [d.to_dict() for d in _dedup_diagnostics(diags)],
            "limitations": [
                _COVERED_PEER_DISCLOSURE,
                "RBI Weekly Statistical Supplement (WSS) Table 4 Scheduled Commercial Bank (SCB) figures reflect the final reporting Friday of each quarter-end month.",
                "SCB Bank Credit is gross of bank provisions while bank Balance Sheet Schedule 9 advances are net; shares indicate broad systemic scale rather than identical accounting bases.",
            ],
        }

    return _with_ro_db(db, db_path, _run)


def summarize_banking_overview(
    *,
    period_id: str | None = None,
    scope_group: str = "banking_standalone",
    company_id: FilterValue = None,
    raw_dir: str | Path = Path("data/raw"),
    db: QuantourDatabase | str | Path | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """High-level multi-pillar overview for CLI, FastAPI overview endpoint, and Research Studio."""

    def _run(ro_db: QuantourDatabase) -> dict[str, Any]:
        scopes_res = get_comparable_scopes(db=ro_db, industry_id=BANKING_INDUSTRY_ID)
        cov_res = get_coverage_diagnostics(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_id,
        )
        valid_df = query_valid_observations(
            db=ro_db,
            industry_id=BANKING_INDUSTRY_ID,
            scope_group=scope_group,
            company_id=company_id,
        )
        available_periods = (
            sorted({str(p) for p in valid_df["period_id"].tolist()}, key=_period_sort_key)
            if not valid_df.empty
            else []
        )
        focus_period = period_id or (available_periods[-1] if available_periods else _PERIOD_ORDER[-1])

        headline_specs: list[tuple[str, bool, bool]] = [
            ("net_interest_income", True, True),
            ("net_interest_margin", True, False),
            ("profit_after_tax", True, True),
            ("deposits", True, True),
            ("advances", True, True),
            ("casa_ratio", True, False),
            ("credit_to_deposit_ratio", False, False),
            ("gross_npa_ratio", False, False),
            ("net_npa_ratio", False, False),
            ("provision_coverage_ratio", True, False),
            ("cost_to_income_ratio", False, False),
            ("roa", True, False),
            ("crar", True, False),
            ("cet1_ratio", True, False),
        ]
        kpis: dict[str, Any] = {}
        for mid, higher_ok, allow_sum in headline_specs:
            if isinstance(company_id, str):
                summary = get_kpi_summary(
                    company_id=company_id,
                    metric_id=mid,
                    scope_group=scope_group,
                    industry_id=BANKING_INDUSTRY_ID,
                    as_of_period_id=period_id,
                    db=ro_db,
                )
            else:
                summary = get_peer_benchmark_summary(
                    metric_id=mid,
                    period_id=focus_period,
                    scope_group=scope_group,
                    company_id=company_id,
                    higher_is_better=higher_ok,
                    include_sum=allow_sum,
                    industry_id=BANKING_INDUSTRY_ID,
                    db=ro_db,
                )
            kpis[mid] = summary.to_dict()

        sector_ctx = compute_banking_sector_context(
            period_id=focus_period,
            scope_group=scope_group,
            raw_dir=raw_dir,
            db=ro_db,
        )
        sources = _collect_sources(ro_db, company_id=company_id, period_id=focus_period)
        return {
            "industry_id": BANKING_INDUSTRY_ID,
            "scope_group": scope_group,
            "focus_period": focus_period,
            "available_periods": available_periods,
            "comparable_scopes": scopes_res.to_dict(),
            "coverage": cov_res.to_dict(),
            "kpis": kpis,
            "sector_context": sector_ctx,
            "sources": [s.to_dict() for s in sources],
            "limitations": [_COVERED_PEER_DISCLOSURE],
        }

    return _with_ro_db(db, db_path, _run)


__all__ = [
    "BANKING_INDUSTRY_ID",
    "analyze_asset_quality_trend",
    "analyze_capital_adequacy",
    "analyze_deposits_and_advances",
    "analyze_funding_and_casa",
    "analyze_nii_and_nim",
    "analyze_profitability_and_efficiency",
    "compute_banking_sector_context",
    "summarize_banking_overview",
]
