"""Deterministic, evidence-backed insight engine for the Indian Banking vertical.

Zero LLMs are used here. Every insight evaluates reproducible rules over
validated read-only DuckDB observations and RBI WSS macro statistics, preserving
financial methodology, comparability restrictions, full source lineage, and
explicit non-causal caveats.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from quantour.analytics.schemas import InsightRecord, SourceReference, extract_source_references, merge_source_refs
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH, open_analytics_db, query_source_provenance
from quantour.industries.banking.analytics import (
    BANKING_INDUSTRY_ID,
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
)

NON_CAUSAL_DISCLAIMER = (
    "Descriptive, evidence-backed finding only; numerical co-movement or period deltas "
    "across financial disclosures do not establish causal proof."
)


@dataclass(frozen=True)
class BankingInsightThresholds:
    """Configurable materiality thresholds for deterministic banking rules."""

    loan_deposit_growth_gap_pp: float = 1.5
    cd_ratio_elevated_pct: float = 93.0
    cd_ratio_increase_bps: float = 100.0
    min_nii_growth_pct: float = 1.0
    min_nim_compression_bps: float = 5.0
    min_nim_window_shift_bps: float = 15.0
    min_gnpa_shift_bps: float = 15.0
    min_casa_shift_bps: float = 100.0
    min_cti_shift_bps: float = 150.0
    min_crar_shift_bps: float = 25.0

    @classmethod
    def from_input(
        cls,
        thresholds: BankingInsightThresholds | Mapping[str, float] | None,
    ) -> BankingInsightThresholds:
        if thresholds is None:
            return cls()
        if isinstance(thresholds, cls):
            return thresholds
        base = asdict(cls())
        for k, v in thresholds.items():
            if k in base and v is not None:
                base[k] = float(v)
        return cls(**base)


def _period_key(pid: str) -> tuple[int, int]:
    try:
        y, q = pid.split("-Q")
        return int(y), int(q)
    except ValueError:
        return (9999, 99)


def _sources_for_company_periods(
    ro_db: QuantourDatabase,
    *,
    company_id: str | None = None,
    period_ids: list[str] | None = None,
    source_ids: set[str] | None = None,
) -> list[SourceReference]:
    df = query_source_provenance(
        db=ro_db,
        industry_id=BANKING_INDUSTRY_ID,
        company_id=company_id,
        period_id=period_ids,
    )
    if source_ids and not df.empty and "source_id" in df.columns:
        filtered = df[df["source_id"].astype(str).isin(source_ids)]
        if not filtered.empty:
            df = filtered
    return extract_source_references(df)


def _collect_block_source_ids(rows: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for r in rows:
        for s in r.get("sources") or []:
            if isinstance(s, dict) and s.get("source_id"):
                out.add(str(s["source_id"]))
    return out


def _rule_loan_growth_exceeds_deposit_growth(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    dep_adv = analyze_deposits_and_advances(scope_group=scope_group, db=ro_db)
    comp_rows = dep_adv.get("loan_vs_deposit_comparison", [])
    by_company: dict[str, list[dict[str, Any]]] = {}
    for row in comp_rows:
        by_company.setdefault(str(row["company_id"]), []).append(row)

    adv_srcs = _collect_block_source_ids(dep_adv["advances"]["growth_series"])
    dep_srcs = _collect_block_source_ids(dep_adv["deposits"]["growth_series"])
    cd_srcs = _collect_block_source_ids(dep_adv["credit_to_deposit_ratio"]["growth_series"])
    relevant_sids = adv_srcs | dep_srcs | cd_srcs

    for cid, rows in sorted(by_company.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        yoy_candidates = [
            r
            for r in rows
            if r.get("loan_minus_deposit_yoy_pp") is not None
            and float(r["loan_minus_deposit_yoy_pp"]) >= thresholds.loan_deposit_growth_gap_pp
        ]
        target = yoy_candidates[-1] if yoy_candidates else None
        qoq_candidates = [
            r
            for r in rows
            if r.get("loan_minus_deposit_qoq_pp") is not None
            and float(r["loan_minus_deposit_qoq_pp"]) >= thresholds.loan_deposit_growth_gap_pp
        ]
        cd_start = first.get("cd_ratio_pct")
        cd_end = latest.get("cd_ratio_pct")
        cd_bps = round((float(cd_end) - float(cd_start)) * 100.0, 1) if cd_start is not None and cd_end is not None else None

        if target is not None:
            gap_pp = float(target["loan_minus_deposit_yoy_pp"])
            adv_g = float(target["advances_yoy_pct"])
            dep_g = float(target["deposits_yoy_pct"])
            cd_val = target.get("cd_ratio_pct")
            period_str = str(target["period"])
            srcs = _sources_for_company_periods(
                ro_db, company_id=cid, period_ids=[str(first["period"]), period_str], source_ids=relevant_sids
            )
            insights.append(
                InsightRecord(
                    insight_id=f"ins_bank_loan_gt_dep_{cid}_{period_str}",
                    rule_id="BANK_LOAN_EXCEEDS_DEPOSIT_GROWTH",
                    headline=(
                        f"{cid.upper()} Net Advances growth (+{adv_g:.2f}% YoY) outpaced Deposits (+{dep_g:.2f}% YoY) "
                        f"by +{gap_pp:.2f} pp in {period_str}"
                    ),
                    business_observation=(
                        f"Under {target['reporting_scope']} ({scope_group}), {cid.upper()} expanded Net Advances "
                        f"+{adv_g:.2f}% YoY to Rs {float(target['advances_inr_cr']):,.0f} Cr vs. Deposits growth of "
                        f"+{dep_g:.2f}% YoY to Rs {float(target['deposits_inr_cr']):,.0f} Cr, lifting the Credit-to-Deposit "
                        f"Ratio to {float(cd_val):.2f}% ({cd_bps:+.0f} bps over {first['period']}..{latest['period']})."
                        if cd_val is not None and cd_bps is not None
                        else f"Under {target['reporting_scope']}, Net Advances grew {gap_pp:+.2f} pp faster YoY than Deposits."
                    ),
                    company_id=cid,
                    reporting_scope=str(target["reporting_scope"]),
                    scope_group=scope_group,
                    period_range=f"{first['period']}..{period_str}",
                    supporting_metrics=[
                        {
                            "advances_inr_cr": target["advances_inr_cr"],
                            "deposits_inr_cr": target["deposits_inr_cr"],
                            "advances_yoy_pct": adv_g,
                            "deposits_yoy_pct": dep_g,
                            "loan_minus_deposit_yoy_pp": gap_pp,
                            "cd_ratio_pct": cd_val,
                            "cd_ratio_window_bps": cd_bps,
                        }
                    ],
                    calculation_methodology=(
                        "Exact Period-End Net Advances (Schedule 9) vs Period-End Total Deposits (Schedule 3); "
                        "YoY growth spread computed over calendar-adjacent 4-quarter intervals without summing stock balances over time."
                    ),
                    formula="loan_deposit_spread_pp = yoy_pct(Net Advances) - yoy_pct(Deposits); CD% = (Net Advances / Deposits) * 100",
                    sources=srcs,
                    limitations=[
                        "Stock balances reflect period-end dates; HDFC Bank post-merger wholesale borrowings elevate baseline CD ratio.",
                    ],
                    non_causal_note=NON_CAUSAL_DISCLAIMER,
                )
            )
        elif qoq_candidates or (cd_end is not None and float(cd_end) >= thresholds.cd_ratio_elevated_pct):
            q_row = qoq_candidates[-1] if qoq_candidates else latest
            gap_q = q_row.get("loan_minus_deposit_qoq_pp")
            adv_q = q_row.get("advances_qoq_pct")
            dep_q = q_row.get("deposits_qoq_pct")
            period_str = str(q_row["period"])
            srcs = _sources_for_company_periods(
                ro_db, company_id=cid, period_ids=[str(first["period"]), period_str], source_ids=relevant_sids
            )
            insights.append(
                InsightRecord(
                    insight_id=f"ins_bank_cd_elevated_{cid}_{period_str}",
                    rule_id="BANK_LOAN_EXCEEDS_DEPOSIT_GROWTH",
                    headline=(
                        f"{cid.upper()} Credit-to-Deposit ratio stood at {float(q_row['cd_ratio_pct']):.2f}% in {period_str}"
                        + (f" (+{float(gap_q):.2f} pp QoQ loan-vs-deposit gap)" if gap_q is not None else "")
                    ),
                    business_observation=(
                        f"Under {q_row['reporting_scope']} ({scope_group}), {cid.upper()} posted QoQ Net Advances growth of "
                        f"{float(adv_q):+.2f}% vs. Deposits growth of {float(dep_q):+.2f}% in {period_str}, keeping the "
                        f"Credit-to-Deposit Ratio at {float(q_row['cd_ratio_pct']):.2f}% (threshold {thresholds.cd_ratio_elevated_pct:.1f}%)."
                        if adv_q is not None and dep_q is not None and q_row.get("cd_ratio_pct") is not None
                        else f"{cid.upper()} Credit-to-Deposit ratio reached {q_row.get('cd_ratio_pct')}% in {period_str}."
                    ),
                    company_id=cid,
                    reporting_scope=str(q_row["reporting_scope"]),
                    scope_group=scope_group,
                    period_range=f"{first['period']}..{period_str}",
                    supporting_metrics=[
                        {
                            "advances_inr_cr": q_row["advances_inr_cr"],
                            "deposits_inr_cr": q_row["deposits_inr_cr"],
                            "advances_qoq_pct": adv_q,
                            "deposits_qoq_pct": dep_q,
                            "loan_minus_deposit_qoq_pp": gap_q,
                            "cd_ratio_pct": q_row.get("cd_ratio_pct"),
                        }
                    ],
                    calculation_methodology="Period-End Net Advances vs Deposits; exact CD ratio calculated on same-scope period-end balances.",
                    formula="CD Ratio (%) = (Net Advances / Deposits) * 100",
                    sources=srcs,
                    limitations=[
                        "Elevated CD ratio reflects both credit expansion and inherited non-deposit long-term liabilities where applicable.",
                    ],
                    non_causal_note=NON_CAUSAL_DISCLAIMER,
                )
            )
    return insights


def _rule_nii_growth_with_nim_compression(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    nii_nim = analyze_nii_and_nim(scope_group=scope_group, db=ro_db)
    rows_by_co: dict[str, list[dict[str, Any]]] = {}
    for r in nii_nim.get("margin_volume_divergence", []):
        rows_by_co.setdefault(str(r["company_id"]), []).append(r)

    sids = _collect_block_source_ids(nii_nim["net_interest_income"]["growth_series"]) | _collect_block_source_ids(
        nii_nim["net_interest_margin"]["growth_series"]
    )
    for cid, rows in sorted(rows_by_co.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        # Prefer YoY signal if available and material; otherwise evaluate full-window (2025-Q2 -> latest) divergence
        yoy_hits = [
            r
            for r in rows
            if r.get("nii_yoy_pct") is not None
            and r.get("nim_yoy_bps") is not None
            and float(r["nii_yoy_pct"]) >= thresholds.min_nii_growth_pct
            and float(r["nim_yoy_bps"]) <= -thresholds.min_nim_compression_bps
        ]
        if yoy_hits:
            hit = yoy_hits[-1]
            nii_pct = float(hit["nii_yoy_pct"])
            nim_bps = float(hit["nim_yoy_bps"])
            p_start = str(rows[max(0, rows.index(hit) - 4)]["period"])
            p_end = str(hit["period"])
            interval_label = "YoY"
            end_nii = float(hit["nii_inr_cr"])
            end_nim = float(hit["nim_pct"])
        else:
            start_nii = first.get("nii_inr_cr")
            end_nii = latest.get("nii_inr_cr")
            start_nim = first.get("nim_pct")
            end_nim = latest.get("nim_pct")
            if not (start_nii and end_nii is not None and start_nim is not None and end_nim is not None):
                continue
            nii_pct = ((float(end_nii) / float(start_nii)) - 1.0) * 100.0
            nim_bps = (float(end_nim) - float(start_nim)) * 100.0
            if not (nii_pct >= thresholds.min_nii_growth_pct and nim_bps <= -thresholds.min_nim_compression_bps):
                continue
            p_start, p_end = str(first["period"]), str(latest["period"])
            interval_label = f"{p_start}..{p_end}"

        srcs = _sources_for_company_periods(ro_db, company_id=cid, period_ids=[p_start, p_end], source_ids=sids)
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_nii_up_nim_down_{cid}_{p_end}",
                rule_id="BANK_NII_GROWTH_WITH_NIM_COMPRESSION",
                headline=(
                    f"{cid.upper()} grew NII +{nii_pct:.2f}% ({interval_label}) despite {abs(nim_bps):.0f} bps "
                    f"NIM compression to {float(end_nim):.2f}%"
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()} expanded quarterly Net Interest Income "
                    f"to Rs {float(end_nii):,.1f} Cr (+{nii_pct:.2f}% over {interval_label}) while reported annualised NIM "
                    f"compressed {abs(nim_bps):.0f} bps to {float(end_nim):.2f}%, showing earning-asset volume expansion coinciding "
                    f"with narrower net interest spreads."
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{p_start}..{p_end}",
                supporting_metrics=[
                    {
                        "nii_end_inr_cr": end_nii,
                        "nii_growth_pct": round(nii_pct, 2),
                        "nim_end_pct": end_nim,
                        "nim_change_bps": round(nim_bps, 1),
                        "interval": interval_label,
                    }
                ],
                calculation_methodology=(
                    "Quarterly flow NII = Interest Earned - Interest Expended (exact 3M XBRL context); NIM taken directly "
                    "from bank-reported quarterly annualised disclosures."
                ),
                formula="nii_change_pct = ((NII_t / NII_base) - 1) * 100; nim_change_bps = (NIM_t - NIM_base) * 100",
                sources=srcs,
                limitations=[
                    "Bank-reported NIM denominators differ slightly across peers (HDFC total earning assets, ICICI includes IT refund interest when disclosed).",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def _rule_asset_quality_trend(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    aq = analyze_asset_quality_trend(scope_group=scope_group, db=ro_db)
    gnpa_by_co: dict[str, list[dict[str, Any]]] = {}
    nnpa_idx: dict[tuple[str, str], dict[str, Any]] = {
        (r["company_id"], r["period"]): r for r in aq["net_npa_ratio"]["growth_series"]
    }
    pcr_idx: dict[tuple[str, str], dict[str, Any]] = {
        (r["company_id"], r["period"]): r for r in aq["provision_coverage_ratio"]["growth_series"]
    }
    for r in aq["gross_npa_ratio"]["growth_series"]:
        gnpa_by_co.setdefault(str(r["company_id"]), []).append(r)

    sids = (
        _collect_block_source_ids(aq["gross_npa_ratio"]["growth_series"])
        | _collect_block_source_ids(aq["net_npa_ratio"]["growth_series"])
        | _collect_block_source_ids(aq["provision_coverage_ratio"]["growth_series"])
    )

    for cid, rows in sorted(gnpa_by_co.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        g0, g1 = first.get("value"), latest.get("value")
        if g0 is None or g1 is None:
            continue
        gnpa_bps = (float(g1) - float(g0)) * 100.0
        if abs(gnpa_bps) < thresholds.min_gnpa_shift_bps:
            continue
        direction = "improved" if gnpa_bps < 0 else "deteriorated"
        n0 = nnpa_idx.get((cid, first["period"]), {}).get("value")
        n1 = nnpa_idx.get((cid, latest["period"]), {}).get("value")
        p0 = pcr_idx.get((cid, first["period"]), {}).get("value")
        p1 = pcr_idx.get((cid, latest["period"]), {}).get("value")
        nnpa_bps = round((float(n1) - float(n0)) * 100.0, 1) if n0 is not None and n1 is not None else None
        pcr_bps = round((float(p1) - float(p0)) * 100.0, 1) if p0 is not None and p1 is not None else None
        srcs = _sources_for_company_periods(
            ro_db, company_id=cid, period_ids=[str(first["period"]), str(latest["period"])], source_ids=sids
        )
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_asset_quality_{cid}_{latest['period']}",
                rule_id="BANK_ASSET_QUALITY_SHIFT",
                headline=(
                    f"{cid.upper()} headline asset quality {direction}: GNPA moved from {float(g0):.2f}% to {float(g1):.2f}% "
                    f"({gnpa_bps:+.0f} bps) over {first['period']}..{latest['period']}"
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()} reduced Gross NPA Ratio from {float(g0):.2f}% "
                    f"to {float(g1):.2f}% ({gnpa_bps:+.0f} bps) and Net NPA Ratio to {float(n1):.2f}% ({nnpa_bps:+.0f} bps), while "
                    f"Specific Provision Coverage stood at {float(p1):.1f}%."
                    if n1 is not None and nnpa_bps is not None and p1 is not None and direction == "improved"
                    else f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()} GNPA Ratio moved {gnpa_bps:+.0f} bps to {float(g1):.2f}%."
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{first['period']}..{latest['period']}",
                supporting_metrics=[
                    {
                        "gnpa_start_pct": g0,
                        "gnpa_end_pct": g1,
                        "gnpa_shift_bps": round(gnpa_bps, 1),
                        "nnpa_start_pct": n0,
                        "nnpa_end_pct": n1,
                        "nnpa_shift_bps": nnpa_bps,
                        "pcr_start_pct": p0,
                        "pcr_end_pct": p1,
                        "pcr_shift_bps": pcr_bps,
                    }
                ],
                calculation_methodology=(
                    "SEBI Reg 33 Standalone Banking GNPA% / NNPA% paired with bank-reported Specific PCR (excluding technical write-offs)."
                ),
                formula="gnpa_shift_bps = (GNPA%_end - GNPA%_start) * 100",
                sources=srcs,
                limitations=[
                    "Specific PCR excludes technical write-offs across HDFC Bank, ICICI Bank, and Axis Bank headline releases.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def _rule_casa_ratio_shifts(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    funding = analyze_funding_and_casa(scope_group=scope_group, db=ro_db)
    by_co: dict[str, list[dict[str, Any]]] = {}
    for r in funding["casa_ratio"]["growth_series"]:
        by_co.setdefault(str(r["company_id"]), []).append(r)
    sids = _collect_block_source_ids(funding["casa_ratio"]["growth_series"])

    for cid, rows in sorted(by_co.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        c0, c1 = first.get("value"), latest.get("value")
        if c0 is None or c1 is None:
            continue
        shift_bps = (float(c1) - float(c0)) * 100.0
        if abs(shift_bps) < thresholds.min_casa_shift_bps:
            continue
        basis = "Quarterly Average (QAB)" if cid == "icici" else "Period-End (MEB)"
        srcs = _sources_for_company_periods(
            ro_db, company_id=cid, period_ids=[str(first["period"]), str(latest["period"])], source_ids=sids
        )
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_casa_shift_{cid}_{latest['period']}",
                rule_id="BANK_CASA_RATIO_SHIFT",
                headline=(
                    f"{cid.upper()} {basis} CASA ratio shifted {shift_bps:+.0f} bps ({float(c0):.1f}% -> {float(c1):.1f}%) "
                    f"over {first['period']}..{latest['period']}"
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()}'s {basis} CASA share declined from "
                    f"{float(c0):.1f}% in {first['period']} to {float(c1):.1f}% in {latest['period']} ({shift_bps:+.0f} bps), "
                    f"reflecting a higher share of term deposits in the funding mix."
                    if shift_bps < 0
                    else f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()} expanded {basis} CASA ratio by +{shift_bps:.0f} bps to {float(c1):.1f}%."
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{first['period']}..{latest['period']}",
                supporting_metrics=[
                    {
                        "casa_basis": basis,
                        "casa_start_pct": c0,
                        "casa_end_pct": c1,
                        "casa_shift_bps": round(shift_bps, 1),
                    }
                ],
                calculation_methodology=f"Bank-disclosed {basis} CASA Ratio% tracked cleanly over standalone quarters without mixing MEB and QAB series inside a bank.",
                formula="casa_shift_bps = (CASA%_end - CASA%_start) * 100",
                sources=srcs,
                limitations=[
                    "Methodology comparability restriction: ICICI Bank headlines Quarterly Average Balance (QAB) CASA whereas HDFC Bank & Axis Bank headline Period-End (MEB) CASA.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def _rule_nim_and_profitability_shifts(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    prof = analyze_profitability_and_efficiency(scope_group=scope_group, db=ro_db)
    nii_nim = analyze_nii_and_nim(scope_group=scope_group, db=ro_db)

    # 1. Window NIM compression/expansion summary across peers
    nim_rows: dict[str, list[dict[str, Any]]] = {}
    for r in nii_nim["net_interest_margin"]["growth_series"]:
        nim_rows.setdefault(str(r["company_id"]), []).append(r)
    nim_sids = _collect_block_source_ids(nii_nim["net_interest_margin"]["growth_series"])
    for cid, rows in sorted(nim_rows.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        v0, v1 = first.get("value"), latest.get("value")
        if v0 is None or v1 is None:
            continue
        bps = (float(v1) - float(v0)) * 100.0
        if abs(bps) < thresholds.min_nim_window_shift_bps:
            continue
        direction = "compressed" if bps < 0 else "expanded"
        srcs = _sources_for_company_periods(
            ro_db, company_id=cid, period_ids=[str(first["period"]), str(latest["period"])], source_ids=nim_sids
        )
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_nim_window_{cid}_{latest['period']}",
                rule_id="BANK_NIM_TRAJECTORY",
                headline=(
                    f"{cid.upper()} reported NIM {direction} {abs(bps):.0f} bps from {float(v0):.2f}% to {float(v1):.2f}% "
                    f"({first['period']}..{latest['period']})"
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()}'s quarterly annualised NIM moved from "
                    f"{float(v0):.2f}% ({first['period']}) to {float(v1):.2f}% ({latest['period']}), a {bps:+.0f} bps shift."
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{first['period']}..{latest['period']}",
                supporting_metrics=[{"nim_start_pct": v0, "nim_end_pct": v1, "nim_shift_bps": round(bps, 1)}],
                calculation_methodology="Direct bank-reported annualised quarterly NIM across consistent standalone scope.",
                formula="nim_shift_bps = (NIM_end - NIM_start) * 100",
                sources=srcs,
                limitations=[
                    "Quarterly NIM reflects asset/liability repricing lags and one-off tax refund interest where disclosed.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )

    # 2. Cost-to-Income & Profitability efficiency shifts
    cti_rows: dict[str, list[dict[str, Any]]] = {}
    for r in prof["cost_to_income_ratio"]["growth_series"]:
        cti_rows.setdefault(str(r["company_id"]), []).append(r)
    pat_idx = {(r["company_id"], r["period"]): r for r in prof["profit_after_tax"]["growth_series"]}
    roa_idx = {(r["company_id"], r["period"]): r for r in prof["roa"]["growth_series"]}
    prof_sids = (
        _collect_block_source_ids(prof["cost_to_income_ratio"]["growth_series"])
        | _collect_block_source_ids(prof["profit_after_tax"]["growth_series"])
        | _collect_block_source_ids(prof["roa"]["growth_series"])
    )

    for cid, rows in sorted(cti_rows.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        c0, c1 = first.get("value"), latest.get("value")
        if c0 is None or c1 is None:
            continue
        cti_bps = (float(c1) - float(c0)) * 100.0
        if abs(cti_bps) < thresholds.min_cti_shift_bps:
            continue
        p0 = pat_idx.get((cid, first["period"]), {}).get("value")
        p1 = pat_idx.get((cid, latest["period"]), {}).get("value")
        r0 = roa_idx.get((cid, first["period"]), {}).get("value")
        r1 = roa_idx.get((cid, latest["period"]), {}).get("value")
        pat_pct = ((float(p1) / float(p0)) - 1.0) * 100.0 if p0 and p1 else None
        srcs = _sources_for_company_periods(
            ro_db, company_id=cid, period_ids=[str(first["period"]), str(latest["period"])], source_ids=prof_sids
        )
        eff_word = "worsened (higher)" if cti_bps > 0 else "improved (lower)"
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_cti_prof_{cid}_{latest['period']}",
                rule_id="BANK_PROFITABILITY_AND_EFFICIENCY",
                headline=(
                    f"{cid.upper()} Cost-to-Income {eff_word} by {cti_bps:+.0f} bps to {float(c1):.2f}% in {latest['period']}"
                    + (f" alongside PAT of Rs {float(p1):,.0f} Cr" if p1 else "")
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()}'s Cost-to-Income Ratio shifted "
                    f"from {float(c0):.2f}% ({first['period']}) to {float(c1):.2f}% ({latest['period']}, {cti_bps:+.0f} bps)"
                    + (f", while quarterly PAT changed {pat_pct:+.2f}% to Rs {float(p1):,.0f} Cr" if pat_pct is not None else "")
                    + (f" and annualised ROA moved from {float(r0):.2f}% to {float(r1):.2f}%." if r0 is not None and r1 is not None else ".")
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{first['period']}..{latest['period']}",
                supporting_metrics=[
                    {
                        "cost_to_income_start_pct": c0,
                        "cost_to_income_end_pct": c1,
                        "cost_to_income_shift_bps": round(cti_bps, 1),
                        "pat_end_inr_cr": p1,
                        "pat_window_pct": round(pat_pct, 2) if pat_pct is not None else None,
                        "roa_annualised_start_pct": r0,
                        "roa_annualised_end_pct": r1,
                    }
                ],
                calculation_methodology=(
                    "Cost-to-Income derived from exact 3M XBRL Operating Expenses / Operating Income; annualised ROA preserved strictly for ICICI & Axis "
                    "while HDFC Bank XBRL non-annualised quarterly ROA remains quarantined outside peer comparison."
                ),
                formula="CTI% = (Operating Expenses / Operating Income) * 100",
                sources=srcs,
                limitations=[
                    "HDFC Bank 2025-Q2 operating income included substantial stake-sale / treasury gains elevating baseline efficiency (~32.79% CTI).",
                    "HDFC Bank standalone annualised ROA is marked unknown_not_disclosed in banking_standalone to enforce annualisation symmetry.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def _rule_capital_adequacy_buffers(
    ro_db: QuantourDatabase,
    thresholds: BankingInsightThresholds,
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    cap = analyze_capital_adequacy(scope_group=scope_group, db=ro_db)
    by_co: dict[str, list[dict[str, Any]]] = {}
    for r in cap.get("regulatory_headroom", []):
        by_co.setdefault(str(r["company_id"]), []).append(r)
    sids = _collect_block_source_ids(cap["crar"]["growth_series"]) | _collect_block_source_ids(
        cap["cet1_ratio"]["growth_series"]
    )
    for cid, rows in sorted(by_co.items()):
        rows.sort(key=lambda r: _period_key(str(r["period"])))
        if len(rows) < 2:
            continue
        first, latest = rows[0], rows[-1]
        c0, c1 = first.get("crar_pct"), latest.get("crar_pct")
        if c0 is None or c1 is None:
            continue
        crar_bps = (float(c1) - float(c0)) * 100.0
        if abs(crar_bps) < thresholds.min_crar_shift_bps:
            continue
        cet0, cet1 = first.get("cet1_pct"), latest.get("cet1_pct")
        srcs = _sources_for_company_periods(
            ro_db, company_id=cid, period_ids=[str(first["period"]), str(latest["period"])], source_ids=sids
        )
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_capital_{cid}_{latest['period']}",
                rule_id="BANK_CAPITAL_ADEQUACY_BUFFER",
                headline=(
                    f"{cid.upper()} Basel III CRAR stood at {float(c1):.2f}% in {latest['period']} "
                    f"({crar_bps:+.0f} bps vs {first['period']}, +{float(latest['headroom_above_11_5_crar_bps']):.0f} bps above 11.50% base)"
                ),
                business_observation=(
                    f"Under {latest['reporting_scope']} ({scope_group}), {cid.upper()}'s Total CRAR moved from {float(c0):.2f}% to "
                    f"{float(c1):.2f}% ({crar_bps:+.0f} bps), with CET1 at {float(cet1):.2f}% (+{float(latest['headroom_above_8_0_cet1_bps']):.0f} bps "
                    f"above 8.00% baseline minimum incl. CCB)."
                    if cet1 is not None and latest.get("headroom_above_8_0_cet1_bps") is not None
                    else f"{cid.upper()} CRAR moved {crar_bps:+.0f} bps to {float(c1):.2f}%."
                ),
                company_id=cid,
                reporting_scope=str(latest["reporting_scope"]),
                scope_group=scope_group,
                period_range=f"{first['period']}..{latest['period']}",
                supporting_metrics=[
                    {
                        "crar_start_pct": c0,
                        "crar_end_pct": c1,
                        "crar_shift_bps": round(crar_bps, 1),
                        "cet1_start_pct": cet0,
                        "cet1_end_pct": cet1,
                        "headroom_crar_bps_vs_11_5": latest.get("headroom_above_11_5_crar_bps"),
                        "headroom_cet1_bps_vs_8_0": latest.get("headroom_above_8_0_cet1_bps"),
                    }
                ],
                calculation_methodology=(
                    "Basel III Total CRAR and CET1 sourced directly from official earnings releases/investor reviews "
                    "(preserving profit-inclusive consistency for ICICI Bank and true CET1 separation for HDFC Bank)."
                ),
                formula="headroom_bps = (reported_ratio% - basel3_base_min%) * 100",
                sources=srcs,
                limitations=[
                    "Baseline 11.50% CRAR / 8.00% CET1 includes the 2.50% Capital Conservation Buffer; HDFC Bank and ICICI Bank additionally carry RBI D-SIB surcharges.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def _rule_peer_position_and_sector_context(
    ro_db: QuantourDatabase,
    *,
    raw_dir: str | Path = Path("data/raw"),
    scope_group: str = "banking_standalone",
) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    nii_nim = analyze_nii_and_nim(scope_group=scope_group, db=ro_db)
    aq = analyze_asset_quality_trend(scope_group=scope_group, db=ro_db)
    gnpa_ranks = aq["gross_npa_ratio"].get("peer_rankings", {})
    nim_ranks = nii_nim["net_interest_margin"].get("peer_rankings", {})
    periods = sorted(set(gnpa_ranks.keys()) & set(nim_ranks.keys()), key=_period_key)
    if len(periods) >= 2:
        p0, p1 = periods[0], periods[-1]
        gnpa_rank_0 = {r["company_id"]: int(r["rank"]) for r in gnpa_ranks[p0]}
        gnpa_rank_1 = {r["company_id"]: int(r["rank"]) for r in gnpa_ranks[p1]}
        shifts = [
            f"{cid.upper()} (#{gnpa_rank_0[cid]}->{gnpa_rank_1[cid]})"
            for cid in sorted(gnpa_rank_1)
            if cid in gnpa_rank_0 and gnpa_rank_0[cid] != gnpa_rank_1[cid]
        ]
        nim_top = sorted(nim_ranks[p1], key=lambda r: int(r["rank"]))[0]
        gnpa_top = sorted(gnpa_ranks[p1], key=lambda r: int(r["rank"]))[0]
        srcs = _sources_for_company_periods(ro_db, period_ids=[p0, p1])
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_peer_position_{p1}",
                rule_id="BANK_PEER_POSITION_SHIFT",
                headline=(
                    f"Peer benchmarking ({p1}): {nim_top['company_id'].upper()} led NIM ({float(nim_top['value']):.2f}%) "
                    f"while {gnpa_top['company_id'].upper()} posted lowest GNPA ({float(gnpa_top['value']):.2f}%)"
                ),
                business_observation=(
                    f"Within the covered 3-bank standalone peer group ({scope_group}) over {p0}..{p1}, "
                    f"{nim_top['company_id'].upper()} maintained Rank #1 in NIM ({float(nim_top['value']):.2f}%), while "
                    f"{gnpa_top['company_id'].upper()} ranked #1 (lowest) in Gross NPA Ratio ({float(gnpa_top['value']):.2f}%)."
                    + (f" GNPA rank shifts between {p0} and {p1}: {', '.join(shifts)}." if shifts else "")
                ),
                company_id="PEER_GROUP",
                reporting_scope=scope_group,
                scope_group=scope_group,
                period_range=f"{p0}..{p1}",
                supporting_metrics=[
                    {
                        "nim_leader": nim_top["company_id"],
                        "nim_leader_pct": nim_top["value"],
                        "lowest_gnpa_peer": gnpa_top["company_id"],
                        "lowest_gnpa_pct": gnpa_top["value"],
                        "gnpa_rank_shifts": shifts,
                    }
                ],
                calculation_methodology="Same-scope peer ranking using tie-aware minimum rank (higher NIM best; lower GNPA% best).",
                formula="Rank #1 NIM = max(NIM); Rank #1 GNPA = min(GNPA%)",
                sources=srcs,
                limitations=[
                    "Peer rankings compare only the 3 covered private-sector banks (HDFC, ICICI, Axis) and exclude PSU/other private peers.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )

    sec_ctx = compute_banking_sector_context(scope_group=scope_group, raw_dir=raw_dir, db=ro_db)
    rows = [r for r in sec_ctx.get("sector_context", []) if r.get("covered_share_of_scb_deposits_pct") is not None]
    if rows:
        latest = rows[-1]
        first = rows[0]
        srcs = _sources_for_company_periods(ro_db, period_ids=[str(first["period_id"]), str(latest["period_id"])])
        insights.append(
            InsightRecord(
                insight_id=f"ins_bank_rbi_scb_context_{latest['period_id']}",
                rule_id="BANK_SECTOR_SCALE_AND_CD_DIVERGENCE",
                headline=(
                    f"Covered 3-bank deposits (Rs {float(latest['covered_3bank_deposits_cr'])/1e5:.2f} L Cr) equaled "
                    f"{float(latest['covered_share_of_scb_deposits_pct']):.2f}% of RBI SCB deposits in {latest['period_id']}"
                ),
                business_observation=(
                    f"In {latest['period_id']}, combined standalone deposits of HDFC Bank, ICICI Bank, and Axis Bank "
                    f"reached Rs {float(latest['covered_3bank_deposits_cr']):,.0f} Cr vs. RBI WSS Scheduled Commercial Bank "
                    f"Aggregate Deposits of Rs {float(latest['scb_aggregate_deposits_cr']):,.0f} Cr (as on {latest['rbi_wss_as_on']}), "
                    f"while the 3-bank aggregate CD ratio ({float(latest['covered_3bank_cd_ratio_pct']):.2f}%) stood above the "
                    f"SCB system CD ratio ({float(latest['scb_cd_ratio_pct']):.2f}%)."
                ),
                company_id="SECTOR_CONTEXT",
                reporting_scope="banking_standalone_vs_rbi_wss",
                scope_group=scope_group,
                period_range=f"{first['period_id']}..{latest['period_id']}",
                supporting_metrics=[latest],
                calculation_methodology=(
                    "Covered 3-bank cross-sectional standalone sum paired with RBI WSS Table 4 Scheduled Commercial Bank macro totals; "
                    "covered peer totals are strictly separated from system totals."
                ),
                formula="covered_share_of_scb_deposits_pct = (sum(3-bank Deposits) / RBI SCB Aggregate Deposits) * 100",
                sources=srcs,
                limitations=[
                    "HDFC Bank, ICICI Bank, and Axis Bank combined represent ~24-25% of Indian SCB deposits and MUST NOT be interpreted as Indian banking-sector totals.",
                    "RBI WSS Table 4 Bank Credit is gross of provisions while standalone Schedule 9 Advances are net of specific provisions.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def generate_banking_insights(
    *,
    db: Any = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    raw_dir: str | Path = Path("data/raw"),
    scope_group: str = "banking_standalone",
    thresholds: BankingInsightThresholds | Mapping[str, float] | None = None,
) -> list[InsightRecord]:
    """Generate deterministic, source-cited insights for Indian Banking over read-only DuckDB."""
    cfg = BankingInsightThresholds.from_input(thresholds)

    def _run(ro_db: QuantourDatabase) -> list[InsightRecord]:
        out: list[InsightRecord] = []
        out.extend(_rule_loan_growth_exceeds_deposit_growth(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_nii_growth_with_nim_compression(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_asset_quality_trend(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_casa_ratio_shifts(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_nim_and_profitability_shifts(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_capital_adequacy_buffers(ro_db, cfg, scope_group=scope_group))
        out.extend(_rule_peer_position_and_sector_context(ro_db, raw_dir=raw_dir, scope_group=scope_group))
        return out

    if db is not None:
        if not getattr(db, "read_only", False):
            raise PermissionError("Insight generation requires a QuantourDatabase opened with read_only=True.")
        return _run(db)

    with open_analytics_db(db_path) as ro_db:
        return _run(ro_db)


__all__ = [
    "BankingInsightThresholds",
    "NON_CAUSAL_DISCLAIMER",
    "generate_banking_insights",
]
