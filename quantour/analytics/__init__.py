"""Centralized read-only analytics interface for Quantour.

Exports structured schemas, comparability/additivity guards, generic industry-agnostic
time-series and peer benchmarking functions, read-only DB summary wrappers, Phase 2 EDA
helpers, and reproducible Markdown Data Quality reporting for reuse across notebooks,
CLI, APIs, and future UIs.
"""

from quantour.analytics.benchmarks import (
    compute_growth_rates as compute_growth_dataframe,
    compute_safe_correlation,
    detect_iqr_outliers,
    verify_dataframe_single_scope,
)
from quantour.analytics.engine import (
    compare_entities,
    compare_historical_periods,
    compare_periods,
    compute_absolute_and_pp_change,
    compute_cagr,
    compute_growth_rates,
    compute_growth_series,
    compute_indexed_trend,
    compute_moving_average,
    compute_peer_aggregate,
    compute_peer_aggregates,
    compute_peer_ranking,
    compute_period_change,
    compute_time_aggregate,
    detect_metric_anomalies,
    detect_significant_changes,
    get_comparable_scopes,
    get_coverage_diagnostics,
    get_kpi_summary,
    get_peer_benchmark_summary,
)
from quantour.analytics.guards import (
    VALID_AGGREGATION_METHODS,
    check_period_adjacency,
    compute_change_metrics,
    enforce_aggregation_rule,
    safe_pct_change,
    validate_comparability,
)
from quantour.analytics.quality_report import generate_data_quality_report
from quantour.analytics.schemas import (
    AnalyticsResult,
    AnomalyDetectionResult,
    CAGRResult,
    ComparabilityError,
    DiagnosticMessage,
    GrowthObservation,
    HHIResult,
    HistoricalComparisonResult,
    IndexedPoint,
    InsightRecord,
    MovingAveragePoint,
    PeerAggregateResult,
    PeerRankEntry,
    SourceReference,
    TelecomDecompositionResult,
    extract_source_references,
    merge_source_refs,
    source_refs_from_df,
)

__all__ = [
    # Schemas, Lineage & Errors
    "AnalyticsResult",
    "AnomalyDetectionResult",
    "CAGRResult",
    "ComparabilityError",
    "DiagnosticMessage",
    "GrowthObservation",
    "HHIResult",
    "HistoricalComparisonResult",
    "IndexedPoint",
    "InsightRecord",
    "MovingAveragePoint",
    "PeerAggregateResult",
    "PeerRankEntry",
    "SourceReference",
    "TelecomDecompositionResult",
    "extract_source_references",
    "merge_source_refs",
    "source_refs_from_df",
    # Comparability & Additivity Guards
    "VALID_AGGREGATION_METHODS",
    "check_period_adjacency",
    "compute_change_metrics",
    "enforce_aggregation_rule",
    "safe_pct_change",
    "validate_comparability",
    # Industry-Agnostic Read-Only Engine (Canonical R2 + Backwards-Compatible Aliases)
    "compare_entities",
    "compare_historical_periods",
    "compare_periods",
    "compute_absolute_and_pp_change",
    "compute_cagr",
    "compute_growth_rates",
    "compute_growth_series",
    "compute_indexed_trend",
    "compute_moving_average",
    "compute_peer_aggregate",
    "compute_peer_aggregates",
    "compute_peer_ranking",
    "compute_period_change",
    "compute_time_aggregate",
    "detect_metric_anomalies",
    "detect_significant_changes",
    # Centralized Read-Only DuckDB Summary Wrappers
    "get_comparable_scopes",
    "get_coverage_diagnostics",
    "get_kpi_summary",
    "get_peer_benchmark_summary",
    # Phase 2 DataFrame Helpers & Quality Report
    "compute_growth_dataframe",
    "compute_safe_correlation",
    "detect_iqr_outliers",
    "generate_data_quality_report",
    "verify_dataframe_single_scope",
]
