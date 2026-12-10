"""Versioned configuration registry for companies and financial metric mappings."""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from quantour.core.models import CompanySpec, IndustrySpec, MetricSpec, PeriodSpec
from quantour.industries.registry import get_adapter, list_supported_industries

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parent / "config"
DEFAULT_COMPANY_REGISTRY_PATH = DEFAULT_CONFIG_DIR / "company_registry.yaml"
DEFAULT_METRIC_MAPPINGS_PATH = DEFAULT_CONFIG_DIR / "metric_mappings.yaml"

_TAXONOMY_ALIASES = {
    ("nse", "http://www.sebi.gov.in/xbrl/2025-01-31/in-capmkt"): "in-gaap-banking",
    ("nse", "http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt"): "in-gaap-banking",
    ("nse", "http://www.bseindia.com/xbrl/fin/2019-09-30/in-bse-fin"): "in-gaap-banking",
    ("nse", "http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin"): "in-gaap-banking",
}

_INDUSTRY_TAXONOMY_ALIASES = {
    ("nse", "banking", "http://www.sebi.gov.in/xbrl/2025-01-31/in-capmkt"): "in-gaap-banking",
    ("nse", "banking", "http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt"): "in-gaap-banking",
    ("nse", "banking", "http://www.bseindia.com/xbrl/fin/2019-09-30/in-bse-fin"): "in-gaap-banking",
    ("nse", "banking", "http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin"): "in-gaap-banking",
    ("nse", "telecom", "http://www.sebi.gov.in/xbrl/2025-01-31/in-capmkt"): "in-indas",
    ("nse", "telecom", "http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt"): "in-indas",
    ("nse", "telecom", "http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin"): "in-indas",
}

_UNIT_ALIASES: dict[str, str] = {
    "USD": "USD",
    "ISO4217:USD": "USD",
    "INR": "INR",
    "ISO4217:INR": "INR",
    "XBRIL:PURE": "RATIO",
    "XBRLI:PURE": "RATIO",
    "PURE": "RATIO",
    "RATIO": "RATIO",
    "PERCENT": "PERCENT",
    "BASIS_POINTS": "BASIS_POINTS",
    "INR_CRORE": "INR_CRORE",
    "INR_LAKH": "INR_LAKH",
    "INR_MILLION": "INR_MILLION",
    "INR_BILLION": "INR_BILLION",
    "USD_MILLION": "USD_MILLION",
    "USD_BILLION": "USD_BILLION",
    "USD_THOUSAND": "USD_THOUSAND",
}


def normalize_provider_unit(raw_unit: str | None) -> str:
    """Normalize provider-specific unit tokens (e.g. iso4217:INR, xbrli:pure) to core scale IDs."""
    if not raw_unit or not str(raw_unit).strip():
        return "UNKNOWN"
    token = str(raw_unit).strip().upper()
    return _UNIT_ALIASES.get(token, token)


@dataclass(frozen=True)
class CompanyOnboardingConfig:
    """Configuration-driven company registration entry."""

    company_id: str
    company_name: str
    legal_entity_name: str
    ticker: str
    exchange: str
    cik: str | None
    industry_id: str
    accounting_standard: str
    fiscal_year_start_month: int
    default_reporting_scope: str
    scope_group: str
    supported_providers: tuple[str, ...]
    parent_company: str | None = None

    def to_company_spec(self) -> CompanySpec:
        return CompanySpec(
            company_id=self.company_id,
            industry_id=self.industry_id,
            company_name=self.company_name,
            legal_entity_name=self.legal_entity_name,
            ticker=self.ticker,
            exchange=self.exchange,
            parent_company=self.parent_company,
            reporting_fiscal_start_month=self.fiscal_year_start_month,
            default_reporting_scope=self.default_reporting_scope,
        )


