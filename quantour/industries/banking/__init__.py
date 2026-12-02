"""Indian Banking vertical adapter (HDFC Bank, ICICI Bank, Axis Bank + RBI macro context)."""

from quantour.industries.banking.analytics import (
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
    summarize_banking_overview,
)
from quantour.industries.banking.extractor import BankingAdapter
from quantour.industries.banking.metrics import (
    get_banking_aliases,
    get_company_specs,
    get_industry_spec,
    get_metric_specs,
    get_period_specs,
    get_primary_analytical_scope_group,
    get_scope_groups,
    load_banking_config,
)
from quantour.industries.banking.sources import get_banking_sources

__all__ = [
    "BankingAdapter",
    "analyze_asset_quality_trend",
    "analyze_capital_adequacy",
    "analyze_deposits_and_advances",
    "analyze_funding_and_casa",
    "analyze_nii_and_nim",
    "analyze_profitability_and_efficiency",
    "compute_banking_sector_context",
    "get_banking_aliases",
    "get_banking_sources",
    "get_company_specs",
    "get_industry_spec",
    "get_metric_specs",
    "get_period_specs",
    "get_primary_analytical_scope_group",
    "get_scope_groups",
    "load_banking_config",
    "summarize_banking_overview",
]
