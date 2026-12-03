"""Catalog discovery endpoints for implemented industries, entities, periods, metrics, and scopes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path

from quantour.analytics.guards import enforce_aggregation_rule
from quantour.api.cache import get_ro_cache
from quantour.api.converters import comparable_series_from_df
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.schemas import (
    CompanyListResponse,
    CompanyProfile,
    IndustryItem,
    IndustryListResponse,
    MetricListResponse,
    MetricProfile,
    PeriodListResponse,
    PeriodProfile,
    ScopeCatalogResponse,
    ScopeGroupMetadata,
)
from quantour.api.utils import clean_float, clean_int, clean_iso_date, clean_req_str, clean_str
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql, query_comparable_peer_groups
from quantour.industries.registry import get_adapter, list_supported_industries

router = APIRouter(tags=["Catalog"])


@router.get(
    "/industries",
    response_model=IndustryListResponse,
    summary="List currently implemented industry verticals",
)
def list_industries(
    db: QuantourDatabase = Depends(get_ro_db),
) -> IndustryListResponse:
    """Return only implemented industry verticals registered in `quantour.industries.registry`."""
    supported = list_supported_industries()
    if not supported:
        return IndustryListResponse(items=[], total=0)

    def _compute() -> IndustryListResponse:
        placeholders = ", ".join("?" for _ in supported)
        df = execute_readonly_sql(
            f"""
            SELECT
                i.industry_id,
                i.industry_name,
                i.description,
                i.default_currency,
                (SELECT COUNT(*) FROM companies c WHERE c.industry_id = i.industry_id) AS company_count,
                (SELECT COUNT(*) FROM metrics m WHERE m.industry_id = i.industry_id) AS metric_count,
                (
                    SELECT COUNT(*) FROM observations o
                    WHERE o.industry_id = i.industry_id
                      AND o.validation_status = 'valid'
                      AND o.canonical_value IS NOT NULL
                ) AS valid_observation_count
            FROM industries i
            WHERE i.industry_id IN ({placeholders})
            ORDER BY i.industry_id
            """,
            supported,
            db=db,
        )
        items = [
            IndustryItem(
                industry_id=clean_req_str(row.get("industry_id")),
                industry_name=clean_req_str(row.get("industry_name")),
                description=clean_req_str(row.get("description")),
                default_currency=clean_req_str(row.get("default_currency"), "INR"),
                company_count=clean_int(row.get("company_count")) or 0,
                metric_count=clean_int(row.get("metric_count")) or 0,
                valid_observation_count=clean_int(row.get("valid_observation_count")) or 0,
            )
            for _, row in df.iterrows()
        ]
        return IndustryListResponse(items=items, total=len(items))

    return get_ro_cache().get_or_compute(
        db_path=db.db_path,
        namespace="catalog.industries",
        key=tuple(supported),
        builder=_compute,
    )


@router.get(
    "/industries/{industry_id}/companies",
    response_model=CompanyListResponse,
    summary="List companies and observed reporting scopes for an industry",
)
def list_industry_companies(
    industry_id: str = Path(description="Canonical industry ID (e.g., telecom)."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> CompanyListResponse:
    """Return company metadata and active reporting scopes/scope_groups."""
    norm_industry = validate_supported_industry(industry_id)

    def _compute() -> CompanyListResponse:
        comp_df = execute_readonly_sql(
            """
            SELECT
                company_id, industry_id, company_name, legal_entity_name,
                ticker, exchange, parent_company, reporting_fiscal_start_month,
                default_reporting_scope
            FROM companies
            WHERE industry_id = ?
            ORDER BY company_id
            """,
            [norm_industry],
            db=db,
        )
        scopes_df = execute_readonly_sql(
            """
            SELECT DISTINCT company_id, reporting_scope, scope_group
            FROM observations
            WHERE industry_id = ?
            ORDER BY company_id, scope_group, reporting_scope
            """,
            [norm_industry],
            db=db,
        )
        scopes_by_company: dict[str, list[str]] = {}
        groups_by_company: dict[str, list[str]] = {}
        for _, row in scopes_df.iterrows():
            cid = clean_req_str(row.get("company_id"))
            r_scope = clean_str(row.get("reporting_scope"))
            s_group = clean_str(row.get("scope_group"))
            if r_scope:
                scopes_by_company.setdefault(cid, [])
                if r_scope not in scopes_by_company[cid]:
                    scopes_by_company[cid].append(r_scope)
            if s_group:
                groups_by_company.setdefault(cid, [])
                if s_group not in groups_by_company[cid]:
                    groups_by_company[cid].append(s_group)

        items = [
            CompanyProfile(
                company_id=clean_req_str(row.get("company_id")),
                industry_id=clean_req_str(row.get("industry_id")),
                company_name=clean_req_str(row.get("company_name")),
                legal_entity_name=clean_req_str(row.get("legal_entity_name")),
                ticker=clean_str(row.get("ticker")),
                exchange=clean_str(row.get("exchange")),
                parent_company=clean_str(row.get("parent_company")),
                reporting_fiscal_start_month=clean_int(row.get("reporting_fiscal_start_month")) or 4,
                default_reporting_scope=clean_req_str(row.get("default_reporting_scope")),
                observed_reporting_scopes=scopes_by_company.get(clean_req_str(row.get("company_id")), []),
                observed_scope_groups=groups_by_company.get(clean_req_str(row.get("company_id")), []),
            )
            for _, row in comp_df.iterrows()
        ]
        return CompanyListResponse(industry_id=norm_industry, items=items, total=len(items))

    return get_ro_cache().get_or_compute(
        db_path=db.db_path,
        namespace="catalog.companies",
        key=norm_industry,
        builder=_compute,
    )


@router.get(
    "/industries/{industry_id}/periods",
    response_model=PeriodListResponse,
    summary="List reporting periods chronologically for an industry",
)
def list_industry_periods(
    industry_id: str = Path(description="Canonical industry ID (e.g., telecom)."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> PeriodListResponse:
    """Return calendar and fiscal period metadata ordered chronologically."""
    norm_industry = validate_supported_industry(industry_id)

    def _compute() -> PeriodListResponse:
        df = execute_readonly_sql(
            """
            SELECT
                rp.period_id,
                DENSE_RANK() OVER (ORDER BY rp.period_start_date) AS period_seq,
                rp.fiscal_period_code,
                rp.fiscal_year,
                rp.period_label,
                rp.period_start_date,
                rp.period_end_date,
                rp.duration_days,
                COUNT(o.observation_id) AS observation_count,
                COUNT(o.observation_id) FILTER (
                    WHERE o.validation_status = 'valid' AND o.canonical_value IS NOT NULL
                ) AS valid_count
            FROM reporting_periods rp
            LEFT JOIN observations o
              ON rp.period_id = o.period_id
             AND o.industry_id = ?
            GROUP BY
                rp.period_id, rp.fiscal_period_code, rp.fiscal_year,
                rp.period_label, rp.period_start_date, rp.period_end_date, rp.duration_days
            ORDER BY rp.period_start_date ASC
            """,
            [norm_industry],
            db=db,
        )
        items = [
            PeriodProfile(
                period_id=clean_req_str(row.get("period_id")),
                period_seq=clean_int(row.get("period_seq")) or 0,
                fiscal_period_code=clean_req_str(row.get("fiscal_period_code")),
                fiscal_year=clean_req_str(row.get("fiscal_year")),
                period_label=clean_req_str(row.get("period_label")),
                period_start_date=clean_iso_date(row.get("period_start_date")) or "",
                period_end_date=clean_iso_date(row.get("period_end_date")) or "",
                duration_days=clean_int(row.get("duration_days")) or 0,
                observation_count=clean_int(row.get("observation_count")) or 0,
                valid_count=clean_int(row.get("valid_count")) or 0,
            )
            for _, row in df.iterrows()
        ]
        return PeriodListResponse(industry_id=norm_industry, items=items, total=len(items))

    return get_ro_cache().get_or_compute(
        db_path=db.db_path,
        namespace="catalog.periods",
        key=norm_industry,
        builder=_compute,
    )


@router.get(
    "/industries/{industry_id}/metrics",
    response_model=MetricListResponse,
    summary="List canonical KPIs with units and additivity rules",
)
def list_industry_metrics(
    industry_id: str = Path(description="Canonical industry ID (e.g., telecom)."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> MetricListResponse:
    """Return canonical metric definitions, units, bounds, and additivity properties."""
    norm_industry = validate_supported_industry(industry_id)

    def _compute() -> MetricListResponse:
        m_df = execute_readonly_sql(
            """
            SELECT
                m.metric_id,
                m.industry_id,
                m.metric_name,
                m.category,
                m.canonical_unit,
                m.aggregation_method,
                m.comparability_notes,
                m.expected_min,
                m.expected_max,
                COUNT(o.observation_id) FILTER (
                    WHERE o.validation_status = 'valid' AND o.canonical_value IS NOT NULL
                ) AS valid_observation_count
            FROM metrics m
            LEFT JOIN observations o
              ON m.metric_id = o.metric_id
             AND m.industry_id = o.industry_id
            WHERE m.industry_id = ?
            GROUP BY
                m.metric_id, m.industry_id, m.metric_name, m.category,
                m.canonical_unit, m.aggregation_method, m.comparability_notes,
                m.expected_min, m.expected_max
            ORDER BY m.category, m.metric_id
            """,
            [norm_industry],
            db=db,
        )
        sg_df = execute_readonly_sql(
            """
            SELECT DISTINCT metric_id, scope_group
            FROM observations
            WHERE industry_id = ?
            ORDER BY metric_id, scope_group
            """,
            [norm_industry],
            db=db,
        )
        sg_map: dict[str, list[str]] = {}
        for _, row in sg_df.iterrows():
            mid = clean_req_str(row.get("metric_id"))
            sg = clean_str(row.get("scope_group"))
            if sg:
                sg_map.setdefault(mid, []).append(sg)

        items: list[MetricProfile] = []
        for _, row in m_df.iterrows():
            mid = clean_req_str(row.get("metric_id"))
            agg_method = clean_req_str(row.get("aggregation_method"))
            unit = clean_req_str(row.get("canonical_unit"))
            peer_sum_diags = enforce_aggregation_rule(
                agg_method,
                "peer_sum",
                canonical_unit=unit,
                raise_on_violation=False,
            )
            is_peer_summable = not any(d.severity == "ERROR" for d in peer_sum_diags)
            items.append(
                MetricProfile(
                    metric_id=mid,
                    industry_id=clean_req_str(row.get("industry_id")),
                    metric_name=clean_req_str(row.get("metric_name")),
                    category=clean_req_str(row.get("category")),
                    canonical_unit=unit,
                    aggregation_method=agg_method,
                    is_additive_over_time=(agg_method == "flow_sum"),
                    is_peer_summable=is_peer_summable,
                    comparability_notes=clean_req_str(row.get("comparability_notes")),
                    expected_min=clean_float(row.get("expected_min")),
                    expected_max=clean_float(row.get("expected_max")),
                    observed_scope_groups=sg_map.get(mid, []),
                    valid_observation_count=clean_int(row.get("valid_observation_count")) or 0,
                )
            )
        return MetricListResponse(industry_id=norm_industry, items=items, total=len(items))

    return get_ro_cache().get_or_compute(
        db_path=db.db_path,
        namespace="catalog.metrics",
        key=norm_industry,
        builder=_compute,
    )


@router.get(
    "/industries/{industry_id}/scopes",
    response_model=ScopeCatalogResponse,
    summary="List scope groups and comparable peer series",
)
def list_industry_scopes(
    industry_id: str = Path(description="Canonical industry ID (e.g., telecom)."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ScopeCatalogResponse:
    """Return configured reporting scope boundaries and `v_comparable_peer_groups` series."""
    norm_industry = validate_supported_industry(industry_id)

    def _compute() -> ScopeCatalogResponse:
        adapter = get_adapter(norm_industry)

        raw_scope_cfg: dict[str, dict[str, object]] = {}
        if norm_industry == "telecom":
            from quantour.industries.telecom.metrics import load_telecom_config

            cfg_groups = load_telecom_config().get("scope_groups", {})
            if isinstance(cfg_groups, dict):
                raw_scope_cfg = cfg_groups
        elif norm_industry == "banking":
            from quantour.industries.banking.metrics import get_scope_groups

            desc_map = {
                "banking_standalone": "Standalone Indian bank disclosures (SEBI Reg 33 / RBI IRAC); primary peer-comparable perimeter.",
                "banking_consolidated": "Consolidated financial group disclosures incl. insurance/NBFC/wealth subsidiaries.",
                "hdfc_non_annualised_roa": "Quarantined non-annualised quarterly HDFC XBRL ROA (~0.45%-0.49%); never mix with annualised ROA.",
            }
            raw_scope_cfg = {
                k: {"description": desc_map.get(k, ""), "compatible_scopes": list(v)}
                for k, v in get_scope_groups().items()
            }
        elif hasattr(adapter, "get_scope_groups"):
            raw_scope_cfg = {
                str(k): {"description": "", "compatible_scopes": list(v)}
                for k, v in adapter.get_scope_groups().items()
            }

        obs_meta_df = execute_readonly_sql(
            """
            SELECT DISTINCT scope_group, reporting_scope, company_id, metric_id
            FROM v_analytics_observations
            WHERE industry_id = ?
            ORDER BY scope_group, company_id, metric_id
            """,
            [norm_industry],
            db=db,
        )
        obs_scopes: dict[str, set[str]] = {}
        obs_companies: dict[str, set[str]] = {}
        obs_metrics: dict[str, set[str]] = {}
        for _, row in obs_meta_df.iterrows():
            sg = clean_req_str(row.get("scope_group"))
            if not sg:
                continue
            r_scope = clean_str(row.get("reporting_scope"))
            comp = clean_str(row.get("company_id"))
            met = clean_str(row.get("metric_id"))
            if r_scope:
                obs_scopes.setdefault(sg, set()).add(r_scope)
            if comp:
                obs_companies.setdefault(sg, set()).add(comp)
            if met:
                obs_metrics.setdefault(sg, set()).add(met)

        ordered_groups = list(dict.fromkeys([*raw_scope_cfg.keys(), *sorted(obs_scopes.keys())]))
        scope_groups: list[ScopeGroupMetadata] = []
        for sg in ordered_groups:
            cfg_entry = raw_scope_cfg.get(sg, {})
            compat = list(cfg_entry.get("compatible_scopes", [])) if isinstance(cfg_entry, dict) else []
            for s in sorted(obs_scopes.get(sg, set())):
                if s not in compat:
                    compat.append(s)
            desc = (
                str(cfg_entry.get("description", "")).strip()
                if isinstance(cfg_entry, dict)
                else ""
            )
            scope_groups.append(
                ScopeGroupMetadata(
                    scope_group=sg,
                    description=desc,
                    compatible_scopes=compat,
                    observed_companies=sorted(obs_companies.get(sg, set())),
                    observed_metrics=sorted(obs_metrics.get(sg, set())),
                )
            )

        comp_df = query_comparable_peer_groups(db=db, industry_id=norm_industry)
        comparable_series = comparable_series_from_df(comp_df)
        total_series = len(comparable_series)
        peer_comparable = sum(1 for item in comparable_series if item.is_peer_comparable)

        return ScopeCatalogResponse(
            industry_id=norm_industry,
            scope_groups=scope_groups,
            comparable_series=comparable_series,
            total_series=total_series,
            peer_comparable_series=peer_comparable,
            limitations=[
                "Only series sharing identical scope_group, canonical_unit, and default_currency are peer-comparable."
            ],
        )

    return get_ro_cache().get_or_compute(
        db_path=db.db_path,
        namespace="catalog.scopes",
        key=norm_industry,
        builder=_compute,
    )
