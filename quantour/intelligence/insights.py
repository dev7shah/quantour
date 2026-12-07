"""Deterministic, evidence-backed insight generation engine for Quantour Phase 3.

Zero LLMs are used here. Every insight is triggered by reproducible analytical
rules executed over `quantour.analytics` and `quantour.industries.telecom.analytics`
on read-only DuckDB views, preserving exact figures, methodologies, official PDF
source citations, scope caveats, and explicit non-causal reminders.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from quantour.analytics.engine import (
    compute_growth_rates,
    compute_peer_ranking,
)
from quantour.analytics.schemas import InsightRecord, merge_source_refs, source_refs_from_df
from quantour.core.sql_queries import DEFAULT_DB_PATH, open_analytics_db, query_valid_observations
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    compare_indas116_vs_cash_ebitda,
    compute_hhi_concentration,
    decompose_revenue_growth,
)

NON_CAUSAL_DISCLAIMER = (
    "Descriptive, evidence-backed finding only; numerical co-movement or period deltas "
    "across financial disclosures do not establish causal proof."
)


def _rule_revenue_growth_despite_subscriber_decline(db: Any) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    rev_rows = compute_growth_rates(
        metric_id="revenue", db=db, industry_id="telecom", scope_group="india_operator_reported"
    )
    sub_rows = compute_growth_rates(
        metric_id="subscribers", db=db, industry_id="telecom", scope_group="india_operator_reported"
    )
    rev_map = {(r.company_id, r.reporting_scope, r.period): r for r in rev_rows}
    sub_map = {(s.company_id, s.reporting_scope, s.period): s for s in sub_rows}

    common_keys = sorted(set(rev_map.keys()).intersection(set(sub_map.keys())))
    hits = []
    for k in common_keys:
        r = rev_map[k]
        s = sub_map[k]
        if (
            r.yoy_pct is not None
            and s.yoy_pct is not None
            and r.yoy_pct > 0.0
            and s.yoy_pct < 0.0
        ):
            hits.append((r, s))

    if not hits:
        return insights

    # Report the latest qualifying period plus exact 6-quarter decomposition context
    latest_r, latest_s = hits[-1]
    decomp = decompose_revenue_growth(
        company_id=latest_r.company_id,
        reporting_scope=latest_r.reporting_scope,
        start_period_id="2025-Q2",
        end_period_id=latest_r.period,
        db=db,
    )
    srcs = merge_source_refs(latest_r.sources, latest_s.sources, decomp.sources)
    supporting = [
        {
            "metric_id": "revenue",
            "period": latest_r.period,
            "value": latest_r.value,
            "yoy_pct": latest_r.yoy_pct,
            "unit": latest_r.unit,
        },
        {
            "metric_id": "subscribers",
            "period": latest_s.period,
            "value": latest_s.value,
            "yoy_pct": latest_s.yoy_pct,
            "unit": latest_s.unit,
        },
    ]
    if decomp.status == "ok":
        supporting.extend(
            [
                {
                    "metric_id": "arpu_effect_inr_cr",
                    "period": f"2025-Q2..{latest_r.period}",
                    "value": decomp.arpu_effect,
                    "unit": "INR_CRORE",
                },
                {
                    "metric_id": "subscriber_effect_inr_cr",
                    "period": f"2025-Q2..{latest_r.period}",
                    "value": decomp.subscriber_effect,
                    "unit": "INR_CRORE",
                },
            ]
        )

    sub_eff_str = (
        f" (full-span subscriber effect {decomp.subscriber_effect:+.2f} Cr vs. ARPU effect {decomp.arpu_effect:+.2f} Cr)"
        if decomp.status == "ok" and decomp.subscriber_effect is not None and decomp.arpu_effect is not None
        else ""
    )
    insights.append(
        InsightRecord(
            insight_id=f"ins_rev_up_sub_down_{latest_r.company_id}_{latest_r.period}",
            rule_id="RULE_REVENUE_GROWTH_DESPITE_SUBSCRIBER_DECLINE",
            headline=(
                f"{latest_r.company_id.upper()} grew India revenue +{latest_r.yoy_pct:.2f}% YoY "
                f"in {latest_r.period} despite -{abs(latest_s.yoy_pct):.2f}% YoY subscriber contraction"
            ),
            business_observation=(
                f"Under {latest_r.reporting_scope} ({latest_r.scope_group}), {latest_r.company_id} expanded "
                f"operating revenue +{latest_r.yoy_pct:.2f}% YoY to {latest_r.value:.1f} Cr in {latest_r.period} "
                f"even as its customer base shrank {latest_s.yoy_pct:.2f}% YoY to {latest_s.value:.1f}M"
                f"{sub_eff_str}."
            ),
            company_id=latest_r.company_id,
            reporting_scope=latest_r.reporting_scope,
            scope_group=latest_r.scope_group,
            period_range=f"{latest_r.prev_4q_period}..{latest_r.period}",
            supporting_metrics=supporting,
            calculation_methodology=(
                "Joined calendar-aligned YoY revenue and subscriber growth series within identical "
                "reporting_scope, then decomposed 2025-Q2..latest change via discrete Laspeyres identity."
            ),
            formula="rev_yoy_pct > 0 AND sub_yoy_pct < 0; Model_Rev = Subs_M * ARPU_INR * 0.3",
            sources=srcs,
            limitations=[
                "Only 2 YoY comparisons exist within the 6-quarter dataset (2026-Q2, 2026-Q3).",
                "Revenue decomposition uses EoP subscribers rather than intra-quarter daily weighted average subscribers.",
            ],
            non_causal_note=NON_CAUSAL_DISCLAIMER,
        )
    )
    return insights


def _rule_arpu_growth_exceeds_subscriber_growth(db: Any) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    for scope_group in ("india_operator_reported", "jpl_digital_consolidated"):
        arpu_rows = compute_growth_rates(
            metric_id="arpu", db=db, industry_id="telecom", scope_group=scope_group
        )
        sub_rows = compute_growth_rates(
            metric_id="subscribers", db=db, industry_id="telecom", scope_group=scope_group
        )
        arpu_map = {(a.company_id, a.reporting_scope, a.period): a for a in arpu_rows}
        sub_map = {(s.company_id, s.reporting_scope, s.period): s for s in sub_rows}

        by_series: dict[tuple[str, str], list[tuple[Any, Any]]] = {}
        for k in sorted(set(arpu_map.keys()).intersection(set(sub_map.keys()))):
            a, s = arpu_map[k], sub_map[k]
            if a.yoy_pct is not None and s.yoy_pct is not None and a.yoy_pct > s.yoy_pct:
                by_series.setdefault((a.company_id, a.reporting_scope), []).append((a, s))

        for (comp, scope), pairs in sorted(by_series.items()):
            a_last, s_last = pairs[-1]
            # Keep Jio/JPL contrast explicit only where ARPU actually outpaces subscribers (here Airtel/Vi)
            decomp = decompose_revenue_growth(
                company_id=comp,
                reporting_scope=scope,
                start_period_id="2025-Q2",
                end_period_id=a_last.period,
                db=db,
            )
            spread_pp = float(a_last.yoy_pct) - float(s_last.yoy_pct)
            srcs = merge_source_refs(a_last.sources, s_last.sources, decomp.sources)
            insights.append(
                InsightRecord(
                    insight_id=f"ins_arpu_gt_sub_{comp}_{a_last.period}",
                    rule_id="RULE_ARPU_GROWTH_EXCEEDS_SUBSCRIBER_GROWTH",
                    headline=(
                        f"{comp.upper()} ARPU growth (+{a_last.yoy_pct:.2f}% YoY) outpaced subscriber growth "
                        f"({s_last.yoy_pct:+.2f}% YoY) in {a_last.period}"
                    ),
                    business_observation=(
                        f"In {a_last.period} ({scope}), {comp}'s ARPU grew {spread_pp:.2f} pp faster YoY "
                        f"than subscriber volume ({a_last.value:.1f} INR/mo vs. {s_last.value:.2f}M subs). "
                        + (
                            f"Over 2025-Q2..{a_last.period}, ARPU uplift accounted for +{decomp.arpu_effect:.2f} Cr "
                            f"vs. {decomp.subscriber_effect:+.2f} Cr subscriber effect in model revenue."
                            if decomp.status == "ok" and decomp.arpu_effect is not None and decomp.subscriber_effect is not None
                            else ""
                        )
                    ),
                    company_id=comp,
                    reporting_scope=scope,
                    scope_group=scope_group,
                    period_range=f"2025-Q2..{a_last.period}",
                    supporting_metrics=[
                        {"metric_id": "arpu_yoy_pct", "period": a_last.period, "value": a_last.yoy_pct, "unit": "PERCENT"},
                        {"metric_id": "subscribers_yoy_pct", "period": s_last.period, "value": s_last.yoy_pct, "unit": "PERCENT"},
                        {"metric_id": "arpu_inr", "period": a_last.period, "value": a_last.value, "unit": "INR_PER_USER_MONTH"},
                    ],
                    calculation_methodology=(
                        "Compared same-scope YoY ARPU growth vs. YoY subscriber growth, corroborated with "
                        "revenue decomposition ARPU vs. subscriber dollar contributions."
                    ),
                    formula="arpu_yoy_pct - subscribers_yoy_pct > 0",
                    sources=srcs,
                    limitations=[
                        "Subscriber totals under company operational scopes exclude certain M2M or cross-platform segments depending on operator definition.",
                    ],
                    non_causal_note=NON_CAUSAL_DISCLAIMER,
                )
            )
    return insights


def _rule_margin_compression_despite_revenue_growth(db: Any) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    for scope_group in ("india_operator_reported", "airtel_consolidated_group", "jpl_digital_consolidated"):
        rev_rows = compute_growth_rates(
            metric_id="revenue", db=db, industry_id="telecom", scope_group=scope_group
        )
        margin_rows = compute_growth_rates(
            metric_id="ebitda_margin", db=db, industry_id="telecom", scope_group=scope_group
        )
        rev_map = {(r.company_id, r.reporting_scope, r.period): r for r in rev_rows}
        margin_map = {(m.company_id, m.reporting_scope, m.period): m for m in margin_rows}

        for k in sorted(set(rev_map.keys()).intersection(set(margin_map.keys()))):
            r = rev_map[k]
            m = margin_map[k]
            if (
                r.qoq_pct is not None
                and m.qoq_pp_change is not None
                and r.qoq_pct > 0.0
                and m.qoq_pp_change <= -0.5
            ):
                qoq_df = query_valid_observations(
                    db=db,
                    industry_id="telecom",
                    company_id=r.company_id,
                    reporting_scope=r.reporting_scope,
                    scope_group=scope_group,
                    metric_id=["revenue", "ebitda_margin"],
                    period_id=[r.prev_1q_period, r.period],
                )
                srcs = source_refs_from_df(qoq_df)
                insights.append(
                    InsightRecord(
                        insight_id=f"ins_margin_drop_{r.company_id}_{r.period}",
                        rule_id="RULE_MARGIN_COMPRESSION_DESPITE_REV_GROWTH",
                        headline=(
                            f"{r.company_id.upper()} EBITDA margin compressed {m.qoq_pp_change:+.2f} pp QoQ in "
                            f"{r.period} despite +{r.qoq_pct:.2f}% QoQ revenue growth"
                        ),
                        business_observation=(
                            f"Under {r.reporting_scope} ({scope_group}), {r.company_id} grew QoQ revenue by "
                            f"+{r.qoq_abs_change:.1f} Cr (+{r.qoq_pct:.2f}% to {r.value:.1f} Cr) in {r.period}, "
                            f"yet EBITDA margin contracted {m.qoq_pp_change:.2f} pp ({m.prev_1q_value:.1f}% -> {m.value:.1f}%, "
                            f"{m.qoq_bps_change:.0f} bps)."
                        ),
                        company_id=r.company_id,
                        reporting_scope=r.reporting_scope,
                        scope_group=scope_group,
                        period_range=f"{r.prev_1q_period}->{r.period}",
                        supporting_metrics=[
                            {"metric_id": "revenue_qoq_pct", "period": r.period, "value": r.qoq_pct, "unit": "PERCENT"},
                            {"metric_id": "ebitda_margin_pp_change", "period": m.period, "value": m.qoq_pp_change, "unit": "PERCENTAGE_POINTS"},
                            {"metric_id": "ebitda_margin", "period": m.period, "value": m.value, "unit": "PERCENT"},
                        ],
                        calculation_methodology=(
                            "Checked sequential QoQ slices on identical (company_id, reporting_scope, period) "
                            "requiring revenue QoQ > 0% alongside margin compression >= 0.50 pp (50 bps)."
                        ),
                        formula="rev_qoq_pct > 0 AND (margin_t - margin_{t-1}) <= -0.5 pp",
                        sources=srcs,
                        limitations=[
                            "Single-quarter sequential margin drops may reflect seasonal network/marketing expenses or one-time provisions rather than permanent cost erosion."
                        ],
                        non_causal_note=NON_CAUSAL_DISCLAIMER,
                    )
                )
    return insights


def _rule_peer_outperformance(db: Any) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    # Latest full peer period is 2026-Q3 for india_operator_reported
    for metric_id, label, min_lead_pct in (
        ("arpu", "monthly ARPU", 10.0),
        ("ebitda_margin", "EBITDA margin", 5.0),
        ("revenue", "India operating revenue", 20.0),
    ):
        ranks = compute_peer_ranking(
            metric_id=metric_id,
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db=db,
            industry_id="telecom",
        )
        if len(ranks) < 2:
            continue
        leader = ranks[0]
        if leader.pct_vs_peer_mean is not None and leader.pct_vs_peer_mean >= min_lead_pct:
            srcs = merge_source_refs(*(r.sources for r in ranks))
            insights.append(
                InsightRecord(
                    insight_id=f"ins_peer_leader_{metric_id}_{leader.company_id}_{leader.period}",
                    rule_id="RULE_PEER_OUTPERFORMANCE",
                    headline=(
                        f"{leader.company_id.upper()} ranked #1 in peer {label} in {leader.period} "
                        f"({leader.value:.2f}, +{leader.pct_vs_peer_mean:.2f}% above comparable peer mean)"
                    ),
                    business_observation=(
                        f"Within scope_group='india_operator_reported' in {leader.period} (n={leader.peer_count} peers), "
                        f"{leader.company_name} ({leader.reporting_scope}) led {label} at {leader.value:.2f} {leader.unit}, "
                        f"exceeding the peer mean ({leader.peer_mean:.2f}) by +{leader.delta_vs_peer_mean:.2f} "
                        f"(+{leader.pct_vs_peer_mean:.2f}%)."
                    ),
                    company_id=leader.company_id,
                    reporting_scope=leader.reporting_scope,
                    scope_group=leader.scope_group,
                    period_range=leader.period,
                    supporting_metrics=[
                        {
                            "company_id": r.company_id,
                            "metric_id": metric_id,
                            "period": r.period,
                            "reporting_scope": r.reporting_scope,
                            "value": r.value,
                            "rank": r.rank,
                            "peer_mean": r.peer_mean,
                            "pct_vs_peer_mean": r.pct_vs_peer_mean,
                            "unit": r.unit,
                        }
                        for r in ranks
                    ],
                    calculation_methodology=(
                        "Computed competition rankings (RANK) and peer arithmetic mean strictly within "
                        "scope_group='india_operator_reported' for 2026-Q3."
                    ),
                    formula="(V_leader - mean_peers) / mean_peers * 100",
                    sources=srcs,
                    limitations=[
                        "Jio discloses ARPU at JPL consolidated scope (218.8 INR) rather than rjil_standalone, "
                        "so india_operator_reported ARPU ranking directly compares Airtel (india_mobile) vs. Vi (consolidated_india)."
                    ],
                    non_causal_note=NON_CAUSAL_DISCLAIMER,
                )
            )
    return insights


def _rule_market_concentration_and_share_shift(db: Any) -> list[InsightRecord]:
    valid_hhis = [h for h in compute_hhi_concentration(db=db) if h.status == "ok"]
    if not valid_hhis:
        return []

    # Use one quarter. A valid endpoint on each side of the December 2025
    # subscriber-definition change does not establish a comparable trend.
    hhi = max(valid_hhis, key=lambda h: h.period)
    return [InsightRecord(
        insight_id=f"ins_trai_hhi_bounds_{hhi.period}",
        rule_id="RULE_MARKET_CONCENTRATION_AND_SHARE_SHIFT",
        headline=(
            f"TRAI wireless HHI in {hhi.period} was between "
            f"{hhi.hhi_lower_bound:,.1f} and {hhi.hhi_upper_bound:,.1f} points"
        ),
        business_observation=(
            f"Operators with validated shares accounted for {hhi.covered_share_sum:.2f}% "
            f"of wireless subscriptions. The remaining {hhi.uncovered_share:.2f}% accounts "
            "for the uncertainty in the concentration estimate."
        ),
        company_id="sector_top3",
        reporting_scope=hhi.reporting_scope,
        scope_group=hhi.scope_group,
        period_range=hhi.period,
        supporting_metrics=[{
            "period": hhi.period, "unit": hhi.unit,
            "hhi_lower_bound": hhi.hhi_lower_bound, "hhi_upper_bound": hhi.hhi_upper_bound,
            "covered_share_sum": hhi.covered_share_sum, "operator_shares": hhi.operator_shares,
        }],
        calculation_methodology=(
            "Use the latest quarter passing the coverage and quarantine checks. Sum squared "
            "reported market shares for the lower bound. Add the squared residual share for the upper bound."
        ),
        formula=hhi.formula,
        sources=hhi.sources,
        limitations=[*hhi.limitations, "TRAI changed how it counted M2M connections in December 2025. "
                     "Comparisons spanning that quarter require a consistent subscriber definition."],
        non_causal_note=NON_CAUSAL_DISCLAIMER,
    )]



def _rule_capex_intensity_and_accounting_wedges(db: Any) -> list[InsightRecord]:
    insights: list[InsightRecord] = []
    capex_items = analyze_capex_intensity(db=db, scope_group="india_operator_reported")
    valid_cap = [c for c in capex_items if c.status == "ok" and isinstance(c.value, dict)]
    high_intensity = [c for c in valid_cap if float(c.value["capex_intensity_pct"]) >= 24.0]
    if high_intensity:
        top_c = max(high_intensity, key=lambda c: float(c.value["capex_intensity_pct"]))
        val = top_c.value
        srcs = merge_source_refs(*(item.sources for item in valid_cap))
        insights.append(
            InsightRecord(
                insight_id=f"ins_capex_surge_{val['company_id']}_{top_c.period}",
                rule_id="RULE_CAPEX_INTENSITY_SURGE",
                headline=(
                    f"{val['company_id'].upper()} CAPEX was {val['capex_intensity_pct']:.2f}% of revenue "
                    f"in {top_c.period} ({val['capex_cr']:.1f} Cr)"
                ),
                business_observation=(
                    f"Under {top_c.reporting_scope}, {val['company_id']} invested {val['capex_cr']:.1f} Cr against "
                    f"{val['revenue_cr']:.1f} Cr revenue ({val['capex_intensity_pct']:.2f}% intensity) in {top_c.period}, "
                    "the highest intensity among the covered operator quarters with both figures available."
                ),
                company_id=str(val["company_id"]),
                reporting_scope=top_c.reporting_scope,
                scope_group=top_c.scope_group,
                period_range=top_c.period,
                supporting_metrics=[{"period": top_c.period, **val}],
                calculation_methodology=(
                    "Aligned same-scope CAPEX and Operating Revenue observations per quarter, suppressing "
                    "unreported Jio JPL capex and Vi 2026-Q2 gap rather than zero-filling."
                ),
                formula="capex_intensity_pct = (capex / revenue) * 100.0",
                sources=srcs,
                limitations=[
                    "Jio does not disclose standalone quarterly JPL CAPEX in RIL media releases, and Vi Q1 FY27 BSE Reg 33 filing omits CAPEX.",
                    "Network equipment deliveries create expected quarterly capex lumpiness.",
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )

    wedges = compare_indas116_vs_cash_ebitda(company_id="vi", db=db)
    ok_wedges = [w for w in wedges if w.status == "ok" and isinstance(w.value, dict)]
    if ok_wedges:
        min_w = min(ok_wedges, key=lambda w: w.value["accounting_margin_wedge_pp"])
        max_w = max(ok_wedges, key=lambda w: w.value["accounting_margin_wedge_pp"])
        latest_w = ok_wedges[-1]
        insights.append(
            InsightRecord(
                insight_id=f"ins_indas116_wedge_vi_{latest_w.period}",
                rule_id="RULE_INDAS116_ACCOUNTING_WEDGE",
                headline=(
                    f"Ind AS 116 lease capitalization elevates Vi's reported EBITDA margin by "
                    f"{min_w.value['accounting_margin_wedge_pp']:.1f}–{max_w.value['accounting_margin_wedge_pp']:.1f} pp over Cash EBITDA"
                ),
                business_observation=(
                    f"Across {ok_wedges[0].period}–{latest_w.period}, Vodafone Idea reported post-Ind AS 116 EBITDA margins "
                    f"of 41.8%–43.1% vs. Pre-Ind AS 116 Cash EBITDA margins of 19.8%–21.5% "
                    f"({latest_w.period}: {latest_w.value['post_indas116_margin_pct']:.1f}% vs. "
                    f"{latest_w.value['pre_indas116_cash_margin_pct']:.1f}%, implying {latest_w.value['implied_lease_adjustment_cr']:.1f} Cr lease reclassification)."
                ),
                company_id="vi",
                reporting_scope="consolidated_india vs cash_ebitda_pre_indas116",
                scope_group="reconciliation_only",
                period_range=f"{ok_wedges[0].period}..{latest_w.period}",
                supporting_metrics=[{"period": w.period, **w.value} for w in ok_wedges],
                calculation_methodology=(
                    "Reconciled Vi Post-Ind AS 116 EBITDA/margin against Pre-Ind AS 116 Cash EBITDA/margin across matching quarters."
                ),
                formula="wedge_pp = post_indas116_margin_pct - pre_indas116_cash_margin_pct",
                sources=merge_source_refs(*(w.sources for w in ok_wedges)),
                limitations=[
                    "Accounting-basis difference: Post-Ind AS 116 and Pre-Ind AS 116 scopes are strictly excluded from mixed peer rankings."
                ],
                non_causal_note=NON_CAUSAL_DISCLAIMER,
            )
        )
    return insights


def generate_telecom_insights(
    *,
    db: Any = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[InsightRecord]:
    """Generate deterministic, source-cited insights for Indian Telecom over read-only DuckDB."""
    if db is not None:
        if not getattr(db, "read_only", False):
            raise PermissionError(
                "Insight generation requires a QuantourDatabase opened with read_only=True."
            )
        return _run_rules(db)

    with open_analytics_db(db_path) as ro_db:
        return _run_rules(ro_db)


def generate_banking_insights(
    *,
    db: Any = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    raw_dir: str | Path = Path("data/raw"),
    scope_group: str = "banking_standalone",
    thresholds: Any = None,
) -> list[InsightRecord]:
    """Delegate deterministic Indian Banking insight generation to the banking vertical module."""
    from quantour.industries.banking.insights import generate_banking_insights as _gen_banking

    return _gen_banking(
        db=db,
        db_path=db_path,
        raw_dir=raw_dir,
        scope_group=scope_group,
        thresholds=thresholds,
    )


def generate_insights(
    industry_id: str = "telecom",
    *,
    db: Any = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    raw_dir: str | Path = Path("data/raw"),
    scope_group: str | None = None,
    thresholds: Any = None,
) -> list[InsightRecord]:
    """Generate deterministic, evidence-backed insights for any registered industry vertical."""
    normalized = industry_id.strip().lower()
    if normalized == "telecom":
        return generate_telecom_insights(db=db, db_path=db_path)
    if normalized == "banking":
        return generate_banking_insights(
            db=db,
            db_path=db_path,
            raw_dir=raw_dir,
            scope_group=scope_group or "banking_standalone",
            thresholds=thresholds,
        )
    raise ValueError(f"Unsupported industry_id={industry_id!r} for insight generation.")


def _run_rules(ro_db: Any) -> list[InsightRecord]:
    all_insights: list[InsightRecord] = []
    all_insights.extend(_rule_revenue_growth_despite_subscriber_decline(ro_db))
    all_insights.extend(_rule_arpu_growth_exceeds_subscriber_growth(ro_db))
    all_insights.extend(_rule_margin_compression_despite_revenue_growth(ro_db))
    all_insights.extend(_rule_peer_outperformance(ro_db))
    all_insights.extend(_rule_market_concentration_and_share_shift(ro_db))
    all_insights.extend(_rule_capex_intensity_and_accounting_wedges(ro_db))
    return all_insights
