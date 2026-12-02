"""Telecom industry adapter and domain financial analytics exports."""

from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_ebitda_margin,
    analyze_market_share,
    analyze_revenue_growth,
    analyze_subscriber_growth,
    benchmark_arpu,
    compare_indas116_vs_cash_ebitda,
    compute_hhi_concentration,
    decompose_revenue_growth,
)

__all__ = [
    "analyze_capex_intensity",
    "analyze_ebitda_margin",
    "analyze_market_share",
    "analyze_revenue_growth",
    "analyze_subscriber_growth",
    "benchmark_arpu",
    "compare_indas116_vs_cash_ebitda",
    "compute_hhi_concentration",
    "decompose_revenue_growth",
]
