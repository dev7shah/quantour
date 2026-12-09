"""Structured deterministic Markdown & JSON report generators for Quantour Part 3."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from quantour.regulatory.service import RegulatoryService

NON_ADVICE_DISCLAIMER = (
    "Regulatory & Macroeconomic Intelligence reports present descriptive official RBI/FBIL/TRAI statistics and "
    "validated company fundamentals for analytical research only. Associations across policy rates, liquidity, and "
    "company metrics are descriptive and do not constitute causality claims or investment advice."
)

REGULATORY_REPORT_SPECS: dict[str, dict[str, Any]] = {
    "rbi_monetary_policy_liquidity_report": {
        "title": "RBI Monetary Policy & Banking System Liquidity Report",
        "description": "Effective policy rates, LAF corridor, MPC events, MMO net liquidity regime, and WACR/TREPS spreads.",
    },
    "india_banking_system_health_report": {
        "title": "India Banking System Health Report (RBI SCBs & Covered Banks)",
        "description": "Scheduled Commercial Bank deposits, credit, CD ratio, M3/FX reserves, and HDFC/ICICI/Axis comparative shares.",
    },
    "sectoral_credit_deployment_report": {
        "title": "Sectoral Deployment of Bank Credit Report",
        "description": "Non-food credit allocation across Agriculture, Industry/Infrastructure/Telecom, Services/NBFC, and Personal Loans.",
    },
    "trai_monthly_telecom_regulatory_report": {
        "title": "TRAI Monthly & Quarterly Telecom Regulatory Report",
        "description": "National & operator wireless/mobile-only/wireline/FWA/VLR/rural trends, gated HHI, and methodology break disclosures.",
    },
    "fx_macro_environment_report": {
        "title": "Official FX Reference Rates & Macroeconomic Context Report",
        "description": "FBIL/RBI daily FX reference rates (USD/EUR/GBP/JPY/AED), FX reserves, MPC FX windows, and NSO/DPIIT macro indicators.",
    },
    "bank_margin_vs_policy_rate_study": {
        "title": "Covered Bank NIM & CD Ratio vs RBI Policy Corridor Study",
        "description": "Descriptive comparison of HDFC Bank, ICICI Bank, and Axis Bank standalone NIM/CD ratios alongside RBI Policy Repo & system CD ratios.",
    },
}


def generate_regulatory_report(
    service: RegulatoryService,
    report_type: str,
    *,
    format: str = "markdown",
) -> dict[str, Any]:
    if report_type not in REGULATORY_REPORT_SPECS:
        raise ValueError(f"Unsupported regulatory report_type: {report_type!r}. Expected one of {sorted(REGULATORY_REPORT_SPECS)}")
    meta = REGULATORY_REPORT_SPECS[report_type]
    gen_at = datetime.now(UTC).isoformat()
    limitations = [NON_ADVICE_DISCLAIMER]
    sections: list[dict[str, Any]] = []
    md: list[str] = [f"# {meta['title']}", f"_Generated at {gen_at}_", ""]

    if report_type == "rbi_monetary_policy_liquidity_report":
        pol = service.get_monetary_policy_analytics()
        liq = service.get_liquidity_analytics()
        sections = [{"heading": "Policy Corridor", "data": pol}, {"heading": "System Liquidity", "data": liq}]
        limitations.append(pol["comparability_note"])
        cor = pol.get("corridor", {})
        hl = liq.get("headline_liquidity", {})
        sp = liq.get("money_market_spreads", {})
        md.extend([
            "## Policy Rate Corridor",
            f"- **Policy Repo Rate**: {cor.get('repo_rate')}% | **SDF Floor**: {cor.get('sdf_floor_rate')}% | **MSF Ceiling**: {cor.get('msf_ceiling_rate')}% (Width: {cor.get('corridor_width_bps')} bps)",
            "",
            "## System Liquidity & Money Markets",
            f"- **Latest Net Liquidity (Sec F)**: {hl.get('latest_net_liquidity_cr')} INR Cr as of {hl.get('as_of_date')} — **{hl.get('regime_label')}**",
            f"- **Overnight Rates & Spreads vs Repo**: WACR {sp.get('wacr_pct')}% ({sp.get('wacr_minus_repo_bps')} bps), TREPS {sp.get('treps_pct')}% ({sp.get('treps_minus_repo_bps')} bps), Market Repo {sp.get('market_repo_pct')}%",
            "",
            "## Recent MPC & Rate Events",
        ])
        for ev in pol.get("events", [])[:12]:
            md.append(f"- **{ev.get('effective_date')}** ({ev.get('event_type')}): {ev.get('title')}")

    elif report_type == "india_banking_system_health_report":
        bnk = service.get_banking_system_analytics()
        mon = service.get_monetary_aggregates_analytics()
        sections = [{"heading": "SCB System Aggregates", "data": bnk}, {"heading": "Monetary & Reserves", "data": mon}]
        limitations.append(bnk["covered_3bank_summary"]["accounting_compatibility_note"])
        lat = bnk.get("latest", {})
        md.extend([
            "## Scheduled Commercial Banks System Aggregates",
            "| Metric | Value | Unit | As Of | YoY % |",
            "| --- | ---: | --- | --- | ---: |",
        ])
        for sid in ("scb_aggregate_deposits", "scb_demand_deposits", "scb_time_deposits", "scb_bank_credit", "scb_investments_gsec", "scb_cd_ratio"):
            item = lat.get(sid)
            if item:
                md.append(f"| {sid} | {item['value']} | {item['unit']} | {item['date']} | {item.get('yoy_growth_pct')} |")
        md.extend(["", "## Covered Peer Banks vs System (Standalone)"])
        for b in bnk.get("covered_banks_vs_system", []):
            md.append(f"- **{b['company_id'].upper()}** ({b['period_id']}): Deposits ₹{b['standalone_deposits_cr']} Cr ({b['approx_share_of_scb_deposits_pct']}% of SCB), Advances ₹{b['standalone_advances_cr']} Cr, CD Ratio {b['standalone_cd_ratio_pct']}%")

    elif report_type == "sectoral_credit_deployment_report":
        sec = service.get_sectoral_credit_analytics()
        sections = [{"heading": "Sectoral Credit Hierarchy", "data": sec}]
        limitations.append(sec["hierarchy_warning"])
        md.extend([
            f"## Non-Food Bank Credit Allocation (As of {sec.get('as_of_date')})",
            f"- **Non-Food Credit Total**: ₹{sec.get('non_food_credit_cr')} Crore",
            "",
            "| Level | Category | Value (INR Cr) | Share of Non-Food (%) | YoY % |",
            "| --- | --- | ---: | ---: | ---: |",
        ])
        for c in sec.get("categories", []):
            md.append(f"| L{c['hierarchy_level']} | {c['display_name']} | {c['value_cr']} | {c['share_of_non_food_credit_pct']} | {c['yoy_growth_pct']} |")

    elif report_type == "trai_monthly_telecom_regulatory_report":
        tel = service.get_telecom_regulatory_analytics()
        sections = [{"heading": "National & Operator TRAI Metrics", "data": tel}]
        limitations.append(tel["scope_guardrail"])
        md.extend([
            "## National TRAI Indicators",
            "| Indicator | Value | Period | Unit | MoM % | YoY % |",
            "| --- | ---: | --- | --- | ---: | ---: |",
        ])
        for sid, item in tel.get("national", {}).items():
            md.append(f"| {sid} | {item['value']} | {item['period_id']} | {item['unit']} | {item.get('mom_pct')} | {item.get('yoy_pct')} |")
        md.extend(["", "## Operator Wireless Snapshot (Full Market Annex-II)", f"_HHI: {tel['market_concentration'].get('hhi_index')} ({tel['market_concentration'].get('note')})_", ""])
        for op in tel.get("operators", []):
            md.append(f"- **{op['operator_id'].upper()}** ({op['period_id']}): {op['wireless_mobile_subs_mn']}M ({op['market_share_pct']}% share), Active VLR: {op['active_vlr_pct']}% (`{op['revision_status']}`)")

    elif report_type == "fx_macro_environment_report":
        fx = service.get_fx_analytics()
        reserves = service.get_monetary_aggregates_analytics()
        macro = service.get_macro_context_analytics()
        sections = [{"heading": "USD/INR Reference Rate", "data": fx}, {"heading": "FX Reserves", "data": reserves}, {"heading": "Macro Context", "data": macro}]
        limitations.append(fx.get("direction_note", ""))
        lat = fx.get("latest", {})
        md.extend([
            "## Official FBIL/RBI Exchange Rate Summary (USD/INR)",
            f"- **Latest Rate**: {lat.get('rate')} INR/USD ({lat.get('date')}) | 1M: {lat.get('monthly_change_pct')}% | YTD: {lat.get('ytd_change_pct')}% | Ann Vol: {lat.get('annualized_volatility_pct')}%",
            "",
            "## External Reserves & Secondary Macro Indicators",
        ])
        tot_r = reserves.get("latest", {}).get("fx_reserves_total_usd")
        if tot_r:
            md.append(f"- **FX Reserves Total**: US$ {tot_r['value']} Mn ({tot_r['date']})")
        for m_id, m_val in macro.items():
            md.append(f"- **{m_id}** ({m_val['source_institution']}): {m_val['value']} {m_val['unit']} as of {m_val['date']} (YoY: {m_val.get('yoy_pct')}%)")

    elif report_type == "bank_margin_vs_policy_rate_study":
        pol = service.get_monetary_policy_analytics()
        bnk = service.get_banking_system_analytics()
        ylds = service.get_yield_analytics()
        sections = [{"heading": "Policy & Yield Benchmarks", "data": {"policy": pol.get("corridor"), "yields": ylds.get("latest_benchmarks")}}, {"heading": "Bank NIMs", "data": pol.get("covered_bank_nims")}, {"heading": "Bank CD Ratios vs SCB", "data": bnk.get("covered_banks_vs_system")}]
        limitations.append(pol["comparability_note"])
        limitations.append(bnk["covered_3bank_summary"]["accounting_compatibility_note"])
        md.extend([
            "## Covered Bank Standalone NIM & CD Ratios Alongside Policy Corridor",
            f"- **Policy Repo Rate**: {pol.get('corridor', {}).get('repo_rate')}% | **System SCB CD Ratio**: {bnk.get('latest', {}).get('scb_cd_ratio', {}).get('value')}% | **10Y G-Sec Par Yield**: {(ylds.get('latest_benchmarks', {}).get('gsec_10y_par_yield_fbil') or {}).get('value')}%",
            "",
            "| Bank | Period | Net Interest Margin (%) | YoY |",
            "| --- | --- | ---: | ---: |",
        ])
        for row in pol.get("covered_bank_nims", [])[-12:]:
            md.append(f"| {row['company_id'].upper()} | {row['period_id']} | {row['canonical_value']} | {row.get('yoy_pct')} |")

    md.extend(["", "## Methodology & Disclaimers"])
    for lim in limitations:
        if lim:
            md.append(f"- {lim}")

    return {
        "report_type": report_type,
        "title": meta["title"],
        "generated_at_utc": gen_at,
        "format": format,
        "sections": sections,
        "limitations": [l for l in limitations if l],
        "markdown": "\n".join(md),
    }
