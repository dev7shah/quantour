"""Deterministic, threshold-driven material change detection and prioritization (R6)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from quantour.analytics.engine import (
    compute_growth_series,
    compute_peer_ranking,
    compute_period_change,
)
from quantour.analytics.schemas import source_refs_from_df
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import query_observation_audit
from quantour.industries.telecom.analytics import analyze_capex_intensity
from quantour.reports.schemas import (
    MaterialChangeItem,
    MaterialSeverity,
    MaterialityThresholdRule,
    to_report_source_refs,
)

STATISTICAL_VS_MATERIALITY_NOTE = (
    "Operational prioritization via configured business materiality thresholds, not a statistical "
    "hypothesis test (short horizon n<=6 quarters); co-movement does not imply causation."
)

DEFAULT_MATERIALITY_RULES: tuple[MaterialityThresholdRule, ...] = (
    MaterialityThresholdRule(
        metric_id="revenue",
        metric_label="Operating Revenue",
        comparison_basis="qoq_pct",
        medium_threshold=2.0,
        high_threshold=5.0,
        unit_label="%",
        rationale="Sequential quarterly revenue swing >=2.0% (5.0% high) highlights topline acceleration or contraction.",
    ),
    MaterialityThresholdRule(
        metric_id="revenue",
        metric_label="Operating Revenue",
        comparison_basis="yoy_pct",
        medium_threshold=5.0,
        high_threshold=10.0,
        unit_label="%",
        rationale="Year-over-year revenue shift >=5.0% (10.0% high) captures structural scale expansion above tariff inflation.",
    ),
    MaterialityThresholdRule(
        metric_id="ebitda",
        metric_label="EBITDA",
        comparison_basis="qoq_pct",
        medium_threshold=3.0,
        high_threshold=6.0,
        unit_label="%",
        rationale="Sequential EBITDA change >=3.0% (6.0% high) flags operating leverage or cost-base inflection.",
    ),
    MaterialityThresholdRule(
        metric_id="ebitda",
        metric_label="EBITDA",
        comparison_basis="yoy_pct",
        medium_threshold=6.0,
        high_threshold=12.0,
        unit_label="%",
        rationale="Annual EBITDA growth >=6.0% (12.0% high) captures sustained cash-earnings momentum.",
    ),
    MaterialityThresholdRule(
        metric_id="ebitda_margin",
        metric_label="EBITDA Margin",
        comparison_basis="qoq_pp",
        medium_threshold=0.5,
        high_threshold=1.5,
        unit_label="pp",
        rationale="Sequential margin move >=0.50 pp (50 bps; 150 bps high) reflects meaningful profitability shift.",
    ),
    MaterialityThresholdRule(
        metric_id="ebitda_margin",
        metric_label="EBITDA Margin",
        comparison_basis="yoy_pp",
        medium_threshold=1.0,
        high_threshold=2.5,
        unit_label="pp",
        rationale="Annual margin expansion/compression >=1.00 pp (250 bps high) tracks multi-quarter operating efficiency.",
    ),
    MaterialityThresholdRule(
        metric_id="capex_intensity",
        metric_label="CAPEX Intensity",
        comparison_basis="qoq_pp",
        medium_threshold=2.0,
        high_threshold=5.0,
        unit_label="pp",
        rationale="Quarterly capex-to-revenue swing >=2.00 pp (5.00 pp high) tracks 5G deployment phasing.",
    ),
    MaterialityThresholdRule(
        metric_id="capex_intensity",
        metric_label="CAPEX Intensity",
        comparison_basis="yoy_pp",
        medium_threshold=3.0,
        high_threshold=6.0,
        unit_label="pp",
        rationale="Year-over-year capex intensity move >=3.00 pp (6.00 pp high) signals investment cycle step-ups or moderation.",
    ),
    MaterialityThresholdRule(
        metric_id="arpu",
        metric_label="Monthly ARPU",
        comparison_basis="qoq_pct",
        medium_threshold=1.5,
        high_threshold=4.0,
        unit_label="%",
        rationale="Sequential ARPU move >=1.5% (4.0% high) isolates tariff pass-through and subscriber mix upgrades.",
    ),
    MaterialityThresholdRule(
        metric_id="arpu",
        metric_label="Monthly ARPU",
        comparison_basis="yoy_pct",
        medium_threshold=4.0,
        high_threshold=8.0,
        unit_label="%",
        rationale="Annual ARPU shift >=4.0% (8.0% high) measures monetization durability.",
    ),
    MaterialityThresholdRule(
        metric_id="subscribers",
        metric_label="Total Subscribers",
        comparison_basis="qoq_pct",
        medium_threshold=1.0,
        high_threshold=2.5,
        unit_label="%",
        rationale="Sequential customer base change >=1.0% (2.5% high) highlights churn/acquisition shifts.",
    ),
    MaterialityThresholdRule(
        metric_id="subscribers",
        metric_label="Total Subscribers",
        comparison_basis="yoy_pct",
        medium_threshold=2.5,
        high_threshold=5.0,
        unit_label="%",
        rationale="Annual subscriber swing >=2.5% (5.0% high) identifies persistent net additions or losses.",
    ),
    MaterialityThresholdRule(
        metric_id="market_share",
        metric_label="TRAI Wireless Share",
        comparison_basis="qoq_pp",
        medium_threshold=0.25,
        high_threshold=0.75,
        unit_label="pp",
        rationale="Quarterly regulatory share shift >=0.25 pp (0.75 pp high) reflects meaningful subscriber reallocation.",
    ),
    MaterialityThresholdRule(
        metric_id="market_share",
        metric_label="TRAI Wireless Share",
        comparison_basis="yoy_pp",
        medium_threshold=0.5,
        high_threshold=1.5,
        unit_label="pp",
        rationale="Annual regulatory share move >=0.50 pp (1.50 pp high) captures competitive share drift.",
    ),
    MaterialityThresholdRule(
        metric_id="rank_shift",
        metric_label="Peer Rank Shift",
        comparison_basis="rank_shift",
        medium_threshold=1.0,
        high_threshold=2.0,
        unit_label="rank",
        rationale="Any change in ordinal competition rank within an identical scope_group.",
    ),
    MaterialityThresholdRule(
        metric_id="data_quality",
        metric_label="Data Integrity & Quarantine",
        comparison_basis="data_quality",
        medium_threshold=1.0,
        high_threshold=1.0,
        unit_label="event",
        rationale="Quarantined observations, structural breaks, or newly unreported required disclosures in target period.",
    ),
    MaterialityThresholdRule(
        metric_id="deposits",
        metric_label="Total Deposits",
        comparison_basis="qoq_pct",
        medium_threshold=2.0,
        high_threshold=5.0,
        unit_label="%",
        rationale="Sequential deposit mobilization move >=2.0% (5.0% high) tracks funding capture.",
    ),
    MaterialityThresholdRule(
        metric_id="deposits",
        metric_label="Total Deposits",
        comparison_basis="yoy_pct",
        medium_threshold=8.0,
        high_threshold=15.0,
        unit_label="%",
        rationale="Annual deposit expansion >=8.0% (15.0% high) measures balance sheet funding scale.",
    ),
    MaterialityThresholdRule(
        metric_id="advances",
        metric_label="Net Advances",
        comparison_basis="qoq_pct",
        medium_threshold=2.5,
        high_threshold=6.0,
        unit_label="%",
        rationale="Sequential Net Advances swing >=2.5% (6.0% high) tracks credit deployment cadence.",
    ),
    MaterialityThresholdRule(
        metric_id="advances",
        metric_label="Net Advances",
        comparison_basis="yoy_pct",
        medium_threshold=10.0,
        high_threshold=18.0,
        unit_label="%",
        rationale="Annual loan-book expansion >=10.0% (18.0% high) highlights asset growth above nominal GDP.",
    ),
    MaterialityThresholdRule(
        metric_id="net_interest_income",
        metric_label="Net Interest Income (NII)",
        comparison_basis="yoy_pct",
        medium_threshold=5.0,
        high_threshold=12.0,
        unit_label="%",
        rationale="Annual NII growth >=5.0% (12.0% high) captures core spread-income trajectory.",
    ),
    MaterialityThresholdRule(
        metric_id="net_interest_margin",
        metric_label="Net Interest Margin (NIM)",
        comparison_basis="qoq_pp",
        medium_threshold=0.08,
        high_threshold=0.18,
        unit_label="pp",
        rationale="Quarterly NIM change >=8 bps (0.08 pp; 18 bps high) signals rate-cycle or deposit-repricing margin shift.",
    ),
    MaterialityThresholdRule(
        metric_id="net_interest_margin",
        metric_label="Net Interest Margin (NIM)",
        comparison_basis="yoy_pp",
        medium_threshold=0.12,
        high_threshold=0.30,
        unit_label="pp",
        rationale="Annual NIM shift >=12 bps (0.12 pp; 30 bps high) tracks sustained yield-vs-cost dynamics.",
    ),
    MaterialityThresholdRule(
        metric_id="casa_ratio",
        metric_label="CASA Ratio",
        comparison_basis="yoy_pp",
        medium_threshold=1.0,
        high_threshold=2.5,
        unit_label="pp",
        rationale="CASA share move >=100 bps (1.0 pp; 250 bps high) signals funding-mix migration toward term deposits.",
    ),
    MaterialityThresholdRule(
        metric_id="credit_to_deposit_ratio",
        metric_label="Credit-to-Deposit Ratio",
        comparison_basis="qoq_pp",
        medium_threshold=1.5,
        high_threshold=3.5,
        unit_label="pp",
        rationale="Sequential CD ratio move >=150 bps (1.5 pp; 350 bps high) indicates loan growth outpacing/lagging deposits.",
    ),
    MaterialityThresholdRule(
        metric_id="gross_npa_ratio",
        metric_label="Gross NPA Ratio",
        comparison_basis="qoq_pp",
        medium_threshold=0.05,
        high_threshold=0.15,
        unit_label="pp",
        rationale="Sequential GNPA shift >=5 bps (0.05 pp; 15 bps high) highlights asset-quality inflection.",
    ),
    MaterialityThresholdRule(
        metric_id="gross_npa_ratio",
        metric_label="Gross NPA Ratio",
        comparison_basis="yoy_pp",
        medium_threshold=0.15,
        high_threshold=0.35,
        unit_label="pp",
        rationale="Annual GNPA ratio shift >=15 bps (35 bps high) measures multi-quarter credit cleanup or stress.",
    ),
    MaterialityThresholdRule(
        metric_id="cost_to_income_ratio",
        metric_label="Cost-to-Income Ratio",
        comparison_basis="qoq_pp",
        medium_threshold=1.5,
        high_threshold=4.0,
        unit_label="pp",
        rationale="Operating efficiency swing >=150 bps (400 bps high) flags branch/tech spend or treasury income effects.",
    ),
    MaterialityThresholdRule(
        metric_id="crar",
        metric_label="Basel III CRAR",
        comparison_basis="qoq_pp",
        medium_threshold=0.3,
        high_threshold=0.8,
        unit_label="pp",
        rationale="Quarterly CRAR shift >=30 bps (80 bps high) signals capital consumption or accretion.",
    ),
    MaterialityThresholdRule(
        metric_id="profit_after_tax",
        metric_label="Profit After Tax (PAT)",
        comparison_basis="yoy_pct",
        medium_threshold=8.0,
        high_threshold=20.0,
        unit_label="%",
        rationale="Annual bottom-line earnings growth >=8.0% (20.0% high).",
    ),
)

_METRIC_FRIENDLY_NAMES: dict[str, str] = {
    "revenue": "Operating Revenue",
    "ebitda": "EBITDA",
    "ebitda_margin": "EBITDA Margin",
    "capex": "Capital Expenditure (CAPEX)",
    "capex_intensity": "CAPEX Intensity (% Revenue)",
    "arpu": "Monthly ARPU",
    "subscribers": "Subscribers",
    "market_share": "TRAI Wireless Market Share",
    "interest_income": "Interest Income",
    "interest_expense": "Interest Expense",
    "net_interest_income": "Net Interest Income (NII)",
    "net_interest_margin": "Net Interest Margin (NIM)",
    "operating_income": "Operating Income",
    "operating_profit": "Operating Profit (PPOP)",
    "profit_after_tax": "Profit After Tax (PAT)",
    "cost_to_income_ratio": "Cost-to-Income Ratio",
    "roa": "Return on Assets (Annualised)",
    "gross_npa": "Gross NPA (INR Cr)",
    "gross_npa_ratio": "Gross NPA Ratio",
    "net_npa_ratio": "Net NPA Ratio",
    "provision_coverage_ratio": "Specific Provision Coverage Ratio",
    "deposits": "Total Deposits",
    "advances": "Net Advances",
    "casa_ratio": "CASA Ratio",
    "credit_to_deposit_ratio": "Credit-to-Deposit Ratio",
    "total_assets": "Total Assets",
    "crar": "Basel III CRAR",
    "cet1_ratio": "CET1 Ratio",
}

_COMPANY_NAMES: dict[str, str] = {
    "jio": "Reliance Jio",
    "airtel": "Bharti Airtel",
    "vi": "Vodafone Idea",
    "sector_top3": "Covered Top-3 Operators",
    "hdfc": "HDFC Bank",
    "icici": "ICICI Bank",
    "axis": "Axis Bank",
    "rbi": "Reserve Bank of India (SCB)",
}


def resolve_materiality_rules(
    overrides: dict[str, float] | None = None,
) -> dict[tuple[str, str], MaterialityThresholdRule]:
    """Return active threshold mapping `(metric_id, comparison_basis) -> rule` with optional overrides."""
    rules: dict[tuple[str, str], MaterialityThresholdRule] = {
        (rule.metric_id, rule.comparison_basis): rule
        for rule in DEFAULT_MATERIALITY_RULES
    }
    if not overrides:
        return rules

    for key, raw_thresh in overrides.items():
        try:
            thresh = abs(float(raw_thresh))
        except (TypeError, ValueError):
            continue
        norm_key = key.strip().lower()
        for (m_id, basis), existing in list(rules.items()):
            if norm_key == f"{m_id}_{basis}" or norm_key == m_id:
                high = max(thresh * 2.0, existing.high_threshold if thresh <= existing.high_threshold else thresh * 1.5)
                rules[(m_id, basis)] = existing.model_copy(
                    update={"medium_threshold": thresh, "high_threshold": round(high, 4)}
                )
    return rules


def _score_magnitude(magnitude: float, medium: float, high: float) -> tuple[MaterialSeverity, float]:
    ratio = magnitude / max(medium, 1e-6)
    if magnitude >= high:
        score = min(98.0, 74.0 + min(24.0, (magnitude / max(high, 1e-6) - 1.0) * 14.0))
        return "high", round(score, 1)
    if magnitude >= medium:
        score = min(73.0, 48.0 + min(24.0, (ratio - 1.0) * 20.0))
        return "medium", round(score, 1)
    return "low", round(min(45.0, ratio * 35.0), 1)


def detect_material_changes(
    *,
    db: QuantourDatabase,
    industry_id: str,
    reporting_period: str,
    comparison_period: str | None,
    company_ids: list[str],
    metrics: list[str],
    scope_group: str,
    materiality_overrides: dict[str, float] | None = None,
    period_order: dict[str, int] | None = None,
) -> list[MaterialChangeItem]:
    """Detect and prioritize material changes between reporting periods and data-governance alerts (R6)."""
    if not db.read_only:
        raise PermissionError("Materiality detection requires QuantourDatabase(..., read_only=True).")

    rules = resolve_materiality_rules(materiality_overrides)
    items: dict[str, MaterialChangeItem] = {}

    def _add_item(item: MaterialChangeItem) -> None:
        existing = items.get(item.change_id)
        if existing is None or item.priority_score > existing.priority_score:
            items[item.change_id] = item

    # 1. Metric QoQ & YoY deltas from growth series at `reporting_period`
    for metric_id in metrics:
        if metric_id == "capex":
            # Evaluate capex intensity below rather than raw noisy quarter-to-quarter capex rupees alone
            continue
        target_scope = "trai_regulatory_wireless" if metric_id == "market_share" else scope_group
        growth_rows = compute_growth_series(
            metric_id=metric_id,
            db=db,
            industry_id=industry_id,
            company_id=company_ids,
            scope_group=target_scope,
            raise_on_incompatible=False,
        )
        at_target = [g for g in growth_rows if g.period == reporting_period]
        for g in at_target:
            if g.status != "ok" or g.value is None:
                continue
            is_pp = g.unit == "PERCENT"
            basis_1q = "qoq_pp" if is_pp else "qoq_pct"
            basis_4q = "yoy_pp" if is_pp else "yoy_pct"

            # QoQ check
            rule_1q = rules.get((metric_id, basis_1q))
            val_1q = g.qoq_pp_change if is_pp else g.qoq_pct
            if rule_1q and val_1q is not None and g.prev_1q_period and abs(val_1q) >= rule_1q.medium_threshold:
                sev, score = _score_magnitude(abs(val_1q), rule_1q.medium_threshold, rule_1q.high_threshold)
                direction = "up" if val_1q > 0 else ("down" if val_1q < 0 else "flat")
                cid = f"mat_{metric_id}_{g.company_id}_{g.reporting_scope}_qoq_{g.prev_1q_period}_{reporting_period}"
                delta_str = (
                    f"{val_1q:+.2f} pp"
                    if is_pp
                    else f"{val_1q:+.2f}% ({g.qoq_abs_change:+.2f})"
                )
                caveats = list(g.limitations)
                if metric_id == "market_share" and any(d.code == "STRUCTURAL_BREAK_CAVEAT" for d in g.diagnostics):
                    caveats.append("Includes TRAI structural break caveat across Dec-2025 M2M consolidation.")
                _add_item(
                    MaterialChangeItem(
                        change_id=cid,
                        metric_id=metric_id,
                        metric_name=_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id),
                        company_id=g.company_id,
                        company_name=_COMPANY_NAMES.get(g.company_id, g.company_id.title()),
                        reporting_scope=g.reporting_scope,
                        scope_group=g.scope_group,
                        current_period=reporting_period,
                        comparison_period=g.prev_1q_period,
                        comparison_kind="qoq",
                        current_value=g.value,
                        previous_value=g.prev_1q_value,
                        abs_delta=g.qoq_abs_change,
                        pct_delta=g.qoq_pct,
                        pp_delta=g.qoq_pp_change,
                        unit=g.unit,
                        direction=direction,
                        threshold_applied=f"|{basis_1q}| >= {rule_1q.medium_threshold}{rule_1q.unit_label} (high >= {rule_1q.high_threshold}{rule_1q.unit_label})",
                        priority_score=score,
                        severity=sev,
                        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                        formula=g.formula,
                        summary=(
                            f"{_COMPANY_NAMES.get(g.company_id, g.company_id)} ({g.reporting_scope}) "
                            f"{_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id)} shifted {delta_str} QoQ "
                            f"from {g.prev_1q_period} ({g.prev_1q_value:.2f}) to {reporting_period} ({g.value:.2f})."
                        ),
                        sources=to_report_source_refs(g.sources),
                        caveats=caveats,
                    )
                )

            # YoY check
            rule_4q = rules.get((metric_id, basis_4q))
            val_4q = g.yoy_pp_change if is_pp else g.yoy_pct
            if rule_4q and val_4q is not None and g.prev_4q_period and abs(val_4q) >= rule_4q.medium_threshold:
                sev, score = _score_magnitude(abs(val_4q), rule_4q.medium_threshold, rule_4q.high_threshold)
                direction = "up" if val_4q > 0 else ("down" if val_4q < 0 else "flat")
                cid = f"mat_{metric_id}_{g.company_id}_{g.reporting_scope}_yoy_{g.prev_4q_period}_{reporting_period}"
                delta_str = (
                    f"{val_4q:+.2f} pp"
                    if is_pp
                    else f"{val_4q:+.2f}% ({g.yoy_abs_change:+.2f})"
                )
                caveats = list(g.limitations)
                if metric_id == "market_share" and any(d.code == "STRUCTURAL_BREAK_CAVEAT" for d in g.diagnostics):
                    caveats.append("YoY TRAI span crosses Dec-2025 Airtel M2M consolidation shift (+71.72M).")
                _add_item(
                    MaterialChangeItem(
                        change_id=cid,
                        metric_id=metric_id,
                        metric_name=_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id),
                        company_id=g.company_id,
                        company_name=_COMPANY_NAMES.get(g.company_id, g.company_id.title()),
                        reporting_scope=g.reporting_scope,
                        scope_group=g.scope_group,
                        current_period=reporting_period,
                        comparison_period=g.prev_4q_period,
                        comparison_kind="yoy",
                        current_value=g.value,
                        previous_value=g.prev_4q_value,
                        abs_delta=g.yoy_abs_change,
                        pct_delta=g.yoy_pct,
                        pp_delta=g.yoy_pp_change,
                        unit=g.unit,
                        direction=direction,
                        threshold_applied=f"|{basis_4q}| >= {rule_4q.medium_threshold}{rule_4q.unit_label} (high >= {rule_4q.high_threshold}{rule_4q.unit_label})",
                        priority_score=round(min(99.0, score + 3.0), 1),
                        severity=sev,
                        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                        formula=g.formula,
                        summary=(
                            f"{_COMPANY_NAMES.get(g.company_id, g.company_id)} ({g.reporting_scope}) "
                            f"{_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id)} shifted {delta_str} YoY "
                            f"from {g.prev_4q_period} ({g.prev_4q_value:.2f}) to {reporting_period} ({g.value:.2f})."
                        ),
                        sources=to_report_source_refs(g.sources),
                        caveats=caveats,
                    )
                )

    # 2. Explicit custom comparison_period delta if different from 1Q/4Q already evaluated
    if comparison_period and period_order:
        gap = period_order.get(reporting_period, 0) - period_order.get(comparison_period, 0)
        if gap not in (1, 4) and gap > 0:
            for metric_id in metrics:
                if metric_id == "capex":
                    continue
                target_scope = "trai_regulatory_wireless" if metric_id == "market_share" else scope_group
                for comp_id in company_ids:
                    res = compute_period_change(
                        company_id=comp_id,
                        metric_id=metric_id,
                        start_period_id=comparison_period,
                        end_period_id=reporting_period,
                        scope_group=target_scope,
                        db=db,
                        industry_id=industry_id,
                        raise_on_incompatible=False,
                    )
                    if res.status != "ok" or res.value_a is None or res.value_b is None:
                        continue
                    is_pp = res.unit == "PERCENT"
                    basis = "yoy_pp" if is_pp else "yoy_pct"
                    rule = rules.get((metric_id, basis))
                    val = res.pp_change if is_pp else res.pct_change
                    if rule and val is not None and abs(val) >= rule.medium_threshold:
                        sev, score = _score_magnitude(abs(val), rule.medium_threshold, rule.high_threshold)
                        cid = f"mat_{metric_id}_{comp_id}_{res.reporting_scope}_span_{comparison_period}_{reporting_period}"
                        _add_item(
                            MaterialChangeItem(
                                change_id=cid,
                                metric_id=metric_id,
                                metric_name=_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id),
                                company_id=comp_id,
                                company_name=_COMPANY_NAMES.get(comp_id, comp_id.title()),
                                reporting_scope=res.reporting_scope,
                                scope_group=res.scope_group,
                                current_period=reporting_period,
                                comparison_period=comparison_period,
                                comparison_kind="yoy" if gap >= 4 else "qoq",
                                current_value=res.value_b,
                                previous_value=res.value_a,
                                abs_delta=res.abs_change,
                                pct_delta=res.pct_change,
                                pp_delta=res.pp_change,
                                unit=res.unit,
                                direction="up" if val > 0 else ("down" if val < 0 else "flat"),
                                threshold_applied=f"Multi-period span ({gap}Q) vs {rule.medium_threshold}{rule.unit_label}",
                                priority_score=score,
                                severity=sev,
                                statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                                formula=res.formula,
                                summary=(
                                    f"{_COMPANY_NAMES.get(comp_id, comp_id)} ({res.reporting_scope}) "
                                    f"{_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id)} changed "
                                    f"{f'{val:+.2f} pp' if is_pp else f'{val:+.2f}%'} over {comparison_period} -> {reporting_period} "
                                    f"({res.value_a:.2f} -> {res.value_b:.2f})."
                                ),
                                sources=to_report_source_refs(res.sources),
                                caveats=list(res.limitations),
                            )
                        )

    # 3. CAPEX intensity shifts across comparable quarters
    if "capex" in metrics and scope_group != "trai_regulatory_wireless":
        capex_items = analyze_capex_intensity(
            scope_group=scope_group,
            company_id=company_ids,
            db=db,
        )
        by_comp_scope: dict[tuple[str, str], dict[str, Any]] = {}
        for item in capex_items:
            if item.status == "ok" and isinstance(item.value, dict):
                by_comp_scope.setdefault((str(item.value["company_id"]), item.reporting_scope), {})[item.period] = item
        if comparison_period:
            rule_cap = rules.get(("capex_intensity", "qoq_pp"))
            for (comp_id, r_scope), pmap in sorted(by_comp_scope.items()):
                curr_c = pmap.get(reporting_period)
                prev_c = pmap.get(comparison_period)
                if curr_c and prev_c and rule_cap:
                    curr_pct = float(curr_c.value["capex_intensity_pct"])
                    prev_pct = float(prev_c.value["capex_intensity_pct"])
                    diff_pp = round(curr_pct - prev_pct, 2)
                    if abs(diff_pp) >= rule_cap.medium_threshold:
                        sev, score = _score_magnitude(abs(diff_pp), rule_cap.medium_threshold, rule_cap.high_threshold)
                        cid = f"mat_capex_int_{comp_id}_{r_scope}_{comparison_period}_{reporting_period}"
                        _add_item(
                            MaterialChangeItem(
                                change_id=cid,
                                metric_id="capex_intensity",
                                metric_name="CAPEX Intensity (% Revenue)",
                                company_id=comp_id,
                                company_name=_COMPANY_NAMES.get(comp_id, comp_id.title()),
                                reporting_scope=r_scope,
                                scope_group=curr_c.scope_group,
                                current_period=reporting_period,
                                comparison_period=comparison_period,
                                comparison_kind="qoq",
                                current_value=curr_pct,
                                previous_value=prev_pct,
                                abs_delta=diff_pp,
                                pct_delta=None,
                                pp_delta=diff_pp,
                                unit="PERCENT",
                                direction="up" if diff_pp > 0 else "down",
                                threshold_applied=f"|capex_intensity_pp| >= {rule_cap.medium_threshold:.2f} pp",
                                priority_score=score,
                                severity=sev,
                                statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                                formula=curr_c.formula,
                                summary=(
                                    f"{_COMPANY_NAMES.get(comp_id, comp_id)} ({r_scope}) CAPEX intensity shifted "
                                    f"{diff_pp:+.2f} pp from {comparison_period} ({prev_pct:.2f}%) to {reporting_period} ({curr_pct:.2f}%)."
                                ),
                                sources=to_report_source_refs([*prev_c.sources, *curr_c.sources]),
                                caveats=[
                                    "Telecom capex reflects network delivery phasing; missing quarters (e.g., Vi 2026-Q2) are not interpolated."
                                ],
                            )
                        )

    # 4. Competitive ranking shifts across comparable peer metrics
    rank_candidates = (
        ("net_interest_margin", "deposits", "advances", "gross_npa_ratio", "cost_to_income_ratio", "crar")
        if industry_id == "banking"
        else ("revenue", "ebitda_margin", "arpu", "subscribers")
    )
    if comparison_period and len(company_ids) >= 2:
        for metric_id in [m for m in rank_candidates if m in metrics]:
            target_scope = scope_group
            higher_ok = metric_id not in {"gross_npa_ratio", "net_npa_ratio", "cost_to_income_ratio", "credit_to_deposit_ratio"}
            curr_ranks = compute_peer_ranking(
                metric_id=metric_id,
                period_id=reporting_period,
                scope_group=target_scope,
                company_id=company_ids,
                higher_is_better=higher_ok,
                db=db,
                industry_id=industry_id,
                raise_on_incompatible=False,
            )
            prev_ranks = compute_peer_ranking(
                metric_id=metric_id,
                period_id=comparison_period,
                scope_group=target_scope,
                company_id=company_ids,
                higher_is_better=higher_ok,
                db=db,
                industry_id=industry_id,
                raise_on_incompatible=False,
            )
            if curr_ranks and prev_ranks:
                prev_map = {r.company_id: r for r in prev_ranks}
                for r in curr_ranks:
                    pr = prev_map.get(r.company_id)
                    if pr is None:
                        continue
                    rank_delta = int(pr.rank) - int(r.rank)
                    if abs(rank_delta) >= 1:
                        cid = f"mat_rank_{metric_id}_{r.company_id}_{comparison_period}_{reporting_period}"
                        _add_item(
                            MaterialChangeItem(
                                change_id=cid,
                                metric_id=metric_id,
                                metric_name=f"{_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id)} Peer Rank",
                                company_id=r.company_id,
                                company_name=r.company_name,
                                reporting_scope=r.reporting_scope,
                                scope_group=r.scope_group,
                                current_period=reporting_period,
                                comparison_period=comparison_period,
                                comparison_kind="rank_shift",
                                current_value=float(r.rank),
                                previous_value=float(pr.rank),
                                abs_delta=float(rank_delta),
                                pct_delta=None,
                                pp_delta=None,
                                unit="RANK",
                                direction="shift",
                                threshold_applied="|rank_shift| >= 1",
                                priority_score=76.0 if abs(rank_delta) >= 1 else 55.0,
                                severity="high" if int(r.rank) == 1 else "medium",
                                statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                                formula="rank_shift = rank_{t-1} - rank_t within identical scope_group",
                                summary=(
                                    f"{r.company_name} moved from peer rank #{int(pr.rank)} ({comparison_period}) to "
                                    f"#{int(r.rank)} ({reporting_period}) on {_METRIC_FRIENDLY_NAMES.get(metric_id, metric_id)}."
                                ),
                                sources=to_report_source_refs([*pr.sources, *r.sources]),
                                caveats=[
                                    f"Computed strictly within comparable scope_group='{r.scope_group}' over {r.peer_count} valid peers."
                                ],
                            )
                        )

    # 5. New or unresolved data quality issues (quarantined rows or disclosure gaps in reporting_period)
    audit_df = query_observation_audit(
        db=db,
        industry_id=industry_id,
        company_id=company_ids,
        period_id=reporting_period,
    )
    if not audit_df.empty:
        q_df = audit_df[audit_df["validation_status"] == "quarantined"]
        if not q_df.empty:
            by_scope_metric = q_df.groupby(["reporting_scope", "metric_id"], dropna=False)
            for (r_scope, m_id), grp in by_scope_metric:
                comps = sorted(grp["company_id"].astype(str).unique().tolist())
                reasons = [
                    str(r)
                    for r in grp["review_reason"].dropna().astype(str).unique().tolist()
                    if r.strip()
                ]
                cid = f"mat_dq_quarantine_{m_id}_{r_scope}_{reporting_period}"
                _add_item(
                    MaterialChangeItem(
                        change_id=cid,
                        metric_id="data_quality",
                        metric_name=f"Quarantined {_METRIC_FRIENDLY_NAMES.get(str(m_id), str(m_id))}",
                        company_id=",".join(comps),
                        company_name=", ".join(_COMPANY_NAMES.get(c, c) for c in comps),
                        reporting_scope=str(r_scope),
                        scope_group=str(grp["scope_group"].iloc[0]),
                        current_period=reporting_period,
                        comparison_period=comparison_period or reporting_period,
                        comparison_kind="data_quality",
                        current_value=float(len(grp)),
                        previous_value=None,
                        abs_delta=float(len(grp)),
                        pct_delta=None,
                        pp_delta=None,
                        unit="QUARANTINED_RECORDS",
                        direction="alert",
                        threshold_applied="quarantined_records >= 1 in reporting_period",
                        priority_score=86.0 if str(m_id) == "market_share" else 72.0,
                        severity="high" if str(m_id) == "market_share" else "medium",
                        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                        formula="COUNT(*) WHERE validation_status = 'quarantined'",
                        summary=(
                            f"{len(grp)} {m_id} observation(s) in {reporting_period} ({', '.join(comps)} / {r_scope}) "
                            f"are quarantined: {reasons[0] if reasons else 'Provisional or structural break pending review.'}"
                        ),
                        sources=to_report_source_refs(source_refs_from_df(grp)),
                        caveats=reasons or ["Excluded from default analytical rankings and HHI aggregations."],
                    )
                )

        # Also check `unknown_not_disclosed` gaps appearing in comparison or reporting period for target metrics
        gap_periods = [reporting_period] + ([comparison_period] if comparison_period else [])
        gap_audit = query_observation_audit(
            db=db,
            industry_id=industry_id,
            company_id=company_ids,
            period_id=gap_periods,
            scope_group=scope_group,
        )
        if not gap_audit.empty:
            unk_df = gap_audit[
                (gap_audit["validation_status"] == "missing")
                & (gap_audit["null_reason_type"] == "unknown_not_disclosed")
                & (gap_audit["metric_id"].isin(metrics))
            ]
            for _, row in unk_df.iterrows():
                comp = str(row["company_id"])
                m_id = str(row["metric_id"])
                pid = str(row["period_id"])
                r_scope = str(row["reporting_scope"])
                cid = f"mat_dq_gap_{m_id}_{comp}_{r_scope}_{pid}"
                reason = (
                    str(row["review_reason"])
                    if pd.notna(row.get("review_reason")) and str(row["review_reason"]).strip()
                    else f"{m_id} was not disclosed in {pid}."
                )
                _add_item(
                    MaterialChangeItem(
                        change_id=cid,
                        metric_id="data_quality",
                        metric_name=f"Disclosure Gap ({_METRIC_FRIENDLY_NAMES.get(m_id, m_id)})",
                        company_id=comp,
                        company_name=_COMPANY_NAMES.get(comp, comp),
                        reporting_scope=r_scope,
                        scope_group=str(row["scope_group"]),
                        current_period=pid,
                        comparison_period=comparison_period or pid,
                        comparison_kind="data_quality",
                        current_value=None,
                        previous_value=None,
                        abs_delta=None,
                        pct_delta=None,
                        pp_delta=None,
                        unit="MISSING_OBSERVATION",
                        direction="alert",
                        threshold_applied="unknown_not_disclosed gap present",
                        priority_score=58.0,
                        severity="medium",
                        statistical_note=STATISTICAL_VS_MATERIALITY_NOTE,
                        formula="validation_status = 'missing' AND null_reason_type = 'unknown_not_disclosed'",
                        summary=f"Disclosure gap preserved as NULL for {_COMPANY_NAMES.get(comp, comp)} {m_id} in {pid} ({r_scope}): {reason}",
                        sources=[],
                        caveats=["Preserved explicitly as NULL; never forward-filled or zero-imputed."],
                    )
                )

    result = list(items.values())
    result.sort(key=lambda it: (-it.priority_score, it.change_id))
    return result
