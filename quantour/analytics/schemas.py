"""Structured JSON-serializable result schemas for Quantour Phase 3 analytics.

Why structured dataclasses instead of plain dicts or bare floats?
Downstream consumers—educational notebooks, deterministic insight rules,
REST APIs, Streamlit dashboards, text-to-SQL layers, and MCP servers—need
every calculated number paired with its unit, currency, period, reporting scope,
formula, traceable official source references, and explicit limitations or
diagnostic messages when calculations cannot safely proceed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime
from decimal import Decimal
import math
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

import numpy as np
import pandas as pd

AnalyticsStatus = Literal["ok", "insufficient_data", "blocked"]
DiagnosticSeverity = Literal["INFO", "WARNING", "ERROR"]


def _is_missing_scalar(value: Any) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, (dict, list, tuple, set, pd.DataFrame, pd.Series, np.ndarray)):
        return False
    try:
        res = pd.isna(value)
        return bool(res) if isinstance(res, (bool, np.bool_)) else False
    except (TypeError, ValueError):
        return False


def _to_json_primitive(value: Any) -> Any:
    """Recursively convert dataclasses, dates, NumPy/Decimal scalars, and NA/float edge values."""
    if _is_missing_scalar(value):
        return None
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _to_json_primitive(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _to_json_primitive(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_primitive(v) for v in value]
    if isinstance(value, set):
        return [_to_json_primitive(v) for v in sorted(value, key=str)]
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating, Decimal)):
        fval = float(value)
        if not math.isfinite(fval):
            return None
        if 0.0 < abs(fval) < 1e-6:
            return fval
        return round(fval, 6)
    return value


@dataclass(frozen=True)
class SourceReference:
    """Traceable primary or regulatory document reference backing an analytical output."""

    source_id: str
    title: str = ""
    publisher: str = ""
    publication_date: str | None = None
    page_number: int | None = None
    document_url: str | None = None
    landing_page_url: str | None = None
    sha256_checksum: str | None = None
    evidence_snippet: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class DiagnosticMessage:
    """Structured warning, block, or insufficiency diagnostic explaining an edge condition."""

    code: str
    severity: DiagnosticSeverity
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


class ComparabilityError(ValueError):
    """Raised when an operation attempts to compare or aggregate incompatible slices."""

    def __init__(
        self,
        message: str,
        diagnostics: list[DiagnosticMessage] | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics: list[DiagnosticMessage] = list(diagnostics or [])


def _source_ref_sort_key(ref: SourceReference) -> tuple[str, bool, int, str]:
    return (
        ref.source_id,
        ref.page_number is None,
        ref.page_number if ref.page_number is not None else 0,
        ref.evidence_snippet or "",
    )


def extract_source_references(
    observations: pd.DataFrame | Sequence[Mapping[str, Any]] | None,
) -> list[SourceReference]:
    """Extract sorted, deduplicated `SourceReference` entries from a DataFrame or mapping sequence."""
    if observations is None:
        return []
    if isinstance(observations, pd.DataFrame):
        if observations.empty or "source_id" not in observations.columns:
            return []
        rows: list[Mapping[str, Any]] = observations.to_dict(orient="records")
    else:
        rows = [
            asdict(item) if is_dataclass(item) and not isinstance(item, type) else item
            for item in observations
        ]
        if not rows:
            return []

    seen: set[tuple[str, int | None, str | None]] = set()
    refs: list[SourceReference] = []
    for row in rows:
        src_id = row.get("source_id")
        if _is_missing_scalar(src_id) or str(src_id).strip() == "":
            continue
        raw_page = row.get("source_page_number")
        if raw_page is None and "page_number" in row:
            raw_page = row.get("page_number")
        page = None if _is_missing_scalar(raw_page) else int(raw_page)
        snippet_raw = row.get("evidence_snippet")
        snippet = None if _is_missing_scalar(snippet_raw) else str(snippet_raw)
        key = (str(src_id), page, snippet)
        if key in seen:
            continue
        seen.add(key)

        pub_raw = row.get("publication_date")
        pub_str = (
            None
            if _is_missing_scalar(pub_raw)
            else (pub_raw.isoformat()[:10] if hasattr(pub_raw, "isoformat") else str(pub_raw)[:10])
        )
        title_raw = row.get("source_title")
        if _is_missing_scalar(title_raw):
            title_raw = row.get("title")
        pub_name = row.get("publisher")
        doc_url = row.get("document_url")
        land_url = row.get("landing_page_url")
        checksum = row.get("sha256_checksum")

        refs.append(
            SourceReference(
                source_id=str(src_id),
                title="" if _is_missing_scalar(title_raw) else str(title_raw),
                publisher="" if _is_missing_scalar(pub_name) else str(pub_name),
                publication_date=pub_str,
                page_number=page,
                document_url=None if _is_missing_scalar(doc_url) else str(doc_url),
                landing_page_url=None if _is_missing_scalar(land_url) else str(land_url),
                sha256_checksum=None if _is_missing_scalar(checksum) else str(checksum),
                evidence_snippet=snippet,
            )
        )
    refs.sort(key=_source_ref_sort_key)
    return refs


def source_refs_from_df(
    df: pd.DataFrame | Sequence[Mapping[str, Any]] | None,
) -> list[SourceReference]:
    """Backwards-compatible alias for `extract_source_references`."""
    return extract_source_references(df)


def merge_source_refs(*ref_lists: list[SourceReference]) -> list[SourceReference]:
    """Combine and deduplicate source references across multiple query inputs."""
    seen: set[tuple[str, int | None, str | None]] = set()
    merged: list[SourceReference] = []
    for refs in ref_lists:
        for ref in refs:
            key = (ref.source_id, ref.page_number, ref.evidence_snippet)
            if key not in seen:
                seen.add(key)
                merged.append(ref)
    merged.sort(key=_source_ref_sort_key)
    return merged


@dataclass(frozen=True)
class AnalyticsResult:
    """Envelope returned by generic analytical operations for API/UI/LLM-free portability."""

    metric_id: str
    operation: str
    status: AnalyticsStatus
    value: Any
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class GrowthObservation:
    """Single period point with QoQ/YoY deltas and explicit percentage-point changes."""

    company_id: str
    metric_id: str
    period: str
    period_seq: int
    value: float | None
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    prev_1q_period: str | None
    prev_1q_value: float | None
    qoq_abs_change: float | None
    qoq_pct: float | None
    qoq_pp_change: float | None
    qoq_bps_change: float | None
    prev_4q_period: str | None
    prev_4q_value: float | None
    yoy_abs_change: float | None
    yoy_pct: float | None
    yoy_pp_change: float | None
    yoy_bps_change: float | None
    formula: str
    status: AnalyticsStatus = "ok"
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class CAGRResult:
    """Compound Annual Growth Rate result with historical coverage sufficiency gating."""

    company_id: str
    metric_id: str
    start_period: str
    end_period: str
    start_value: float | None
    end_value: float | None
    periods_observed: int
    quarters_elapsed: int
    years_elapsed: float
    cagr_pct: float | None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class MovingAveragePoint:
    """Calendar-contiguous rolling moving average point."""

    company_id: str
    metric_id: str
    period: str
    period_seq: int
    window: int
    value: float | None
    moving_average: float | None
    points_in_window: int
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class IndexedPoint:
    """Base-100 indexed performance trend observation."""

    company_id: str
    metric_id: str
    period: str
    base_period: str
    value: float | None
    base_value: float | None
    indexed_value: float | None
    unit: str
    currency: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class PeerRankEntry:
    """Single peer's competition rank, dense rank, and variance vs. peer mean."""

    company_id: str
    company_name: str
    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    value: float
    unit: str
    currency: str
    rank: int | float
    dense_rank: int
    peer_count: int
    peer_mean: float
    delta_vs_peer_mean: float
    pct_vs_peer_mean: float | None
    formula: str
    status: AnalyticsStatus = "ok"
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    average_rank: float | None = None
    tied_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class PeerAggregateResult:
    """Cross-company or temporal aggregate obeying additive/non-additive metric rules."""

    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    unit: str
    currency: str
    company_count: int
    companies: list[str]
    unweighted_mean: float | None
    weighted_mean: float | None
    median: float | None
    min_value: float | None
    max_value: float | None
    aggregate_sum: float | None
    weight_metric_id: str | None
    weights_used: dict[str, float]
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class HistoricalComparisonResult:
    """Pairwise comparison between two periods or two comparable companies."""

    comparison_kind: Literal["period_vs_period", "entity_vs_entity"]
    metric_id: str
    subject_a: str
    subject_b: str
    value_a: float | None
    value_b: float | None
    abs_change: float | None
    pct_change: float | None
    pp_change: float | None
    bps_change: float | None
    unit: str
    currency: str
    period: str
    reporting_scope: str
    scope_group: str
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class AnomalyDetectionResult:
    """Flagged step-change, IQR, or Z-score distribution anomaly (flagged, never auto-deleted)."""

    company_id: str
    metric_id: str
    period: str
    reporting_scope: str
    scope_group: str
    value: float
    unit: str
    currency: str
    reason_flags: list[str]
    qoq_pct: float | None
    qoq_pp: float | None
    iqr_lower_fence: float | None
    iqr_upper_fence: float | None
    formula: str
    status: AnalyticsStatus = "ok"
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    z_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class TelecomDecompositionResult:
    """Exact discrete decomposition of quarterly subscriber revenue into sub/ARPU/interaction."""

    company_id: str
    reporting_scope: str
    scope_group: str
    start_period: str
    end_period: str
    start_subscribers_m: float | None
    end_subscribers_m: float | None
    start_arpu_inr: float | None
    end_arpu_inr: float | None
    start_reported_revenue: float | None
    end_reported_revenue: float | None
    reported_revenue_change: float | None
    start_model_revenue: float | None
    end_model_revenue: float | None
    model_revenue_change: float | None
    subscriber_effect: float | None
    arpu_effect: float | None
    interaction_effect: float | None
    unexplained_residual: float | None
    model_to_reported_ratio_start: float | None
    model_to_reported_ratio_end: float | None
    unit: str
    currency: str
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    @property
    def period_range(self) -> str:
        return f"{self.start_period}..{self.end_period}"

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class HHIResult:
    """Herfindahl-Hirschman Index concentration score bounded by regulatory market coverage."""

    period: str
    reporting_scope: str
    scope_group: str
    unit: str
    currency: str
    hhi_lower_bound: float | None
    hhi_upper_bound: float | None
    covered_share_sum: float
    uncovered_share: float
    valid_operator_count: int
    quarantined_operator_count: int
    operator_shares: dict[str, float]
    concentration_band: str
    is_partial_market: bool
    formula: str
    status: AnalyticsStatus
    sources: list[SourceReference] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    @property
    def period_id(self) -> str:
        return self.period

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)


@dataclass(frozen=True)
class InsightRecord:
    """Deterministic, source-cited business insight generated without LLM inference."""

    insight_id: str
    rule_id: str
    headline: str
    business_observation: str
    company_id: str
    reporting_scope: str
    scope_group: str
    period_range: str
    supporting_metrics: list[dict[str, Any]]
    calculation_methodology: str
    formula: str
    sources: list[SourceReference]
    limitations: list[str]
    non_causal_note: str = (
        "Descriptive analytical observation grounded in validated historical filings; "
        "statistical co-movement or period deltas do not establish causal proof."
    )

    def to_dict(self) -> dict[str, Any]:
        return _to_json_primitive(self)
