"""Banking industry metadata, metric catalog, scope definitions, and aliases."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml

from quantour.core.models import CompanySpec, IndustrySpec, MetricSpec, PeriodSpec

CONFIG_PATH = Path(__file__).with_name("config.yaml")


def load_banking_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load and parse `quantour/industries/banking/config.yaml`."""
    return yaml.safe_load(config_path.read_text(encoding="utf-8"))


def get_industry_spec(config_path: Path = CONFIG_PATH) -> IndustrySpec:
    cfg = load_banking_config(config_path)["industry"]
    return IndustrySpec(**cfg)


def get_company_specs(config_path: Path = CONFIG_PATH) -> list[CompanySpec]:
    rows = load_banking_config(config_path)["companies"]
    return [CompanySpec(**row, industry_id="banking") for row in rows]


def get_period_specs(config_path: Path = CONFIG_PATH) -> list[PeriodSpec]:
    rows = load_banking_config(config_path)["periods"]
    periods: list[PeriodSpec] = []
    for row in rows:
        periods.append(
            PeriodSpec(
                period_id=row["period_id"],
                fiscal_period_code=row["fiscal_period_code"],
                fiscal_year=row["fiscal_year"],
                period_label=row["period_label"],
                period_start_date=date.fromisoformat(row["period_start_date"]),
                period_end_date=date.fromisoformat(row["period_end_date"]),
                duration_days=int(row["duration_days"]),
            )
        )
    return periods


def get_metric_specs(config_path: Path = CONFIG_PATH) -> list[MetricSpec]:
    rows = load_banking_config(config_path)["metrics"]
    return [MetricSpec(**row, industry_id="banking") for row in rows]


def get_scope_groups(config_path: Path = CONFIG_PATH) -> dict[str, list[str]]:
    raw = load_banking_config(config_path).get("scope_groups", {})
    return {str(k): [str(v) for v in vals] for k, vals in raw.items()}


def get_primary_analytical_scope_group(config_path: Path = CONFIG_PATH) -> str:
    return str(load_banking_config(config_path).get("primary_analytical_scope_group", "banking_standalone"))


def get_banking_aliases(config_path: Path = CONFIG_PATH) -> dict[str, dict[str, str]]:
    raw = load_banking_config(config_path).get("aliases", {})
    return {str(k): {str(ak): str(av) for ak, av in vals.items()} for k, vals in raw.items()}