@dataclass(frozen=True)
class MetricMappingRule:
    """Versioned rule mapping a provider concept to a Quantour canonical metric."""

    mapping_id: str
    mapping_version: str
    provider: str
    taxonomy: str
    concept: str
    industry_id: str
    canonical_metric_id: str
    metric_classification: str  # stock | flow | ratio
    period_type: str  # instant | duration | any
    min_duration_days: int | None
    max_duration_days: int | None
    expected_raw_unit: str
    canonical_unit: str
    currency: str
    accounting_standard: str
    tolerance_abs: float = 0.01
    tolerance_rel: float = 0.005
    status: str = "verified"  # verified | ambiguous | blocked | restricted_staging_only
    company_overrides: dict[str, str] = field(default_factory=dict)
    scope_overrides: dict[str, str] = field(default_factory=dict)
    notes: str = ""

    def effective_status(self, company_id: str, reporting_scope: str | None = None) -> str:
        """Resolve effective rule status honoring company- and scope-specific blocks."""
        cid = company_id.strip().lower()
        if cid in self.company_overrides:
            return self.company_overrides[cid]
        if reporting_scope:
            scope_key = reporting_scope.strip().lower()
            if scope_key in self.scope_overrides:
                return self.scope_overrides[scope_key]
        return self.status


@dataclass
class IngestionRegistry:
    """In-memory view of configured industries, companies, metrics, and mappings."""

    company_registry_version: str
    mapping_registry_version: str
    industries: dict[str, IndustrySpec]
    companies: dict[str, CompanyOnboardingConfig]
    canonical_metrics: dict[str, dict[str, MetricSpec]]
    mappings: tuple[MetricMappingRule, ...]
    precedence: dict[str, int]
    _company_lookup: dict[str, str] = field(init=False, repr=False)
    _adapter_cache: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        lookup: dict[str, str] = {}
        for cid, cfg in self.companies.items():
            lookup[cid.lower()] = cid
            if cfg.ticker:
                lookup[cfg.ticker.lower()] = cid
            if cfg.cik:
                digits = str(cfg.cik).strip().lstrip("0")
                lookup[str(cfg.cik).strip()] = cid
                lookup[digits.zfill(10)] = cid
                lookup[f"cik{digits.zfill(10)}"] = cid
        self._company_lookup = lookup

    def get_company(self, identifier: str) -> CompanyOnboardingConfig:
        """Resolve company config by `company_id`, ticker symbol, or CIK."""
        key = identifier.strip().lower()
        if key not in self._company_lookup:
            known = sorted(self.companies)
            raise KeyError(
                f"Company {identifier!r} is not onboarded in company_registry.yaml (known: {known})."
            )
        return self.companies[self._company_lookup[key]]

    def get_industry_spec(self, industry_id: str) -> IndustrySpec:
        """Return `IndustrySpec`, reusing registered industry adapters when present."""
        norm = industry_id.strip().lower()
        if norm in list_supported_industries():
            adapter = self._adapter_cache.setdefault(norm, get_adapter(norm))
            return adapter.get_industry()
        if norm in self.industries:
            return self.industries[norm]
        raise KeyError(f"Industry {industry_id!r} not configured in adapters or registry.")

    def get_metric_specs(self, industry_id: str) -> dict[str, MetricSpec]:
        """Return canonical `MetricSpec` catalog for `industry_id`."""
        norm = industry_id.strip().lower()
        specs: dict[str, MetricSpec] = {}
        if norm in list_supported_industries():
            adapter = self._adapter_cache.setdefault(norm, get_adapter(norm))
            for m in adapter.get_metrics():
                specs[m.metric_id] = m
        for mid, mspec in self.canonical_metrics.get(norm, {}).items():
            specs.setdefault(mid, mspec)
        return specs

    def resolve_mapping(
        self,
        provider: str,
        concept: str,
        *,
        taxonomy: str | None = None,
        industry_id: str | None = None,
    ) -> MetricMappingRule | None:
        """Find a configured mapping rule by provider + concept (+ optional taxonomy/industry)."""
        prov = provider.strip().lower()
        tax = taxonomy.strip().lower() if taxonomy else ""
        ind = industry_id.strip().lower() if industry_id else None
        if ind is not None and (prov, ind, tax) in _INDUSTRY_TAXONOMY_ALIASES:
            tax = _INDUSTRY_TAXONOMY_ALIASES[(prov, ind, tax)]
        else:
            tax = _TAXONOMY_ALIASES.get((prov, tax), tax)

        candidates = [
            rule
            for rule in self.mappings
            if rule.provider == prov
            and rule.concept == concept
            and rule.taxonomy.lower() == tax
            and (ind is None or rule.industry_id == ind)
        ]
        return candidates[0] if len(candidates) == 1 else None

    def source_precedence(self, source_type_or_provider: str) -> int:
        return self.precedence.get(source_type_or_provider.strip().lower(), 40)

    def resolve_period_id(
        self,
        period_end: str | date,
        company: CompanyOnboardingConfig,
    ) -> tuple[str, PeriodSpec]:
        """Map a period-end date to Quantour's canonical calendar-quarter `YYYY-Qn` PeriodSpec."""
        if isinstance(period_end, str):
            end_dt = datetime.strptime(period_end[:10], "%Y-%m-%d").date()
        else:
            end_dt = period_end

        cal_q = (end_dt.month - 1) // 3 + 1
        period_id = f"{end_dt.year}-Q{cal_q}"

        q_start_month = (cal_q - 1) * 3 + 1
        q_end_month = cal_q * 3
        canonical_start = date(end_dt.year, q_start_month, 1)
        canonical_end = date(
            end_dt.year, q_end_month, calendar.monthrange(end_dt.year, q_end_month)[1]
        )

        fy_start = company.fiscal_year_start_month
        fy_end_year = end_dt.year + 1 if end_dt.month >= fy_start else end_dt.year
        fiscal_q = ((end_dt.month - fy_start) % 12) // 3 + 1
        fiscal_year = f"FY{fy_end_year}"
        fiscal_period_code = f"Q{fiscal_q}_FY{str(fy_end_year)[-2:]}"

        month_abbr = calendar.month_abbr[q_end_month]
        period_label = f"{fiscal_period_code.replace('_', ' ')} ({month_abbr} {end_dt.year})"

        return period_id, PeriodSpec(
            period_id=period_id,
            fiscal_period_code=fiscal_period_code,
            fiscal_year=fiscal_year,
            period_label=period_label,
            period_start_date=canonical_start,
            period_end_date=canonical_end,
            duration_days=(canonical_end - canonical_start).days + 1,
        )


