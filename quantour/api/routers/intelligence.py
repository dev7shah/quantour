"""Deterministic, evidence-backed analytical insights endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.converters import insight_to_model
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.public_bundle import read_public_json
from quantour.api.schemas import InsightCategoryLiteral, InsightItemModel, InsightsListResponse
from quantour.api.utils import period_in_range
from quantour.core.database import QuantourDatabase
from quantour.core.public_bundle import PUBLIC_OVERVIEWS
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER, generate_insights

router = APIRouter(tags=["Intelligence"])


def _matches_metric(item: InsightItemModel, metric_id: str) -> bool:
    target = metric_id.strip().lower()
    if any(
        sm.metric_id and target in sm.metric_id.lower()
        for sm in item.supporting_metrics
    ):
        return True
    if target in item.insight_id.lower() or target in item.formula.lower():
        return True
    if target == "market_share" and item.rule_id == "RULE_MARKET_CONCENTRATION_AND_SHARE_SHIFT":
        return True
    if target == "ebitda_margin" and item.rule_id in {
        "RULE_MARGIN_COMPRESSION_DESPITE_REV_GROWTH",
        "RULE_INDAS116_ACCOUNTING_WEDGE",
    }:
        return True
    if target == "capex" and item.rule_id == "RULE_CAPEX_INTENSITY_SURGE":
        return True
    banking_rule_map = {
        "net_interest_income": ("BANK_NII",),
        "net_interest_margin": ("BANK_NIM", "BANK_NII", "BANK_PEER"),
        "gross_npa_ratio": ("BANK_ASSET_QUALITY", "BANK_PEER"),
        "net_npa_ratio": ("BANK_ASSET_QUALITY",),
        "provision_coverage_ratio": ("BANK_ASSET_QUALITY",),
        "advances": ("BANK_LOAN", "BANK_SECTOR"),
        "deposits": ("BANK_LOAN", "BANK_SECTOR"),
        "credit_to_deposit_ratio": ("BANK_LOAN", "BANK_SECTOR"),
        "casa_ratio": ("BANK_CASA",),
        "crar": ("BANK_CAPITAL",),
        "cet1_ratio": ("BANK_CAPITAL",),
        "profit_after_tax": ("BANK_PROFITABILITY",),
        "cost_to_income_ratio": ("BANK_PROFITABILITY",),
        "roa": ("BANK_PROFITABILITY",),
    }
    if any(item.rule_id.startswith(p) for p in banking_rule_map.get(target, ())):
        return True
    return False


def get_insight_models(
    industry_id: str, settings: ApiSettings, db: QuantourDatabase,
) -> list[InsightItemModel]:
    snapshot = read_public_json(settings, PUBLIC_OVERVIEWS) or {}
    items = snapshot.get("insights_by_industry", {}).get(industry_id)
    if items is not None:
        return [InsightItemModel.model_validate(item) for item in items]

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="intelligence.insights",
        key=(industry_id, getattr(db, "allow_local_sources", True), settings.raw_dir.as_posix()),
        builder=lambda: [
            insight_to_model(ins) for ins in generate_insights(industry_id, db=db, raw_dir=settings.raw_dir)
        ],
    )


@router.get(
    "/insights",
    response_model=InsightsListResponse,
    summary="List deterministic, source-cited analytical insights",
)
def list_insights(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    company_id: str | None = Query(default=None, description="Optional company filter (e.g., jio, airtel, vi, hdfc, icici, axis)."),
    metric_id: str | None = Query(default=None, description="Optional metric filter (e.g., revenue, arpu, net_interest_margin, gross_npa_ratio)."),
    category: InsightCategoryLiteral | None = Query(default=None, description="Optional deterministic insight category filter."),
    period_id: str | None = Query(default=None, description="Optional period filter (matches exact period or enclosing range)."),
    scope_group: str | None = Query(default=None, description="Optional scope_group filter."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> InsightsListResponse:
    """Return deterministic, zero-LLM insights backed by validated filings and official sources."""
    norm_industry = validate_supported_industry(industry_id)
    all_models = get_insight_models(norm_industry, settings, db)

    categories_available = list(dict.fromkeys(m.category for m in all_models))
    filtered = all_models
    if company_id is not None:
        cid = company_id.strip().lower()
        filtered = [m for m in filtered if m.company_id.lower() == cid]
    if scope_group is not None:
        sg = scope_group.strip().lower()
        filtered = [m for m in filtered if m.scope_group.lower() == sg]
    if category is not None:
        filtered = [m for m in filtered if m.category == category]
    if period_id is not None:
        pid = period_id.strip()
        filtered = [
            m
            for m in filtered
            if period_in_range(pid, m.period_range)
            or any(sm.period and period_in_range(pid, sm.period) for sm in m.supporting_metrics)
        ]
    if metric_id is not None:
        filtered = [m for m in filtered if _matches_metric(m, metric_id)]

    return InsightsListResponse(
        industry_id=norm_industry,
        total=len(filtered),
        categories_available=categories_available,
        non_causal_disclaimer=NON_CAUSAL_DISCLAIMER,
        items=filtered,
    )
