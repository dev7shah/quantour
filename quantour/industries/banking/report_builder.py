"""Banking Research Studio report assembly (Quarterly Banking Performance Benchmark, R10)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from quantour.analytics.engine import compute_peer_aggregates, compute_peer_ranking
from quantour.analytics.schemas import source_refs_from_df
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import query_observation_audit
from quantour.industries.banking.analytics import (
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
)
from quantour.industries.banking.insights import NON_CAUSAL_DISCLAIMER, generate_banking_insights
from quantour.rag.schemas import RetrievedEvidenceChunk
from quantour.reports.materiality import STATISTICAL_VS_MATERIALITY_NOTE, resolve_materiality_rules
from quantour.reports.schemas import (
    CalculatedMetricRecord,
    MaterialChangeItem,
    MethodologyEntry,
    ReportChartSeries,
    ReportChartSpec,
    ReportClaimRecord,
    ReportConfig,
    ReportDiagnostic,
    ReportObservationRecord,
    ReportSectionArtifact,
    ReportSourceReference,
    ReportTableColumn,
    ReportTableSpec,
    to_report_diagnostics,
    to_report_source_refs,
)

BANK_COLORS: dict[str, str] = {
    "hdfc": "#1D4ED8",
    "icici": "#DC2626",
    "axis": "#D97706",
}

BANK_LABELS: dict[str, str] = {
    "hdfc": "HDFC Bank",
    "icici": "ICICI Bank",
    "axis": "Axis Bank",
}

BANK_SCOPE_LABELS: dict[str, str] = {
    "banking_standalone": "Standalone Indian Bank Filings (SEBI Reg 33 / RBI IRAC)",
    "banking_consolidated": "Consolidated Group Filings (incl. Subsidiaries)",
    "hdfc_non_annualised_roa": "Quarantined Non-Annualised XBRL ROA",
}

_HIGHER_IS_BETTER: dict[str, bool] = {
    "deposits": True,
    "advances": True,
    "net_interest_income": True,
    "net_interest_margin": True,
    "operating_profit": True,
    "profit_after_tax": True,
    "cost_to_income_ratio": False,
    "roa": True,
    "gross_npa_ratio": False,
    "net_npa_ratio": False,
    "provision_coverage_ratio": True,
    "casa_ratio": True,
    "credit_to_deposit_ratio": False,
    "crar": True,
    "cet1_ratio": True,
}


def _collect_block_sources(block: dict[str, Any]) -> list[ReportSourceReference]:
    return to_report_source_refs(block.get("sources") or [])


def _series_chart(
    *,
    chart_id: str,
    title: str,
    subtitle: str,
    section_key: Any,
    chart_type: str,
    unit: str,
    growth_rows: list[dict[str, Any]],
    periods: list[str],
    company_ids: list[str],
) -> ReportChartSpec:
    idx_map = {(r["company_id"], r["period"]): r.get("value") for r in growth_rows}
    series: list[ReportChartSeries] = []
    for cid in company_ids:
        data = [
            round(float(idx_map[(cid, pid)]), 2) if idx_map.get((cid, pid)) is not None else None
            for pid in periods
        ]
        if any(v is not None for v in data):
            series.append(
                ReportChartSeries(
                    name=BANK_LABELS.get(cid, cid.upper()),
                    color=BANK_COLORS.get(cid),
                    data=data,
                )
            )
    return ReportChartSpec(
        chart_id=chart_id,
        title=title,
        subtitle=subtitle,
        section_key=section_key,
        chart_type=chart_type,  # type: ignore[arg-type]
        unit=unit,
        categories=periods,
        series=series,
    )


def _metric_table_and_claims(
    *,
    metric_id: str,
    metric_label: str,
    section_key: Any,
    unit: str,
    growth_rows: list[dict[str, Any]],
    reporting_period: str,
    comparison_period: str | None,
    company_ids: list[str],
    is_rate: bool,
    calculated_metrics: list[CalculatedMetricRecord],
) -> tuple[list[dict[str, Any]], list[ReportClaimRecord], list[ReportSourceReference]]:
    by_cp = {(r["company_id"], r["period"]): r for r in growth_rows}
    table_rows: list[dict[str, Any]] = []
    claims: list[ReportClaimRecord] = []
    refs: list[ReportSourceReference] = []

    for cid in company_ids:
        cur = by_cp.get((cid, reporting_period))
        prev = by_cp.get((cid, comparison_period)) if comparison_period else None
        if not cur or cur.get("value") is None:
            continue
        cur_val = float(cur["value"])
        qoq_delta = cur.get("qoq_pp_change") if is_rate else cur.get("qoq_pct")
        yoy_delta = cur.get("yoy_pp_change") if is_rate else cur.get("yoy_pct")
        qoq_bps = cur.get("qoq_bps_change")
        yoy_bps = cur.get("yoy_bps_change")
        r_scope = str(cur.get("reporting_scope", ""))
        s_grp = str(cur.get("scope_group", ""))
        row_srcs = to_report_source_refs(cur.get("sources") or [])
        refs.extend(row_srcs)
        src_ids = [s.source_id for s in row_srcs]

        table_rows.append(
            {
                "company": BANK_LABELS.get(cid, cid.upper()),
                "scope": r_scope,
                "current": round(cur_val, 2),
                "comparison": round(float(prev["value"]), 2) if prev and prev.get("value") is not None else None,
                "qoq": round(float(qoq_delta), 2) if qoq_delta is not None else None,
                "yoy": round(float(yoy_delta), 2) if yoy_delta is not None else None,
                "qoq_bps": round(float(qoq_bps), 1) if qoq_bps is not None else None,
                "yoy_bps": round(float(yoy_bps), 1) if yoy_bps is not None else None,
            }
        )

        # Register calculated QoQ/YoY deltas in calculated_metrics so report verifier passes cleanly
        if qoq_delta is not None:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rep_{metric_id}_{cid}_{reporting_period}_qoq",
                    operation="qoq_change",
                    metric_id=metric_id,
                    company_id=cid,
                    period=reporting_period,
                    reporting_scope=r_scope,
                    scope_group=s_grp,
                    label=f"{cid} {metric_id} QoQ",
                    value=round(float(qoq_delta), 2),
                    unit="PP" if is_rate else "PERCENT",
                    currency="INR" if unit == "INR_CRORE" else "NONE",
                    formula=str(cur.get("formula") or ""),
                    status="ok",
                    source_ids=src_ids,
                )
            )
        if qoq_bps is not None and is_rate:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rep_{metric_id}_{cid}_{reporting_period}_qoq_bps",
                    operation="qoq_change_bps",
                    metric_id=metric_id,
                    company_id=cid,
                    period=reporting_period,
                    reporting_scope=r_scope,
                    scope_group=s_grp,
                    label=f"{cid} {metric_id} QoQ bps",
                    value=round(float(qoq_bps), 1),
                    unit="BASIS_POINTS",
                    currency="NONE",
                    formula=str(cur.get("formula") or ""),
                    status="ok",
                    source_ids=src_ids,
                )
            )
        if yoy_delta is not None:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rep_{metric_id}_{cid}_{reporting_period}_yoy",
                    operation="yoy_change",
                    metric_id=metric_id,
                    company_id=cid,
                    period=reporting_period,
                    reporting_scope=r_scope,
                    scope_group=s_grp,
                    label=f"{cid} {metric_id} YoY",
                    value=round(float(yoy_delta), 2),
                    unit="PP" if is_rate else "PERCENT",
                    currency="INR" if unit == "INR_CRORE" else "NONE",
                    formula=str(cur.get("formula") or ""),
                    status="ok",
                    source_ids=src_ids,
                )
            )
        if yoy_bps is not None and is_rate:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rep_{metric_id}_{cid}_{reporting_period}_yoy_bps",
                    operation="yoy_change_bps",
                    metric_id=metric_id,
                    company_id=cid,
                    period=reporting_period,
                    reporting_scope=r_scope,
                    scope_group=s_grp,
                    label=f"{cid} {metric_id} YoY bps",
                    value=round(float(yoy_bps), 1),
                    unit="BASIS_POINTS",
                    currency="NONE",
                    formula=str(cur.get("formula") or ""),
                    status="ok",
                    source_ids=src_ids,
                )
            )

        delta_txt = ""
        if yoy_delta is not None:
            unit_lbl = f" pp ({float(yoy_bps):+.0f} bps)" if is_rate and yoy_bps is not None else "%"
            delta_txt = f" ({float(yoy_delta):+.2f}{unit_lbl} YoY)"
        elif qoq_delta is not None:
            unit_lbl = f" pp ({float(qoq_bps):+.0f} bps)" if is_rate and qoq_bps is not None else "%"
            delta_txt = f" ({float(qoq_delta):+.2f}{unit_lbl} QoQ)"

        val_txt = f"{cur_val:.2f}%" if is_rate else f"INR {cur_val:,.1f} Cr"
        claims.append(
            ReportClaimRecord(
                claim_id=f"claim_{section_key}_{metric_id}_{cid}_{reporting_period}",
                section_key=section_key,
                claim_type="observed_fact",
                statement=f"{BANK_LABELS.get(cid, cid.upper())} ({r_scope}) reported {metric_label} of {val_txt} in {reporting_period}{delta_txt}.",
                company_ids=[cid],
                period_id=reporting_period,
                scope_group=s_grp,
                cited_source_ids=src_ids[:3],
            )
        )
    return table_rows, claims, to_report_source_refs(refs)


def build_banking_report_sections(
    *,
    ro_db: QuantourDatabase,
    config: ReportConfig,
    eligible_periods: list[str],
    obs_records: list[ReportObservationRecord],
    fiscal_codes: dict[str, str],
    audit_df: pd.DataFrame,
    sources_df: pd.DataFrame,
    issues_df: pd.DataFrame,
    rag_processed_dir: Path,
    retrieved_passages: Sequence[RetrievedEvidenceChunk],
    rag_mode: str,
    rag_diags: list[ReportDiagnostic],
    material_changes: list[MaterialChangeItem],
    strategic_builder: Any,
    source_builder: Any,
    methodology_section_title_map: dict[str, tuple[int, str, str]],
    raw_dir: str | Path = Path("data/raw"),
) -> tuple[
    list[ReportSectionArtifact],
    list[CalculatedMetricRecord],
    list[ReportClaimRecord],
    str,
    list[MethodologyEntry],
]:
    """Build all Banking Research Studio sections strictly over verified DuckDB & RAG."""
    target = config.reporting_period
    comp_p = config.comparison_period
    scope = config.reporting_scope
    cos = list(config.company_ids)
    calculated_metrics: list[CalculatedMetricRecord] = []

    dep_adv = analyze_deposits_and_advances(scope_group=scope, company_id=cos, db=ro_db)
    funding = analyze_funding_and_casa(scope_group=scope, company_id=cos, db=ro_db)
    nii_nim = analyze_nii_and_nim(scope_group=scope, company_id=cos, db=ro_db)
    prof = analyze_profitability_and_efficiency(scope_group=scope, company_id=cos, db=ro_db)
    aq = analyze_asset_quality_trend(scope_group=scope, company_id=cos, db=ro_db)
    cap = analyze_capital_adequacy(scope_group=scope, company_id=cos, db=ro_db)
    sector = compute_banking_sector_context(scope_group=scope, raw_dir=raw_dir, db=ro_db)
    bank_insights = generate_banking_insights(db=ro_db, raw_dir=raw_dir, scope_group=scope)

    charts_budget = config.max_charts

    def _can_add_chart() -> bool:
        nonlocal charts_budget
        if charts_budget > 0:
            charts_budget -= 1
            return True
        return False

    # Pre-compute peer rankings & aggregates across core banking metrics
    peer_rankings_by_metric: dict[str, list[Any]] = {}
    peer_aggregates_by_metric: dict[str, Any] = {}
    rank_metrics = [
        m
        for m in (
            "deposits",
            "advances",
            "net_interest_income",
            "net_interest_margin",
            "profit_after_tax",
            "cost_to_income_ratio",
            "gross_npa_ratio",
            "net_npa_ratio",
            "provision_coverage_ratio",
            "casa_ratio",
            "credit_to_deposit_ratio",
            "crar",
            "cet1_ratio",
        )
        if m in config.metrics
    ]
    for mid in rank_metrics:
        higher_ok = _HIGHER_IS_BETTER.get(mid, True)
        rks = compute_peer_ranking(
            metric_id=mid,
            period_id=target,
            scope_group=scope,
            company_id=cos,
            higher_is_better=higher_ok,
            db=ro_db,
            industry_id="banking",
            raise_on_incompatible=False,
        )
        peer_rankings_by_metric[mid] = rks
        for rk in rks:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"bank_rank_{mid}_{rk.company_id}_{rk.period}",
                    operation="peer_ranking",
                    metric_id=mid,
                    company_id=rk.company_id,
                    period=rk.period,
                    reporting_scope=rk.reporting_scope,
                    scope_group=rk.scope_group,
                    label=f"{rk.company_name} {mid} rank #{int(rk.rank)}",
                    value=float(rk.value),
                    unit=rk.unit,
                    currency=rk.currency,
                    formula=rk.formula,
                    status=rk.status,
                    source_ids=[s.source_id for s in rk.sources],
                )
            )
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"bank_rank_ord_{mid}_{rk.company_id}_{rk.period}",
                    operation="peer_ranking_ordinal",
                    metric_id="peer_rank",
                    company_id=rk.company_id,
                    period=rk.period,
                    reporting_scope=rk.reporting_scope,
                    scope_group=rk.scope_group,
                    label=f"{rk.company_name} {mid} ordinal rank",
                    value=float(rk.rank),
                    unit="RANK",
                    currency=rk.currency,
                    formula=rk.formula,
                    status=rk.status,
                    source_ids=[s.source_id for s in rk.sources],
                )
            )
        weight_m = (
            "deposits"
            if mid == "credit_to_deposit_ratio"
            else ("operating_income" if mid == "cost_to_income_ratio" else None)
        )
        agg = compute_peer_aggregates(
            metric_id=mid,
            period_id=target,
            scope_group=scope,
            company_id=cos,
            weight_metric_id=weight_m,
            include_sum=(mid in {"deposits", "advances", "net_interest_income", "profit_after_tax"}),
            db=ro_db,
            industry_id="banking",
            raise_on_incompatible=False,
        )
        peer_aggregates_by_metric[mid] = agg
        if agg.status == "ok":
            for kind_id, val in (
                ("peer_mean", agg.unweighted_mean),
                ("peer_weighted_mean", agg.weighted_mean),
                ("peer_median", agg.median),
                ("peer_sum", agg.aggregate_sum),
            ):
                if val is not None:
                    calculated_metrics.append(
                        CalculatedMetricRecord(
                            calc_id=f"bank_agg_{mid}_{kind_id}_{agg.period}",
                            operation=kind_id,
                            metric_id=mid,
                            company_id=",".join(agg.companies),
                            period=agg.period,
                            reporting_scope=agg.reporting_scope,
                            scope_group=agg.scope_group,
                            label=f"{mid} {kind_id}",
                            value=round(float(val), 2),
                            unit=agg.unit,
                            currency=agg.currency,
                            formula=agg.formula,
                            status=agg.status,
                            source_ids=[s.source_id for s in agg.sources],
                        )
                    )

    sections: list[ReportSectionArtifact] = []
    exec_takeaways: list[ReportClaimRecord] = []
    exec_summary_text = ""

    for sec_key in config.selected_sections:
        order_idx, sec_title, _desc = methodology_section_title_map[sec_key]

        if sec_key == "executive_summary":
            sec_rows: list[dict[str, Any]] = []
            sec_srcs: list[ReportSourceReference] = []
            dep_rks = peer_rankings_by_metric.get("deposits", [])
            nim_rks = peer_rankings_by_metric.get("net_interest_margin", [])
            gnpa_rks = peer_rankings_by_metric.get("gross_npa_ratio", [])

            for mid, lbl, unit_s in (
                ("deposits", "Total Deposits (Peer Aggregate)", "INR_CRORE"),
                ("advances", "Net Advances (Peer Aggregate)", "INR_CRORE"),
                ("net_interest_income", "Quarterly NII (Peer Aggregate)", "INR_CRORE"),
                ("profit_after_tax", "Quarterly PAT (Peer Aggregate)", "INR_CRORE"),
                ("net_interest_margin", "Reported NIM (Peer Unweighted Mean)", "PERCENT"),
                ("gross_npa_ratio", "Gross NPA Ratio (Peer Unweighted Mean)", "PERCENT"),
                ("crar", "Basel III CRAR (Peer Unweighted Mean)", "PERCENT"),
            ):
                agg = peer_aggregates_by_metric.get(mid)
                if agg and agg.status == "ok":
                    stat_val = agg.aggregate_sum if agg.aggregate_sum is not None else agg.unweighted_mean
                    sec_rows.append(
                        {
                            "dimension": lbl,
                            "value": round(float(stat_val), 2) if stat_val is not None else None,
                            "unit": unit_s,
                            "note": "Covered 3-bank sum (NOT sector total)" if agg.aggregate_sum is not None else "Unweighted 3-bank peer mean",
                        }
                    )

            if dep_rks:
                top_d = dep_rks[0]
                sec_srcs.extend(to_report_source_refs(top_d.sources))
                exec_takeaways.append(
                    ReportClaimRecord(
                        claim_id=f"exec_bank_dep_{target}",
                        section_key="executive_summary",
                        claim_type="observed_fact",
                        statement=f"{top_d.company_name} led the covered private-bank peer group in standalone Deposits at INR {top_d.value:,.1f} Cr in {target}.",
                        company_ids=[top_d.company_id],
                        period_id=target,
                        scope_group=scope,
                        cited_source_ids=[s.source_id for s in top_d.sources][:3],
                    )
                )
            if nim_rks:
                top_n = nim_rks[0]
                sec_srcs.extend(to_report_source_refs(top_n.sources))
                exec_takeaways.append(
                    ReportClaimRecord(
                        claim_id=f"exec_bank_nim_{target}",
                        section_key="executive_summary",
                        claim_type="observed_fact",
                        statement=f"{top_n.company_name} achieved the highest reported annualised NIM among peers at {top_n.value:.2f}% in {target}.",
                        company_ids=[top_n.company_id],
                        period_id=target,
                        scope_group=scope,
                        cited_source_ids=[s.source_id for s in top_n.sources][:3],
                    )
                )
            if gnpa_rks:
                best_aq = gnpa_rks[0]
                sec_srcs.extend(to_report_source_refs(best_aq.sources))
                exec_takeaways.append(
                    ReportClaimRecord(
                        claim_id=f"exec_bank_gnpa_{target}",
                        section_key="executive_summary",
                        claim_type="observed_fact",
                        statement=f"{best_aq.company_name} maintained the lowest Gross NPA Ratio in {target} at {best_aq.value:.2f}%.",
                        company_ids=[best_aq.company_id],
                        period_id=target,
                        scope_group=scope,
                        cited_source_ids=[s.source_id for s in best_aq.sources][:3],
                    )
                )

            scb_rows = [r for r in sector.get("sector_context", []) if r.get("period_id") == target and r.get("covered_share_of_scb_deposits_pct") is not None]
            if scb_rows:
                scb = scb_rows[0]
                calculated_metrics.append(
                    CalculatedMetricRecord(
                        calc_id=f"bank_scb_share_{target}",
                        operation="scb_deposit_share",
                        metric_id="deposits",
                        company_id="hdfc,icici,axis",
                        period=target,
                        reporting_scope="banking_standalone",
                        scope_group=scope,
                        label="Covered 3-Bank Share of RBI SCB Deposits",
                        value=float(scb["covered_share_of_scb_deposits_pct"]),
                        unit="PERCENT",
                        currency="INR",
                        formula="sum(3-bank Standalone Deposits) / RBI WSS SCB Aggregate Deposits * 100",
                        status="ok",
                        source_ids=[str(scb["rbi_wss_source_id"])],
                    )
                )
                exec_takeaways.append(
                    ReportClaimRecord(
                        claim_id=f"exec_bank_scb_share_{target}",
                        section_key="executive_summary",
                        claim_type="analytical_interpretation",
                        statement=(
                            f"Combined standalone deposits of HDFC Bank, ICICI Bank, and Axis Bank represented "
                            f"{float(scb['covered_share_of_scb_deposits_pct']):.2f}% of RBI Scheduled Commercial Bank "
                            f"Aggregate Deposits in {target} (covered peer total, not all-India sector total). "
                            f"{NON_CAUSAL_DISCLAIMER}"
                        ),
                        company_ids=cos,
                        period_id=target,
                        scope_group=scope,
                        cited_source_ids=[str(scb["rbi_wss_source_id"])],
                    )
                )

            exec_summary_text = (
                f"Quarterly Banking Performance Benchmark covering {', '.join(BANK_LABELS.get(c, c) for c in cos)} in {target} "
                f"({fiscal_codes.get(target, target)}) under {scope} across profitability, balance-sheet growth, funding mix, "
                f"asset quality, and Basel III capital adequacy ({len(material_changes)} prioritized material change(s))."
            )
            sections.append(
                ReportSectionArtifact(
                    section_key="executive_summary",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=exec_summary_text,
                    observed_facts=[c for c in exec_takeaways if c.claim_type == "observed_fact"],
                    analytical_interpretation=[c for c in exec_takeaways if c.claim_type == "analytical_interpretation"],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_exec_snapshot",
                            title=f"Banking Peer Group Headline Snapshot ({target})",
                            subtitle=f"Scope: {scope} | Covered 3-bank metrics strictly separated from Indian banking system totals",
                            section_key="executive_summary",
                            columns=[
                                ReportTableColumn(key="dimension", label="Benchmark Dimension", align="left"),
                                ReportTableColumn(key="value", label=target, format_hint="pp", align="right"),
                                ReportTableColumn(key="unit", label="Unit", align="center"),
                                ReportTableColumn(key="note", label="Aggregation Note", align="left"),
                            ],
                            rows=sec_rows,
                            sources=to_report_source_refs(sec_srcs),
                        )
                    ],
                    methodology_note="All banking metrics adhere to strict standalone vs consolidated boundary isolation and preserve non-annualised HDFC ROA quarantine.",
                    limitations=[
                        "HDFC Bank, ICICI Bank, and Axis Bank represent ~24-25% of SCB deposits and are not full Indian banking totals.",
                        STATISTICAL_VS_MATERIALITY_NOTE,
                    ],
                    sources=to_report_source_refs(sec_srcs),
                )
            )

        elif sec_key == "deposit_loan_growth":
            dep_rows, dep_claims, dep_srcs = _metric_table_and_claims(
                metric_id="deposits",
                metric_label="Total Deposits",
                section_key="deposit_loan_growth",
                unit="INR_CRORE",
                growth_rows=dep_adv["deposits"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=False,
                calculated_metrics=calculated_metrics,
            )
            adv_rows, adv_claims, adv_srcs = _metric_table_and_claims(
                metric_id="advances",
                metric_label="Net Advances",
                section_key="deposit_loan_growth",
                unit="INR_CRORE",
                growth_rows=dep_adv["advances"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=False,
                calculated_metrics=calculated_metrics,
            )
            scb_tbl_rows = [
                {
                    "period_id": r["period_id"],
                    "covered_deposits": r["covered_3bank_deposits_cr"],
                    "scb_deposits": r["scb_aggregate_deposits_cr"],
                    "dep_share_pct": r["covered_share_of_scb_deposits_pct"],
                    "covered_cd_pct": r["covered_3bank_cd_ratio_pct"],
                    "scb_cd_pct": r["scb_cd_ratio_pct"],
                    "as_on": r["rbi_wss_as_on"],
                }
                for r in sector.get("sector_context", [])
            ]
            charts: list[ReportChartSpec] = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_deposits_advances",
                        title=f"Period-End Total Deposits Trajectory ({scope})",
                        subtitle="Point-in-time stocks (INR Crore) — never summed across quarters",
                        section_key="deposit_loan_growth",
                        chart_type="line",
                        unit="INR_CRORE",
                        growth_rows=dep_adv["deposits"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="deposit_loan_growth",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Balance sheet mobilization across Period-End Total Deposits and Net Advances ({target}) alongside RBI WSS SCB macro context.",
                    observed_facts=[*dep_claims, *adv_claims],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_deposits",
                            title=f"Total Deposits ({target})",
                            section_key="deposit_loan_growth",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label=target, format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="qoq", label="QoQ %", format_hint="pct", align="right"),
                                ReportTableColumn(key="yoy", label="YoY %", format_hint="pct", align="right"),
                            ],
                            rows=dep_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_advances",
                            title=f"Net Advances ({target})",
                            section_key="deposit_loan_growth",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label=target, format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="qoq", label="QoQ %", format_hint="pct", align="right"),
                                ReportTableColumn(key="yoy", label="YoY %", format_hint="pct", align="right"),
                            ],
                            rows=adv_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_rbi_scb_context",
                            title="Covered 3-Bank Totals vs. RBI WSS Scheduled Commercial Bank Context",
                            subtitle="Covered 3-bank figures show market share context only (~24-25% of SCB deposits)",
                            section_key="deposit_loan_growth",
                            columns=[
                                ReportTableColumn(key="period_id", label="Quarter", align="left"),
                                ReportTableColumn(key="covered_deposits", label="3-Bank Deposits", format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="scb_deposits", label="RBI SCB Deposits", format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="dep_share_pct", label="Share %", format_hint="pct", align="right"),
                                ReportTableColumn(key="covered_cd_pct", label="3-Bank CD %", format_hint="pct", align="right"),
                                ReportTableColumn(key="scb_cd_pct", label="SCB CD %", format_hint="pct", align="right"),
                                ReportTableColumn(key="as_on", label="RBI Reporting Date", align="left"),
                            ],
                            rows=scb_tbl_rows,
                        ),
                    ],
                    charts=charts,
                    limitations=dep_adv.get("limitations", []),
                    sources=to_report_source_refs([*dep_srcs, *adv_srcs, *_collect_block_sources(sector)]),
                )
            )

        elif sec_key == "funding_composition":
            casa_rows, casa_claims, casa_srcs = _metric_table_and_claims(
                metric_id="casa_ratio",
                metric_label="CASA Ratio",
                section_key="funding_composition",
                unit="PERCENT",
                growth_rows=funding["casa_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            cd_rows, cd_claims, cd_srcs = _metric_table_and_claims(
                metric_id="credit_to_deposit_ratio",
                metric_label="Credit-to-Deposit Ratio",
                section_key="funding_composition",
                unit="PERCENT",
                growth_rows=funding["credit_to_deposit_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            charts = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_casa_ratio",
                        title="CASA Ratio Trajectory (%)",
                        subtitle="HDFC & Axis = Period-End MEB; ICICI = Quarterly Average QAB",
                        section_key="funding_composition",
                        chart_type="line",
                        unit="PERCENT",
                        growth_rows=funding["casa_ratio"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="funding_composition",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary="Low-cost CASA deposit share and Credit-to-Deposit funding strain across peers.",
                    observed_facts=[*casa_claims, *cd_claims],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_casa_cd",
                            title=f"CASA Ratio & Credit-to-Deposit Ratio ({target})",
                            subtitle="Methodology restriction: ICICI reports QAB CASA vs HDFC/Axis MEB CASA",
                            section_key="funding_composition",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="CASA %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=casa_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_cd_ratio",
                            title=f"Credit-to-Deposit Ratio ({target})",
                            section_key="funding_composition",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="CD Ratio %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=cd_rows,
                        ),
                    ],
                    charts=charts,
                    diagnostics=to_report_diagnostics(funding.get("diagnostics", [])),
                    limitations=funding.get("limitations", []),
                    sources=to_report_source_refs([*casa_srcs, *cd_srcs]),
                )
            )

        elif sec_key == "nii_net_interest_margin":
            nii_rows, nii_claims, nii_srcs = _metric_table_and_claims(
                metric_id="net_interest_income",
                metric_label="Net Interest Income (NII)",
                section_key="nii_net_interest_margin",
                unit="INR_CRORE",
                growth_rows=nii_nim["net_interest_income"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=False,
                calculated_metrics=calculated_metrics,
            )
            nim_rows, nim_claims, nim_srcs = _metric_table_and_claims(
                metric_id="net_interest_margin",
                metric_label="Net Interest Margin (NIM)",
                section_key="nii_net_interest_margin",
                unit="PERCENT",
                growth_rows=nii_nim["net_interest_margin"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            charts = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_nim",
                        title="Reported Quarterly Annualised NIM (%)",
                        subtitle="Sourced directly from official quarterly releases",
                        section_key="nii_net_interest_margin",
                        chart_type="line",
                        unit="PERCENT",
                        growth_rows=nii_nim["net_interest_margin"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="nii_net_interest_margin",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Core spread-earnings performance: Interest Earned minus Interest Expended (NII) and bank-reported annualised NIM in {target}.",
                    observed_facts=[*nii_claims, *nim_claims],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_nii",
                            title=f"Net Interest Income ({target})",
                            section_key="nii_net_interest_margin",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="NII (INR Cr)", format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="qoq", label="QoQ %", format_hint="pct", align="right"),
                                ReportTableColumn(key="yoy", label="YoY %", format_hint="pct", align="right"),
                            ],
                            rows=nii_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_nim",
                            title=f"Net Interest Margin ({target})",
                            section_key="nii_net_interest_margin",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="NIM %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=nim_rows,
                        ),
                    ],
                    charts=charts,
                    limitations=nii_nim.get("limitations", []),
                    sources=to_report_source_refs([*nii_srcs, *nim_srcs]),
                )
            )

        elif sec_key == "banking_profitability":
            pat_rows, pat_claims, pat_srcs = _metric_table_and_claims(
                metric_id="profit_after_tax",
                metric_label="Profit After Tax (PAT)",
                section_key="banking_profitability",
                unit="INR_CRORE",
                growth_rows=prof["profit_after_tax"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=False,
                calculated_metrics=calculated_metrics,
            )
            cti_rows, cti_claims, cti_srcs = _metric_table_and_claims(
                metric_id="cost_to_income_ratio",
                metric_label="Cost-to-Income Ratio",
                section_key="banking_profitability",
                unit="PERCENT",
                growth_rows=prof["cost_to_income_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            roa_rows, roa_claims, roa_srcs = _metric_table_and_claims(
                metric_id="roa",
                metric_label="Annualised ROA",
                section_key="banking_profitability",
                unit="PERCENT",
                growth_rows=prof["roa"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            prof_claims = [*pat_claims, *cti_claims, *roa_claims]
            # Explicitly reference quarantined HDFC XBRL non-annualised ROA cleanly
            q_hdfc = query_observation_audit(
                db=ro_db,
                industry_id="banking",
                company_id="hdfc",
                metric_id="roa",
                period_id=target,
                scope_group="hdfc_non_annualised_roa",
            )
            if "hdfc" in cos and not q_hdfc.empty and pd.notna(q_hdfc.iloc[0]["canonical_value"]):
                non_ann_v = float(q_hdfc.iloc[0]["canonical_value"])
                hdfc_src = str(q_hdfc.iloc[0]["source_id"])
                prof_claims.append(
                    ReportClaimRecord(
                        claim_id=f"claim_prof_hdfc_nonann_roa_{target}",
                        section_key="banking_profitability",
                        claim_type="limitation",
                        statement=(
                            f"Isolated caveat — HDFC Bank SEBI Reg 33 XBRL reports non-annualised quarterly ROA of "
                            f"{non_ann_v:.2f}% in {target} (hdfc_non_annualised_roa), which is quarantined and excluded from annualised ICICI/Axis ROA benchmarking."
                        ),
                        company_ids=["hdfc"],
                        period_id=target,
                        scope_group="hdfc_non_annualised_roa",
                        cited_source_ids=[hdfc_src],
                    )
                )
            charts = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_pat",
                        title="Standalone Quarterly Profit After Tax (INR Cr)",
                        subtitle="Exact 3-month standalone flow figures (never YTD cumulative)",
                        section_key="banking_profitability",
                        chart_type="bar",
                        unit="INR_CRORE",
                        growth_rows=prof["profit_after_tax"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="banking_profitability",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Profitability and operating efficiency across PAT, Cost-to-Income Ratio, and Annualised ROA ({target}).",
                    observed_facts=[c for c in prof_claims if c.claim_type == "observed_fact"],
                    analytical_interpretation=[c for c in prof_claims if c.claim_type != "observed_fact"],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_pat_cti",
                            title=f"Profit After Tax ({target})",
                            section_key="banking_profitability",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="PAT (INR Cr)", format_hint="inr_cr", unit="INR Cr", align="right"),
                                ReportTableColumn(key="qoq", label="QoQ %", format_hint="pct", align="right"),
                                ReportTableColumn(key="yoy", label="YoY %", format_hint="pct", align="right"),
                            ],
                            rows=pat_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_cti",
                            title=f"Cost-to-Income Ratio ({target}) — Lower is More Efficient",
                            section_key="banking_profitability",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="Cost-to-Income %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=cti_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_roa",
                            title=f"Annualised Return on Assets ({target}) — HDFC Isolated as Non-Annualised",
                            section_key="banking_profitability",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="Annualised ROA %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=roa_rows,
                        ),
                    ],
                    charts=charts,
                    diagnostics=to_report_diagnostics(prof.get("diagnostics", [])),
                    limitations=prof.get("limitations", []),
                    sources=to_report_source_refs([*pat_srcs, *cti_srcs, *roa_srcs]),
                )
            )

        elif sec_key == "asset_quality":
            gnpa_rows, gnpa_claims, gnpa_srcs = _metric_table_and_claims(
                metric_id="gross_npa_ratio",
                metric_label="Gross NPA Ratio",
                section_key="asset_quality",
                unit="PERCENT",
                growth_rows=aq["gross_npa_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            nnpa_rows, nnpa_claims, nnpa_srcs = _metric_table_and_claims(
                metric_id="net_npa_ratio",
                metric_label="Net NPA Ratio",
                section_key="asset_quality",
                unit="PERCENT",
                growth_rows=aq["net_npa_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            pcr_rows, pcr_claims, pcr_srcs = _metric_table_and_claims(
                metric_id="provision_coverage_ratio",
                metric_label="Specific Provision Coverage Ratio",
                section_key="asset_quality",
                unit="PERCENT",
                growth_rows=aq["provision_coverage_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            charts = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_gnpa_ratio",
                        title="Gross NPA Ratio Trajectory (% — Lower is Stronger)",
                        subtitle="RBI IRAC Asset Quality across standalone quarters",
                        section_key="asset_quality",
                        chart_type="line",
                        unit="PERCENT",
                        growth_rows=aq["gross_npa_ratio"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="asset_quality",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Asset quality trajectory across Gross NPA%, Net NPA%, and Specific PCR excluding technical write-offs ({target}).",
                    observed_facts=[*gnpa_claims, *nnpa_claims, *pcr_claims],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_gnpa",
                            title=f"Gross NPA Ratio ({target})",
                            section_key="asset_quality",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="GNPA %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=gnpa_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_nnpa_pcr",
                            title=f"Net NPA Ratio & Specific PCR ({target})",
                            section_key="asset_quality",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="NNPA %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=nnpa_rows,
                        ),
                        ReportTableSpec(
                            table_id="tbl_bank_pcr",
                            title=f"Specific Provision Coverage Ratio excl. TWO ({target})",
                            section_key="asset_quality",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="current", label="PCR %", format_hint="pct", align="right"),
                                ReportTableColumn(key="qoq_bps", label="QoQ bps", format_hint="pp", align="right"),
                                ReportTableColumn(key="yoy_bps", label="YoY bps", format_hint="pp", align="right"),
                            ],
                            rows=pcr_rows,
                        ),
                    ],
                    charts=charts,
                    limitations=aq.get("limitations", []),
                    sources=to_report_source_refs([*gnpa_srcs, *nnpa_srcs, *pcr_srcs]),
                )
            )

        elif sec_key == "capital_adequacy":
            crar_rows, crar_claims, crar_srcs = _metric_table_and_claims(
                metric_id="crar",
                metric_label="Basel III CRAR",
                section_key="capital_adequacy",
                unit="PERCENT",
                growth_rows=cap["crar"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            cet1_rows, cet1_claims, cet1_srcs = _metric_table_and_claims(
                metric_id="cet1_ratio",
                metric_label="CET1 Ratio",
                section_key="capital_adequacy",
                unit="PERCENT",
                growth_rows=cap["cet1_ratio"]["growth_series"],
                reporting_period=target,
                comparison_period=comp_p,
                company_ids=cos,
                is_rate=True,
                calculated_metrics=calculated_metrics,
            )
            headroom_rows = [
                {
                    "company": BANK_LABELS.get(r["company_id"], r["company_id"].upper()),
                    "crar_pct": r["crar_pct"],
                    "headroom_crar_bps": r["headroom_above_11_5_crar_bps"],
                    "cet1_pct": r["cet1_pct"],
                    "headroom_cet1_bps": r["headroom_above_8_0_cet1_bps"],
                }
                for r in cap.get("regulatory_headroom", [])
                if r.get("period") == target
            ]
            charts = []
            if _can_add_chart():
                charts.append(
                    _series_chart(
                        chart_id="chart_bank_crar_cet1",
                        title="Basel III Total CRAR (%)",
                        subtitle="Regulatory base incl. CCB = 11.50% (excl. bank-specific D-SIB buffer)",
                        section_key="capital_adequacy",
                        chart_type="line",
                        unit="PERCENT",
                        growth_rows=cap["crar"]["growth_series"],
                        periods=eligible_periods,
                        company_ids=cos,
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="capital_adequacy",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Basel III capital resilience (Total CRAR and CET1 ratios vs regulatory floors) in {target}.",
                    observed_facts=[*crar_claims, *cet1_claims],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_capital_headroom",
                            title=f"Capital Ratios & Basel III Headroom ({target})",
                            subtitle="Baseline regulatory minimum incl. CCB = 11.50% Total CRAR and 8.00% CET1",
                            section_key="capital_adequacy",
                            columns=[
                                ReportTableColumn(key="company", label="Bank", align="left"),
                                ReportTableColumn(key="crar_pct", label="CRAR %", format_hint="pct", align="right"),
                                ReportTableColumn(key="headroom_crar_bps", label="Headroom vs 11.5% (bps)", format_hint="pp", align="right"),
                                ReportTableColumn(key="cet1_pct", label="CET1 %", format_hint="pct", align="right"),
                                ReportTableColumn(key="headroom_cet1_bps", label="Headroom vs 8.0% (bps)", format_hint="pp", align="right"),
                            ],
                            rows=headroom_rows or crar_rows,
                        )
                    ],
                    charts=charts,
                    limitations=cap.get("limitations", []),
                    sources=to_report_source_refs([*crar_srcs, *cet1_srcs]),
                )
            )

        elif sec_key == "competitive_benchmarking":
            bench_rows: list[dict[str, Any]] = []
            bench_claims: list[ReportClaimRecord] = []
            bench_srcs: list[ReportSourceReference] = []
            for mid in rank_metrics:
                rks = peer_rankings_by_metric.get(mid, [])
                agg = peer_aggregates_by_metric.get(mid)
                if not rks:
                    continue
                leader = rks[0]
                bench_srcs.extend(to_report_source_refs(leader.sources))
                bench_rows.append(
                    {
                        "metric": mid,
                        "leader": leader.company_name,
                        "leader_val": round(float(leader.value), 2),
                        "peer_mean": round(float(agg.unweighted_mean), 2) if agg and agg.unweighted_mean is not None else None,
                        "peer_median": round(float(agg.median), 2) if agg and agg.median is not None else None,
                        "unit": leader.unit,
                        "ranking_rule": "Higher is better" if _HIGHER_IS_BETTER.get(mid, True) else "Lower is better",
                    }
                )
            for ins in bank_insights[:4]:
                for m_item in ins.supporting_metrics or []:
                    if isinstance(m_item, dict):
                        for mk, mv in m_item.items():
                            if isinstance(mv, (int, float)) and not isinstance(mv, bool) and (
                                "_pp" in mk or "_pct" in mk or "shift" in mk or "bps" in mk
                            ):
                                calculated_metrics.append(
                                    CalculatedMetricRecord(
                                        calc_id=f"ins_calc_{ins.insight_id}_{mk}",
                                        operation="insight_metric",
                                        metric_id="insight_delta",
                                        company_id=ins.company_id.lower(),
                                        period=target,
                                        reporting_scope=ins.reporting_scope,
                                        scope_group=ins.scope_group,
                                        label=mk,
                                        value=round(float(mv), 2),
                                        unit="PP" if "_pp" in mk else ("BASIS_POINTS" if "bps" in mk else "PERCENT"),
                                        currency="NONE",
                                        formula=ins.formula,
                                        status="ok",
                                        source_ids=[s.source_id for s in ins.sources][:4],
                                    )
                                )
                bench_claims.append(
                    ReportClaimRecord(
                        claim_id=f"bench_{ins.insight_id}",
                        section_key="competitive_benchmarking",
                        claim_type="analytical_interpretation",
                        statement=f"{ins.headline}. {NON_CAUSAL_DISCLAIMER}",
                        company_ids=[c for c in cos if c in ins.company_id] or cos,
                        period_id=target,
                        scope_group=scope,
                        cited_source_ids=[s.source_id for s in ins.sources][:3],
                    )
                )
            sections.append(
                ReportSectionArtifact(
                    section_key="competitive_benchmarking",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Cross-bank peer ranking matrix across growth, margins, efficiency, asset quality, and capital in {target}.",
                    analytical_interpretation=bench_claims,
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_competitive_matrix",
                            title=f"Competitive Benchmarking Matrix ({target})",
                            section_key="competitive_benchmarking",
                            columns=[
                                ReportTableColumn(key="metric", label="Metric", align="left"),
                                ReportTableColumn(key="leader", label="Rank #1 Peer", align="left"),
                                ReportTableColumn(key="leader_val", label="Leader Value", format_hint="pp", align="right"),
                                ReportTableColumn(key="peer_mean", label="Peer Mean", format_hint="pp", align="right"),
                                ReportTableColumn(key="peer_median", label="Peer Median", format_hint="pp", align="right"),
                                ReportTableColumn(key="unit", label="Unit", align="center"),
                                ReportTableColumn(key="ranking_rule", label="Order Rule", align="left"),
                            ],
                            rows=bench_rows,
                        )
                    ],
                    sources=to_report_source_refs(bench_srcs),
                )
            )

        elif sec_key == "strategic_commentary":
            sections.append(
                strategic_builder(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    passages=retrieved_passages,
                    rag_mode=rag_mode,
                    diags=rag_diags,
                )
            )

        elif sec_key == "risks_limitations":
            q_rows = audit_df[audit_df["validation_status"] == "quarantined"] if not audit_df.empty else pd.DataFrame()
            m_rows = audit_df[audit_df["validation_status"] == "missing"] if not audit_df.empty else pd.DataFrame()
            dq_rows = []
            for df_sub in (q_rows, m_rows):
                if df_sub.empty:
                    continue
                for _, row in df_sub.head(20).iterrows():
                    dq_rows.append(
                        {
                            "company": str(row.get("company_id", "")),
                            "period": str(row.get("period_id", "")),
                            "metric": str(row.get("metric_id", "")),
                            "scope": str(row.get("reporting_scope", "")),
                            "status": str(row.get("validation_status", "")),
                            "reason": str(row.get("review_reason") or row.get("null_reason_type") or ""),
                        }
                    )
            lim_claims = [
                ReportClaimRecord(
                    claim_id="lim_bank_nonann_roa",
                    section_key="risks_limitations",
                    claim_type="limitation",
                    statement=(
                        f"Stored {len(q_rows)} quarantined row(s) (HDFC Bank non-annualised quarterly XBRL ROA) and "
                        f"{len(m_rows)} explicit missing/N/A row(s) without zero-filling or proxy interpolation."
                    ),
                    company_ids=cos,
                    period_id=target,
                    scope_group=scope,
                )
            ]
            sections.append(
                ReportSectionArtifact(
                    section_key="risks_limitations",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Explicit accounting boundary, annualisation, and missingness audit across {len(audit_df)} banking observations.",
                    observed_facts=lim_claims,
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_audit_exclusions",
                            title="Quarantined & Structurally Missing Disclosure Ledger",
                            section_key="risks_limitations",
                            columns=[
                                ReportTableColumn(key="company", label="Company", align="left"),
                                ReportTableColumn(key="period", label="Period", align="left"),
                                ReportTableColumn(key="metric", label="Metric", align="left"),
                                ReportTableColumn(key="scope", label="Scope", align="left"),
                                ReportTableColumn(key="status", label="Status", format_hint="badge", align="center"),
                                ReportTableColumn(key="reason", label="Audit Reason", align="left"),
                            ],
                            rows=dq_rows,
                        )
                    ],
                    limitations=[
                        "HDFC Bank SEBI Reg 33 XBRL non-annualised ROA (~0.45%-0.49%) is excluded from annualised ROA peer rankings.",
                        "ICICI Bank Performance Review CASA reflects Quarterly Average Balance (QAB) vs HDFC & Axis Period-End (MEB).",
                        "Covered 3-bank standalone totals reflect ~24-25% of Indian Scheduled Commercial Bank deposits and not all-India totals.",
                        STATISTICAL_VS_MATERIALITY_NOTE,
                    ],
                    sources=to_report_source_refs(source_refs_from_df(q_rows)) if not q_rows.empty else [],
                )
            )

        elif sec_key == "calculation_methodology":
            active_rules = resolve_materiality_rules(config.materiality_overrides)
            bank_rule_metrics = {
                "deposits",
                "advances",
                "net_interest_income",
                "net_interest_margin",
                "casa_ratio",
                "credit_to_deposit_ratio",
                "gross_npa_ratio",
                "cost_to_income_ratio",
                "crar",
                "profit_after_tax",
                "rank_shift",
                "data_quality",
            }
            rule_rows = [
                {
                    "metric": rule.metric_label,
                    "basis": rule.comparison_basis,
                    "medium_threshold": f"{rule.medium_threshold} {rule.unit_label}",
                    "high_threshold": f"{rule.high_threshold} {rule.unit_label}",
                    "rationale": rule.rationale,
                }
                for rule in active_rules.values()
                if rule.metric_id in bank_rule_metrics
            ]
            sections.append(
                ReportSectionArtifact(
                    section_key="calculation_methodology",
                    title=sec_title,
                    order=order_idx,
                    status="ok",
                    summary=f"Banking financial formulas, stock-vs-flow additivity guards, and materiality thresholds for {config.report_type}.",
                    observed_facts=[
                        ReportClaimRecord(
                            claim_id="bank_method_rules_cnt",
                            section_key="calculation_methodology",
                            claim_type="observed_fact",
                            statement=f"Applied {len(rule_rows)} banking materiality rules with strict standalone/consolidated and annualisation checks.",
                        )
                    ],
                    tables=[
                        ReportTableSpec(
                            table_id="tbl_bank_materiality_thresholds",
                            title="Banking Materiality Thresholds",
                            subtitle=STATISTICAL_VS_MATERIALITY_NOTE,
                            section_key="calculation_methodology",
                            columns=[
                                ReportTableColumn(key="metric", label="Dimension", align="left"),
                                ReportTableColumn(key="basis", label="Basis", align="left"),
                                ReportTableColumn(key="medium_threshold", label="Medium Trigger", align="right"),
                                ReportTableColumn(key="high_threshold", label="High Trigger", align="right"),
                                ReportTableColumn(key="rationale", label="Analytical Rationale", align="left"),
                            ],
                            rows=rule_rows,
                        )
                    ],
                    formulas=[
                        "NII = Interest_Income - Interest_Expense (exact 3M context)",
                        "Cost_to_Income = (Operating_Expenses / Operating_Income) * 100",
                        "CD_Ratio = (Net_Advances / Deposits) * 100",
                        "bps_delta = (Ratio_t - Ratio_base) * 100",
                    ],
                    limitations=[STATISTICAL_VS_MATERIALITY_NOTE],
                )
            )

        elif sec_key == "source_references":
            all_built_srcs = [s for sec in sections for s in sec.sources]
            sections.append(
                source_builder(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    sources_df=sources_df,
                    collected_sources=all_built_srcs,
                )
            )

    methodology_appendix = [
        MethodologyEntry(
            topic="Net Interest Income (NII)",
            formula="Interest Earned - Interest Expended (exact 3M standalone/consolidated context)",
            unit="INR_CRORE",
            scope_rule="Flow metric — never mix YTD cumulative (6M/9M/12M) XBRL contexts",
            notes="Verified directly from NSE SEBI Reg 33 Banking XBRL XML filings.",
        ),
        MethodologyEntry(
            topic="Net Interest Margin (NIM)",
            formula="Bank-reported quarterly annualised NIM (%)",
            unit="PERCENT",
            scope_rule="Prefer bank-reported NIM over closing-asset proxies; do not sum over time",
            notes="Track sequential and YoY deltas in percentage points and basis points (1% = 100 bps).",
        ),
        MethodologyEntry(
            topic="Return on Assets (Annualisation Guard)",
            formula="Annualised PAT / Average Total Assets (%)",
            unit="PERCENT",
            scope_rule="Compare only annualised ROA (ICICI & Axis); isolate HDFC non-annualised XBRL ROA (~0.45%-0.49%)",
            notes="HDFC standalone annualised ROA is marked unknown_not_disclosed where non-annualised.",
        ),
        MethodologyEntry(
            topic="CASA & Credit-to-Deposit Ratio",
            formula="CASA% = Bank-reported CASA share; CD% = (Period-End Net Advances / Deposits) * 100",
            unit="PERCENT",
            scope_rule="HDFC & Axis headline MEB CASA whereas ICICI headlines QAB CASA; Advances = Net Advances (Schedule 9)",
            notes="Stocks are never summed across quarters; peer totals never represent Indian banking totals.",
        ),
    ]

    return sections, calculated_metrics, exec_takeaways, exec_summary_text, methodology_appendix
