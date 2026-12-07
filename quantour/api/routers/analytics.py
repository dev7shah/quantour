"""Read-only Phase 3 analytical endpoints for Quantour Phase 4."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from quantour.analytics.engine import (
    compare_entities,
    compute_cagr,
    compute_growth_series,
    compute_indexed_trend,
    compute_moving_average,
    compute_peer_aggregates,
    compute_peer_ranking,
    compute_period_change,
    detect_metric_anomalies,
    get_coverage_diagnostics,
)
from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.converters import (
    anomaly_to_model,
    cagr_to_model,
    capex_result_to_model,
    collect_unavailable_peer_diagnostics,
    comparison_to_model,
    coverage_cells_from_df,
    decomposition_to_model,
    dedup_diagnostic_models,
    dedup_source_models,
    dedup_strings,
    diagnostic_to_model,
    growth_to_model,
    hhi_to_model,
    indas116_result_to_model,
    indexed_to_model,
    ma_to_model,
    peer_agg_to_model,
    peer_rank_to_model,
    source_ref_to_model,
)
from quantour.api.dependencies import (
    compute_dataset_version,
    get_ro_db,
    validate_catalog_ids,
    validate_supported_industry,
)
from quantour.api.errors import InvalidParameterError, UnsupportedIndustryError
from quantour.api.public_bundle import read_public_json
from quantour.api.routers.intelligence import get_insight_models
from quantour.api.schemas import (
    BankingMetricBundleModel,
    BankingOverviewHistoricalSeriesModel,
    BankingOverviewKpisModel,
    BankingOverviewResponse,
    BankingPillarAnalyticsResponse,
    BankingSectorContextItemModel,
    BankingSectorContextResponse,
    BenchmarkMatrixPeriodItem,
    BenchmarkMatrixResponse,
    CapexIntensityResponse,
    CompetitiveBenchmarkResponse,
    DiagnosticMessageModel,
    GrowthAnalyticsResponse,
    HistoricalComparisonModel,
    IndAs116ReconciliationResponse,
    MarketOverviewCoverageSummaryModel,
    MarketOverviewHistoricalSeriesModel,
    MarketOverviewKpisModel,
    MarketOverviewResponse,
    MarketShareHHIResponse,
    PeerAggregateModel,
    PeerRankEntryModel,
    QuarantinedShareRecordModel,
    SourceReferenceModel,
    TelecomDecompositionResponse,
    TieMethodLiteral,
    TimeseriesResponse,
)
from quantour.api.utils import (
    clean_float,
    clean_req_str,
    clean_str,
    parse_multi_value_param,
    parse_quarter_seq,
)
from quantour.core.database import QuantourDatabase
from quantour.core.public_bundle import PUBLIC_OVERVIEWS
from quantour.core.sql_queries import (
    execute_readonly_sql,
    query_data_coverage_gaps,
    query_valid_observations,
)
from quantour.industries.banking.analytics import (
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
)
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_ebitda_margin,
    analyze_market_share,
    analyze_subscriber_growth,
    benchmark_arpu,
    compare_indas116_vs_cash_ebitda,
    decompose_revenue_growth,
)
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER

router = APIRouter(prefix="/analytics", tags=["Analytics"])


def _require_telecom(industry_id: str) -> str:
    norm = validate_supported_industry(industry_id)
    if norm != "telecom":
        raise UnsupportedIndustryError(norm, ["telecom"])
    return norm


def _require_banking(industry_id: str) -> str:
    norm = validate_supported_industry(industry_id)
    if norm != "banking":
        raise UnsupportedIndustryError(norm, ["banking"])
    return norm


def _resolve_latest_period_id(db: QuantourDatabase, industry_id: str | None = None) -> str:
    if industry_id:
        df = execute_readonly_sql(
            """
            SELECT rp.period_id
            FROM reporting_periods rp
            WHERE EXISTS (
                SELECT 1 FROM observations o
                WHERE o.period_id = rp.period_id AND o.industry_id = ?
            )
            ORDER BY rp.period_start_date DESC
            LIMIT 1
            """,
            params=[industry_id],
            db=db,
        )
        if not df.empty:
            return clean_req_str(df["period_id"].iloc[0])
    df = execute_readonly_sql(
        "SELECT period_id FROM reporting_periods ORDER BY period_start_date DESC LIMIT 1",
        db=db,
    )
    if df.empty:
        raise InvalidParameterError("No reporting periods are populated in the database.")
    return clean_req_str(df["period_id"].iloc[0])


def _get_period_seq_map(db: QuantourDatabase) -> dict[str, int]:
    df = execute_readonly_sql(
        """
        SELECT period_id, DENSE_RANK() OVER (ORDER BY period_start_date) AS period_seq
        FROM reporting_periods
        ORDER BY period_start_date ASC
        """,
        db=db,
    )
    out: dict[str, int] = {}
    for _, row in df.iterrows():
        pid = clean_req_str(row.get("period_id"))
        q_seq = parse_quarter_seq(pid)
        out[pid] = q_seq if q_seq is not None else int(row.get("period_seq", 0))
    return out


def _empty_peer_aggregate(
    *,
    metric_id: str,
    period_id: str,
    scope_group: str | None,
    reporting_scope: str | None,
    unit: str = "UNKNOWN",
    currency: str = "UNKNOWN",
) -> PeerAggregateModel:
    return PeerAggregateModel(
        metric_id=metric_id,
        period=period_id,
        reporting_scope=reporting_scope or "",
        scope_group=scope_group or "",
        unit=unit,
        currency=currency,
        company_count=0,
        companies=[],
        formula="unweighted_mean = mean(x_i); weighted_mean = sum(w_i * x_i) / sum(w_i)",
        status="insufficient_data",
    )


def _build_market_share_response(
    *,
    industry_id: str,
    min_covered_share: float,
    ms_raw: dict[str, object],
    as_of_period: str | None = None,
) -> MarketShareHHIResponse:
    growth_models = [growth_to_model(g) for g in ms_raw.get("growth_series", [])]  # type: ignore[arg-type]
    hhi_models = [hhi_to_model(h) for h in ms_raw.get("hhi_concentration", [])]  # type: ignore[arg-type]
    valid_hhis = [h for h in hhi_models if h.status == "ok" and (as_of_period is None or h.period <= as_of_period)]
    latest_valid_hhi = valid_hhis[-1] if valid_hhis else None

    quarantined_models = [
        QuarantinedShareRecordModel(
            company_id=clean_req_str(rec.get("company_id")),
            period_id=clean_req_str(rec.get("period_id")),
            canonical_value=clean_float(rec.get("canonical_value")),
            source_id=clean_req_str(rec.get("source_id")),
            review_reason=clean_str(rec.get("review_reason")),
        )
        for rec in ms_raw.get("quarantined_records", [])  # type: ignore[attr-defined]
    ]
    sources = dedup_source_models(
        [
            *[s for g in growth_models for s in g.sources],
            *[s for h in hhi_models for s in h.sources],
        ]
    )
    diags = dedup_diagnostic_models(
        [
            *[d for g in growth_models for d in g.diagnostics],
            *[d for h in hhi_models for d in h.diagnostics],
        ]
    )
    limitations = dedup_strings(
        [
            *[str(x) for x in ms_raw.get("limitations", [])],  # type: ignore[attr-defined]
            *[l for h in hhi_models for l in h.limitations],
        ]
    )
    return MarketShareHHIResponse(
        industry_id=industry_id,
        min_covered_share=min_covered_share,
        growth_series=growth_models,
        hhi_concentration=hhi_models,
        latest_valid_hhi=latest_valid_hhi,
        quarantined_records=quarantined_models,
        sources=sources,
        diagnostics=diags,
        limitations=limitations,
    )


def _compute_benchmark_bundle(
    db: QuantourDatabase,
    *,
    industry_id: str,
    metric_id: str,
    period_id: str,
    scope_group: str | None,
    reporting_scope: str | None,
    company_ids: list[str] | None,
    tie_method: TieMethodLiteral,
    higher_is_better: bool,
    weight_metric_id: str | None,
    include_sum: bool,
    strict: bool,
) -> CompetitiveBenchmarkResponse:
    company_filter: str | list[str] | None = (
        company_ids[0] if company_ids and len(company_ids) == 1 else company_ids
    )

    if (
        industry_id == "telecom"
        and metric_id == "arpu"
        and reporting_scope is None
        and tie_method == "min"
        and higher_is_better is True
        and include_sum is False
        and weight_metric_id is None
    ):
        raw = benchmark_arpu(
            period_id=period_id,
            scope_group=scope_group,
            company_id=company_filter,
            raise_on_incompatible=strict,
            db=db,
        )
        rankings = [peer_rank_to_model(r) for r in raw["rankings"]]
        aggregate = peer_agg_to_model(raw["aggregate"])
        sources = [source_ref_to_model(s) for s in raw["sources"]]
        diags = [diagnostic_to_model(d) for d in raw["diagnostics"]]
        limitations = list(raw["limitations"])

        extra_diags, extra_sources = collect_unavailable_peer_diagnostics(
            db,
            industry_id=industry_id,
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            company_ids=company_ids,
            ranked_companies={r.company_id for r in rankings},
        )
        all_diags = dedup_diagnostic_models([*diags, *extra_diags])
        all_sources = dedup_source_models([*sources, *extra_sources])
        return CompetitiveBenchmarkResponse(
            industry_id=industry_id,
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group or aggregate.scope_group,
            status=raw["status"],
            unit=raw["unit"],
            currency=raw["currency"],
            formula=raw["formula"],
            tie_method=tie_method,
            higher_is_better=higher_is_better,
            rankings=rankings,
            aggregate=aggregate,
            sources=all_sources,
            diagnostics=all_diags,
            limitations=limitations,
        )

    rank_entries = compute_peer_ranking(
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_id=company_filter,
        higher_is_better=higher_is_better,
        tie_method=tie_method,
        db=db,
        industry_id=industry_id,
        raise_on_incompatible=strict,
    )
    agg_res = compute_peer_aggregates(
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_id=company_filter,
        weight_metric_id=weight_metric_id,
        include_sum=include_sum,
        db=db,
        industry_id=industry_id,
        raise_on_incompatible=strict,
    )
    rankings = [peer_rank_to_model(r) for r in rank_entries]
    aggregate = peer_agg_to_model(agg_res)

    extra_diags, extra_sources = collect_unavailable_peer_diagnostics(
        db,
        industry_id=industry_id,
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_ids=company_ids,
        ranked_companies={r.company_id for r in rankings},
    )
    all_diags = dedup_diagnostic_models(
        [*aggregate.diagnostics, *(d for r in rankings for d in r.diagnostics), *extra_diags]
    )
    all_sources = dedup_source_models(
        [*aggregate.sources, *(s for r in rankings for s in r.sources), *extra_sources]
    )
    limitations = dedup_strings(
        [*aggregate.limitations, *(l for r in rankings for l in r.limitations)]
    )

    if aggregate.status == "blocked" or any(r.status == "blocked" for r in rankings):
        overall_status = "blocked"
    elif aggregate.status == "insufficient_data" and not rankings:
        overall_status = "insufficient_data"
    else:
        overall_status = aggregate.status

    return CompetitiveBenchmarkResponse(
        industry_id=industry_id,
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group or aggregate.scope_group or None,
        status=overall_status,
        unit=aggregate.unit,
        currency=aggregate.currency,
        formula=rank_entries[0].formula if rank_entries else aggregate.formula,
        tie_method=tie_method,
        higher_is_better=higher_is_better,
        rankings=rankings,
        aggregate=aggregate,
        sources=all_sources,
        diagnostics=all_diags,
        limitations=limitations,
    )


def _public_overview(
    settings: ApiSettings,
    industry: str,
    period_id: str | None,
    scope_group: str,
) -> dict | None:
    snapshot = read_public_json(settings, PUBLIC_OVERVIEWS)
    if not snapshot:
        return None
    overview = (
        snapshot["overview_by_period"].get(industry, {}).get(period_id)
        if period_id
        else snapshot.get(f"{industry}_overview")
    )
    if overview and overview["scope_group"] == scope_group:
        return overview
    return None


@router.get(
    "/market-overview",
    response_model=MarketOverviewResponse,
    summary="Executive overview of covered peer KPIs, trajectories, HHI, insights, and coverage",
)
def get_market_overview(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    period_id: str | None = Query(default=None, description="Target quarter ID (defaults to latest period)."),
    scope_group: str = Query(default="india_operator_reported", description="Primary comparable scope group."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> MarketOverviewResponse:
    """Return covered peer aggregates, weighted margins, ARPU, historical series, TRAI HHI, and top insights."""
    norm_industry = _require_telecom(industry_id)
    if not getattr(db, "read_only", False):
        raise PermissionError("Operation requires a strictly read-only database handle.")
    precomputed = _public_overview(settings, norm_industry, period_id, scope_group)
    if precomputed is not None:
        return MarketOverviewResponse.model_validate(precomputed)
    target_period = period_id or _resolve_latest_period_id(db)
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        period_ids=[target_period],
        scope_group=scope_group,
    )
    dataset_version = compute_dataset_version(db, settings.db_path)

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.telecom_overview",
        key=(norm_industry, target_period, scope_group, dataset_version),
        builder=lambda: _build_market_overview_response(
            norm_industry=norm_industry,
            target_period=target_period,
            scope_group=scope_group,
            dataset_version=dataset_version,
            settings=settings,
            db=db,
        ),
    )


def _build_market_overview_response(
    *,
    norm_industry: str,
    target_period: str,
    scope_group: str,
    dataset_version: str,
    settings: ApiSettings,
    db: QuantourDatabase,
) -> MarketOverviewResponse:

    rev_ranks = [
        peer_rank_to_model(r)
        for r in compute_peer_ranking(
            metric_id="revenue",
            period_id=target_period,
            scope_group=scope_group,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    ]
    rev_agg = peer_agg_to_model(
        compute_peer_aggregates(
            metric_id="revenue",
            period_id=target_period,
            scope_group=scope_group,
            include_sum=True,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    )
    sub_ranks = [
        peer_rank_to_model(r)
        for r in compute_peer_ranking(
            metric_id="subscribers",
            period_id=target_period,
            scope_group=scope_group,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    ]
    sub_agg = peer_agg_to_model(
        compute_peer_aggregates(
            metric_id="subscribers",
            period_id=target_period,
            scope_group=scope_group,
            include_sum=True,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    )
    ebitda_agg = peer_agg_to_model(
        compute_peer_aggregates(
            metric_id="ebitda",
            period_id=target_period,
            scope_group=scope_group,
            include_sum=True,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    )

    margin_bundle = analyze_ebitda_margin(
        period_id=target_period,
        scope_group=scope_group,
        db=db,
    )
    margin_aggs = margin_bundle.get("peer_aggregates_by_period", [])
    ebitda_margin_weighted = (
        peer_agg_to_model(margin_aggs[0])
        if margin_aggs
        else _empty_peer_aggregate(
            metric_id="ebitda_margin",
            period_id=target_period,
            scope_group=scope_group,
            reporting_scope=None,
            unit="PERCENT",
            currency="INR",
        )
    )
    ebitda_margin_rankings = [peer_rank_to_model(r) for r in margin_bundle.get("rankings", [])]

    arpu_benchmark = _compute_benchmark_bundle(
        db,
        industry_id=norm_industry,
        metric_id="arpu",
        period_id=target_period,
        scope_group=scope_group,
        reporting_scope=None,
        company_ids=None,
        tie_method="min",
        higher_is_better=True,
        weight_metric_id=None,
        include_sum=False,
        strict=False,
    )

    jpl_ref_list = compute_peer_ranking(
        metric_id="arpu",
        period_id=target_period,
        scope_group="jpl_digital_consolidated",
        db=db,
        industry_id=norm_industry,
        raise_on_incompatible=False,
    )
    jpl_reference_arpu = peer_rank_to_model(jpl_ref_list[0]) if jpl_ref_list else None

    rev_hist = [
        growth_to_model(g)
        for g in compute_growth_series(
            metric_id="revenue",
            scope_group=scope_group,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    ]
    margin_hist = [
        growth_to_model(g)
        for g in compute_growth_series(
            metric_id="ebitda_margin",
            scope_group=scope_group,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    ]
    arpu_hist = [
        growth_to_model(g)
        for g in compute_growth_series(
            metric_id="arpu",
            scope_group=scope_group,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=False,
        )
    ]
    sub_hist_raw = analyze_subscriber_growth(scope_group=scope_group, db=db)
    sub_hist = [growth_to_model(g) for g in sub_hist_raw.get("growth_series", [])]

    ms_raw = analyze_market_share(db=db)
    trai_market_share = _build_market_share_response(
        industry_id=norm_industry,
        min_covered_share=80.0,
        ms_raw=ms_raw,
        as_of_period=target_period,
    )

    all_insights = get_insight_models(norm_industry, settings, db)
    # A finding becomes available in the final quarter of its comparison.
    snapshot_insights = [
        item for item in all_insights
        if item.scope_group == scope_group
        and item.period_range.replace("->", "..").split("..")[-1] == target_period
    ]
    top_insights = snapshot_insights[:5]

    cov_res = get_coverage_diagnostics(industry_id=norm_industry, db=db)
    cov_val = cov_res.value if isinstance(cov_res.value, dict) else {}
    coverage_summary = MarketOverviewCoverageSummaryModel(
        total_cells=int(cov_val.get("total_cells", 0)),
        counts_by_status={str(k): int(v) for k, v in cov_val.get("counts_by_status", {}).items()},
        source_provenance_count=int(cov_val.get("source_provenance_count", 0)),
        diagnostics=[diagnostic_to_model(d) for d in cov_res.diagnostics],
    )

    covered_label = (
        f"Covered operators ({', '.join(rev_agg.companies) or 'none'}) inside scope_group='{scope_group}' — "
        "partial covered peer sum, never a 100% total industry market figure."
    )
    headline_kpis = MarketOverviewKpisModel(
        is_full_market_total=False,
        covered_market_label=covered_label,
        revenue_aggregate=rev_agg,
        revenue_rankings=rev_ranks,
        subscribers_aggregate=sub_agg,
        subscribers_rankings=sub_ranks,
        ebitda_aggregate=ebitda_agg,
        ebitda_margin_weighted=ebitda_margin_weighted,
        ebitda_margin_rankings=ebitda_margin_rankings,
        arpu_benchmark=arpu_benchmark,
        jpl_reference_arpu=jpl_reference_arpu,
    )

    all_sources = dedup_source_models(
        [
            *rev_agg.sources,
            *sub_agg.sources,
            *ebitda_agg.sources,
            *ebitda_margin_weighted.sources,
            *arpu_benchmark.sources,
            *(jpl_reference_arpu.sources if jpl_reference_arpu else []),
            *trai_market_share.sources,
            *(s for g in rev_hist for s in g.sources),
        ]
    )
    all_diags = dedup_diagnostic_models(
        [
            *rev_agg.diagnostics,
            *sub_agg.diagnostics,
            *ebitda_agg.diagnostics,
            *ebitda_margin_weighted.diagnostics,
            *arpu_benchmark.diagnostics,
            *coverage_summary.diagnostics,
        ]
    )
    limitations = dedup_strings(
        [
            "Covered operator aggregates have is_full_market_total=False and exclude BSNL/MTNL and enterprise/non-covered operators.",
            *arpu_benchmark.limitations,
            *[str(x) for x in margin_bundle.get("limitations", [])],
            *trai_market_share.limitations,
        ]
    )

    return MarketOverviewResponse(
        industry_id=norm_industry,
        period_id=target_period,
        scope_group=scope_group,
        dataset_version=dataset_version,
        is_full_market_total=False,
        headline_kpis=headline_kpis,
        historical_series=MarketOverviewHistoricalSeriesModel(
            revenue=rev_hist,
            ebitda_margin=margin_hist,
            arpu=arpu_hist,
            subscribers=sub_hist,
        ),
        trai_market_share=trai_market_share,
        top_insights=top_insights,
        total_insights_count=len(snapshot_insights),
        coverage_summary=coverage_summary,
        sources=all_sources,
        diagnostics=all_diags,
        limitations=limitations,
        non_causal_disclaimer=NON_CAUSAL_DISCLAIMER,
    )


@router.get(
    "/timeseries",
    response_model=TimeseriesResponse,
    summary="Time-series growth, moving average, base-100 index, CAGR, and anomaly detection",
)
def get_timeseries_analytics(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    metric_id: str = Query(description="Canonical metric ID (e.g., revenue, arpu, ebitda_margin)."),
    scope_group: str | None = Query(default=None, description="Comparability scope group."),
    company_ids: list[str] | None = Query(
        default=None,
        description="Optional company filter supporting repeated or comma-separated IDs.",
    ),
    reporting_scope: str | None = Query(default=None, description="Optional reporting scope filter."),
    base_period_id: str | None = Query(default=None, description="Optional anchor period for Base-100 index."),
    ma_window: int = Query(default=4, ge=1, le=20, description="Trailing contiguous moving-average window."),
    min_cagr_periods: int = Query(default=8, ge=2, le=40, description="Minimum periods required to unlock CAGR."),
    min_cagr_years: float = Query(default=2.0, gt=0.0, le=20.0, description="Minimum elapsed years required for CAGR."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> TimeseriesResponse:
    """Compute calendar-aligned QoQ/YoY growth, rolling MA, indexed trend, gated CAGR, and anomalies."""
    norm_industry = validate_supported_industry(industry_id)
    parsed_companies = parse_multi_value_param(company_ids)
    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.timeseries",
        key=(
            norm_industry,
            metric_id,
            scope_group,
            tuple(parsed_companies) if parsed_companies else None,
            reporting_scope,
            base_period_id,
            ma_window,
            min_cagr_periods,
            min_cagr_years,
        ),
        builder=lambda: _compute_timeseries_analytics(
            norm_industry=norm_industry,
            metric_id=metric_id,
            scope_group=scope_group,
            parsed_companies=parsed_companies,
            reporting_scope=reporting_scope,
            base_period_id=base_period_id,
            ma_window=ma_window,
            min_cagr_periods=min_cagr_periods,
            min_cagr_years=min_cagr_years,
            db=db,
        ),
    )


def _compute_timeseries_analytics(
    *,
    norm_industry: str,
    metric_id: str,
    scope_group: str | None,
    parsed_companies: list[str] | None,
    reporting_scope: str | None,
    base_period_id: str | None,
    ma_window: int,
    min_cagr_periods: int,
    min_cagr_years: float,
    db: QuantourDatabase,
) -> TimeseriesResponse:
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        metric_id=metric_id,
        company_ids=parsed_companies,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        period_ids=[base_period_id] if base_period_id else None,
    )

    company_filter: str | list[str] | None = (
        parsed_companies[0] if parsed_companies and len(parsed_companies) == 1 else parsed_companies
    )

    raw_growth = compute_growth_series(
        metric_id=metric_id,
        db=db,
        industry_id=norm_industry,
        company_id=company_filter,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        raise_on_incompatible=True,
    )
    raw_ma = compute_moving_average(
        metric_id=metric_id,
        window=ma_window,
        db=db,
        industry_id=norm_industry,
        company_id=company_filter,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        raise_on_incompatible=True,
    )
    raw_idx = compute_indexed_trend(
        metric_id=metric_id,
        base_period_id=base_period_id,
        db=db,
        industry_id=norm_industry,
        company_id=company_filter,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        raise_on_incompatible=True,
    )
    raw_anomalies = detect_metric_anomalies(
        metric_id=metric_id,
        db=db,
        industry_id=norm_industry,
        company_id=company_filter,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        raise_on_incompatible=True,
    )

    extra_limitations: list[str] = []
    if (
        norm_industry == "telecom"
        and metric_id == "subscribers"
        and (scope_group == "trai_regulatory_wireless" or reporting_scope == "trai_wireless_total")
    ):
        sub_bundle = analyze_subscriber_growth(
            scope_group=scope_group or "trai_regulatory_wireless",
            company_id=company_filter,
            reporting_scope=reporting_scope,
            db=db,
        )
        growth_models = [growth_to_model(g) for g in sub_bundle["growth_series"]]
        if base_period_id is None:
            indexed_models = [indexed_to_model(i) for i in sub_bundle["indexed_series"]]
        else:
            indexed_models = [indexed_to_model(i) for i in raw_idx]
        extra_limitations.extend(str(x) for x in sub_bundle.get("limitations", []))
    elif (
        norm_industry == "telecom"
        and metric_id == "market_share"
        and (scope_group in {None, "trai_regulatory_wireless"})
    ):
        ms_bundle = analyze_market_share(db=db)
        growth_models = [growth_to_model(g) for g in ms_bundle["growth_series"]]
        if parsed_companies:
            comp_set = set(parsed_companies)
            growth_models = [g for g in growth_models if g.company_id in comp_set]
        if reporting_scope:
            growth_models = [g for g in growth_models if g.reporting_scope == reporting_scope]
        indexed_models = [indexed_to_model(i) for i in raw_idx]
        extra_limitations.extend(str(x) for x in ms_bundle.get("limitations", []))
    else:
        growth_models = [growth_to_model(g) for g in raw_growth]
        indexed_models = [indexed_to_model(i) for i in raw_idx]

    ma_models = [ma_to_model(p) for p in raw_ma]
    anomaly_models = [anomaly_to_model(a) for a in raw_anomalies]

    series_keys = sorted({(g.company_id, g.reporting_scope, g.scope_group) for g in growth_models})
    cagr_models = [
        cagr_to_model(
            compute_cagr(
                company_id=comp,
                metric_id=metric_id,
                reporting_scope=r_scope,
                scope_group=s_group,
                min_periods=min_cagr_periods,
                min_years=min_cagr_years,
                db=db,
                industry_id=norm_industry,
                raise_on_incompatible=False,
            )
        )
        for comp, r_scope, s_group in series_keys
    ]

    extra_diags, extra_sources = collect_unavailable_peer_diagnostics(
        db,
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_ids=parsed_companies,
    )

    all_sources = dedup_source_models(
        [
            *(s for g in growth_models for s in g.sources),
            *(s for c in cagr_models for s in c.sources),
            *extra_sources,
        ]
    )
    all_diags = dedup_diagnostic_models(
        [
            *(d for g in growth_models for d in g.diagnostics),
            *(d for i in indexed_models for d in i.diagnostics),
            *(d for c in cagr_models for d in c.diagnostics),
            *extra_diags,
        ]
    )
    limitations = dedup_strings(
        [
            *extra_limitations,
            *(l for g in growth_models for l in g.limitations),
            *(l for i in indexed_models for l in i.limitations),
            *(l for c in cagr_models for l in c.limitations),
        ]
    )

    if any(g.status == "blocked" for g in growth_models):
        overall_status = "blocked"
    elif not growth_models:
        overall_status = "insufficient_data"
    else:
        overall_status = "ok"

    unit = growth_models[0].unit if growth_models else "UNKNOWN"
    currency = growth_models[0].currency if growth_models else "UNKNOWN"
    resolved_scope_group = scope_group or (growth_models[0].scope_group if growth_models else None)

    return TimeseriesResponse(
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=resolved_scope_group,
        reporting_scope=reporting_scope,
        status=overall_status,
        unit=unit,
        currency=currency,
        ma_window=ma_window,
        min_cagr_periods=min_cagr_periods,
        min_cagr_years=min_cagr_years,
        growth_series=growth_models,
        moving_average_series=ma_models,
        indexed_series=indexed_models,
        cagr_results=cagr_models,
        anomalies=anomaly_models,
        sources=all_sources,
        diagnostics=all_diags,
        limitations=limitations,
    )


@router.get(
    "/growth",
    response_model=GrowthAnalyticsResponse,
    summary="QoQ/YoY growth rates, period-over-period comparisons, and gated CAGR",
)
def get_growth_analytics(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    metric_id: str = Query(description="Canonical metric ID."),
    scope_group: str | None = Query(default=None, description="Comparability scope group."),
    company_id: str | None = Query(default=None, description="Optional company filter."),
    reporting_scope: str | None = Query(default=None, description="Optional reporting scope filter."),
    start_period_id: str | None = Query(default=None, description="Optional start period filter."),
    end_period_id: str | None = Query(default=None, description="Optional end period filter."),
    min_cagr_periods: int = Query(default=8, ge=2, le=40, description="Minimum periods required for CAGR."),
    min_cagr_years: float = Query(default=2.0, gt=0.0, le=20.0, description="Minimum years required for CAGR."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> GrowthAnalyticsResponse:
    """Compute growth rates, endpoint period change, and coverage-gated CAGR."""
    norm_industry = validate_supported_industry(industry_id)
    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.growth",
        key=(
            norm_industry,
            metric_id,
            scope_group,
            company_id,
            reporting_scope,
            start_period_id,
            end_period_id,
            min_cagr_periods,
            min_cagr_years,
        ),
        builder=lambda: _compute_growth_analytics(
            norm_industry=norm_industry,
            metric_id=metric_id,
            scope_group=scope_group,
            company_id=company_id,
            reporting_scope=reporting_scope,
            start_period_id=start_period_id,
            end_period_id=end_period_id,
            min_cagr_periods=min_cagr_periods,
            min_cagr_years=min_cagr_years,
            db=db,
        ),
    )


def _compute_growth_analytics(
    *,
    norm_industry: str,
    metric_id: str,
    scope_group: str | None,
    company_id: str | None,
    reporting_scope: str | None,
    start_period_id: str | None,
    end_period_id: str | None,
    min_cagr_periods: int,
    min_cagr_years: float,
    db: QuantourDatabase,
) -> GrowthAnalyticsResponse:
    period_checks = [p for p in (start_period_id, end_period_id) if p is not None]
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        metric_id=metric_id,
        period_ids=period_checks or None,
        company_ids=[company_id] if company_id else None,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
    )

    seq_map = _get_period_seq_map(db)
    start_seq = seq_map.get(start_period_id) if start_period_id else None
    end_seq = seq_map.get(end_period_id) if end_period_id else None
    if start_seq is not None and end_seq is not None and start_seq >= end_seq:
        raise InvalidParameterError(
            f"Invalid growth period range '{start_period_id}..{end_period_id}': "
            "end_period_id must be strictly after start_period_id.",
            code="INVALID_PERIOD_RANGE",
            details={"start_period_id": start_period_id, "end_period_id": end_period_id},
        )

    raw_growth = compute_growth_series(
        metric_id=metric_id,
        db=db,
        industry_id=norm_industry,
        company_id=company_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        raise_on_incompatible=True,
    )
    growth_models = [growth_to_model(g) for g in raw_growth]
    if start_seq is not None:
        growth_models = [g for g in growth_models if g.period_seq >= start_seq]
    if end_seq is not None:
        growth_models = [g for g in growth_models if g.period_seq <= end_seq]

    by_series: dict[tuple[str, str, str], list[str]] = {}
    for g in growth_models:
        by_series.setdefault((g.company_id, g.reporting_scope, g.scope_group), []).append(g.period)

    comparisons: list[HistoricalComparisonModel] = []
    cagr_models = []
    for (comp, r_scope, s_group), p_list in sorted(by_series.items()):
        eff_start = start_period_id or p_list[0]
        eff_end = end_period_id or p_list[-1]
        if eff_start != eff_end:
            comparisons.append(
                comparison_to_model(
                    compute_period_change(
                        company_id=comp,
                        metric_id=metric_id,
                        start_period_id=eff_start,
                        end_period_id=eff_end,
                        reporting_scope=r_scope,
                        scope_group=s_group,
                        db=db,
                        industry_id=norm_industry,
                        raise_on_incompatible=False,
                    )
                )
            )
        cagr_models.append(
            cagr_to_model(
                compute_cagr(
                    company_id=comp,
                    metric_id=metric_id,
                    reporting_scope=r_scope,
                    scope_group=s_group,
                    start_period_id=start_period_id,
                    end_period_id=end_period_id,
                    min_periods=min_cagr_periods,
                    min_years=min_cagr_years,
                    db=db,
                    industry_id=norm_industry,
                    raise_on_incompatible=False,
                )
            )
        )

    extra_diags, extra_sources = collect_unavailable_peer_diagnostics(
        db,
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_ids=[company_id] if company_id else None,
    )
    all_sources = dedup_source_models(
        [
            *(s for g in growth_models for s in g.sources),
            *(s for c in cagr_models for s in c.sources),
            *extra_sources,
        ]
    )
    all_diags = dedup_diagnostic_models(
        [
            *(d for g in growth_models for d in g.diagnostics),
            *(d for p in comparisons for d in p.diagnostics),
            *(d for c in cagr_models for d in c.diagnostics),
            *extra_diags,
        ]
    )
    limitations = dedup_strings(
        [
            *(l for g in growth_models for l in g.limitations),
            *(l for p in comparisons for l in p.limitations),
            *(l for c in cagr_models for l in c.limitations),
        ]
    )

    unit = growth_models[0].unit if growth_models else "UNKNOWN"
    currency = growth_models[0].currency if growth_models else "UNKNOWN"
    status = "ok" if growth_models else "insufficient_data"

    return GrowthAnalyticsResponse(
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=scope_group or (growth_models[0].scope_group if growth_models else None),
        company_id=company_id,
        reporting_scope=reporting_scope,
        start_period_id=start_period_id,
        end_period_id=end_period_id,
        status=status,
        unit=unit,
        currency=currency,
        growth_series=growth_models,
        period_comparisons=comparisons,
        cagr_results=cagr_models,
        sources=all_sources,
        diagnostics=all_diags,
        limitations=limitations,
    )


@router.get(
    "/benchmarks",
    response_model=CompetitiveBenchmarkResponse,
    summary="Scope-isolated cross-sectional peer rankings and aggregates",
)
def get_competitive_benchmarks(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    metric_id: str = Query(description="Canonical metric ID."),
    period_id: str = Query(description="Target reporting period ID."),
    scope_group: str | None = Query(default=None, description="Comparability scope group."),
    company_ids: list[str] | None = Query(
        default=None,
        description="Optional company filter supporting repeated or comma-separated IDs.",
    ),
    reporting_scope: str | None = Query(default=None, description="Optional reporting scope filter."),
    tie_method: TieMethodLiteral = Query(default="min", description="Tie ranking rule: min, dense, or average."),
    higher_is_better: bool = Query(default=True, description="Rank descending when True, ascending when False."),
    weight_metric_id: str | None = Query(default=None, description="Optional peer weight metric ID."),
    include_sum: bool = Query(default=False, description="Include peer sum when metric is peer-summable."),
    strict: bool = Query(default=True, description="When True, comparability/additivity violations raise HTTP 422."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> CompetitiveBenchmarkResponse:
    """Rank peers and compute aggregates strictly inside compatible scopes/units/currencies."""
    norm_industry = validate_supported_industry(industry_id)
    parsed_companies = parse_multi_value_param(company_ids)

    def _compute() -> CompetitiveBenchmarkResponse:
        validate_catalog_ids(
            db,
            industry_id=norm_industry,
            metric_id=metric_id,
            period_ids=[period_id],
            company_ids=parsed_companies,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
        )
        if weight_metric_id is not None:
            validate_catalog_ids(db, industry_id=norm_industry, metric_id=weight_metric_id)

        return _compute_benchmark_bundle(
            db,
            industry_id=norm_industry,
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            company_ids=parsed_companies,
            tie_method=tie_method,
            higher_is_better=higher_is_better,
            weight_metric_id=weight_metric_id,
            include_sum=include_sum,
            strict=strict,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.benchmarks",
        key=(
            norm_industry,
            metric_id,
            period_id,
            scope_group,
            tuple(parsed_companies) if parsed_companies else None,
            reporting_scope,
            tie_method,
            higher_is_better,
            weight_metric_id,
            include_sum,
            strict,
        ),
        builder=_compute,
    )


@router.get(
    "/benchmarks/matrix",
    response_model=BenchmarkMatrixResponse,
    summary="Multi-period matrix of peer rankings, aggregates, and cell coverage status",
)
def get_benchmark_matrix(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    metric_id: str = Query(description="Canonical metric ID."),
    scope_group: str = Query(description="Comparability scope group."),
    company_ids: list[str] | None = Query(
        default=None,
        description="Optional company filter supporting repeated or comma-separated IDs.",
    ),
    tie_method: TieMethodLiteral = Query(default="min", description="Tie ranking rule: min, dense, or average."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BenchmarkMatrixResponse:
    """Return chronological rankings, aggregates, and coverage status cells for heatmaps and trends."""
    norm_industry = validate_supported_industry(industry_id)
    parsed_companies = parse_multi_value_param(company_ids)
    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.benchmarks_matrix",
        key=(
            norm_industry,
            metric_id,
            scope_group,
            tuple(parsed_companies) if parsed_companies else None,
            tie_method,
        ),
        builder=lambda: _compute_benchmark_matrix(
            norm_industry=norm_industry,
            metric_id=metric_id,
            scope_group=scope_group,
            parsed_companies=parsed_companies,
            tie_method=tie_method,
            db=db,
        ),
    )


def _compute_benchmark_matrix(
    *,
    norm_industry: str,
    metric_id: str,
    scope_group: str,
    parsed_companies: list[str] | None,
    tie_method: TieMethodLiteral,
    db: QuantourDatabase,
) -> BenchmarkMatrixResponse:
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        metric_id=metric_id,
        company_ids=parsed_companies,
        scope_group=scope_group,
    )

    m_df = execute_readonly_sql(
        "SELECT canonical_unit, aggregation_method FROM metrics WHERE industry_id = ? AND metric_id = ?",
        [norm_industry, metric_id],
        db=db,
    )
    agg_method = clean_req_str(m_df["aggregation_method"].iloc[0]) if not m_df.empty else ""
    include_sum = agg_method == "flow_sum"

    default_weight_metric: str | None = {
        "arpu": "subscribers",
        "ebitda_margin": "revenue",
        "credit_to_deposit_ratio": "deposits",
        "cost_to_income_ratio": "operating_income",
        "net_npa_ratio": "advances",
        "roa": "total_assets",
    }.get(metric_id)
    higher_is_better = metric_id not in {
        "gross_npa_ratio",
        "net_npa_ratio",
        "gross_npa",
        "cost_to_income_ratio",
        "credit_to_deposit_ratio",
        "interest_expense",
    }

    periods_df = execute_readonly_sql(
        "SELECT period_id, fiscal_period_code, period_label FROM reporting_periods ORDER BY period_start_date ASC",
        db=db,
    )

    company_filter: str | list[str] | None = (
        parsed_companies[0] if parsed_companies and len(parsed_companies) == 1 else parsed_companies
    )

    period_items: list[BenchmarkMatrixPeriodItem] = []
    all_sources: list[SourceReferenceModel] = []
    all_diags: list[DiagnosticMessageModel] = []
    all_limitations: list[str] = []
    matrix_unit = "UNKNOWN"
    matrix_currency = "UNKNOWN"

    for _, prow in periods_df.iterrows():
        pid = clean_req_str(prow.get("period_id"))
        eff_weight: str | None = None
        if default_weight_metric is not None:
            w_df = query_valid_observations(
                db=db,
                industry_id=norm_industry,
                metric_id=default_weight_metric,
                period_id=pid,
                scope_group=scope_group,
                company_id=company_filter,
            )
            if not w_df.empty:
                eff_weight = default_weight_metric

        bundle = _compute_benchmark_bundle(
            db,
            industry_id=norm_industry,
            metric_id=metric_id,
            period_id=pid,
            scope_group=scope_group,
            reporting_scope=None,
            company_ids=parsed_companies,
            tie_method=tie_method,
            higher_is_better=higher_is_better,
            weight_metric_id=eff_weight,
            include_sum=include_sum,
            strict=False,
        )
        if matrix_unit == "UNKNOWN" and bundle.unit != "UNKNOWN":
            matrix_unit = bundle.unit
        if matrix_currency == "UNKNOWN" and bundle.currency != "UNKNOWN":
            matrix_currency = bundle.currency

        period_items.append(
            BenchmarkMatrixPeriodItem(
                period_id=pid,
                fiscal_period_code=clean_req_str(prow.get("fiscal_period_code")),
                period_label=clean_req_str(prow.get("period_label")),
                status=bundle.status,
                rankings=bundle.rankings,
                aggregate=bundle.aggregate,
                diagnostics=bundle.diagnostics,
            )
        )
        all_sources.extend(bundle.sources)
        all_diags.extend(bundle.diagnostics)
        all_limitations.extend(bundle.limitations)

    gaps_df = query_data_coverage_gaps(
        db=db,
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=scope_group,
        company_id=company_filter,
    )
    coverage_cells = coverage_cells_from_df(gaps_df)

    return BenchmarkMatrixResponse(
        industry_id=norm_industry,
        metric_id=metric_id,
        scope_group=scope_group,
        tie_method=tie_method,
        unit=matrix_unit,
        currency=matrix_currency,
        periods=period_items,
        coverage_cells=coverage_cells,
        sources=dedup_source_models(all_sources),
        diagnostics=dedup_diagnostic_models(all_diags),
        limitations=dedup_strings(all_limitations),
    )


@router.get(
    "/compare/entities",
    response_model=HistoricalComparisonModel,
    summary="Head-to-head comparable peer comparison for a single period",
)
def compare_two_entities(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    company_a: str = Query(description="Baseline company ID."),
    company_b: str = Query(description="Comparison company ID."),
    metric_id: str = Query(description="Canonical metric ID."),
    period_id: str = Query(description="Reporting period ID."),
    scope_group: str | None = Query(default=None, description="Comparability scope group."),
    reporting_scope: str | None = Query(default=None, description="Optional reporting scope filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> HistoricalComparisonModel:
    """Compare two comparable entities in the exact same period, unit, currency, and scope_group."""
    norm_industry = validate_supported_industry(industry_id)

    def _compute() -> HistoricalComparisonModel:
        validate_catalog_ids(
            db,
            industry_id=norm_industry,
            metric_id=metric_id,
            period_ids=[period_id],
            company_ids=[company_a, company_b],
            scope_group=scope_group,
            reporting_scope=reporting_scope,
        )

        res = compare_entities(
            company_a=company_a,
            company_b=company_b,
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            db=db,
            industry_id=norm_industry,
            raise_on_incompatible=True,
        )
        model = comparison_to_model(res)

        if model.status != "ok":
            extra_diags, extra_sources = collect_unavailable_peer_diagnostics(
                db,
                industry_id=norm_industry,
                metric_id=metric_id,
                period_id=period_id,
                scope_group=scope_group,
                reporting_scope=reporting_scope,
                company_ids=[company_a, company_b],
            )
            model = model.model_copy(
                update={
                    "diagnostics": dedup_diagnostic_models([*model.diagnostics, *extra_diags]),
                    "sources": dedup_source_models([*model.sources, *extra_sources]),
                }
            )
        return model

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.compare_entities",
        key=(norm_industry, company_a, company_b, metric_id, period_id, scope_group, reporting_scope),
        builder=_compute,
    )


@router.get(
    "/telecom/market-share",
    response_model=MarketShareHHIResponse,
    summary="TRAI wireless subscriber market shares and coverage-gated HHI concentration",
)
def get_telecom_market_share(
    industry_id: str = Query(default="telecom", description="Supported industry ID (telecom)."),
    period_id: str | None = Query(default=None, description="Optional quarter filter."),
    min_covered_share: float = Query(default=80.0, ge=0.0, le=100.0, description="Minimum valid covered market share (%) required to compute HHI."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> MarketShareHHIResponse:
    """Return TRAI wireless shares, HHI lower/upper bounds, structural break caveats, and quarantined quarters."""
    norm_industry = _require_telecom(industry_id)

    def _compute() -> MarketShareHHIResponse:
        if period_id is not None:
            validate_catalog_ids(db, industry_id=norm_industry, period_ids=[period_id])
        ms_raw = analyze_market_share(
            period_id=period_id,
            min_covered_share=min_covered_share,
            db=db,
        )
        return _build_market_share_response(
            industry_id=norm_industry,
            min_covered_share=min_covered_share,
            ms_raw=ms_raw,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.telecom_market_share",
        key=(norm_industry, period_id, min_covered_share),
        builder=_compute,
    )


@router.get(
    "/telecom/decomposition",
    response_model=TelecomDecompositionResponse,
    summary="Discrete revenue growth decomposition into Subscriber, ARPU, and Interaction effects",
)
def get_telecom_revenue_decomposition(
    industry_id: str = Query(default="telecom", description="Supported industry ID (telecom)."),
    company_id: str | None = Query(default=None, description="Optional company filter."),
    reporting_scope: str | None = Query(default=None, description="Optional exact reporting scope."),
    scope_group: str | None = Query(default=None, description="Optional comparability scope group."),
    start_period_id: str = Query(default="2025-Q2", description="Start quarter ID."),
    end_period_id: str = Query(default="2026-Q3", description="End quarter ID."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> TelecomDecompositionResponse:
    """Decompose quarterly subscriber revenue change strictly within matching company reporting scopes."""
    norm_industry = _require_telecom(industry_id)
    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.telecom_decomposition",
        key=(norm_industry, company_id, reporting_scope, scope_group, start_period_id, end_period_id),
        builder=lambda: _compute_telecom_decomposition(
            norm_industry=norm_industry,
            company_id=company_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            start_period_id=start_period_id,
            end_period_id=end_period_id,
            db=db,
        ),
    )


def _compute_telecom_decomposition(
    *,
    norm_industry: str,
    company_id: str | None,
    reporting_scope: str | None,
    scope_group: str | None,
    start_period_id: str,
    end_period_id: str,
    db: QuantourDatabase,
) -> TelecomDecompositionResponse:
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        period_ids=[start_period_id, end_period_id],
        company_ids=[company_id] if company_id else None,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
    )

    if company_id is not None and reporting_scope is not None:
        targets = [(company_id, reporting_scope)]
    else:
        clauses = ["industry_id = ?", "metric_id = 'revenue'"]
        params: list[object] = [norm_industry]
        if company_id is not None:
            clauses.append("company_id = ?")
            params.append(company_id)
        if reporting_scope is not None:
            clauses.append("reporting_scope = ?")
            params.append(reporting_scope)
        if scope_group is not None:
            clauses.append("scope_group = ?")
            params.append(scope_group)
        targets_df = execute_readonly_sql(
            f"""
            SELECT DISTINCT company_id, reporting_scope
            FROM observations
            WHERE {' AND '.join(clauses)}
            ORDER BY company_id, reporting_scope
            """,
            params,
            db=db,
        )
        targets = [
            (clean_req_str(r["company_id"]), clean_req_str(r["reporting_scope"]))
            for _, r in targets_df.iterrows()
        ]

    models = [
        decomposition_to_model(
            decompose_revenue_growth(
                company_id=comp,
                reporting_scope=r_scope,
                scope_group=scope_group,
                start_period_id=start_period_id,
                end_period_id=end_period_id,
                db=db,
            )
        )
        for comp, r_scope in targets
    ]
    return TelecomDecompositionResponse(
        industry_id=norm_industry,
        start_period_id=start_period_id,
        end_period_id=end_period_id,
        items=models,
        sources=dedup_source_models(s for m in models for s in m.sources),
        diagnostics=dedup_diagnostic_models(d for m in models for d in m.diagnostics),
        limitations=dedup_strings(l for m in models for l in m.limitations),
    )


@router.get(
    "/telecom/indas116-reconciliation",
    response_model=IndAs116ReconciliationResponse,
    summary="Reconcile Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA margins",
)
def get_indas116_reconciliation(
    industry_id: str = Query(default="telecom", description="Supported industry ID (telecom)."),
    company_id: str = Query(default="vi", description="Company ID (default: vi)."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> IndAs116ReconciliationResponse:
    """Quantify lease-capitalization accounting margin wedge without mixing reporting scopes."""
    norm_industry = _require_telecom(industry_id)

    def _compute() -> IndAs116ReconciliationResponse:
        validate_catalog_ids(db, industry_id=norm_industry, company_ids=[company_id])
        raw = compare_indas116_vs_cash_ebitda(company_id=company_id, db=db)
        items = [indas116_result_to_model(r) for r in raw]
        status = (
            "blocked"
            if any(i.status == "blocked" for i in items)
            else ("ok" if any(i.status == "ok" for i in items) else "insufficient_data")
        )
        return IndAs116ReconciliationResponse(
            industry_id=norm_industry,
            company_id=company_id,
            status=status,
            items=items,
            sources=dedup_source_models(s for i in items for s in i.sources),
            diagnostics=dedup_diagnostic_models(d for i in items for d in i.diagnostics),
            limitations=dedup_strings(l for i in items for l in i.limitations),
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.telecom_indas116",
        key=(norm_industry, company_id),
        builder=_compute,
    )


@router.get(
    "/telecom/capex-intensity",
    response_model=CapexIntensityResponse,
    summary="Quarterly CAPEX / Operating Revenue intensity preserving unreported gaps",
)
def get_capex_intensity(
    industry_id: str = Query(default="telecom", description="Supported industry ID (telecom)."),
    scope_group: str = Query(default="india_operator_reported", description="Comparability scope group."),
    company_id: str | None = Query(default=None, description="Optional company filter."),
    period_id: str | None = Query(default=None, description="Optional period filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> CapexIntensityResponse:
    """Compute quarterly CAPEX intensity while keeping unreported CAPEX disclosures explicit NULL."""
    norm_industry = _require_telecom(industry_id)

    def _compute() -> CapexIntensityResponse:
        validate_catalog_ids(
            db,
            industry_id=norm_industry,
            scope_group=scope_group,
            company_ids=[company_id] if company_id else None,
            period_ids=[period_id] if period_id else None,
        )
        raw = analyze_capex_intensity(
            scope_group=scope_group,
            company_id=company_id,
            period_id=period_id,
            db=db,
        )
        items = [capex_result_to_model(r) for r in raw]
        return CapexIntensityResponse(
            industry_id=norm_industry,
            scope_group=scope_group,
            items=items,
            ok_count=sum(1 for i in items if i.status == "ok"),
            insufficient_data_count=sum(1 for i in items if i.status == "insufficient_data"),
            sources=dedup_source_models(s for i in items for s in i.sources),
            diagnostics=dedup_diagnostic_models(d for i in items for d in i.diagnostics),
            limitations=dedup_strings(l for i in items for l in i.limitations),
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.telecom_capex",
        key=(norm_industry, scope_group, company_id, period_id),
        builder=_compute,
    )


# ---------------------------------------------------------------------------
# Banking Vertical Endpoints (Phase 9)
# ---------------------------------------------------------------------------


def _banking_metric_bundle_to_model(metric_key: str, raw_bundle: dict[str, object]) -> BankingMetricBundleModel:
    raw_pr = raw_bundle.get("peer_rankings", [])
    if isinstance(raw_pr, dict):
        peer_ranking_items = [
            peer_rank_to_model(r)
            for pid in sorted(raw_pr.keys())
            for r in (raw_pr[pid] if isinstance(raw_pr[pid], list) else [])
        ]
    else:
        peer_ranking_items = [peer_rank_to_model(r) for r in raw_pr]  # type: ignore[union-attr]
    return BankingMetricBundleModel(
        metric_id=str(raw_bundle.get("metric_id") or metric_key),
        growth_series=[growth_to_model(g) for g in raw_bundle.get("growth_series", [])],  # type: ignore[arg-type]
        indexed_series=[indexed_to_model(i) for i in raw_bundle.get("indexed_series", [])],  # type: ignore[arg-type]
        peer_rankings=peer_ranking_items,
        peer_aggregates=[peer_agg_to_model(a) for a in raw_bundle.get("peer_aggregates", [])],  # type: ignore[arg-type]
    )


def _banking_pillar_to_response(
    pillar: str,
    raw: dict[str, object],
    *,
    metric_keys: tuple[str, ...],
    comparison_key: str | None = None,
) -> BankingPillarAnalyticsResponse:
    metrics_map: dict[str, BankingMetricBundleModel] = {}
    for key in metric_keys:
        bundle = raw.get(key)
        if isinstance(bundle, dict):
            metrics_map[key] = _banking_metric_bundle_to_model(key, bundle)

    comparisons: list[dict[str, object]] = []
    if comparison_key and isinstance(raw.get(comparison_key), list):
        comparisons = [dict(item) for item in raw[comparison_key] if isinstance(item, dict)]  # type: ignore[index]

    return BankingPillarAnalyticsResponse(
        industry_id="banking",
        pillar=pillar,
        scope_group=str(raw.get("scope_group") or "banking_standalone"),
        period_id=None if raw.get("period_id") is None else str(raw["period_id"]),
        status=str(raw.get("status") or "ok"),  # type: ignore[arg-type]
        metrics=metrics_map,
        comparisons=comparisons,
        comparison_kind=comparison_key,
        sources=[source_ref_to_model(s) for s in raw.get("sources", [])],  # type: ignore[arg-type]
        diagnostics=[diagnostic_to_model(d) for d in raw.get("diagnostics", [])],  # type: ignore[arg-type]
        limitations=dedup_strings(str(x) for x in raw.get("limitations", [])),  # type: ignore[arg-type]
    )


def _banking_rank_and_agg(
    db: QuantourDatabase,
    *,
    metric_id: str,
    period_id: str,
    scope_group: str,
    higher_is_better: bool = True,
    weight_metric_id: str | None = None,
    include_sum: bool = False,
) -> tuple[PeerAggregateModel, list[PeerRankEntryModel]]:
    ranks = [
        peer_rank_to_model(r)
        for r in compute_peer_ranking(
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            higher_is_better=higher_is_better,
            db=db,
            industry_id="banking",
            raise_on_incompatible=False,
        )
    ]
    agg = peer_agg_to_model(
        compute_peer_aggregates(
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            weight_metric_id=weight_metric_id,
            include_sum=include_sum,
            db=db,
            industry_id="banking",
            raise_on_incompatible=False,
        )
    )
    return agg, ranks


@router.get(
    "/banking/overview",
    response_model=BankingOverviewResponse,
    summary="Banking executive overview with RBI SCB macro context, KPIs, and insights",
)
def get_banking_overview(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Target quarter ID (defaults to latest banking period)."),
    scope_group: str = Query(default="banking_standalone", description="Primary comparable banking scope group."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingOverviewResponse:
    """Return covered private-bank KPIs, RBI SCB sector context, historical trajectories, and banking insights."""
    norm_industry = _require_banking(industry_id)
    if not getattr(db, "read_only", False):
        raise PermissionError("Operation requires a strictly read-only database handle.")
    precomputed = _public_overview(settings, norm_industry, period_id, scope_group)
    if precomputed is not None:
        return BankingOverviewResponse.model_validate(precomputed)
    target_period = period_id or _resolve_latest_period_id(db, norm_industry)
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        period_ids=[target_period],
        scope_group=scope_group,
    )
    dataset_version = compute_dataset_version(db, settings.db_path)

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_overview",
        key=(
            norm_industry,
            target_period,
            scope_group,
            dataset_version,
            settings.deployment_mode,
            settings.deployment_policy,
            getattr(db, "allow_local_sources", True),
        ),
        builder=lambda: _build_banking_overview_response(
            norm_industry=norm_industry,
            target_period=target_period,
            scope_group=scope_group,
            dataset_version=dataset_version,
            settings=settings,
            db=db,
        ),
    )


def _build_banking_overview_response(
    *,
    norm_industry: str,
    target_period: str,
    scope_group: str,
    dataset_version: str,
    settings: ApiSettings,
    db: QuantourDatabase,
) -> BankingOverviewResponse:
    seq_map = _get_period_seq_map(db)
    target_seq = seq_map.get(target_period, 10**6)

    deposits_agg, deposits_ranks = _banking_rank_and_agg(
        db, metric_id="deposits", period_id=target_period, scope_group=scope_group, include_sum=True
    )
    advances_agg, advances_ranks = _banking_rank_and_agg(
        db, metric_id="advances", period_id=target_period, scope_group=scope_group, include_sum=True
    )
    nii_agg, nii_ranks = _banking_rank_and_agg(
        db, metric_id="net_interest_income", period_id=target_period, scope_group=scope_group, include_sum=True
    )
    pat_agg, pat_ranks = _banking_rank_and_agg(
        db, metric_id="profit_after_tax", period_id=target_period, scope_group=scope_group, include_sum=True
    )
    nim_agg, nim_ranks = _banking_rank_and_agg(
        db, metric_id="net_interest_margin", period_id=target_period, scope_group=scope_group
    )
    _, gnpa_ranks = _banking_rank_and_agg(
        db, metric_id="gross_npa_ratio", period_id=target_period, scope_group=scope_group, higher_is_better=False
    )
    _, nnpa_ranks = _banking_rank_and_agg(
        db, metric_id="net_npa_ratio", period_id=target_period, scope_group=scope_group, higher_is_better=False
    )
    _, casa_ranks = _banking_rank_and_agg(
        db, metric_id="casa_ratio", period_id=target_period, scope_group=scope_group
    )
    _, cd_ranks = _banking_rank_and_agg(
        db, metric_id="credit_to_deposit_ratio", period_id=target_period, scope_group=scope_group,
        higher_is_better=False, weight_metric_id="deposits"
    )
    _, crar_ranks = _banking_rank_and_agg(
        db, metric_id="crar", period_id=target_period, scope_group=scope_group
    )
    _, roa_ranks = _banking_rank_and_agg(
        db, metric_id="roa", period_id=target_period, scope_group=scope_group, weight_metric_id="total_assets"
    )

    def _hist(mid: str) -> list:
        return [
            growth_to_model(g)
            for g in compute_growth_series(
                metric_id=mid,
                scope_group=scope_group,
                db=db,
                industry_id=norm_industry,
                raise_on_incompatible=False,
            )
            if seq_map.get(g.period, 0) <= target_seq
        ]

    deposits_hist = _hist("deposits")
    advances_hist = _hist("advances")
    nii_hist = _hist("net_interest_income")
    nim_hist = _hist("net_interest_margin")
    pat_hist = _hist("profit_after_tax")
    gnpa_hist = _hist("gross_npa_ratio")
    casa_hist = _hist("casa_ratio")
    crar_hist = _hist("crar")

    raw_dir = (
        settings.raw_dir
        if settings.deployment_mode == "public"
        else (
            settings.db_path.parent.parent / "raw"
            if (settings.db_path.parent.parent / "raw").exists()
            else settings.raw_dir
        )
    )
    sec_raw = compute_banking_sector_context(
        period_id=None,
        scope_group=scope_group,
        raw_dir=raw_dir,
        db=db,
    )
    sector_items = [
        BankingSectorContextItemModel.model_validate(item)
        for item in sec_raw.get("sector_context", [])
        if seq_map.get(str(item.get("period_id", "")), 0) <= target_seq
    ]
    latest_sector = next(
        (item for item in sector_items if item.period_id == target_period),
        sector_items[-1] if sector_items else None,
    )

    all_insights = get_insight_models(norm_industry, settings, db)
    snapshot_insights = [
        item for item in all_insights
        if item.period_range.replace("->", "..").split("..")[-1] == target_period
        and (item.scope_group == scope_group or item.scope_group == "banking_standalone")
    ]
    top_insights = (snapshot_insights or all_insights)[:6]

    cov_res = get_coverage_diagnostics(industry_id=norm_industry, db=db)
    cov_val = cov_res.value if isinstance(cov_res.value, dict) else {}
    coverage_summary = MarketOverviewCoverageSummaryModel(
        total_cells=int(cov_val.get("total_cells", 0)),
        counts_by_status={str(k): int(v) for k, v in cov_val.get("counts_by_status", {}).items()},
        source_provenance_count=int(cov_val.get("source_provenance_count", 0)),
        diagnostics=[diagnostic_to_model(d) for d in cov_res.diagnostics],
    )

    covered_label = (
        f"Covered private banks ({', '.join(deposits_agg.companies) or 'none'}) inside scope_group='{scope_group}' — "
        "reflects covered peer aggregates (~24-25% of Indian SCB deposits), never an all-India banking total."
    )
    headline_kpis = BankingOverviewKpisModel(
        is_full_market_total=False,
        covered_market_label=covered_label,
        deposits_aggregate=deposits_agg,
        deposits_rankings=deposits_ranks,
        advances_aggregate=advances_agg,
        advances_rankings=advances_ranks,
        nii_aggregate=nii_agg,
        nii_rankings=nii_ranks,
        pat_aggregate=pat_agg,
        pat_rankings=pat_ranks,
        nim_weighted=nim_agg,
        nim_rankings=nim_ranks,
        gnpa_ratio_rankings=gnpa_ranks,
        nnpa_ratio_rankings=nnpa_ranks,
        casa_ratio_rankings=casa_ranks,
        cd_ratio_rankings=cd_ranks,
        crar_rankings=crar_ranks,
        roa_rankings=roa_ranks,
        hdfc_quarantined_roa_note=(
            "HDFC Bank SEBI Reg 33 XBRL non-annualised quarterly ROA (~0.45%-0.49%) is quarantined under "
            "hdfc_non_annualised_roa; standalone annualised ROA for HDFC Bank is explicitly retained as unknown_not_disclosed."
        ),
    )

    extra_sources = [source_ref_to_model(s) for s in sec_raw.get("sources", [])]
    extra_diags = [diagnostic_to_model(d) for d in sec_raw.get("diagnostics", [])]
    all_sources = dedup_source_models(
        [
            *deposits_agg.sources,
            *advances_agg.sources,
            *nii_agg.sources,
            *pat_agg.sources,
            *nim_agg.sources,
            *extra_sources,
            *(s for g in deposits_hist for s in g.sources),
        ]
    )
    all_diags = dedup_diagnostic_models(
        [
            *deposits_agg.diagnostics,
            *advances_agg.diagnostics,
            *nii_agg.diagnostics,
            *pat_agg.diagnostics,
            *nim_agg.diagnostics,
            *extra_diags,
            *coverage_summary.diagnostics,
        ]
    )
    limitations = dedup_strings(
        [
            "Covered 3-bank peer aggregates (HDFC Bank, ICICI Bank, Axis Bank) equal ~24-25% of Indian Scheduled Commercial Bank deposits per RBI WSS Table 4 and must not be represented as total Indian banking-sector aggregates.",
            "Advances follow Balance Sheet Schedule 9 Period-End Net Advances; Gross NPA Ratio uses bank-reported Gross Advances as denominator.",
            "ICICI Bank reports quarterly average CASA (QAB) whereas HDFC Bank and Axis Bank report period-end CASA (MEB); CASA comparisons note this structural difference.",
            "HDFC Bank non-annualised quarterly ROA (~0.45%-0.49%) is isolated and quarantined under hdfc_non_annualised_roa.",
            *[str(x) for x in sec_raw.get("limitations", [])],
        ]
    )

    return BankingOverviewResponse(
        industry_id=norm_industry,
        period_id=target_period,
        scope_group=scope_group,
        dataset_version=dataset_version,
        is_full_market_total=False,
        headline_kpis=headline_kpis,
        historical_series=BankingOverviewHistoricalSeriesModel(
            deposits=deposits_hist,
            advances=advances_hist,
            net_interest_income=nii_hist,
            net_interest_margin=nim_hist,
            profit_after_tax=pat_hist,
            gross_npa_ratio=gnpa_hist,
            casa_ratio=casa_hist,
            crar=crar_hist,
        ),
        sector_context=sector_items,
        latest_sector_context=latest_sector,
        top_insights=top_insights,
        total_insights_count=len(all_insights),
        coverage_summary=coverage_summary,
        sources=all_sources,
        diagnostics=all_diags,
        limitations=limitations,
        non_causal_disclaimer=NON_CAUSAL_DISCLAIMER,
    )


def _run_banking_pillar(
    db: QuantourDatabase,
    *,
    industry_id: str,
    scope_group: str,
    period_id: str | None,
    company_ids: list[str] | None,
) -> tuple[str, list[str] | str | None]:
    norm_industry = _require_banking(industry_id)
    parsed_companies = parse_multi_value_param(company_ids)
    validate_catalog_ids(
        db,
        industry_id=norm_industry,
        scope_group=scope_group,
        company_ids=parsed_companies,
        period_ids=[period_id] if period_id else None,
    )
    company_filter: list[str] | str | None = (
        parsed_companies[0] if parsed_companies and len(parsed_companies) == 1 else parsed_companies
    )
    return norm_industry, company_filter


@router.get(
    "/banking/nii-nim",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking NII, Net Interest Margin, and margin-vs-volume divergence analytics",
)
def get_banking_nii_nim(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_nii_and_nim(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "nii_nim",
            raw,
            metric_keys=("net_interest_income", "net_interest_margin", "interest_income", "interest_expense"),
            comparison_key="margin_volume_divergence",
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("nii_nim", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/deposits-advances",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking deposits, Schedule 9 net advances, and Credit-to-Deposit growth analytics",
)
def get_banking_deposits_advances(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_deposits_and_advances(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "deposits_advances",
            raw,
            metric_keys=("deposits", "advances", "credit_to_deposit_ratio"),
            comparison_key="loan_vs_deposit_comparison",
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("deposits_advances", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/funding-casa",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking CASA ratio and funding composition with QAB vs MEB caveats",
)
def get_banking_funding_casa(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_funding_and_casa(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "funding_casa",
            raw,
            metric_keys=("casa_ratio", "credit_to_deposit_ratio", "deposits"),
            comparison_key="funding_composition",
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("funding_casa", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/asset-quality",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking Gross NPA, Net NPA, and Specific Provision Coverage analytics",
)
def get_banking_asset_quality(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_asset_quality_trend(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "asset_quality",
            raw,
            metric_keys=("gross_npa_ratio", "net_npa_ratio", "gross_npa", "provision_coverage_ratio"),
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("asset_quality", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/profitability",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking PAT, Operating Profit, Cost-to-Income, and annualised ROA benchmarking",
)
def get_banking_profitability(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_profitability_and_efficiency(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "profitability",
            raw,
            metric_keys=("profit_after_tax", "operating_profit", "operating_income", "cost_to_income_ratio", "roa"),
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("profitability", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/capital-adequacy",
    response_model=BankingPillarAnalyticsResponse,
    summary="Banking Basel III CRAR, CET1 ratio, and regulatory buffer headroom",
)
def get_banking_capital_adequacy(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    company_ids: list[str] | None = Query(default=None, description="Optional company filter."),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingPillarAnalyticsResponse:
    def _compute() -> BankingPillarAnalyticsResponse:
        _, company_filter = _run_banking_pillar(
            db, industry_id=industry_id, scope_group=scope_group, period_id=period_id, company_ids=company_ids
        )
        raw = analyze_capital_adequacy(
            period_id=period_id, scope_group=scope_group, company_id=company_filter, db=db
        )
        return _banking_pillar_to_response(
            "capital_adequacy",
            raw,
            metric_keys=("crar", "cet1_ratio"),
            comparison_key="regulatory_headroom",
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_pillar",
        key=("capital_adequacy", industry_id.strip().lower(), period_id, scope_group, tuple(company_ids) if company_ids else None),
        builder=_compute,
    )


@router.get(
    "/banking/sector-context",
    response_model=BankingSectorContextResponse,
    summary="Covered 3-bank deposits/credit share vs RBI WSS Scheduled Commercial Bank totals",
)
def get_banking_sector_context(
    industry_id: str = Query(default="banking", description="Supported industry ID (banking)."),
    period_id: str | None = Query(default=None, description="Optional target period filter."),
    scope_group: str = Query(default="banking_standalone", description="Banking comparability scope group."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> BankingSectorContextResponse:
    norm_industry = _require_banking(industry_id)

    def _compute() -> BankingSectorContextResponse:
        validate_catalog_ids(
            db,
            industry_id=norm_industry,
            scope_group=scope_group,
            period_ids=[period_id] if period_id else None,
        )
        raw_dir = (
            settings.raw_dir
            if settings.deployment_mode == "public"
            else (
                settings.db_path.parent.parent / "raw"
                if (settings.db_path.parent.parent / "raw").exists()
                else settings.raw_dir
            )
        )
        raw = compute_banking_sector_context(
            period_id=period_id,
            scope_group=scope_group,
            raw_dir=raw_dir,
            db=db,
        )
        return BankingSectorContextResponse(
            industry_id="banking",
            scope_group=str(raw.get("scope_group") or scope_group),
            period_id=None if raw.get("period_id") is None else str(raw["period_id"]),
            status=str(raw.get("status") or "ok"),  # type: ignore[arg-type]
            is_full_market_total=False,
            sector_context=[
                BankingSectorContextItemModel.model_validate(item)
                for item in raw.get("sector_context", [])
            ],
            sources=[source_ref_to_model(s) for s in raw.get("sources", [])],
            diagnostics=[diagnostic_to_model(d) for d in raw.get("diagnostics", [])],
            limitations=dedup_strings(str(x) for x in raw.get("limitations", [])),
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="analytics.banking_sector_context",
        key=(
            norm_industry,
            period_id,
            scope_group,
            settings.deployment_mode,
            settings.deployment_policy,
            getattr(db, "allow_local_sources", True),
        ),
        builder=_compute,
    )
