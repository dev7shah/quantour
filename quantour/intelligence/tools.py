"""Typed analytical tools wrapping Phase 3 analytics & telecom domain functions.

Every tool validates its arguments against `SemanticCatalog`, delegates mathematical
and accounting computations strictly to `quantour.analytics.engine`,
`quantour.industries.telecom.analytics`, `quantour.intelligence.insights`, and
`quantour.core.sql_queries` (zero duplicated formulas), and returns structured rows,
units, periods, scopes, ECharts specs, diagnostics, limitations, and PDF citations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantour.analytics.engine import (
    compare_entities,
    compute_cagr,
    compute_growth_series,
    compute_peer_ranking,
    compute_period_change,
    get_coverage_diagnostics,
    get_peer_benchmark_summary,
)
from quantour.analytics.schemas import (
    ComparabilityError,
    DiagnosticMessage,
    SourceReference,
    merge_source_refs,
    source_refs_from_df,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    execute_readonly_sql,
    query_kpi_timeseries,
    query_observation_audit,
)
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_market_share,
    compare_indas116_vs_cash_ebitda,
    compute_hhi_concentration,
    decompose_revenue_growth,
)
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER, generate_insights, generate_telecom_insights
from quantour.intelligence.semantic_catalog import SemanticCatalog


class ToolArgumentError(ValueError):
    """Raised when a tool argument violates the SemanticCatalog contract."""

    def __init__(self, message: str, *, code: str = "INVALID_TOOL_ARGUMENT") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LookupTimeseriesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str
    company_ids: list[str] = Field(default_factory=list)
    scope_group: str | None = None
    reporting_scope: str | None = None
    start_period_id: str | None = None
    end_period_id: str | None = None


class GrowthAnalyticsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str
    company_ids: list[str] = Field(default_factory=list)
    scope_group: str | None = None
    reporting_scope: str | None = None
    start_period_id: str | None = None
    end_period_id: str | None = None
    include_cagr: bool = False


class PeerRankingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str
    period_id: str
    scope_group: str | None = None
    company_ids: list[str] = Field(default_factory=list)
    higher_is_better: bool = True
    tie_method: Literal["min", "dense", "average"] = "min"


class CompareEntitiesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_a: str
    company_b: str
    metric_id: str
    period_id: str
    scope_group: str | None = None


class PeerBenchmarkArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str
    period_id: str
    scope_group: str | None = None
    company_ids: list[str] = Field(default_factory=list)
    include_sum: bool = False


class MarketShareHHIArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_id: str | None = None
    min_covered_share: float = 80.0


class RevenueDecompositionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str
    reporting_scope: str
    start_period_id: str
    end_period_id: str
    scope_group: str | None = None


class IndAs116ReconciliationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str = "vi"
    period_id: str | None = None


class CapexIntensityArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_ids: list[str] = Field(default_factory=list)
    period_id: str | None = None
    scope_group: str = "india_operator_reported"


class DeterministicInsightsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str | None = None
    metric_id: str | None = None
    period_id: str | None = None
    category: str | None = None
    industry_id: str | None = None


@dataclass
class ToolInvocationRecord:
    """Audit record describing which analytical tool ran and with which parameters."""

    tool_name: str
    arguments: dict[str, Any]
    wrapped_functions: list[str]


@dataclass
class ToolExecutionResult:
    """Unified normalized output returned by every Phase 5 analytical tool."""

    tool_invocation: ToolInvocationRecord
    status: Literal["ok", "partial", "insufficient_data", "incompatible_scope"]
    rows: list[dict[str, Any]]
    columns: list[str]
    summary_metrics: dict[str, Any] = field(default_factory=dict)
    units: list[str] = field(default_factory=list)
    periods: list[str] = field(default_factory=list)
    reporting_scopes: list[str] = field(default_factory=list)
    scope_groups: list[str] = field(default_factory=list)
    methodology: str = ""
    formula: str | None = None
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    chart: dict[str, Any] | None = None
    execution_ms: float = 0.0
    abstention_reason: str | None = None


def _validate_catalog_inputs(
    catalog: SemanticCatalog,
    *,
    metric_id: str | None = None,
    company_ids: list[str] | None = None,
    period_id: str | None = None,
    start_period_id: str | None = None,
    end_period_id: str | None = None,
    scope_group: str | None = None,
) -> None:
    if metric_id is not None and catalog.get_metric(metric_id) is None:
        raise ToolArgumentError(
            f"Unknown metric '{metric_id}'. Available metrics: {[m.metric_id for m in catalog.metrics]}.",
            code="UNKNOWN_METRIC",
        )
    if company_ids:
        known_cos = {c.company_id for c in catalog.companies}
        for cid in company_ids:
            if cid not in known_cos:
                raise ToolArgumentError(
                    f"Unknown company '{cid}'. Available companies: {sorted(known_cos)}.",
                    code="UNKNOWN_COMPANY",
                )
    for pname in (period_id, start_period_id, end_period_id):
        if pname is not None and catalog.get_period(pname) is None:
            raise ToolArgumentError(
                f"Unknown reporting period '{pname}'. Available periods: {[p.period_id for p in catalog.reporting_periods]}.",
                code="UNKNOWN_PERIOD",
            )
    if scope_group is not None:
        known_sgs = {sg.scope_group for sg in catalog.scope_groups}
        if scope_group not in known_sgs:
            raise ToolArgumentError(
                f"Unknown scope_group '{scope_group}'. Available scope groups: {sorted(known_sgs)}.",
                code="UNKNOWN_SCOPE_GROUP",
            )


def _banking_metric_limitations(metric_id: str, company_ids: list[str] | tuple[str, ...]) -> list[str]:
    """Attach mandatory methodological caveats for banking ratios when comparing across banks."""
    notes: list[str] = []
    co_set = {str(c).lower() for c in company_ids}
    if metric_id == "casa_ratio" and "icici" in co_set and (co_set & {"hdfc", "axis"} or len(co_set) != 1):
        notes.append(
            "Methodological caution: ICICI Bank discloses Quarterly Average Balance (QAB) CASA whereas HDFC Bank "
            "and Axis Bank disclose Period-End Month-End Balance (MEB) CASA; interpret cross-bank CASA differences with caution due to denominator timing conventions."
        )
    elif metric_id == "gross_npa_ratio":
        notes.append(
            "Methodological caution: Gross NPA Ratio uses bank-reported Gross Advances as its denominator, whereas Balance Sheet advances reflect Period-End Net Advances (Schedule 9)."
        )
    elif metric_id == "roa":
        notes.append(
            "Methodological caution: HDFC Bank SEBI Reg 33 XBRL reports non-annualised quarterly ROA (~0.45%-0.49%), isolated and excluded from annualised ICICI & Axis ROA benchmarks."
        )
    return notes


def _round_opt(val: float | None, digits: int = 2) -> float | None:
    return round(float(val), digits) if val is not None else None


def _infer_tool_industry(
    catalog: SemanticCatalog,
    *,
    industry_id: str | None = None,
    metric_id: str | None = None,
    company_ids: list[str] | None = None,
    scope_group: str | None = None,
) -> str:
    if industry_id:
        return industry_id
    if metric_id:
        m_meta = catalog.get_metric(metric_id)
        if m_meta and m_meta.industry_id:
            return m_meta.industry_id
    if company_ids:
        for cid in company_ids:
            c_meta = catalog.get_company(cid)
            if c_meta and c_meta.industry_id:
                return c_meta.industry_id
    if scope_group:
        for sg in catalog.scope_groups:
            if sg.scope_group == scope_group and sg.industry_id:
                return sg.industry_id
    return "telecom" if "telecom" in catalog.supported_industries else catalog.supported_industries[0]


def _default_scope_for_metric(
    catalog: SemanticCatalog,
    *,
    metric_id: str,
    company_ids: list[str] | None = None,
) -> str | None:
    m_meta = catalog.get_metric(metric_id)
    if m_meta is None:
        return None
    if m_meta.industry_id == "banking":
        if "banking_standalone" in m_meta.observed_scope_groups:
            return "banking_standalone"
        return m_meta.observed_scope_groups[0] if m_meta.observed_scope_groups else None
    if metric_id == "market_share":
        return "trai_regulatory_wireless"
    if (company_ids or []) == ["jio"] and metric_id in {"arpu", "subscribers"}:
        return "jpl_digital_consolidated"
    if "india_operator_reported" in m_meta.observed_scope_groups:
        return "india_operator_reported"
    return m_meta.observed_scope_groups[0] if m_meta.observed_scope_groups else None


def _explain_non_valid_slice(
    *,
    db: QuantourDatabase,
    industry_id: str | None = None,
    metric_id: str | None = None,
    period_id: str | None = None,
    company_ids: list[str] | None = None,
    scope_group: str | None = None,
    allow_cross_scope_fallback: bool = False,
) -> tuple[list[DiagnosticMessage], list[str], list[SourceReference]]:
    audit_df = query_observation_audit(
        db=db,
        industry_id=industry_id,
        metric_id=metric_id,
        period_id=period_id,
        company_id=company_ids or None,
        scope_group=scope_group,
    )
    non_valid = (
        audit_df[audit_df["validation_status"] != "valid"]
        if not audit_df.empty
        else audit_df
    )
    # Fall back without scope_group filter only when requested slice returned 0 valid rows
    if allow_cross_scope_fallback and non_valid.empty and scope_group is not None and (company_ids or metric_id):
        alt_df = query_observation_audit(
            db=db,
            industry_id=industry_id,
            metric_id=metric_id,
            period_id=period_id,
            company_id=company_ids or None,
        )
        if not alt_df.empty:
            non_valid = alt_df[alt_df["validation_status"] != "valid"]

    diags: list[DiagnosticMessage] = []
    limitations: list[str] = []
    sources: list[SourceReference] = []
    if not non_valid.empty:
        sources = source_refs_from_df(non_valid)
        for _, row in non_valid.iterrows():
            cid = str(row["company_id"])
            pid = str(row["period_id"])
            st = str(row["validation_status"])
            reason = str(row.get("review_reason") or "Excluded from valid analytics.")
            diags.append(
                DiagnosticMessage(
                    code=f"SLICE_{st.upper()}",
                    severity="WARNING",
                    message=f"{cid} {metric_id or ''} in {pid} is `{st}`: {reason}",
                    details={"company_id": cid, "period_id": pid, "status": st},
                )
            )
            formatted_reason = f"{cid} ({pid}): {reason}"
            if formatted_reason not in limitations:
                limitations.append(formatted_reason)
    return diags, limitations, sources


def _period_seq_bounds(
    catalog: SemanticCatalog, start_period_id: str | None, end_period_id: str | None
) -> tuple[int | None, int | None]:
    start_seq = None
    end_seq = None
    if start_period_id:
        p = catalog.get_period(start_period_id)
        start_seq = p.period_seq if p else None
    if end_period_id:
        p = catalog.get_period(end_period_id)
        end_seq = p.period_seq if p else None
    return start_seq, end_seq


def run_lookup_metric_timeseries(
    args: LookupTimeseriesArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `compute_growth_series` & `query_kpi_timeseries` for historical KPI lookup."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        metric_id=args.metric_id,
        company_ids=args.company_ids,
        start_period_id=args.start_period_id,
        end_period_id=args.end_period_id,
        scope_group=args.scope_group,
    )

    m_meta = catalog.get_metric(args.metric_id)
    assert m_meta is not None
    eff_ind = m_meta.industry_id
    eff_scope = args.scope_group
    if eff_scope is None and args.reporting_scope is None:
        eff_scope = _default_scope_for_metric(catalog, metric_id=args.metric_id, company_ids=args.company_ids)

    growth_rows = compute_growth_series(
        metric_id=args.metric_id,
        db=db,
        industry_id=eff_ind,
        company_id=args.company_ids or None,
        reporting_scope=args.reporting_scope,
        scope_group=eff_scope,
        raise_on_incompatible=False,
    )

    start_seq, end_seq = _period_seq_bounds(catalog, args.start_period_id, args.end_period_id)
    period_seq_map = {p.period_id: p.period_seq for p in catalog.reporting_periods}
    filtered = [
        r
        for r in growth_rows
        if (start_seq is None or period_seq_map.get(r.period, 0) >= start_seq)
        and (end_seq is None or period_seq_map.get(r.period, 999) <= end_seq)
    ]

    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = []
    units: set[str] = set()
    scopes: set[str] = set()
    scope_groups: set[str] = set()
    periods: list[str] = []

    is_rate_or_share = m_meta.aggregation_method in {"ratio", "share_percent"}
    for r in filtered:
        srcs.extend(r.sources)
        diags.extend(r.diagnostics)
        lims.extend(r.limitations)
        if r.unit:
            units.add(r.unit)
        if r.reporting_scope:
            scopes.add(r.reporting_scope)
        if r.scope_group:
            scope_groups.add(r.scope_group)
        if r.period not in periods:
            periods.append(r.period)
        c_meta = catalog.get_company(r.company_id)
        qoq_val = r.qoq_pp_change if is_rate_or_share else r.qoq_pct
        yoy_val = r.yoy_pp_change if is_rate_or_share else r.yoy_pct
        rows.append(
            {
                "company_id": r.company_id,
                "company_name": c_meta.company_name if c_meta else r.company_id,
                "period_id": r.period,
                "metric_id": r.metric_id,
                "reporting_scope": r.reporting_scope,
                "scope_group": r.scope_group,
                "canonical_value": _round_opt(r.value, 2),
                "unit": r.unit,
                "qoq_change": _round_opt(qoq_val, 2),
                "qoq_unit": "pp" if is_rate_or_share else "%",
                "yoy_change": _round_opt(yoy_val, 2),
                "yoy_unit": "pp" if is_rate_or_share else "%",
                "status": r.status,
            }
        )

    # Explain any requested missing/quarantined slices
    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db,
        industry_id=eff_ind,
        metric_id=args.metric_id,
        company_ids=args.company_ids,
        scope_group=eff_scope,
        period_id=args.end_period_id if args.start_period_id == args.end_period_id else None,
        allow_cross_scope_fallback=(len(rows) == 0),
    )
    diags.extend(nv_diags)
    lims.extend(nv_lims)
    srcs.extend(nv_srcs)

    # Ensure source refs hydrated even for single-point lookups via query_kpi_timeseries
    if not rows:
        status: Literal["ok", "partial", "insufficient_data", "incompatible_scope"] = "insufficient_data"
        reason = (
            lims[0]
            if lims
            else f"No validated observations exist for {args.metric_id} under scope_group='{eff_scope}'."
        )
    else:
        status = "partial" if nv_diags else "ok"
        reason = None

    chart = None
    if rows:
        series_map: dict[str, dict[str, Any]] = {}
        for item in rows:
            key = f"{item['company_id']}::{item['reporting_scope']}"
            if key not in series_map:
                series_map[key] = {
                    "id": key,
                    "label": f"{item['company_name']} ({item['reporting_scope']})",
                    "company_id": item["company_id"],
                    "points": [],
                }
            series_map[key]["points"].append(
                {"period": item["period_id"], "value": item["canonical_value"]}
            )
        chart = {
            "chart_type": "bar" if len(periods) == 1 else "line",
            "title": f"{m_meta.metric_name} — Historical Trend",
            "subtitle": f"Scope Group: {eff_scope or ', '.join(sorted(scope_groups))}",
            "unit": m_meta.canonical_unit,
            "currency": m_meta.default_currency,
            "periods": sorted(periods, key=lambda pid: period_seq_map.get(pid, 0)),
            "series": list(series_map.values()),
        }

    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="lookup_metric_timeseries",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.analytics.engine.compute_growth_series"],
        ),
        status=status,
        rows=rows,
        columns=list(rows[0].keys()) if rows else [],
        summary_metrics={
            "observation_count": len(rows),
            "metric_id": args.metric_id,
            "scope_group": eff_scope,
        },
        units=sorted(units) or [m_meta.canonical_unit],
        periods=sorted(periods, key=lambda pid: period_seq_map.get(pid, 0)),
        reporting_scopes=sorted(scopes),
        scope_groups=sorted(scope_groups) or ([eff_scope] if eff_scope else []),
        methodology=(
            f"Validated observations from `v_kpi_timeseries` via Phase 3 `compute_growth_series` "
            f"with calendar-adjacent QoQ (delta=1) and YoY (delta=4) checks within identical reporting scope."
        ),
        formula=m_meta.formula or catalog.formulas.get("qoq_pct"),
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        chart=chart,
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
        abstention_reason=reason,
    )


def run_growth_analytics(
    args: GrowthAnalyticsArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `compute_growth_series`, `compare_periods`, and optional `compute_cagr`."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        metric_id=args.metric_id,
        company_ids=args.company_ids,
        start_period_id=args.start_period_id,
        end_period_id=args.end_period_id,
        scope_group=args.scope_group,
    )
    m_meta = catalog.get_metric(args.metric_id)
    assert m_meta is not None
    eff_ind = m_meta.industry_id
    eff_scope = args.scope_group or _default_scope_for_metric(
        catalog, metric_id=args.metric_id, company_ids=args.company_ids
    )

    growth_rows = compute_growth_series(
        metric_id=args.metric_id,
        db=db,
        industry_id=eff_ind,
        company_id=args.company_ids or None,
        reporting_scope=args.reporting_scope,
        scope_group=eff_scope,
        raise_on_incompatible=False,
    )

    is_rate_or_share = m_meta.aggregation_method in {"ratio", "share_percent"}
    period_seq_map = {p.period_id: p.period_seq for p in catalog.reporting_periods}
    start_seq, end_seq = _period_seq_bounds(catalog, args.start_period_id, args.end_period_id)

    filtered = [
        r
        for r in growth_rows
        if (start_seq is None or period_seq_map.get(r.period, 0) >= start_seq)
        and (end_seq is None or period_seq_map.get(r.period, 999) <= end_seq)
    ]

    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = []
    rows: list[dict[str, Any]] = []
    wrapped = ["quantour.analytics.engine.compute_growth_series"]
    summary: dict[str, Any] = {"metric_id": args.metric_id, "scope_group": eff_scope}

    for r in filtered:
        srcs.extend(r.sources)
        diags.extend(r.diagnostics)
        lims.extend(r.limitations)
        c_meta = catalog.get_company(r.company_id)
        rows.append(
            {
                "company_id": r.company_id,
                "company_name": c_meta.company_name if c_meta else r.company_id,
                "period_id": r.period,
                "reporting_scope": r.reporting_scope,
                "scope_group": r.scope_group,
                "canonical_value": _round_opt(r.value, 2),
                "unit": r.unit,
                "qoq_diff": _round_opt(r.qoq_pp_change if is_rate_or_share else r.qoq_abs_change, 2),
                "qoq_pct": None if is_rate_or_share else _round_opt(r.qoq_pct, 2),
                "yoy_diff": _round_opt(r.yoy_pp_change if is_rate_or_share else r.yoy_abs_change, 2),
                "yoy_pct": None if is_rate_or_share else _round_opt(r.yoy_pct, 2),
            }
        )

    # Optional explicit start->end delta & CAGR check
    target_co = args.company_ids[0] if len(args.company_ids) == 1 else None
    if target_co and args.start_period_id and args.end_period_id and args.start_period_id != args.end_period_id:
        wrapped.append("quantour.analytics.engine.compare_periods")
        try:
            comp = compare_periods(
                company_id=target_co,
                metric_id=args.metric_id,
                start_period_id=args.start_period_id,
                end_period_id=args.end_period_id,
                reporting_scope=args.reporting_scope,
                scope_group=eff_scope,
                db=db,
                industry_id=eff_ind,
                raise_on_incompatible=False,
            )
            srcs.extend(comp.sources)
            diags.extend(comp.diagnostics)
            lims.extend(comp.limitations)
            summary["period_comparison"] = {
                "start_period": args.start_period_id,
                "end_period": args.end_period_id,
                "value_start": _round_opt(comp.value_a, 2),
                "value_end": _round_opt(comp.value_b, 2),
                "abs_change": _round_opt(comp.abs_change, 2),
                "pct_change": None if is_rate_or_share else _round_opt(comp.pct_change, 2),
                "pp_change": _round_opt(comp.pp_change, 2),
            }
        except Exception as exc:
            diags.append(DiagnosticMessage(code="PERIOD_COMPARE_ERROR", severity="WARNING", message=str(exc)))

    if target_co and args.include_cagr:
        wrapped.append("quantour.analytics.engine.compute_cagr")
        cagr_res = compute_cagr(
            company_id=target_co,
            metric_id=args.metric_id,
            reporting_scope=args.reporting_scope,
            scope_group=eff_scope,
            start_period_id=args.start_period_id,
            end_period_id=args.end_period_id,
            db=db,
            industry_id=eff_ind,
            raise_on_incompatible=False,
        )
        srcs.extend(cagr_res.sources)
        diags.extend(cagr_res.diagnostics)
        lims.extend(cagr_res.limitations)
        summary["cagr_status"] = cagr_res.status
        summary["cagr_pct"] = _round_opt(cagr_res.cagr_pct, 2)

    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db,
        industry_id=eff_ind,
        metric_id=args.metric_id,
        period_id=args.start_period_id if args.start_period_id == args.end_period_id else None,
        company_ids=args.company_ids,
        scope_group=eff_scope,
        allow_cross_scope_fallback=(len(rows) == 0),
    )
    diags.extend(nv_diags)
    lims.extend(nv_lims)
    srcs.extend(nv_srcs)

    periods = sorted({r["period_id"] for r in rows}, key=lambda pid: period_seq_map.get(pid, 0))
    scopes = sorted({str(r["reporting_scope"]) for r in rows})
    scope_groups = sorted({str(r["scope_group"]) for r in rows})

    chart = None
    if rows:
        series_map: dict[str, dict[str, Any]] = {}
        for item in rows:
            key = f"{item['company_id']}::{item['reporting_scope']}"
            if key not in series_map:
                series_map[key] = {
                    "id": key,
                    "label": f"{item['company_name']} ({item['reporting_scope']})",
                    "company_id": item["company_id"],
                    "points": [],
                }
            series_map[key]["points"].append(
                {
                    "period": item["period_id"],
                    "value": item["canonical_value"],
                    "qoq_pct": item["qoq_pct"],
                    "yoy_pct": item["yoy_pct"],
                }
            )
        chart = {
            "chart_type": "line",
            "title": f"{m_meta.metric_name} — QoQ & YoY Growth Trajectory",
            "subtitle": f"Scope Group: {eff_scope or ', '.join(scope_groups)}",
            "unit": m_meta.canonical_unit,
            "currency": m_meta.default_currency,
            "periods": periods,
            "series": list(series_map.values()),
        }

    status: Literal["ok", "partial", "insufficient_data", "incompatible_scope"] = (
        "insufficient_data" if not rows else ("partial" if nv_diags or summary.get("cagr_status") == "insufficient_data" else "ok")
    )
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="compute_growth_analytics",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=wrapped,
        ),
        status=status,
        rows=rows,
        columns=list(rows[0].keys()) if rows else [],
        summary_metrics=summary,
        units=[m_meta.canonical_unit],
        periods=periods,
        reporting_scopes=scopes,
        scope_groups=scope_groups,
        methodology=(
            "QoQ and YoY changes computed via Phase 3 `compute_growth_series` requiring strict calendar adjacency "
            "(period_seq delta = 1 for QoQ, 4 for YoY). Rate/share metrics report percentage-point (pp) changes rather than relative %."
        ),
        formula=catalog.formulas["qoq_pct"] + " | " + catalog.formulas["yoy_pct"],
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        chart=chart,
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
        abstention_reason=(lims[0] if not rows and lims else None),
    )


def run_peer_ranking(
    args: PeerRankingArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `compute_peer_ranking` enforcing strict scope_group boundaries."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        metric_id=args.metric_id,
        company_ids=args.company_ids,
        period_id=args.period_id,
        scope_group=args.scope_group,
    )
    m_meta = catalog.get_metric(args.metric_id)
    assert m_meta is not None
    eff_ind = m_meta.industry_id
    eff_scope = args.scope_group or _default_scope_for_metric(
        catalog, metric_id=args.metric_id, company_ids=args.company_ids
    )

    entries = compute_peer_ranking(
        metric_id=args.metric_id,
        period_id=args.period_id,
        scope_group=eff_scope,
        company_id=args.company_ids or None,
        tie_method=args.tie_method,
        higher_is_better=args.higher_is_better,
        industry_id=eff_ind,
        db=db,
        raise_on_incompatible=False,
    )

    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db,
        industry_id=eff_ind,
        metric_id=args.metric_id,
        period_id=args.period_id,
        company_ids=args.company_ids or None,
        scope_group=eff_scope,
    )

    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = list(nv_diags)
    lims: list[str] = list(nv_lims)
    scopes: set[str] = set()

    for e in entries:
        srcs.extend(e.sources)
        diags.extend(e.diagnostics)
        lims.extend(e.limitations)
        if e.reporting_scope:
            scopes.add(e.reporting_scope)
        c_meta = catalog.get_company(e.company_id)
        rows.append(
            {
                "rank": int(e.rank),
                "company_id": e.company_id,
                "company_name": c_meta.company_name if c_meta else e.company_id,
                "period_id": e.period,
                "reporting_scope": e.reporting_scope,
                "scope_group": e.scope_group,
                "canonical_value": _round_opt(e.value, 2),
                "unit": e.unit,
                "delta_vs_peer_mean": _round_opt(e.delta_vs_peer_mean, 2),
                "pct_vs_peer_mean": _round_opt(e.pct_vs_peer_mean, 2),
            }
        )

    if not rows:
        reason = (
            lims[0]
            if lims
            else f"No comparable valid peer observations exist for {args.metric_id} in {args.period_id} under scope_group='{eff_scope}'."
        )
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="rank_peers",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.analytics.engine.compute_peer_ranking"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=[m_meta.canonical_unit],
            periods=[args.period_id],
            scope_groups=[eff_scope],
            methodology="Peer ranking via Phase 3 `compute_peer_ranking` within an isolated compatible scope_group.",
            sources=merge_source_refs([*srcs, *nv_srcs]),
            diagnostics=diags,
            limitations=list(dict.fromkeys(lims)),
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    chart = {
        "chart_type": "bar",
        "title": f"{m_meta.metric_name} Ranking — {args.period_id}",
        "subtitle": f"Comparable scope_group: {eff_scope}",
        "unit": m_meta.canonical_unit,
        "currency": m_meta.default_currency,
        "periods": [args.period_id],
        "series": [
            {
                "id": args.metric_id,
                "label": m_meta.metric_name,
                "points": [
                    {"period": r["company_name"], "company_id": r["company_id"], "value": r["canonical_value"]}
                    for r in rows
                ],
            }
        ],
    }

    leader = rows[0]
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="rank_peers",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.analytics.engine.compute_peer_ranking"],
        ),
        status="partial" if nv_diags else "ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "leader_company": leader["company_name"],
            "leader_value": leader["canonical_value"],
            "ranked_companies": len(rows),
            "period_id": args.period_id,
            "scope_group": eff_scope,
        },
        units=[m_meta.canonical_unit],
        periods=[args.period_id],
        reporting_scopes=sorted(scopes),
        scope_groups=[eff_scope],
        methodology="Scope-isolated ranking computed via Phase 3 `compute_peer_ranking`.",
        sources=merge_source_refs([*srcs, *nv_srcs]),
        diagnostics=diags,
        limitations=list(dict.fromkeys([*lims, *_banking_metric_limitations(args.metric_id, [str(r.get("company_id", "")) for r in rows])])),
        chart=chart,
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_compare_entities(
    args: CompareEntitiesArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `compare_entities`, converting scope mismatches to structured abstention."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        metric_id=args.metric_id,
        company_ids=[args.company_a, args.company_b],
        period_id=args.period_id,
        scope_group=args.scope_group,
    )
    m_meta = catalog.get_metric(args.metric_id)
    assert m_meta is not None
    eff_ind = m_meta.industry_id
    eff_scope = args.scope_group
    if eff_scope is None and args.metric_id == "market_share":
        eff_scope = "trai_regulatory_wireless"

    try:
        cmp_res = compare_entities(
            company_a=args.company_a,
            company_b=args.company_b,
            metric_id=args.metric_id,
            period_id=args.period_id,
            scope_group=eff_scope,
            industry_id=eff_ind,
            db=db,
            raise_on_incompatible=True,
        )
    except ComparabilityError as exc:
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="compare_companies_head_to_head",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.analytics.engine.compare_entities"],
            ),
            status="incompatible_scope",
            rows=[],
            columns=[],
            units=[m_meta.canonical_unit],
            periods=[args.period_id],
            scope_groups=[eff_scope] if eff_scope else [],
            methodology="Strict comparability check via Phase 3 `compare_entities` blocked unsafe scope mixing.",
            diagnostics=list(exc.diagnostics),
            limitations=[str(exc)],
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=str(exc),
        )

    if cmp_res.status != "ok" or cmp_res.value_a is None or cmp_res.value_b is None:
        nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
            db=db,
            metric_id=args.metric_id,
            period_id=args.period_id,
            company_ids=[args.company_a, args.company_b],
            scope_group=eff_scope,
        )
        reason = (
            nv_lims[0]
            if nv_lims
            else (cmp_res.limitations[0] if cmp_res.limitations else "Insufficient comparable observations for head-to-head comparison.")
        )
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="compare_companies_head_to_head",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.analytics.engine.compare_entities"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=[m_meta.canonical_unit],
            periods=[args.period_id],
            scope_groups=[cmp_res.scope_group] if cmp_res.scope_group else ([eff_scope] if eff_scope else []),
            methodology="Phase 3 `compare_entities` with provenance coverage explanation.",
            sources=merge_source_refs([*cmp_res.sources, *nv_srcs]),
            diagnostics=[*cmp_res.diagnostics, *nv_diags],
            limitations=list(dict.fromkeys([*cmp_res.limitations, *nv_lims])),
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    co_a = catalog.get_company(args.company_a)
    co_b = catalog.get_company(args.company_b)
    is_rate_or_share = m_meta.aggregation_method in {"ratio", "share_percent"}
    rows = [
        {
            "company_id": args.company_a,
            "company_name": co_a.company_name if co_a else args.company_a,
            "period_id": args.period_id,
            "scope_group": cmp_res.scope_group,
            "reporting_scope": cmp_res.reporting_scope,
            "canonical_value": _round_opt(cmp_res.value_a, 2),
            "unit": cmp_res.unit,
        },
        {
            "company_id": args.company_b,
            "company_name": co_b.company_name if co_b else args.company_b,
            "period_id": args.period_id,
            "scope_group": cmp_res.scope_group,
            "reporting_scope": cmp_res.reporting_scope,
            "canonical_value": _round_opt(cmp_res.value_b, 2),
            "unit": cmp_res.unit,
        },
    ]
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="compare_companies_head_to_head",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.analytics.engine.compare_entities"],
        ),
        status="ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "company_a": rows[0]["company_name"],
            "value_a": rows[0]["canonical_value"],
            "company_b": rows[1]["company_name"],
            "value_b": rows[1]["canonical_value"],
            "abs_diff_b_minus_a": _round_opt(cmp_res.abs_change, 2),
            "pct_diff_b_vs_a": None if is_rate_or_share else _round_opt(cmp_res.pct_change, 2),
            "pp_diff_b_vs_a": _round_opt(cmp_res.pp_change, 2),
        },
        units=[cmp_res.unit],
        periods=[args.period_id],
        reporting_scopes=[cmp_res.reporting_scope] if cmp_res.reporting_scope else [],
        scope_groups=[cmp_res.scope_group] if cmp_res.scope_group else [],
        methodology="Head-to-head scope-isolated entity comparison via Phase 3 `compare_entities`.",
        formula=cmp_res.formula,
        sources=merge_source_refs(cmp_res.sources),
        diagnostics=list(cmp_res.diagnostics),
        limitations=list(dict.fromkeys([*cmp_res.limitations, *_banking_metric_limitations(args.metric_id, [args.company_a, args.company_b])])),
        chart={
            "chart_type": "bar",
            "title": f"{m_meta.metric_name}: {rows[0]['company_name']} vs {rows[1]['company_name']} ({args.period_id})",
            "subtitle": f"Scope Group: {cmp_res.scope_group}",
            "unit": cmp_res.unit,
            "currency": cmp_res.currency,
            "periods": [args.period_id],
            "series": [
                {
                    "id": args.metric_id,
                    "label": m_meta.metric_name,
                    "points": [
                        {"period": r["company_name"], "company_id": r["company_id"], "value": r["canonical_value"]}
                        for r in rows
                    ],
                }
            ],
        },
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_peer_benchmark_summary(
    args: PeerBenchmarkArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `get_peer_benchmark_summary` (rankings + covered-peer aggregates)."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        metric_id=args.metric_id,
        company_ids=args.company_ids,
        period_id=args.period_id,
        scope_group=args.scope_group,
    )
    m_meta = catalog.get_metric(args.metric_id)
    assert m_meta is not None
    eff_ind = m_meta.industry_id
    eff_scope = args.scope_group or _default_scope_for_metric(
        catalog, metric_id=args.metric_id, company_ids=args.company_ids
    )
    try:
        res = get_peer_benchmark_summary(
            metric_id=args.metric_id,
            period_id=args.period_id,
            scope_group=eff_scope,
            company_id=args.company_ids or None,
            include_sum=args.include_sum and m_meta.is_peer_summable,
            industry_id=eff_ind,
            db=db,
        )
    except ComparabilityError as exc:
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="benchmark_peers_with_aggregates",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.analytics.engine.get_peer_benchmark_summary"],
            ),
            status="incompatible_scope",
            rows=[],
            columns=[],
            units=[m_meta.canonical_unit],
            periods=[args.period_id],
            scope_groups=[eff_scope],
            diagnostics=list(exc.diagnostics),
            limitations=[str(exc)],
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=str(exc),
        )

    val = res.value if isinstance(res.value, dict) else {}
    rankings = val.get("rankings") or []
    agg = val.get("aggregate")
    rows: list[dict[str, Any]] = []
    for entry in rankings:
        e_dict = entry.to_dict() if hasattr(entry, "to_dict") else dict(entry)
        cid = str(e_dict.get("company_id", ""))
        c_meta = catalog.get_company(cid)
        rows.append(
            {
                "rank": int(e_dict["rank"]),
                "company_id": cid,
                "company_name": c_meta.company_name if c_meta else cid,
                "period_id": args.period_id,
                "reporting_scope": e_dict.get("reporting_scope"),
                "scope_group": e_dict.get("scope_group"),
                "canonical_value": _round_opt(e_dict.get("value"), 2),
                "unit": e_dict.get("unit"),
                "delta_vs_peer_mean": _round_opt(e_dict.get("delta_vs_peer_mean"), 2),
                "pct_vs_peer_mean": _round_opt(e_dict.get("pct_vs_peer_mean"), 2),
            }
        )

    agg_dict = agg.to_dict() if hasattr(agg, "to_dict") else (agg if isinstance(agg, dict) else {})
    summary = {
        "peer_count": agg_dict.get("company_count", len(rows)),
        "peer_mean": _round_opt(agg_dict.get("unweighted_mean"), 2),
        "peer_median": _round_opt(agg_dict.get("median"), 2),
        "covered_peer_sum": _round_opt(agg_dict.get("aggregate_sum"), 2),
        "scope_group": eff_scope,
    }
    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db, metric_id=args.metric_id, period_id=args.period_id, scope_group=eff_scope
    )
    status: Literal["ok", "partial", "insufficient_data", "incompatible_scope"] = (
        "insufficient_data" if not rows else ("partial" if nv_diags else "ok")
    )
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="benchmark_peers_with_aggregates",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.analytics.engine.get_peer_benchmark_summary"],
        ),
        status=status,
        rows=rows,
        columns=list(rows[0].keys()) if rows else [],
        summary_metrics=summary,
        units=[m_meta.canonical_unit],
        periods=[args.period_id],
        scope_groups=[eff_scope],
        methodology="Scope-isolated peer ranking and covered-peer summary statistics via Phase 3 `get_peer_benchmark_summary`. Covered peer totals exclude operators outside the coverage perimeter.",
        formula=res.formula,
        sources=merge_source_refs([*res.sources, *nv_srcs]),
        diagnostics=[*res.diagnostics, *nv_diags],
        limitations=list(dict.fromkeys([*res.limitations, *nv_lims, *_banking_metric_limitations(args.metric_id, [str(r.get("company_id", "")) for r in rows])])),
        chart=(
            {
                "chart_type": "bar",
                "title": f"{m_meta.metric_name} Peer Benchmark ({args.period_id})",
                "subtitle": f"Covered Peer Mean: {summary['peer_mean']} | Scope: {eff_scope}",
                "unit": m_meta.canonical_unit,
                "currency": m_meta.default_currency,
                "periods": [args.period_id],
                "series": [
                    {
                        "id": args.metric_id,
                        "label": m_meta.metric_name,
                        "points": [
                            {"period": r["company_name"], "company_id": r["company_id"], "value": r["canonical_value"]}
                            for r in rows
                        ],
                    }
                ],
            }
            if rows
            else None
        ),
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
        abstention_reason=(nv_lims[0] if not rows and nv_lims else None),
    )


def run_market_share_and_hhi(
    args: MarketShareHHIArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `analyze_market_share` and `compute_hhi_concentration`."""
    started = time.perf_counter()
    _validate_catalog_inputs(catalog, period_id=args.period_id)

    hhi_list = compute_hhi_concentration(
        period_id=args.period_id,
        min_covered_share=args.min_covered_share,
        db=db,
    )
    ms_bundle = analyze_market_share(
        period_id=args.period_id,
        min_covered_share=args.min_covered_share,
        db=db,
    )

    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = list(ms_bundle.get("limitations", []))
    hhi_summary: list[dict[str, Any]] = []
    periods: list[str] = []

    for h in hhi_list:
        srcs.extend(h.sources)
        diags.extend(h.diagnostics)
        lims.extend(h.limitations)
        if h.period not in periods:
            periods.append(h.period)
        hhi_summary.append(
            {
                "period_id": h.period,
                "status": h.status,
                "covered_share_pct": _round_opt(h.covered_share_sum, 2),
                "uncovered_share_pct": _round_opt(h.uncovered_share, 2),
                "hhi_lower_bound": _round_opt(h.hhi_lower_bound, 1),
                "hhi_upper_bound": _round_opt(h.hhi_upper_bound, 1),
                "concentration_band": h.concentration_band,
            }
        )
        for op_id, share_val in sorted(h.operator_shares.items(), key=lambda item: item[1], reverse=True):
            c_meta = catalog.get_company(op_id)
            rows.append(
                {
                    "period_id": h.period,
                    "company_id": op_id,
                    "company_name": c_meta.company_name if c_meta else op_id,
                    "market_share_pct": _round_opt(share_val, 2),
                    "covered_top3_share_pct": _round_opt(h.covered_share_sum, 2),
                    "uncovered_rest_share_pct": _round_opt(h.uncovered_share, 2),
                    "hhi_lower_bound": _round_opt(h.hhi_lower_bound, 1),
                    "hhi_upper_bound": _round_opt(h.hhi_upper_bound, 1),
                }
            )

    # Check if user specifically asked for a quarantined period like 2026-Q3 or 2025-Q4
    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db,
        metric_id="market_share",
        period_id=args.period_id,
        scope_group="trai_regulatory_wireless",
    )
    diags.extend(nv_diags)
    lims.extend(nv_lims)
    srcs.extend(nv_srcs)

    valid_hhi = [h for h in hhi_summary if h.get("hhi_lower_bound") is not None]
    if not rows or (args.period_id and not valid_hhi):
        reason = (
            nv_lims[0]
            if nv_lims
            else (
                lims[0]
                if lims
                else f"TRAI regulatory wireless market share data is unavailable or quarantined for period '{args.period_id}'."
            )
        )
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="analyze_market_share_and_hhi",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=[
                    "quantour.industries.telecom.analytics.analyze_market_share",
                    "quantour.industries.telecom.analytics.compute_hhi_concentration",
                ],
            ),
            status="insufficient_data",
            rows=rows,
            columns=list(rows[0].keys()) if rows else [],
            summary_metrics={"hhi_by_period": hhi_summary},
            units=["PERCENT"],
            periods=[args.period_id] if args.period_id else periods,
            reporting_scopes=["trai_wireless_total"],
            scope_groups=["trai_regulatory_wireless"],
            methodology="TRAI regulatory wireless subscriber share & Herfindahl-Hirschman Index (HHI = sum of squared shares, 0-10,000 scale).",
            formula=catalog.formulas["hhi"],
            sources=merge_source_refs(srcs),
            diagnostics=diags,
            limitations=list(dict.fromkeys(lims)),
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    latest_hhi = valid_hhi[-1] if valid_hhi else {}
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="analyze_market_share_and_hhi",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=[
                "quantour.industries.telecom.analytics.analyze_market_share",
                "quantour.industries.telecom.analytics.compute_hhi_concentration",
            ],
        ),
        status="partial" if nv_diags else "ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "latest_valid_period": latest_hhi.get("period_id"),
            "covered_top3_share_pct": latest_hhi.get("covered_share_pct"),
            "uncovered_rest_share_pct": latest_hhi.get("uncovered_share_pct"),
            "hhi_lower_bound": latest_hhi.get("hhi_lower_bound"),
            "hhi_upper_bound": latest_hhi.get("hhi_upper_bound"),
            "concentration_band": latest_hhi.get("concentration_band"),
            "hhi_by_period": hhi_summary,
        },
        units=["PERCENT"],
        periods=periods,
        reporting_scopes=["trai_wireless_total"],
        scope_groups=["trai_regulatory_wireless"],
        methodology="TRAI regulatory wireless market share & bounded HHI concentration via Phase 3 `compute_hhi_concentration`. Top-3 covered share is separated explicitly from uncovered operators (BSNL/MTNL/others).",
        formula=catalog.formulas["hhi"],
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        chart={
            "chart_type": "bar",
            "title": f"TRAI Wireless Market Share — {latest_hhi.get('period_id', '')}",
            "subtitle": f"HHI: {latest_hhi.get('hhi_lower_bound')}–{latest_hhi.get('hhi_upper_bound')} ({latest_hhi.get('concentration_band')})",
            "unit": "PERCENT",
            "currency": "INR",
            "periods": [str(latest_hhi.get("period_id", ""))],
            "series": [
                {
                    "id": "market_share",
                    "label": "TRAI Wireless Share (%)",
                    "points": [
                        {"period": r["company_name"], "company_id": r["company_id"], "value": r["market_share_pct"]}
                        for r in rows
                        if r["period_id"] == latest_hhi.get("period_id")
                    ],
                }
            ],
        },
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_revenue_decomposition(
    args: RevenueDecompositionArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `decompose_revenue_growth` (ARPU vs Subscriber vs Interaction effects)."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        company_ids=[args.company_id],
        start_period_id=args.start_period_id,
        end_period_id=args.end_period_id,
        scope_group=args.scope_group,
    )
    co_meta = catalog.get_company(args.company_id)
    if args.scope_group:
        sg_meta = next((s for s in catalog.scope_groups if s.scope_group == args.scope_group), None)
        if sg_meta and args.reporting_scope not in sg_meta.compatible_scopes:
            msg = (
                f"Reporting scope '{args.reporting_scope}' does not belong to requested scope group '{args.scope_group}'."
            )
            return ToolExecutionResult(
                tool_invocation=ToolInvocationRecord(
                    tool_name="decompose_revenue_growth",
                    arguments=args.model_dump(exclude_none=True),
                    wrapped_functions=["quantour.industries.telecom.analytics.decompose_revenue_growth"],
                ),
                status="incompatible_scope",
                rows=[],
                columns=[],
                units=["INR_CRORE"],
                periods=[args.start_period_id, args.end_period_id],
                reporting_scopes=[args.reporting_scope],
                scope_groups=[args.scope_group],
                diagnostics=[DiagnosticMessage(code="INCOMPATIBLE_DECOMPOSITION_SCOPE", severity="ERROR", message=msg)],
                limitations=[msg],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                abstention_reason=msg,
            )
    if co_meta and args.reporting_scope not in co_meta.observed_reporting_scopes:
        msg = (
            f"{co_meta.company_name} does not report under perimeter '{args.reporting_scope}' "
            f"(scope_group='{args.scope_group or 'unspecified'}'). Observed scopes: {co_meta.observed_reporting_scopes}."
        )
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="decompose_revenue_growth",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.industries.telecom.analytics.decompose_revenue_growth"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=["INR_CRORE"],
            periods=[args.start_period_id, args.end_period_id],
            reporting_scopes=[args.reporting_scope],
            scope_groups=[args.scope_group] if args.scope_group else [],
            diagnostics=[DiagnosticMessage(code="SCOPE_NOT_REPORTED_FOR_COMPANY", severity="WARNING", message=msg)],
            limitations=[msg],
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=msg,
        )
    dec = decompose_revenue_growth(
        company_id=args.company_id,
        reporting_scope=args.reporting_scope,
        start_period_id=args.start_period_id,
        end_period_id=args.end_period_id,
        scope_group=args.scope_group,
        db=db,
    )
    c_meta = catalog.get_company(args.company_id)
    co_name = c_meta.company_name if c_meta else args.company_id

    if dec.status != "ok":
        reason = dec.limitations[0] if dec.limitations else "Insufficient ARPU, subscriber, or revenue observations for decomposition."
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="decompose_revenue_growth",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.industries.telecom.analytics.decompose_revenue_growth"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=[dec.unit],
            periods=[args.start_period_id, args.end_period_id],
            reporting_scopes=[args.reporting_scope],
            scope_groups=[dec.scope_group] if dec.scope_group else [],
            formula=dec.formula,
            sources=merge_source_refs(dec.sources),
            diagnostics=list(dec.diagnostics),
            limitations=list(dec.limitations),
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    rows = [
        {"component": "Start Model Revenue", "value_inr_cr": _round_opt(dec.start_model_revenue, 2), "reported_revenue_inr_cr": _round_opt(dec.start_reported_revenue, 2), "period_span": args.start_period_id},
        {"component": "Subscriber Volume Effect", "value_inr_cr": _round_opt(dec.subscriber_effect, 2), "reported_revenue_inr_cr": None, "period_span": f"{args.start_period_id}->{args.end_period_id}"},
        {"component": "ARPU Pricing Effect", "value_inr_cr": _round_opt(dec.arpu_effect, 2), "reported_revenue_inr_cr": None, "period_span": f"{args.start_period_id}->{args.end_period_id}"},
        {"component": "Interaction Effect", "value_inr_cr": _round_opt(dec.interaction_effect, 2), "reported_revenue_inr_cr": None, "period_span": f"{args.start_period_id}->{args.end_period_id}"},
        {"component": "End Model Revenue", "value_inr_cr": _round_opt(dec.end_model_revenue, 2), "reported_revenue_inr_cr": _round_opt(dec.end_reported_revenue, 2), "period_span": args.end_period_id},
    ]
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="decompose_revenue_growth",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.industries.telecom.analytics.decompose_revenue_growth"],
        ),
        status="ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "company_name": co_name,
            "reported_revenue_change_inr_cr": _round_opt(dec.reported_revenue_change, 2),
            "model_revenue_change_inr_cr": _round_opt(dec.model_revenue_change, 2),
            "arpu_effect_inr_cr": _round_opt(dec.arpu_effect, 2),
            "subscriber_effect_inr_cr": _round_opt(dec.subscriber_effect, 2),
            "interaction_effect_inr_cr": _round_opt(dec.interaction_effect, 2),
            "unexplained_residual_inr_cr": _round_opt(dec.unexplained_residual, 2),
            "start_arpu_inr": _round_opt(dec.start_arpu_inr, 2),
            "end_arpu_inr": _round_opt(dec.end_arpu_inr, 2),
            "start_subscribers_m": _round_opt(dec.start_subscribers_m, 2),
            "end_subscribers_m": _round_opt(dec.end_subscribers_m, 2),
        },
        units=["INR_CRORE"],
        periods=[args.start_period_id, args.end_period_id],
        reporting_scopes=[dec.reporting_scope],
        scope_groups=[dec.scope_group],
        methodology=(
            "Arithmetic identity decomposition via Phase 3 `decompose_revenue_growth`: "
            "splits wireless revenue delta into ARPU pricing effect, subscriber volume effect, interaction effect, and non-wireless residual. Non-causal accounting identity."
        ),
        formula=dec.formula,
        sources=merge_source_refs(dec.sources),
        diagnostics=list(dec.diagnostics),
        limitations=list(dec.limitations),
        chart={
            "chart_type": "bar",
            "title": f"{co_name} Revenue Growth Decomposition ({args.start_period_id} -> {args.end_period_id})",
            "subtitle": f"Reporting Scope: {dec.reporting_scope}",
            "unit": "INR_CRORE",
            "currency": "INR",
            "periods": [args.start_period_id, args.end_period_id],
            "series": [
                {
                    "id": "decomp",
                    "label": "Revenue Bridge (INR Cr)",
                    "points": [
                        {"period": "Subscriber Effect", "value": _round_opt(dec.subscriber_effect, 2)},
                        {"period": "ARPU Effect", "value": _round_opt(dec.arpu_effect, 2)},
                        {"period": "Interaction", "value": _round_opt(dec.interaction_effect, 2)},
                        {"period": "Reported Change", "value": _round_opt(dec.reported_revenue_change, 2)},
                    ],
                }
            ],
        },
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_indas116_reconciliation(
    args: IndAs116ReconciliationArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `compare_indas116_vs_cash_ebitda` (post-Ind AS 116 vs Cash EBITDA)."""
    started = time.perf_counter()
    _validate_catalog_inputs(catalog, company_ids=[args.company_id], period_id=args.period_id)

    results = compare_indas116_vs_cash_ebitda(company_id=args.company_id, db=db)
    if args.period_id:
        results = [r for r in results if r.period == args.period_id]

    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = []
    periods: list[str] = []

    for r in results:
        if r.status != "ok" or not isinstance(r.value, dict):
            continue
        srcs.extend(r.sources)
        diags.extend(r.diagnostics)
        lims.extend(r.limitations)
        periods.append(r.period or "")
        v = r.value
        rows.append(
            {
                "company_id": args.company_id,
                "period_id": r.period,
                "post_indas116_ebitda_cr": _round_opt(v.get("post_indas116_ebitda_cr"), 2),
                "pre_indas116_cash_ebitda_cr": _round_opt(v.get("pre_indas116_cash_ebitda_cr"), 2),
                "implied_lease_adjustment_cr": _round_opt(v.get("implied_lease_adjustment_cr"), 2),
                "post_indas116_margin_pct": _round_opt(v.get("post_indas116_margin_pct"), 2),
                "pre_indas116_cash_margin_pct": _round_opt(v.get("pre_indas116_cash_margin_pct"), 2),
                "accounting_margin_wedge_pp": _round_opt(v.get("accounting_margin_wedge_pp"), 2),
            }
        )

    if not rows:
        reason = f"No Ind AS 116 vs Pre-Ind AS 116 Cash EBITDA reconciliation disclosures exist for '{args.company_id}'."
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="reconcile_indas116_ebitda",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.industries.telecom.analytics.compare_indas116_vs_cash_ebitda"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=["INR_CRORE", "PERCENT"],
            periods=[args.period_id] if args.period_id else [],
            scope_groups=["india_operator_reported", "pre_indas116_cash"],
            limitations=[reason],
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    latest = rows[-1]
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="reconcile_indas116_ebitda",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.industries.telecom.analytics.compare_indas116_vs_cash_ebitda"],
        ),
        status="ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "latest_period": latest["period_id"],
            "post_indas116_margin_pct": latest["post_indas116_margin_pct"],
            "pre_indas116_cash_margin_pct": latest["pre_indas116_cash_margin_pct"],
            "accounting_margin_wedge_pp": latest["accounting_margin_wedge_pp"],
            "implied_lease_adjustment_cr": latest["implied_lease_adjustment_cr"],
        },
        units=["INR_CRORE", "PERCENT"],
        periods=periods,
        reporting_scopes=["consolidated_india", "cash_ebitda_pre_indas116"],
        scope_groups=["india_operator_reported", "pre_indas116_cash"],
        methodology="Explicitly reconciles post-Ind AS 116 Reported EBITDA against pre-Ind AS 116 Cash EBITDA without mixing both into one pooled series.",
        formula=catalog.formulas["indas116_wedge_inr_cr"],
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        chart={
            "chart_type": "line",
            "title": f"{args.company_id.upper()} Reported vs Cash EBITDA Margin (Ind AS 116 Wedge)",
            "subtitle": "Post-Ind AS 116 (%) vs Pre-Ind AS 116 Cash Margin (%)",
            "unit": "PERCENT",
            "currency": "INR",
            "periods": periods,
            "series": [
                {
                    "id": "post_indas116",
                    "label": "Reported EBITDA Margin (Ind AS 116)",
                    "points": [{"period": r["period_id"], "value": r["post_indas116_margin_pct"]} for r in rows],
                },
                {
                    "id": "pre_indas116",
                    "label": "Cash EBITDA Margin (Pre-Ind AS 116)",
                    "points": [{"period": r["period_id"], "value": r["pre_indas116_cash_margin_pct"]} for r in rows],
                },
            ],
        },
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_capex_intensity(
    args: CapexIntensityArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap Phase 3 `analyze_capex_intensity`."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        company_ids=args.company_ids,
        period_id=args.period_id,
        scope_group=args.scope_group,
    )
    results = analyze_capex_intensity(
        scope_group=args.scope_group,
        company_id=args.company_ids or None,
        period_id=args.period_id,
        db=db,
    )
    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = []
    periods: list[str] = []

    for r in results:
        srcs.extend(r.sources)
        diags.extend(r.diagnostics)
        lims.extend(r.limitations)
        if isinstance(r.value, dict) and r.value.get("capex_intensity_pct") is not None:
            v = r.value
            cid = str(v["company_id"])
            c_meta = catalog.get_company(cid)
            if r.period and r.period not in periods:
                periods.append(r.period)
            rows.append(
                {
                    "company_id": cid,
                    "company_name": c_meta.company_name if c_meta else cid,
                    "period_id": r.period,
                    "reporting_scope": r.reporting_scope,
                    "scope_group": r.scope_group,
                    "capex_cr": _round_opt(v.get("capex_cr"), 2),
                    "revenue_cr": _round_opt(v.get("revenue_cr"), 2),
                    "capex_intensity_pct": _round_opt(v.get("capex_intensity_pct"), 2),
                }
            )

    nv_diags, nv_lims, nv_srcs = _explain_non_valid_slice(
        db=db,
        metric_id="capex",
        period_id=args.period_id,
        company_ids=args.company_ids or None,
    )
    diags.extend(nv_diags)
    lims.extend(nv_lims)
    srcs.extend(nv_srcs)

    if not rows:
        reason = nv_lims[0] if nv_lims else "No paired CAPEX & Revenue observations found for requested slice."
        return ToolExecutionResult(
            tool_invocation=ToolInvocationRecord(
                tool_name="analyze_capex_intensity",
                arguments=args.model_dump(exclude_none=True),
                wrapped_functions=["quantour.industries.telecom.analytics.analyze_capex_intensity"],
            ),
            status="insufficient_data",
            rows=[],
            columns=[],
            units=["PERCENT"],
            periods=[args.period_id] if args.period_id else [],
            scope_groups=[args.scope_group],
            formula=catalog.formulas["capex_intensity_pct"],
            sources=merge_source_refs(srcs),
            diagnostics=diags,
            limitations=list(dict.fromkeys(lims)),
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            abstention_reason=reason,
        )

    period_seq_map = {p.period_id: p.period_seq for p in catalog.reporting_periods}
    periods = sorted(periods, key=lambda p: period_seq_map.get(p, 0))
    if nv_diags:
        lims.append("Coverage is partial. CAPEX intensity is shown only where both CAPEX and revenue are available in the same scope.")
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="analyze_capex_intensity",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=["quantour.industries.telecom.analytics.analyze_capex_intensity"],
        ),
        status="partial" if nv_diags else "ok",
        rows=rows,
        columns=list(rows[0].keys()),
        summary_metrics={
            "peak_intensity_row": max(rows, key=lambda x: x["capex_intensity_pct"]),
            "scope_group": args.scope_group,
        },
        units=["PERCENT", "INR_CRORE"],
        periods=periods,
        scope_groups=[args.scope_group],
        methodology="Scope-matched CAPEX Intensity = (CAPEX / Revenue) * 100 via Phase 3 `analyze_capex_intensity`.",
        formula=catalog.formulas["capex_intensity_pct"],
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        chart={
            "chart_type": "line",
            "title": "CAPEX Intensity (% of Revenue)",
            "subtitle": f"Scope Group: {args.scope_group}",
            "unit": "PERCENT",
            "currency": "INR",
            "periods": periods,
            "series": [
                {
                    "id": cid,
                    "label": (catalog.get_company(cid).company_name if catalog.get_company(cid) else cid),
                    "company_id": cid,
                    "points": [
                        {"period": r["period_id"], "value": r["capex_intensity_pct"]}
                        for r in rows
                        if r["company_id"] == cid
                    ],
                }
                for cid in sorted({r["company_id"] for r in rows})
            ],
        },
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


def run_deterministic_insights(
    args: DeterministicInsightsArgs,
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    """Wrap deterministic insight generators (`telecom` / `banking`) with optional filters."""
    started = time.perf_counter()
    _validate_catalog_inputs(
        catalog,
        company_ids=[args.company_id] if args.company_id else None,
        metric_id=args.metric_id,
        period_id=args.period_id,
    )
    eff_ind = _infer_tool_industry(
        catalog,
        industry_id=args.industry_id,
        metric_id=args.metric_id,
        company_ids=[args.company_id] if args.company_id else None,
    )
    insights = generate_insights(eff_ind, db=db)
    filtered = []
    metric_rule_map = {
        "net_interest_income": ("BANK_NII", "NII"),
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
    for ins in insights:
        supporting_metrics_ids = {
            str(item.get("metric_id", ""))
            for item in (ins.supporting_metrics or [])
            if isinstance(item, dict)
        }
        supporting_periods = {
            str(item.get("period", ""))
            for item in (ins.supporting_metrics or [])
            if isinstance(item, dict)
        }
        if args.company_id and ins.company_id != args.company_id:
            continue
        if args.metric_id and args.metric_id not in supporting_metrics_ids:
            prefixes = metric_rule_map.get(args.metric_id, ())
            if not any(ins.rule_id.startswith(p) for p in prefixes):
                continue
        if args.period_id and (
            args.period_id not in ins.period_range and args.period_id not in supporting_periods
        ):
            continue
        filtered.append(ins)

    rows: list[dict[str, Any]] = []
    srcs: list[SourceReference] = []
    diags: list[DiagnosticMessage] = []
    lims: list[str] = [NON_CAUSAL_DISCLAIMER]

    for ins in filtered:
        srcs.extend(ins.sources)
        lims.extend(ins.limitations)
        rows.append(
            {
                "insight_id": ins.insight_id,
                "rule_id": ins.rule_id,
                "company_id": ins.company_id,
                "reporting_scope": ins.reporting_scope,
                "scope_group": ins.scope_group,
                "period_range": ins.period_range,
                "headline": ins.headline,
                "business_observation": ins.business_observation,
                "formula": ins.formula,
            }
        )

    wrapped_fn = (
        "quantour.industries.banking.insights.generate_banking_insights"
        if eff_ind == "banking"
        else "quantour.intelligence.insights.generate_telecom_insights"
    )
    return ToolExecutionResult(
        tool_invocation=ToolInvocationRecord(
            tool_name="retrieve_deterministic_insights",
            arguments=args.model_dump(exclude_none=True),
            wrapped_functions=[wrapped_fn],
        ),
        status="ok" if rows else "insufficient_data",
        rows=rows,
        columns=list(rows[0].keys()) if rows else [],
        summary_metrics={"insight_count": len(rows)},
        units=[],
        periods=sorted({ins.period_range for ins in filtered if ins.period_range}),
        reporting_scopes=sorted({ins.reporting_scope for ins in filtered if ins.reporting_scope}),
        scope_groups=sorted({ins.scope_group for ins in filtered if ins.scope_group}),
        methodology=f"Deterministic rule-based findings via `{wrapped_fn}`.",
        formula="; ".join(dict.fromkeys(ins.formula for ins in filtered if ins.formula)) or None,
        sources=merge_source_refs(srcs),
        diagnostics=diags,
        limitations=list(dict.fromkeys(lims)),
        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
        abstention_reason=("No deterministic insights matched the requested filter." if not rows else None),
    )


__all__ = [
    "CapexIntensityArgs",
    "CompareEntitiesArgs",
    "DeterministicInsightsArgs",
    "GrowthAnalyticsArgs",
    "IndAs116ReconciliationArgs",
    "LookupTimeseriesArgs",
    "MarketShareHHIArgs",
    "PeerBenchmarkArgs",
    "PeerRankingArgs",
    "RevenueDecompositionArgs",
    "ToolArgumentError",
    "ToolExecutionResult",
    "ToolInvocationRecord",
    "run_capex_intensity",
    "run_compare_entities",
    "run_deterministic_insights",
    "run_growth_analytics",
    "run_indas116_reconciliation",
    "run_lookup_metric_timeseries",
    "run_market_share_and_hhi",
    "run_peer_benchmark_summary",
    "run_peer_ranking",
    "run_revenue_decomposition",
]
