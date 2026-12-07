"""Canonical telecom metric definitions, scopes, and comparability rules.

Why explicit scope groups are critical in Indian Telecom:
1. Bharti Airtel reports both Consolidated (including Africa + Indus Towers)
   and India Mobile Services. Comparing Consolidated Airtel directly with
   India-only Vodafone Idea would distort market sizing by ~35%.
2. Reliance Jio discloses both Jio Platforms Limited (JPL) and Reliance Jio
   Infocomm Limited (RJIL). Revenue from Operations differs from Gross Revenue
   (inclusive of GST) by ~18%.
3. Vodafone Idea highlights both Reported EBITDA (post-Ind AS 116) and Cash
   EBITDA (pre-Ind AS 116 lease costs).
4. TRAI reports regulatory Gross Revenue (GR), AGR, and subscriber market share
   which use license-fee accounting and differ from Ind AS GAAP disclosures.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml

from quantour.core.models import CompanySpec, IndustrySpec, MetricSpec, PeriodSpec

CONFIG_PATH = Path(__file__).with_name("config.yaml")


def load_telecom_config() -> dict[str, Any]:
    """Load declarative telecom configuration from `config.yaml`."""
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def get_scope_groups() -> dict[str, list[str]]:
    """Return mapping of `scope_group` -> allowed `reporting_scope` values."""
    raw = load_telecom_config().get("scope_groups", {})
    return {k: list(v.get("compatible_scopes", [])) for k, v in raw.items()}


def get_telecom_aliases() -> dict[str, dict[str, str]]:
    """Return telecom-specific alias tables for companies, periods, and metrics."""
    raw = load_telecom_config().get("aliases", {})
    return {
        "companies": dict(raw.get("companies", {})),
        "periods": dict(raw.get("periods", {})),
        "metrics": dict(raw.get("metrics", {})),
    }


def get_industry_spec() -> IndustrySpec:
    cfg = load_telecom_config()["industry"]
    return IndustrySpec(
        industry_id=cfg["industry_id"],
        industry_name=cfg["industry_name"],
        description=cfg["description"].strip(),
        default_currency=cfg["default_currency"],
    )


def get_company_specs() -> list[CompanySpec]:
    cfg = load_telecom_config()
    industry_id = cfg["industry"]["industry_id"]
    return [
        CompanySpec(
            company_id=item["company_id"],
            industry_id=industry_id,
            company_name=item["company_name"],
            legal_entity_name=item["legal_entity_name"],
            ticker=item.get("ticker"),
            exchange=item.get("exchange"),
            parent_company=item.get("parent_company"),
            reporting_fiscal_start_month=int(item["reporting_fiscal_start_month"]),
            default_reporting_scope=item["default_reporting_scope"],
        )
        for item in cfg["companies"]
    ]


def get_period_specs() -> list[PeriodSpec]:
    cfg = load_telecom_config()
    return [
        PeriodSpec(
            period_id=item["period_id"],
            fiscal_period_code=item["fiscal_period_code"],
            fiscal_year=item["fiscal_year"],
            period_label=item["period_label"],
            period_start_date=date.fromisoformat(item["period_start_date"]),
            period_end_date=date.fromisoformat(item["period_end_date"]),
            duration_days=int(item["duration_days"]),
        )
        for item in cfg["reporting_periods"]
    ]


def get_metric_specs() -> list[MetricSpec]:
    """Return telecom KPIs with canonical units and bounds."""
    return [
        MetricSpec(
            metric_id="revenue",
            industry_id="telecom",
            metric_name="Operating Revenue",
            category="financial",
            canonical_unit="INR_CRORE",
            aggregation_method="flow_sum",
            comparability_notes=(
                "Use scope_group='india_operator_reported' for India operating revenue "
                "(excluding GST); keep JPL consolidated, Airtel global consolidated, and "
                "TRAI Gross Revenue in separate scope_groups."
            ),
            expected_min=0.0,
            expected_max=200000.0,
        ),
        MetricSpec(
            metric_id="ebitda",
            industry_id="telecom",
            metric_name="EBITDA",
            category="financial",
            canonical_unit="INR_CRORE",
            aggregation_method="flow_sum",
            comparability_notes=(
                "Reported EBITDA is post-Ind AS 116 (includes lease depreciation/interest "
                "reclassification). Do not mix post-Ind AS 116 EBITDA with Cash EBITDA "
                "(scope_group='pre_indas116_cash')."
            ),
            expected_min=-50000.0,
            expected_max=100000.0,
        ),
        MetricSpec(
            metric_id="ebitda_margin",
            industry_id="telecom",
            metric_name="EBITDA Margin",
            category="financial",
            canonical_unit="PERCENT",
            aggregation_method="ratio",
            comparability_notes=(
                "Calculated as EBITDA / Operating Revenue * 100 within the exact same "
                "reporting_scope and Ind AS 116 basis."
            ),
            expected_min=0.0,
            expected_max=100.0,
        ),
        MetricSpec(
            metric_id="capex",
            industry_id="telecom",
            metric_name="Capital Expenditure (CAPEX)",
            category="financial",
            canonical_unit="INR_CRORE",
            aggregation_method="flow_sum",
            comparability_notes=(
                "Quarterly network/tangible capex excluding spectrum auction renewals "
                "unless explicitly noted. Jio quarterly standalone capex may be null if "
                "not separately broken out in RIL quarterly media releases."
            ),
            expected_min=0.0,
            expected_max=50000.0,
        ),
        MetricSpec(
            metric_id="arpu",
            industry_id="telecom",
            metric_name="Average Revenue Per User (ARPU)",
            category="operational",
            canonical_unit="INR_PER_USER_MONTH",
            aggregation_method="point_in_time",
            comparability_notes=(
                "Company-reported wireless/mobile ARPU reflects operator denominator rules "
                "(e.g., excluding/including M2M or FTTH). Do not silently equate with "
                "TRAI regulatory wireless ARPU (scope_group='trai_regulatory_wireless')."
            ),
            expected_min=50.0,
            expected_max=1000.0,
        ),
        MetricSpec(
            metric_id="subscribers",
            industry_id="telecom",
            metric_name="Total Subscribers",
            category="operational",
            canonical_unit="MILLION_SUBSCRIBERS",
            aggregation_method="point_in_time",
            comparability_notes=(
                "End-of-quarter subscriber count in millions. Company disclosures may "
                "report India mobile-only vs total wireless+FTTH, whereas TRAI reports "
                "standardized licensed wireless access subscribers."
            ),
            expected_min=1.0,
            expected_max=1500.0,
        ),
        MetricSpec(
            metric_id="rural_wireless_mix",
            industry_id="telecom",
            metric_name="Rural Share of Operator Wireless Subscribers",
            category="operational",
            canonical_unit="PERCENT",
            aggregation_method="ratio",
            comparability_notes=(
                "Rural Mobile + FWA subscribers as a share of an operator's own national Mobile + FWA "
                "subscribers. TRAI table 1.17 reports rural market share separately."
            ),
            expected_min=0.0,
            expected_max=100.0,
        ),
        MetricSpec(
            metric_id="market_share",
            industry_id="telecom",
            metric_name="Wireless Subscriber Market Share",
            category="regulatory_market",
            canonical_unit="PERCENT",
            aggregation_method="share_percent",
            comparability_notes=(
                "Authoritative market share comes from TRAI quarterly Performance "
                "Indicators Reports / monthly subscription press releases across India "
                "wireless subscribers (scope_group='trai_regulatory_wireless')."
            ),
            expected_min=0.0,
            expected_max=100.0,
        ),
    ]
