"""Deterministic, evidence-backed analytical insights endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from quantour.api.converters import insight_to_model
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.schemas import InsightCategoryLiteral, InsightItemModel, InsightsListResponse
from quantour.api.utils import period_in_range
from quantour.core.database import QuantourDatabase
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER, generate_telecom_insights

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
    return False


@router.get(
    "/insights",
    response_model=InsightsListResponse,
    summary="List deterministic, source-cited analytical insights",
)
def list_insights(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    company_id: str | None = Query(default=None, description="Optional company filter (e.g., jio, airtel, vi, sector_top3)."),
    metric_id: str | None = Query(default=None, description="Optional metric filter (e.g., revenue, arpu, ebitda_margin, capex, subscribers, market_share)."),
    category: InsightCategoryLiteral | None = Query(default=None, description="Optional deterministic insight category filter."),
    period_id: str | None = Query(default=None, description="Optional period filter (matches exact period or enclosing range)."),
    scope_group: str | None = Query(default=None, description="Optional scope_group filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> InsightsListResponse:
    """Return deterministic, zero-LLM insights backed by validated filings and official sources."""
    norm_industry = validate_supported_industry(industry_id)
    raw_insights = generate_telecom_insights(db=db) if norm_industry == "telecom" else []
    all_models = [insight_to_model(ins) for ins in raw_insights]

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