def load_ingestion_registry(
    company_registry_path: Path = DEFAULT_COMPANY_REGISTRY_PATH,
    metric_mappings_path: Path = DEFAULT_METRIC_MAPPINGS_PATH,
) -> IngestionRegistry:
    """Load and validate configuration-driven companies and metric mappings."""
    company_raw = yaml.safe_load(company_registry_path.read_text(encoding="utf-8")) or {}
    mapping_raw = yaml.safe_load(metric_mappings_path.read_text(encoding="utf-8")) or {}

    industries: dict[str, IndustrySpec] = {}
    for iid, row in (company_raw.get("industries") or {}).items():
        norm = str(iid).strip().lower()
        industries[norm] = IndustrySpec(
            industry_id=norm,
            industry_name=str(row["industry_name"]),
            description=str(row.get("description") or ""),
            default_currency=str(row.get("default_currency") or "USD"),
        )

    companies: dict[str, CompanyOnboardingConfig] = {}
    for cid, row in (company_raw.get("companies") or {}).items():
        norm = str(cid).strip().lower()
        companies[norm] = CompanyOnboardingConfig(
            company_id=norm,
            company_name=str(row["company_name"]),
            legal_entity_name=str(row["legal_entity_name"]),
            ticker=str(row.get("ticker") or ""),
            exchange=str(row.get("exchange") or ""),
            cik=(str(row["cik"]) if row.get("cik") is not None else None),
            industry_id=str(row["industry_id"]).strip().lower(),
            accounting_standard=str(row["accounting_standard"]),
            fiscal_year_start_month=int(row["fiscal_year_start_month"]),
            default_reporting_scope=str(row["default_reporting_scope"]),
            scope_group=str(row["scope_group"]),
            supported_providers=tuple(str(p).strip().lower() for p in (row.get("supported_providers") or [])),
            parent_company=row.get("parent_company"),
        )

    canonical_metrics: dict[str, dict[str, MetricSpec]] = {}
    for iid, metrics_dict in (mapping_raw.get("canonical_metrics") or {}).items():
        norm_ind = str(iid).strip().lower()
        bucket: dict[str, MetricSpec] = {}
        for mid, mrow in (metrics_dict or {}).items():
            bucket[mid] = MetricSpec(
                metric_id=mid,
                industry_id=norm_ind,
                metric_name=str(mrow["metric_name"]),
                category=str(mrow["category"]),
                canonical_unit=str(mrow["canonical_unit"]),
                aggregation_method=str(mrow["aggregation_method"]),
                comparability_notes=str(mrow.get("comparability_notes") or ""),
                expected_min=(float(mrow["expected_min"]) if mrow.get("expected_min") is not None else None),
                expected_max=(float(mrow["expected_max"]) if mrow.get("expected_max") is not None else None),
            )
        canonical_metrics[norm_ind] = bucket

    mappings: list[MetricMappingRule] = []
    seen_ids: set[str] = set()
    for item in mapping_raw.get("mappings") or []:
        mid = str(item["mapping_id"])
        if mid in seen_ids:
            raise ValueError(f"Duplicate mapping_id {mid!r} in {metric_mappings_path}.")
        seen_ids.add(mid)
        mappings.append(
            MetricMappingRule(
                mapping_id=mid,
                mapping_version=str(item.get("mapping_version") or "1.0.0"),
                provider=str(item["provider"]).strip().lower(),
                taxonomy=str(item["taxonomy"]).strip(),
                concept=str(item["concept"]).strip(),
                industry_id=str(item["industry_id"]).strip().lower(),
                canonical_metric_id=str(item["canonical_metric_id"]).strip(),
                metric_classification=str(item["metric_classification"]).strip().lower(),
                period_type=str(item["period_type"]).strip().lower(),
                min_duration_days=(int(item["min_duration_days"]) if item.get("min_duration_days") is not None else None),
                max_duration_days=(int(item["max_duration_days"]) if item.get("max_duration_days") is not None else None),
                expected_raw_unit=str(item["expected_raw_unit"]).strip().upper(),
                canonical_unit=str(item["canonical_unit"]).strip().upper(),
                currency=str(item["currency"]).strip().upper(),
                accounting_standard=str(item["accounting_standard"]).strip(),
                tolerance_abs=float(item.get("tolerance_abs", 0.01)),
                tolerance_rel=float(item.get("tolerance_rel", 0.005)),
                status=str(item.get("status") or "verified").strip().lower(),
                company_overrides={str(k).lower(): str(v).lower() for k, v in (item.get("company_overrides") or {}).items()},
                scope_overrides={str(k).lower(): str(v).lower() for k, v in (item.get("scope_overrides") or {}).items()},
                notes=str(item.get("notes") or ""),
            )
        )

    precedence = {
        str(k).strip().lower(): int(v)
        for k, v in (mapping_raw.get("source_precedence") or {}).items()
    }

    return IngestionRegistry(
        company_registry_version=str(company_raw.get("registry_version") or "1.0.0"),
        mapping_registry_version=str(mapping_raw.get("registry_version") or "1.0.0"),
        industries=industries,
        companies=companies,
        canonical_metrics=canonical_metrics,
        mappings=tuple(mappings),
        precedence=precedence,
    )
