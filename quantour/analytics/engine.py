"""Industry-agnostic SQL & Python analytics engine for Quantour Phase 3.

All database-backed queries execute strictly over read-only DuckDB connections
(`open_analytics_db` / `query_valid_observations`), enforce explicit dimension
comparability via `quantour.analytics.guards`, never fabricate missing data,
and return structured dataclasses preserving formulas and official source lineage.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from statistics import mean, median, stdev
from typing import Any, Callable, Literal, Mapping, Sequence, TypeVar

import pandas as pd

from quantour.analytics.guards import (
    _infer_currency_from_unit,
    check_period_adjacency,
    compute_change_metrics,
    enforce_aggregation_rule,
    safe_pct_change,
    validate_comparability,
)
from quantour.analytics.schemas import (
    AnalyticsResult,
    AnalyticsStatus,
    AnomalyDetectionResult,
    CAGRResult,
    ComparabilityError,
    DiagnosticMessage,
    GrowthObservation,
    HistoricalComparisonResult,
    IndexedPoint,
    MovingAveragePoint,
    PeerAggregateResult,
    PeerRankEntry,
    SourceReference,
    extract_source_references,
    merge_source_refs,
    source_refs_from_df,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    DEFAULT_DB_PATH,
    DbHandleOrPath,
    FilterValue,
    open_analytics_db,
    query_comparable_peer_groups,
    query_data_coverage_gaps,
    query_source_provenance,
    query_valid_observations,
)

_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_T = TypeVar("_T")


def _is_missing_str(val: Any) -> bool:
    if val is None or val is pd.NA or val is pd.NaT:
        return True
    try:
        if pd.isna(val):
            return True
    except (TypeError, ValueError):
        pass
    return not str(val).strip()


def _parse_period_seq(period_id: Any) -> int | None:
    if _is_missing_str(period_id):
        return None
    match = _QUARTER_RE.match(str(period_id).strip())
    if not match:
        return None
    year, quarter = int(match.group(1)), int(match.group(2))
    return year * 4 + quarter


def _infer_currency_series(unit_series: pd.Series) -> pd.Series:
    return unit_series.map(lambda val: _infer_currency_from_unit(val) or "UNSPECIFIED")


def _with_readonly_db(
    db: DbHandleOrPath,
    db_path: str | Path,
    fn: Callable[[QuantourDatabase], _T],
) -> _T:
    if isinstance(db, QuantourDatabase):
        if not db.read_only:
            raise PermissionError(
                "Read-only analytics functions require a QuantourDatabase opened with read_only=True."
            )
        return fn(db)
    target_path = db if db is not None else db_path
    with open_analytics_db(target_path) as ro_db:
        return fn(ro_db)


def _resolve_observations_df(
    observations_df: pd.DataFrame | None = None,
    *,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
) -> pd.DataFrame:
    """Load validated observations from read-only DuckDB or normalize an in-memory DataFrame."""
    if observations_df is None:
        df = query_valid_observations(
            db=db,
            db_path=db_path,
            industry_id=industry_id,
            company_id=company_id,
            period_id=period_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )
    else:
        if isinstance(db, QuantourDatabase) and not db.read_only:
            raise PermissionError(
                "Read-only analytics functions require a QuantourDatabase opened with read_only=True."
            )
        df = observations_df.copy()
        filter_pairs: list[tuple[str, FilterValue]] = [
            ("industry_id", industry_id),
            ("company_id", company_id),
            ("period_id", period_id),
            ("metric_id", metric_id),
            ("reporting_scope", reporting_scope),
            ("scope_group", scope_group),
        ]
        for col, flt in filter_pairs:
            if flt is None or col not in df.columns:
                continue
            if isinstance(flt, str):
                df = df[df[col] == flt]
            else:
                df = df[df[col].isin(list(flt))]
        df = df.copy()

    if df.empty:
        return df

    if "validation_status" in df.columns:
        df = df[df["validation_status"] == "valid"].copy()
    if "canonical_value" in df.columns:
        df = df[df["canonical_value"].notna()].copy()
    if df.empty:
        return df

    if "company_name" not in df.columns:
        df["company_name"] = df["company_id"]
    if "default_currency" not in df.columns:
        if "currency" in df.columns:
            df["default_currency"] = df["currency"]
        elif "canonical_unit" in df.columns:
            df["default_currency"] = _infer_currency_series(df["canonical_unit"])
        else:
            df["default_currency"] = "UNSPECIFIED"
    if "aggregation_method" not in df.columns:
        df["aggregation_method"] = "unspecified"

    parsed = df["period_id"].map(_parse_period_seq)
    if parsed.notna().all():
        # Always override period_seq with true YYYY-Qn calendar spacing even when
        # DuckDB v_analytics_observations supplied DENSE_RANK() period_seq.
        df["period_seq"] = parsed.astype(int)
    elif "period_seq" not in df.columns or df["period_seq"].isna().any():
        if "period_start_date" in df.columns and df["period_start_date"].notna().all():
            starts = pd.to_datetime(df["period_start_date"])
            df["period_seq"] = (starts.dt.year * 4 + starts.dt.quarter).astype(int)
        else:
            non_missing_pids = [str(p).strip() for p in df["period_id"].tolist() if not _is_missing_str(p)]
            fiscal_matches = [re.match(r"^Q([1-4])_FY(\d{2}|\d{4})$", pid) for pid in non_missing_pids]
            if non_missing_pids and all(m is not None for m in fiscal_matches):
                def _fiscal_seq(p: Any) -> int:
                    if _is_missing_str(p):
                        return 0
                    m = re.match(r"^Q([1-4])_FY(\d{2}|\d{4})$", str(p).strip())
                    assert m is not None
                    fy = int(m.group(2))
                    if len(m.group(2)) != 4:
                        fy += 2000
                    return fy * 4 + int(m.group(1))

                df["period_seq"] = df["period_id"].map(_fiscal_seq)
            elif non_missing_pids and all(_parse_period_seq(pid) is not None for pid in non_missing_pids):
                df["period_seq"] = df["period_id"].map(
                    lambda p: 0 if _is_missing_str(p) else int(_parse_period_seq(p))  # type: ignore[arg-type]
                )
            else:
                valid_pids = sorted(set(non_missing_pids))
                pid_to_seq = {pid: i + 1 for i, pid in enumerate(valid_pids)}
                df["period_seq"] = df["period_id"].map(
                    lambda p: 0 if _is_missing_str(p) else pid_to_seq[str(p).strip()]
                )

    df["period_seq"] = df["period_seq"].astype(int)
    df["canonical_value"] = df["canonical_value"].astype(float)
    return df


def _assert_no_duplicate_periods(
    df: pd.DataFrame,
    *,
    context: str,
    raise_on_incompatible: bool = True,
) -> list[DiagnosticMessage]:
    dup_cols = [
        c
        for c in ("company_id", "reporting_scope", "scope_group", "metric_id", "period_id")
        if c in df.columns
    ]
    if not dup_cols or not df.duplicated(subset=dup_cols).any():
        return []
    dup_rows = df[df.duplicated(subset=dup_cols, keep=False)]
    dup_keys = sorted(
        {
            tuple(str(row[c]) for c in dup_cols)
            for _, row in dup_rows.iterrows()
        }
    )
    diag = DiagnosticMessage(
        code="DUPLICATE_PERIOD",
        severity="ERROR",
        message=(
            f"Duplicate period observations detected in {context} for {dup_keys}; "
            "each (company_id, reporting_scope, scope_group, metric_id, period_id) must be unique."
        ),
        details={"duplicate_keys": [list(k) for k in dup_keys]},
    )
    if raise_on_incompatible:
        raise ComparabilityError(diag.message, diagnostics=[diag])
    return [diag]


def _assert_no_duplicate_companies(
    df: pd.DataFrame,
    *,
    context: str,
    raise_on_incompatible: bool = True,
) -> list[DiagnosticMessage]:
    if "company_id" not in df.columns or not df["company_id"].duplicated().any():
        return []
    dup_period_diags = _assert_no_duplicate_periods(
        df, context=context, raise_on_incompatible=raise_on_incompatible
    )
    if dup_period_diags:
        return dup_period_diags
    dups = sorted(df[df["company_id"].duplicated()]["company_id"].unique().tolist())
    diag = DiagnosticMessage(
        code="INCOMPATIBLE_SCOPE",
        severity="ERROR",
        message=(
            f"Multiple reporting_scopes/rows present for company {dups} in {context}; "
            "filter reporting_scope explicitly."
        ),
        details={"duplicate_companies": dups},
    )
    if raise_on_incompatible:
        raise ComparabilityError(diag.message, diagnostics=[diag])
    return [diag]


def _first_meta(df: pd.DataFrame, col: str, default: str = "UNKNOWN") -> str:
    if df.empty or col not in df.columns:
        return default
    vals = [str(v) for v in df[col].dropna().unique().tolist() if str(v).strip()]
    if not vals:
        return default
    return vals[0] if len(vals) == 1 else ", ".join(sorted(vals))


def _check_empty_slice(
    df: pd.DataFrame,
    *,
    metric_id: str,
    operation: str,
    period: str = "",
    reporting_scope: str = "",
    scope_group: str = "",
) -> AnalyticsResult:
    return AnalyticsResult(
        metric_id=metric_id or "unspecified",
        operation=operation,
        status="insufficient_data",
        value=None,
        unit="UNKNOWN",
        currency="UNKNOWN",
        period=period,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        formula=operation,
        sources=[],
        diagnostics=[
            DiagnosticMessage(
                code="INSUFFICIENT_DATA",
                severity="WARNING",
                message="No validated observations matched the requested filters.",
            )
        ],
        limitations=["Empty analytical slice after filtering to valid, non-null observations."],
    )


def compute_growth_series(
    *,
    metric_id: str,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    raise_on_incompatible: bool = True,
) -> list[GrowthObservation]:
    """Compute calendar-adjacent QoQ and YoY growth with explicit percentage-point changes.

    Respects `period_seq` calendar spacing so missing intermediate quarters never
    produce spurious QoQ or YoY rates, and guards zero or negative denominators.
    """
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return []

    diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_period=False,
        raise_on_incompatible=raise_on_incompatible,
    )
    diags.extend(
        _assert_no_duplicate_periods(
            df, context=f"growth series ({metric_id})", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in diags):
        return [
            GrowthObservation(
                company_id=_first_meta(df, "company_id", ""),
                metric_id=metric_id,
                period=_first_meta(df, "period_id", ""),
                period_seq=0,
                value=None,
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                reporting_scope=_first_meta(df, "reporting_scope", ""),
                scope_group=_first_meta(df, "scope_group", ""),
                prev_1q_period=None,
                prev_1q_value=None,
                qoq_abs_change=None,
                qoq_pct=None,
                qoq_pp_change=None,
                qoq_bps_change=None,
                prev_4q_period=None,
                prev_4q_value=None,
                yoy_abs_change=None,
                yoy_pct=None,
                yoy_pp_change=None,
                yoy_bps_change=None,
                formula="QoQ% / YoY% growth series (blocked due to comparability violation)",
                status="blocked",
                sources=extract_source_references(df),
                diagnostics=diags,
            )
        ]

    results: list[GrowthObservation] = []
    formula = (
        "QoQ% = (V_t - V_{t-1}) / V_{t-1} * 100 (for V_{t-1} > 0 and seq_gap=1); "
        "YoY% = (V_t - V_{t-4}) / V_{t-4} * 100 (for V_{t-4} > 0 and seq_gap=4); "
        "pp_change = V_t - V_{t-k} (PERCENT/RATIO metrics)"
    )

    group_cols = ["company_id", "reporting_scope", "scope_group", "metric_id"]
    for (_, _, _, _), grp in df.groupby(group_cols, sort=True):
        grp_sorted = grp.sort_values("period_seq")
        seq_rows = {int(row["period_seq"]): row for _, row in grp_sorted.iterrows()}
        seqs = sorted(seq_rows.keys())

        for seq in seqs:
            cur = seq_rows[seq]
            cur_val = float(cur["canonical_value"])
            unit = str(cur["canonical_unit"])
            currency = str(cur["default_currency"])
            agg_method = str(cur["aggregation_method"])
            cur_period = str(cur["period_id"])
            row_diags: list[DiagnosticMessage] = []
            limitations: list[str] = []

            prev_1q = seq_rows.get(seq - 1)
            prev_1q_period: str | None = None
            prev_1q_val: float | None = None
            if prev_1q is not None:
                prev_1q_period = str(prev_1q["period_id"])
                prev_1q_val = float(prev_1q["canonical_value"])
                q_abs, q_pct, q_pp, q_bps, q_diags = compute_change_metrics(
                    cur_val,
                    prev_1q_val,
                    unit=unit,
                    aggregation_method=agg_method,
                    context=f"{cur['company_id']} {cur_period} QoQ",
                )
                row_diags.extend(q_diags)
            else:
                q_abs = q_pct = q_pp = q_bps = None
                adj_diag = check_period_adjacency(
                    seq,
                    None,
                    expected_lag=1,
                    current_period=cur_period,
                    has_earlier_observations=any(s < seq for s in seqs),
                    context=f"{cur['company_id']} QoQ",
                )
                if adj_diag is not None:
                    row_diags.append(adj_diag)

            prev_4q = seq_rows.get(seq - 4)
            prev_4q_period: str | None = None
            prev_4q_val: float | None = None
            if prev_4q is not None:
                prev_4q_period = str(prev_4q["period_id"])
                prev_4q_val = float(prev_4q["canonical_value"])
                y_abs, y_pct, y_pp, y_bps, y_diags = compute_change_metrics(
                    cur_val,
                    prev_4q_val,
                    unit=unit,
                    aggregation_method=agg_method,
                    context=f"{cur['company_id']} {cur_period} YoY",
                )
                row_diags.extend(y_diags)
            else:
                y_abs = y_pct = y_pp = y_bps = None
                if any(s < seq - 4 for s in seqs):
                    yoy_adj = check_period_adjacency(
                        seq,
                        None,
                        expected_lag=4,
                        current_period=cur_period,
                        has_earlier_observations=True,
                        context=f"{cur['company_id']} YoY",
                    )
                    if yoy_adj is not None:
                        row_diags.append(yoy_adj)

            ref_frames = [pd.DataFrame([cur])]
            if prev_1q is not None:
                ref_frames.append(pd.DataFrame([prev_1q]))
            if prev_4q is not None:
                ref_frames.append(pd.DataFrame([prev_4q]))
            sources = extract_source_references(pd.concat(ref_frames, ignore_index=True))

            results.append(
                GrowthObservation(
                    company_id=str(cur["company_id"]),
                    metric_id=metric_id,
                    period=cur_period,
                    period_seq=seq,
                    value=cur_val,
                    unit=unit,
                    currency=currency,
                    reporting_scope=str(cur["reporting_scope"]),
                    scope_group=str(cur["scope_group"]),
                    prev_1q_period=prev_1q_period,
                    prev_1q_value=prev_1q_val,
                    qoq_abs_change=q_abs,
                    qoq_pct=q_pct,
                    qoq_pp_change=q_pp,
                    qoq_bps_change=q_bps,
                    prev_4q_period=prev_4q_period,
                    prev_4q_value=prev_4q_val,
                    yoy_abs_change=y_abs,
                    yoy_pct=y_pct,
                    yoy_pp_change=y_pp,
                    yoy_bps_change=y_bps,
                    formula=formula,
                    status="ok",
                    sources=sources,
                    diagnostics=row_diags,
                    limitations=limitations,
                )
            )

    return results


compute_growth_rates = compute_growth_series


def compute_cagr(
    *,
    company_id: str,
    metric_id: str,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
    start_period_id: str | None = None,
    end_period_id: str | None = None,
    min_periods: int = 8,
    min_years: float = 2.0,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> CAGRResult:
    """Compute Compound Annual Growth Rate gated by minimum historical coverage.

    Quarterly elapsed years are calculated strictly from calendar spacing:
    `years_elapsed = (end_period_seq - start_period_seq) / 4.0`.
    By default (`min_periods=8`, `min_years=2.0`), 6-quarter datasets (5 quarterly
    steps = 1.25 years) return `status="insufficient_data"` with structured
    diagnostics rather than extrapolating multi-year compound rates prematurely.
    """
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    formula = "CAGR (%) = ((V_end / V_start) ** (4.0 / quarters_elapsed) - 1.0) * 100"
    if df.empty:
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=start_period_id or "",
            end_period=end_period_id or "",
            start_value=None,
            end_value=None,
            periods_observed=0,
            quarters_elapsed=0,
            years_elapsed=0.0,
            cagr_pct=None,
            unit="UNKNOWN",
            currency="UNKNOWN",
            period="",
            reporting_scope=reporting_scope or "",
            scope_group=scope_group or "",
            formula=formula,
            status="insufficient_data",
            diagnostics=[
                DiagnosticMessage(
                    code="INSUFFICIENT_CAGR_HISTORY",
                    severity="WARNING",
                    message=f"No valid observations available to compute CAGR for {company_id}.{metric_id}.",
                )
            ],
        )

    diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_reporting_scope=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    diags.extend(
        _assert_no_duplicate_periods(
            df, context=f"CAGR ({company_id}.{metric_id})", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in diags):
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=start_period_id or "",
            end_period=end_period_id or "",
            start_value=None,
            end_value=None,
            periods_observed=len(df),
            quarters_elapsed=0,
            years_elapsed=0.0,
            cagr_pct=None,
            unit=_first_meta(df, "canonical_unit"),
            currency=_first_meta(df, "default_currency"),
            period=f"{start_period_id or ''}..{end_period_id or ''}".strip("."),
            reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
            scope_group=scope_group or _first_meta(df, "scope_group", ""),
            formula=formula,
            status="blocked",
            sources=extract_source_references(df),
            diagnostics=diags,
        )

    df_sorted = df.sort_values("period_seq")
    unit = str(df_sorted.iloc[0]["canonical_unit"])
    currency = str(df_sorted.iloc[0]["default_currency"])
    scope = str(df_sorted.iloc[0]["reporting_scope"])
    s_group = str(df_sorted.iloc[0]["scope_group"])
    sources = extract_source_references(df_sorted)

    if start_period_id is not None:
        start_slice = df_sorted[df_sorted["period_id"] == start_period_id]
        if start_slice.empty:
            return CAGRResult(
                company_id=company_id,
                metric_id=metric_id,
                start_period=start_period_id,
                end_period=end_period_id or str(df_sorted.iloc[-1]["period_id"]),
                start_value=None,
                end_value=None,
                periods_observed=len(df_sorted),
                quarters_elapsed=0,
                years_elapsed=0.0,
                cagr_pct=None,
                unit=unit,
                currency=currency,
                period=f"{start_period_id}..{end_period_id or df_sorted.iloc[-1]['period_id']}",
                reporting_scope=scope,
                scope_group=s_group,
                formula=formula,
                status="insufficient_data",
                sources=sources,
                diagnostics=[
                    DiagnosticMessage(
                        code="MISSING_PERIOD",
                        severity="WARNING",
                        message=f"Requested start_period_id '{start_period_id}' is missing.",
                    )
                ],
            )
        start_row = start_slice.iloc[0]
    else:
        start_row = df_sorted.iloc[0]

    if end_period_id is not None:
        end_slice = df_sorted[df_sorted["period_id"] == end_period_id]
        if end_slice.empty:
            return CAGRResult(
                company_id=company_id,
                metric_id=metric_id,
                start_period=str(start_row["period_id"]),
                end_period=end_period_id,
                start_value=float(start_row["canonical_value"]),
                end_value=None,
                periods_observed=len(df_sorted),
                quarters_elapsed=0,
                years_elapsed=0.0,
                cagr_pct=None,
                unit=unit,
                currency=currency,
                period=f"{start_row['period_id']}..{end_period_id}",
                reporting_scope=scope,
                scope_group=s_group,
                formula=formula,
                status="insufficient_data",
                sources=sources,
                diagnostics=[
                    DiagnosticMessage(
                        code="MISSING_PERIOD",
                        severity="WARNING",
                        message=f"Requested end_period_id '{end_period_id}' is missing.",
                    )
                ],
            )
        end_row = end_slice.iloc[-1]
    else:
        end_row = df_sorted.iloc[-1]

    start_seq = int(start_row["period_seq"])
    end_seq = int(end_row["period_seq"])
    start_val = float(start_row["canonical_value"])
    end_val = float(end_row["canonical_value"])
    period_range = f"{start_row['period_id']}..{end_row['period_id']}"
    quarters_elapsed = end_seq - start_seq
    years_elapsed = quarters_elapsed / 4.0

    explicit_range = start_period_id is not None and end_period_id is not None
    if end_seq < start_seq or (explicit_range and end_seq <= start_seq):
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=str(start_row["period_id"]),
            end_period=str(end_row["period_id"]),
            start_value=start_val,
            end_value=end_val,
            periods_observed=0,
            quarters_elapsed=quarters_elapsed,
            years_elapsed=years_elapsed,
            cagr_pct=None,
            unit=unit,
            currency=currency,
            period=period_range,
            reporting_scope=scope,
            scope_group=s_group,
            formula=formula,
            status="blocked",
            sources=sources,
            diagnostics=[
                DiagnosticMessage(
                    code="INVALID_PERIOD_RANGE",
                    severity="ERROR",
                    message=(
                        f"Invalid CAGR period range '{period_range}': end period must be strictly "
                        "after start period."
                    ),
                    details={"start_seq": start_seq, "end_seq": end_seq},
                )
            ],
        )

    window_df = df_sorted[(df_sorted["period_seq"] >= start_seq) & (df_sorted["period_seq"] <= end_seq)]
    periods_observed = len(window_df)
    win_sources = extract_source_references(window_df)

    if quarters_elapsed <= 0 or periods_observed < min_periods or years_elapsed < min_years:
        gate_diags = [
            DiagnosticMessage(
                code="INSUFFICIENT_CAGR_HISTORY",
                severity="WARNING",
                message=(
                    f"CAGR requires at least {min_periods} periods and {min_years:.2f} years; "
                    f"observed {periods_observed} periods ({years_elapsed:.2f} years over {period_range})."
                ),
                details={
                    "periods_observed": periods_observed,
                    "min_periods": min_periods,
                    "years_elapsed": years_elapsed,
                    "min_years": min_years,
                },
            )
        ]
        if start_val == 0.0:
            gate_diags.append(
                DiagnosticMessage(
                    code="ZERO_DENOMINATOR",
                    severity="WARNING",
                    message="CAGR start_value is zero; compound growth rate is undefined.",
                )
            )
        elif start_val < 0.0 or end_val <= 0.0:
            gate_diags.append(
                DiagnosticMessage(
                    code="NEGATIVE_BASE",
                    severity="WARNING",
                    message=f"CAGR endpoint is non-positive (start={start_val}, end={end_val}).",
                )
            )
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=str(start_row["period_id"]),
            end_period=str(end_row["period_id"]),
            start_value=start_val,
            end_value=end_val,
            periods_observed=periods_observed,
            quarters_elapsed=quarters_elapsed,
            years_elapsed=years_elapsed,
            cagr_pct=None,
            unit=unit,
            currency=currency,
            period=period_range,
            reporting_scope=scope,
            scope_group=s_group,
            formula=formula,
            status="insufficient_data",
            sources=win_sources,
            diagnostics=gate_diags,
            limitations=[
                f"Historical coverage ({periods_observed} quarters / {years_elapsed:.2f} years) is below CAGR reliability threshold."
            ],
        )

    if start_val == 0.0:
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=str(start_row["period_id"]),
            end_period=str(end_row["period_id"]),
            start_value=start_val,
            end_value=end_val,
            periods_observed=periods_observed,
            quarters_elapsed=quarters_elapsed,
            years_elapsed=years_elapsed,
            cagr_pct=None,
            unit=unit,
            currency=currency,
            period=period_range,
            reporting_scope=scope,
            scope_group=s_group,
            formula=formula,
            status="blocked",
            sources=win_sources,
            diagnostics=[
                DiagnosticMessage(
                    code="ZERO_DENOMINATOR",
                    severity="WARNING",
                    message="CAGR start_value is zero; compound growth rate is mathematically undefined.",
                )
            ],
        )

    if start_val < 0.0 or end_val <= 0.0:
        return CAGRResult(
            company_id=company_id,
            metric_id=metric_id,
            start_period=str(start_row["period_id"]),
            end_period=str(end_row["period_id"]),
            start_value=start_val,
            end_value=end_val,
            periods_observed=periods_observed,
            quarters_elapsed=quarters_elapsed,
            years_elapsed=years_elapsed,
            cagr_pct=None,
            unit=unit,
            currency=currency,
            period=period_range,
            reporting_scope=scope,
            scope_group=s_group,
            formula=formula,
            status="blocked",
            sources=win_sources,
            diagnostics=[
                DiagnosticMessage(
                    code="NEGATIVE_BASE",
                    severity="WARNING",
                    message=(
                        f"CAGR cannot take fractional power over non-positive endpoints "
                        f"(start={start_val}, end={end_val})."
                    ),
                )
            ],
        )

    cagr_pct = ((end_val / start_val) ** (1.0 / years_elapsed) - 1.0) * 100.0
    limitations: list[str] = []
    if years_elapsed < 2.0:
        limitations.append(
            f"Short horizon ({years_elapsed:.2f} years): annualized rate extrapolates seasonal/short-term fluctuations."
        )

    return CAGRResult(
        company_id=company_id,
        metric_id=metric_id,
        start_period=str(start_row["period_id"]),
        end_period=str(end_row["period_id"]),
        start_value=start_val,
        end_value=end_val,
        periods_observed=periods_observed,
        quarters_elapsed=quarters_elapsed,
        years_elapsed=years_elapsed,
        cagr_pct=cagr_pct,
        unit=unit,
        currency=currency,
        period=period_range,
        reporting_scope=scope,
        scope_group=s_group,
        formula=formula,
        status="ok",
        sources=win_sources,
        diagnostics=[],
        limitations=limitations,
    )


def compute_moving_average(
    *,
    metric_id: str,
    window: int = 4,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    raise_on_incompatible: bool = True,
) -> list[MovingAveragePoint]:
    """Compute strict calendar-contiguous trailing `window`-quarter moving average."""
    if window < 1:
        raise ValueError("Moving average window must be >= 1.")
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return []

    diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    diags.extend(
        _assert_no_duplicate_periods(
            df, context=f"moving average ({metric_id})", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in diags):
        return [
            MovingAveragePoint(
                company_id=_first_meta(df, "company_id", ""),
                metric_id=metric_id,
                period=_first_meta(df, "period_id", ""),
                period_seq=0,
                window=window,
                value=None,
                moving_average=None,
                points_in_window=0,
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                reporting_scope=_first_meta(df, "reporting_scope", ""),
                scope_group=_first_meta(df, "scope_group", ""),
                formula=f"MA_{window}(t) (blocked due to comparability violation)",
                status="blocked",
                sources=extract_source_references(df),
                diagnostics=diags,
            )
        ]

    points: list[MovingAveragePoint] = []
    formula = f"MA_{window}(t) = mean(V_{{t-{window-1}}}, ..., V_t) requiring all {window} contiguous quarters"

    for _, grp in df.groupby(["company_id", "reporting_scope", "scope_group", "metric_id"], sort=True):
        seq_map = {int(r["period_seq"]): r for _, r in grp.sort_values("period_seq").iterrows()}
        for seq in sorted(seq_map.keys()):
            cur = seq_map[seq]
            win_seqs = list(range(seq - window + 1, seq + 1))
            win_rows = [seq_map[s] for s in win_seqs if s in seq_map]
            count_in_win = len(win_rows)
            row_diags: list[DiagnosticMessage] = []
            if count_in_win == window:
                ma_val: float | None = sum(float(r["canonical_value"]) for r in win_rows) / float(window)
                status: AnalyticsStatus = "ok"
                srcs = extract_source_references(pd.DataFrame(win_rows))
            else:
                ma_val = None
                status = "insufficient_data"
                srcs = extract_source_references(pd.DataFrame([cur]))
                missing_seqs = [s for s in win_seqs if s not in seq_map]
                row_diags.append(
                    DiagnosticMessage(
                        code="MISSING_PERIOD" if any(s > min(seq_map.keys()) for s in missing_seqs) else "INSUFFICIENT_DATA",
                        severity="INFO",
                        message=(
                            f"Only {count_in_win} of {window} contiguous quarters available ending {cur['period_id']}; "
                            f"trailing {window}Q moving average kept NULL."
                        ),
                    )
                )

            points.append(
                MovingAveragePoint(
                    company_id=str(cur["company_id"]),
                    metric_id=metric_id,
                    period=str(cur["period_id"]),
                    period_seq=seq,
                    window=window,
                    value=float(cur["canonical_value"]),
                    moving_average=ma_val,
                    points_in_window=count_in_win,
                    unit=str(cur["canonical_unit"]),
                    currency=str(cur["default_currency"]),
                    reporting_scope=str(cur["reporting_scope"]),
                    scope_group=str(cur["scope_group"]),
                    formula=formula,
                    status=status,
                    sources=srcs,
                    diagnostics=row_diags,
                )
            )
    return points


def compute_indexed_trend(
    *,
    metric_id: str,
    base_period_id: str | None = None,
    base: float = 100.0,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    raise_on_incompatible: bool = True,
) -> list[IndexedPoint]:
    """Compute base-`base` (default 100) performance index relative to earliest or specified `base_period_id`."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return []

    diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    diags.extend(
        _assert_no_duplicate_periods(
            df, context=f"indexed trend ({metric_id})", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in diags):
        return [
            IndexedPoint(
                company_id=_first_meta(df, "company_id", ""),
                metric_id=metric_id,
                period=_first_meta(df, "period_id", ""),
                base_period=base_period_id or "",
                value=None,
                base_value=None,
                indexed_value=None,
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                reporting_scope=_first_meta(df, "reporting_scope", ""),
                scope_group=_first_meta(df, "scope_group", ""),
                formula=f"Index(t) = (V_t / V_base) * {base:g} (blocked due to comparability violation)",
                status="blocked",
                sources=extract_source_references(df),
                diagnostics=diags,
            )
        ]

    points: list[IndexedPoint] = []
    formula = f"Index(t) = (V_t / V_base) * {base:.1f} (requires V_base > 0)"

    grouped = list(df.groupby(["company_id", "reporting_scope", "scope_group", "metric_id"], sort=True))
    earliest_bases = {
        str(grp.sort_values("period_seq").iloc[0]["period_id"])
        for _, grp in grouped
    }
    unaligned_bases = base_period_id is None and len(earliest_bases) > 1

    for _, grp in grouped:
        grp_sorted = grp.sort_values("period_seq")
        if base_period_id is not None:
            base_rows = grp_sorted[grp_sorted["period_id"] == base_period_id]
            base_row = base_rows.iloc[0] if not base_rows.empty else None
        else:
            base_row = grp_sorted.iloc[0]

        for _, cur in grp_sorted.iterrows():
            cur_val = float(cur["canonical_value"])
            row_diags: list[DiagnosticMessage] = []
            limitations: list[str] = []
            if unaligned_bases:
                row_diags.append(
                    DiagnosticMessage(
                        code="INCOMPATIBLE_BASE_PERIOD",
                        severity="WARNING",
                        message=(
                            f"Multiple earliest base periods {sorted(earliest_bases)} used across peers; "
                            "pass explicit base_period_id to calendar-align indexed trends."
                        ),
                    )
                )
                limitations.append("Base periods differ across companies when base_period_id is omitted.")

            if base_row is None:
                points.append(
                    IndexedPoint(
                        company_id=str(cur["company_id"]),
                        metric_id=metric_id,
                        period=str(cur["period_id"]),
                        base_period=base_period_id or "",
                        value=cur_val,
                        base_value=None,
                        indexed_value=None,
                        unit=str(cur["canonical_unit"]),
                        currency=str(cur["default_currency"]),
                        reporting_scope=str(cur["reporting_scope"]),
                        scope_group=str(cur["scope_group"]),
                        formula=formula,
                        status="insufficient_data",
                        sources=extract_source_references(pd.DataFrame([cur])),
                        diagnostics=row_diags
                        + [
                            DiagnosticMessage(
                                code="MISSING_PERIOD",
                                severity="WARNING",
                                message=f"Base period '{base_period_id}' missing for {cur['company_id']}.",
                            )
                        ],
                        limitations=limitations,
                    )
                )
                continue

            base_val = float(base_row["canonical_value"])
            b_pid = str(base_row["period_id"])
            srcs = extract_source_references(pd.DataFrame([base_row, cur]))
            if base_val == 0.0:
                idx_val: float | None = None
                status: AnalyticsStatus = "blocked"
                row_diags.append(
                    DiagnosticMessage(
                        code="ZERO_DENOMINATOR",
                        severity="WARNING",
                        message=f"Base period {b_pid} value is 0; base-{base:g} index undefined.",
                    )
                )
            elif base_val < 0.0:
                idx_val = None
                status = "blocked"
                row_diags.append(
                    DiagnosticMessage(
                        code="NEGATIVE_BASE",
                        severity="WARNING",
                        message=f"Base period {b_pid} value ({base_val}) is negative; base-{base:g} index suppressed.",
                    )
                )
            else:
                idx_val = (cur_val / base_val) * float(base)
                status = "ok"

            points.append(
                IndexedPoint(
                    company_id=str(cur["company_id"]),
                    metric_id=metric_id,
                    period=str(cur["period_id"]),
                    base_period=b_pid,
                    value=cur_val,
                    base_value=base_val,
                    indexed_value=idx_val,
                    unit=str(cur["canonical_unit"]),
                    currency=str(cur["default_currency"]),
                    reporting_scope=str(cur["reporting_scope"]),
                    scope_group=str(cur["scope_group"]),
                    formula=formula,
                    status=status,
                    sources=srcs,
                    diagnostics=row_diags,
                    limitations=limitations,
                )
            )
    return points


def compute_period_change(
    *,
    company_id: str,
    metric_id: str,
    start_period_id: str,
    end_period_id: str,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> HistoricalComparisonResult:
    """Compare two reporting periods for a single company and compatible reporting scope."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        period_id=[start_period_id, end_period_id],
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    formula = "abs_change = V_end - V_start; pct_change = (V_end - V_start) / V_start * 100; pp = abs_change (PERCENT)"
    if df.empty:
        return HistoricalComparisonResult(
            comparison_kind="period_vs_period",
            metric_id=metric_id,
            subject_a=start_period_id,
            subject_b=end_period_id,
            value_a=None,
            value_b=None,
            abs_change=None,
            pct_change=None,
            pp_change=None,
            bps_change=None,
            unit="UNKNOWN",
            currency="UNKNOWN",
            period=f"{start_period_id}->{end_period_id}",
            reporting_scope=reporting_scope or "",
            scope_group=scope_group or "",
            formula=formula,
            status="insufficient_data",
            diagnostics=[
                DiagnosticMessage(
                    code="MISSING_PERIOD",
                    severity="WARNING",
                    message=f"Missing observations for {company_id}.{metric_id} across {start_period_id}->{end_period_id}.",
                )
            ],
        )

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_reporting_scope=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_periods(
            df,
            context=f"period change ({company_id}.{metric_id})",
            raise_on_incompatible=raise_on_incompatible,
        )
    )
    if any(d.severity == "ERROR" for d in comp_diags):
        return HistoricalComparisonResult(
            comparison_kind="period_vs_period",
            metric_id=metric_id,
            subject_a=start_period_id,
            subject_b=end_period_id,
            value_a=None,
            value_b=None,
            abs_change=None,
            pct_change=None,
            pp_change=None,
            bps_change=None,
            unit=_first_meta(df, "canonical_unit"),
            currency=_first_meta(df, "default_currency"),
            period=f"{start_period_id}->{end_period_id}",
            reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
            scope_group=scope_group or _first_meta(df, "scope_group", ""),
            formula=formula,
            status="blocked",
            sources=extract_source_references(df),
            diagnostics=comp_diags,
        )

    unit = str(df.iloc[0]["canonical_unit"])
    currency = str(df.iloc[0]["default_currency"])
    scope = str(df.iloc[0]["reporting_scope"])
    s_group = str(df.iloc[0]["scope_group"])
    agg_method = str(df.iloc[0]["aggregation_method"])
    row_a = df[df["period_id"] == start_period_id]
    row_b = df[df["period_id"] == end_period_id]
    val_a = float(row_a.iloc[0]["canonical_value"]) if not row_a.empty else None
    val_b = float(row_b.iloc[0]["canonical_value"]) if not row_b.empty else None
    abs_chg, pct_chg, pp_chg, bps_chg, diags = compute_change_metrics(
        val_b,
        val_a,
        unit=unit,
        aggregation_method=agg_method,
        context=f"{company_id} {start_period_id}->{end_period_id}",
    )
    status: AnalyticsStatus = "ok" if (val_a is not None and val_b is not None) else "insufficient_data"
    limitations: list[str] = []
    if pp_chg is not None:
        limitations.append(
            "Ratio/percentage metric: prefer percentage-point (pp) and basis-point (bps) deltas over relative % change."
        )

    return HistoricalComparisonResult(
        comparison_kind="period_vs_period",
        metric_id=metric_id,
        subject_a=start_period_id,
        subject_b=end_period_id,
        value_a=val_a,
        value_b=val_b,
        abs_change=abs_chg,
        pct_change=pct_chg,
        pp_change=pp_chg,
        bps_change=bps_chg,
        unit=unit,
        currency=currency,
        period=f"{start_period_id}->{end_period_id}",
        reporting_scope=scope,
        scope_group=s_group,
        formula=formula,
        status=status,
        sources=extract_source_references(df),
        diagnostics=diags,
        limitations=limitations,
    )


compare_periods = compute_period_change
compute_absolute_and_pp_change = compute_period_change
compare_historical_periods = compute_period_change


def compare_entities(
    *,
    company_a: str,
    company_b: str,
    metric_id: str,
    period_id: str,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> HistoricalComparisonResult:
    """Compare two peer companies in the same period, unit, currency, and `scope_group`."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=[company_a, company_b],
        metric_id=metric_id,
        period_id=period_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    formula = "abs_diff = V_B - V_A; rel_diff_pct = (V_B - V_A) / V_A * 100"
    if df.empty:
        return HistoricalComparisonResult(
            comparison_kind="entity_vs_entity",
            metric_id=metric_id,
            subject_a=company_a,
            subject_b=company_b,
            value_a=None,
            value_b=None,
            abs_change=None,
            pct_change=None,
            pp_change=None,
            bps_change=None,
            unit="UNKNOWN",
            currency="UNKNOWN",
            period=period_id,
            reporting_scope=reporting_scope or "",
            scope_group=scope_group or "",
            formula=formula,
            status="insufficient_data",
            diagnostics=[
                DiagnosticMessage(
                    code="MISSING_PERIOD",
                    severity="WARNING",
                    message=f"Missing comparable peer records for {company_a} vs {company_b} in {period_id}.",
                )
            ],
        )

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_period=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_companies(
            df,
            context=f"entity comparison ({company_a} vs {company_b}, {period_id})",
            raise_on_incompatible=raise_on_incompatible,
        )
    )
    if any(d.severity == "ERROR" for d in comp_diags):
        return HistoricalComparisonResult(
            comparison_kind="entity_vs_entity",
            metric_id=metric_id,
            subject_a=company_a,
            subject_b=company_b,
            value_a=None,
            value_b=None,
            abs_change=None,
            pct_change=None,
            pp_change=None,
            bps_change=None,
            unit=_first_meta(df, "canonical_unit"),
            currency=_first_meta(df, "default_currency"),
            period=period_id,
            reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
            scope_group=scope_group or _first_meta(df, "scope_group", ""),
            formula=formula,
            status="blocked",
            sources=extract_source_references(df),
            diagnostics=comp_diags,
        )

    unit = str(df.iloc[0]["canonical_unit"])
    currency = str(df.iloc[0]["default_currency"])
    s_group = str(df.iloc[0]["scope_group"])
    agg_method = str(df.iloc[0]["aggregation_method"])
    scopes = sorted({str(v) for v in df["reporting_scope"].unique()})
    row_a = df[df["company_id"] == company_a]
    row_b = df[df["company_id"] == company_b]
    val_a = float(row_a.iloc[0]["canonical_value"]) if not row_a.empty else None
    val_b = float(row_b.iloc[0]["canonical_value"]) if not row_b.empty else None
    abs_chg, pct_chg, pp_chg, bps_chg, diags = compute_change_metrics(
        val_b,
        val_a,
        unit=unit,
        aggregation_method=agg_method,
        context=f"{company_b} vs {company_a} ({period_id})",
    )
    status: AnalyticsStatus = "ok" if (val_a is not None and val_b is not None) else "insufficient_data"

    return HistoricalComparisonResult(
        comparison_kind="entity_vs_entity",
        metric_id=metric_id,
        subject_a=company_a,
        subject_b=company_b,
        value_a=val_a,
        value_b=val_b,
        abs_change=abs_chg,
        pct_change=pct_chg,
        pp_change=pp_chg,
        bps_change=bps_chg,
        unit=unit,
        currency=currency,
        period=period_id,
        reporting_scope=", ".join(scopes),
        scope_group=s_group,
        formula=formula,
        status=status,
        sources=extract_source_references(df),
        diagnostics=diags,
    )


def compute_peer_ranking(
    *,
    metric_id: str,
    period_id: str,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    company_id: FilterValue = None,
    higher_is_better: bool = True,
    tie_method: Literal["min", "dense", "average"] = "min",
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> list[PeerRankEntry]:
    """Compute tie-aware peer rankings (`min`, `dense`, or `average`) with explicit tie diagnostics."""
    if tie_method not in {"min", "dense", "average"}:
        raise ValueError(f"Unsupported tie_method={tie_method!r}; expected 'min', 'dense', or 'average'.")

    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        period_id=period_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return []

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_period=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_companies(
            df, context="peer ranking slice", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in comp_diags):
        return [
            PeerRankEntry(
                company_id=_first_meta(df, "company_id", ""),
                company_name=_first_meta(df, "company_name", ""),
                metric_id=metric_id,
                period=period_id,
                reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
                scope_group=scope_group or _first_meta(df, "scope_group", ""),
                value=0.0,
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                rank=0,
                dense_rank=0,
                peer_count=len(df),
                peer_mean=0.0,
                delta_vs_peer_mean=0.0,
                pct_vs_peer_mean=None,
                formula="Peer ranking (blocked due to comparability violation)",
                status="blocked",
                sources=extract_source_references(df),
                diagnostics=comp_diags,
                average_rank=None,
                tied_count=0,
            )
        ]

    work = df.copy()
    ascending = not higher_is_better
    work["min_rank"] = work["canonical_value"].rank(method="min", ascending=ascending).astype(int)
    work["dense_rank"] = work["canonical_value"].rank(method="dense", ascending=ascending).astype(int)
    work["average_rank"] = work["canonical_value"].rank(method="average", ascending=ascending).astype(float)
    val_counts = work["canonical_value"].value_counts()
    work["tied_count"] = work["canonical_value"].map(val_counts).astype(int)

    if tie_method == "min":
        work["selected_rank"] = work["min_rank"]
    elif tie_method == "dense":
        work["selected_rank"] = work["dense_rank"]
    else:
        work["selected_rank"] = work["average_rank"]

    work = work.sort_values(["selected_rank", "company_id"], ascending=[True, True])

    tied_groups: dict[float, list[str]] = {}
    for val_key, grp in work.groupby("canonical_value"):
        if len(grp) > 1:
            tied_groups[float(val_key)] = sorted(grp["company_id"].astype(str).tolist())

    peer_mean = float(work["canonical_value"].mean())
    peer_count = len(work)
    order_desc = "DESC" if higher_is_better else "ASC"
    rank_fn_label = {"min": "RANK()", "dense": "DENSE_RANK()", "average": "AVG_RANK()"}[tie_method]
    formula = (
        f"{rank_fn_label} OVER (PARTITION BY period_id, scope_group, metric_id, canonical_unit, default_currency "
        f"ORDER BY canonical_value {order_desc}) [tie_method={tie_method}]"
    )

    peer_sources = extract_source_references(work)
    entries: list[PeerRankEntry] = []
    for _, row in work.iterrows():
        val = float(row["canonical_value"])
        unit = str(row["canonical_unit"])
        d_rank = int(row["dense_rank"])
        avg_rank = float(row["average_rank"])
        t_count = int(row["tied_count"])
        sel_rank: int | float = (
            float(row["selected_rank"]) if tie_method == "average" else int(row["selected_rank"])
        )

        row_diags: list[DiagnosticMessage] = []
        pct_vs_mean, diag = safe_pct_change(val, peer_mean, context=f"{row['company_id']} vs peer mean")
        if diag is not None:
            row_diags.append(diag)
        if t_count > 1 and val in tied_groups:
            tied_companies = tied_groups[val]
            row_diags.append(
                DiagnosticMessage(
                    code="PEER_TIE_DETECTED",
                    severity="INFO",
                    message=(
                        f"Peer tie at {val} {unit} among {tied_companies}; "
                        f"assigned rank={sel_rank} using tie_method='{tie_method}'."
                    ),
                    details={
                        "tied_companies": tied_companies,
                        "tied_value": val,
                        "tie_method": tie_method,
                        "assigned_rank": sel_rank,
                        "dense_rank": d_rank,
                        "average_rank": avg_rank,
                    },
                )
            )

        entries.append(
            PeerRankEntry(
                company_id=str(row["company_id"]),
                company_name=str(row["company_name"]),
                metric_id=metric_id,
                period=period_id,
                reporting_scope=str(row["reporting_scope"]),
                scope_group=str(row["scope_group"]),
                value=val,
                unit=unit,
                currency=str(row["default_currency"]),
                rank=sel_rank,
                dense_rank=d_rank,
                peer_count=peer_count,
                peer_mean=peer_mean,
                delta_vs_peer_mean=val - peer_mean,
                pct_vs_peer_mean=pct_vs_mean,
                formula=formula,
                sources=list(peer_sources),
                diagnostics=row_diags,
                average_rank=avg_rank,
                tied_count=t_count,
            )
        )
    return entries


def compute_peer_aggregates(
    *,
    metric_id: str,
    period_id: str,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    company_id: FilterValue = None,
    weight_metric_id: str | None = None,
    weights: Mapping[str, float | None] | None = None,
    include_sum: bool = False,
    observations_df: pd.DataFrame | None = None,
    weights_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> PeerAggregateResult:
    """Compute unweighted peer average, optional weighted mean, and additivity-guarded peer sum."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        period_id=period_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    formula = "unweighted_mean = mean(x_i); weighted_mean = sum(w_i * x_i) / sum(w_i)"
    if df.empty:
        return PeerAggregateResult(
            metric_id=metric_id,
            period=period_id,
            reporting_scope=reporting_scope or "",
            scope_group=scope_group or "",
            unit="UNKNOWN",
            currency="UNKNOWN",
            company_count=0,
            companies=[],
            unweighted_mean=None,
            weighted_mean=None,
            median=None,
            min_value=None,
            max_value=None,
            aggregate_sum=None,
            weight_metric_id=weight_metric_id,
            weights_used={},
            formula=formula,
            status="insufficient_data",
            diagnostics=[
                DiagnosticMessage(
                    code="INSUFFICIENT_DATA",
                    severity="WARNING",
                    message=f"No peer observations available for {metric_id} in {period_id}.",
                )
            ],
        )

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_period=True,
        require_single_aggregation_method=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_companies(
            df, context="peer aggregate slice", raise_on_incompatible=raise_on_incompatible
        )
    )
    if any(d.severity == "ERROR" for d in comp_diags):
        return PeerAggregateResult(
            metric_id=metric_id,
            period=period_id,
            reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
            scope_group=scope_group or _first_meta(df, "scope_group", ""),
            unit=_first_meta(df, "canonical_unit"),
            currency=_first_meta(df, "default_currency"),
            company_count=len(df),
            companies=sorted({str(c) for c in df["company_id"].tolist()}),
            unweighted_mean=None,
            weighted_mean=None,
            median=None,
            min_value=None,
            max_value=None,
            aggregate_sum=None,
            weight_metric_id=weight_metric_id,
            weights_used={},
            formula=formula,
            status="blocked",
            sources=extract_source_references(df),
            diagnostics=comp_diags,
        )

    unit = str(df.iloc[0]["canonical_unit"])
    currency = str(df.iloc[0]["default_currency"])
    s_group = str(df.iloc[0]["scope_group"])
    agg_method = str(df.iloc[0]["aggregation_method"])
    scopes = sorted({str(v) for v in df["reporting_scope"].unique()})
    vals = [float(v) for v in df["canonical_value"].tolist()]
    companies_list = [str(c) for c in df["company_id"].tolist()]

    diags: list[DiagnosticMessage] = []
    limitations: list[str] = []
    srcs = extract_source_references(df)
    status: AnalyticsStatus = "ok"

    agg_sum: float | None = None
    if include_sum:
        sum_diags = enforce_aggregation_rule(
            agg_method,
            "peer_sum",
            canonical_unit=unit,
            values=vals,
            raise_on_violation=raise_on_incompatible,
        )
        diags.extend(sum_diags)
        if any(d.severity == "ERROR" for d in sum_diags):
            status = "blocked"
            agg_sum = None
        else:
            agg_sum = sum(vals)
    else:
        mean_diags = enforce_aggregation_rule(
            agg_method,
            "peer_mean",
            canonical_unit=unit,
            values=vals,
            raise_on_violation=raise_on_incompatible,
        )
        diags.extend(mean_diags)
        if any(d.severity == "ERROR" for d in mean_diags):
            status = "blocked"
        elif agg_method == "share_percent" and sum(vals) < 100.0 - 1e-6:
            limitations.append(
                f"Covered peer shares sum to {sum(vals):.2f}% (<100%); do not treat as complete market."
            )

    weighted_mean: float | None = None
    weights_used: dict[str, float] = {}

    if weights is not None or weight_metric_id is not None:
        weight_map: dict[str, float | None] = {}
        weight_rule_blocked = False
        if weights is not None:
            weight_map = {
                str(k): (None if (v is None or v is pd.NA or v is pd.NaT) else float(v))
                for k, v in weights.items()
            }
            extra_keys = sorted(k for k in weight_map if k not in set(companies_list))
            if extra_keys:
                diags.append(
                    DiagnosticMessage(
                        code="WEIGHT_ALIGNMENT_INFO",
                        severity="INFO",
                        message=f"Ignoring weights for companies not in peer slice: {extra_keys}.",
                        details={"ignored_companies": extra_keys},
                    )
                )
        elif weight_metric_id is not None:
            w_df = _resolve_observations_df(
                weights_df if weights_df is not None else observations_df,
                db=db,
                db_path=db_path,
                industry_id=industry_id,
                company_id=companies_list,
                metric_id=weight_metric_id,
                period_id=period_id,
                reporting_scope=reporting_scope,
                scope_group=scope_group or s_group,
            )
            if not w_df.empty:
                w_diags = validate_comparability(
                    w_df,
                    require_single_metric=True,
                    require_single_unit=True,
                    require_single_currency=True,
                    require_single_scope_group=True,
                    require_single_period=True,
                    require_single_aggregation_method=True,
                    raise_on_incompatible=raise_on_incompatible,
                )
                w_diags.extend(
                    _assert_no_duplicate_companies(
                        w_df,
                        context=f"peer weights ({weight_metric_id}, {period_id})",
                        raise_on_incompatible=raise_on_incompatible,
                    )
                )
                # Each weight must describe the population used for its own metric.
                metric_scopes = df.set_index("company_id")["reporting_scope"]
                expected = w_df["company_id"].map(metric_scopes)
                mismatched = expected.isna() | w_df["reporting_scope"].isna() | w_df["reporting_scope"].ne(expected)
                if mismatched.any():
                    companies = sorted(w_df.loc[mismatched, "company_id"].unique().tolist())
                    diag = DiagnosticMessage(
                        code="INCOMPATIBLE_SCOPE",
                        severity="ERROR",
                        message=f"Peer weights and metrics require matching reporting scopes for {companies}.",
                        details={"companies": companies},
                    )
                    if raise_on_incompatible:
                        raise ComparabilityError(diag.message, diagnostics=[diag])
                    w_diags.append(diag)
                w_agg = str(w_df.iloc[0]["aggregation_method"])
                w_unit = str(w_df.iloc[0]["canonical_unit"])
                if not any(d.severity == "ERROR" for d in w_diags):
                    w_diags.extend(
                        enforce_aggregation_rule(
                            agg_method,
                            "peer_weighted_mean",
                            canonical_unit=unit,
                            values=vals,
                            weight_aggregation_method=w_agg,
                            weight_unit=w_unit,
                            raise_on_violation=raise_on_incompatible,
                        )
                    )
                for d in w_diags:
                    if d not in diags:
                        diags.append(d)
                if any(d.severity == "ERROR" for d in w_diags):
                    status = "blocked"
                    weight_rule_blocked = True
                else:
                    weight_map = {
                        str(r["company_id"]): float(r["canonical_value"])
                        for _, r in w_df.iterrows()
                    }
                srcs = merge_source_refs(srcs, extract_source_references(w_df))

        if not weight_rule_blocked:
            missing_w = [c for c in companies_list if c not in weight_map or weight_map[c] is None]
            if missing_w:
                if status == "ok":
                    status = "insufficient_data"
                diags.append(
                    DiagnosticMessage(
                        code="MISSING_PERIOD",
                        severity="WARNING",
                        message=f"Missing weight values for peer(s) {missing_w}; weighted mean suppressed.",
                    )
                )
            elif any(
                float(weight_map[c]) < 0.0 or not math.isfinite(float(weight_map[c]))  # type: ignore[arg-type]
                for c in companies_list
            ):
                status = "blocked"
                diags.append(
                    DiagnosticMessage(
                        code="NEGATIVE_BASE",
                        severity="WARNING",
                        message="Negative or non-finite peer weight encountered; weighted mean suppressed.",
                    )
                )
            else:
                total_w = sum(float(weight_map[c]) for c in companies_list)  # type: ignore[arg-type]
                if total_w <= 0.0:
                    status = "blocked"
                    diags.append(
                        DiagnosticMessage(
                            code="ZERO_DENOMINATOR",
                            severity="WARNING",
                            message="Sum of peer weights is zero; weighted mean is undefined.",
                        )
                    )
                elif status != "blocked":
                    weights_used = {c: float(weight_map[c]) for c in companies_list}  # type: ignore[arg-type]
                    weighted_mean = sum(
                        float(row["canonical_value"]) * weights_used[str(row["company_id"])]
                        for _, row in df.iterrows()
                    ) / total_w

    return PeerAggregateResult(
        metric_id=metric_id,
        period=period_id,
        reporting_scope=", ".join(scopes),
        scope_group=s_group,
        unit=unit,
        currency=currency,
        company_count=len(vals),
        companies=companies_list,
        unweighted_mean=sum(vals) / len(vals),
        weighted_mean=weighted_mean,
        median=float(median(vals)),
        min_value=min(vals),
        max_value=max(vals),
        aggregate_sum=agg_sum,
        weight_metric_id=weight_metric_id,
        weights_used=weights_used,
        formula=formula,
        status=status,
        sources=srcs,
        diagnostics=diags,
        limitations=limitations,
    )


compute_peer_aggregate = compute_peer_aggregates


def compute_time_aggregate(
    *,
    company_id: str,
    metric_id: str,
    period_ids: Sequence[str] | None = None,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    raise_on_incompatible: bool = True,
) -> AnalyticsResult:
    """Aggregate an additive (`flow_sum`) metric across periods; blocks stock/ratio/share sums."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        period_id=list(period_ids) if period_ids else None,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return _check_empty_slice(
            df,
            metric_id=metric_id,
            operation="time_sum",
            reporting_scope=reporting_scope or "",
            scope_group=scope_group or "",
        )

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        require_single_reporting_scope=True,
        require_single_aggregation_method=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_periods(
            df,
            context=f"time aggregate ({company_id}.{metric_id})",
            raise_on_incompatible=raise_on_incompatible,
        )
    )

    agg_method = str(df.iloc[0]["aggregation_method"])
    unit = _first_meta(df, "canonical_unit")
    currency = _first_meta(df, "default_currency")
    scope = reporting_scope or _first_meta(df, "reporting_scope", "")
    s_group = scope_group or _first_meta(df, "scope_group", "")

    if not any(d.severity == "ERROR" for d in comp_diags):
        comp_diags.extend(
            enforce_aggregation_rule(
                agg_method,
                "time_sum",
                canonical_unit=unit,
                raise_on_violation=raise_on_incompatible,
            )
        )

    if any(d.severity == "ERROR" for d in comp_diags):
        return AnalyticsResult(
            metric_id=metric_id,
            operation="time_sum",
            status="blocked",
            value=None,
            unit=unit,
            currency=currency,
            period=", ".join(period_ids) if period_ids else "",
            reporting_scope=scope,
            scope_group=s_group,
            formula="sum(V_t for t in periods) (additive flow_sum metrics only)",
            sources=extract_source_references(df),
            diagnostics=comp_diags,
        )

    df_sorted = df.sort_values("period_seq")
    diags: list[DiagnosticMessage] = list(comp_diags)
    limitations: list[str] = []
    if period_ids is not None:
        missing = [p for p in period_ids if p not in set(df_sorted["period_id"].tolist())]
        if missing:
            diags.append(
                DiagnosticMessage(
                    code="MISSING_PERIOD",
                    severity="WARNING",
                    message=f"Requested period(s) {missing} missing; cannot produce full-period sum.",
                    details={"missing_periods": missing},
                )
            )
            return AnalyticsResult(
                metric_id=metric_id,
                operation="time_sum",
                status="insufficient_data",
                value=None,
                unit=unit,
                currency=currency,
                period=", ".join(period_ids),
                reporting_scope=scope,
                scope_group=s_group,
                formula="sum(V_t for t in period_ids) (flow_sum only)",
                sources=extract_source_references(df_sorted),
                diagnostics=diags,
            )
    else:
        start_seq = int(df_sorted.iloc[0]["period_seq"])
        end_seq = int(df_sorted.iloc[-1]["period_seq"])
        expected_span = end_seq - start_seq + 1
        if expected_span > len(df_sorted):
            diags.append(
                DiagnosticMessage(
                    code="MISSING_PERIOD",
                    severity="WARNING",
                    message=(
                        f"Internal calendar gap detected in {df_sorted.iloc[0]['period_id']}..{df_sorted.iloc[-1]['period_id']}: "
                        f"observed {len(df_sorted)} of {expected_span} quarters; sum covers observed quarters only."
                    ),
                    details={
                        "observed_periods": len(df_sorted),
                        "expected_span_periods": expected_span,
                        "missing_count": expected_span - len(df_sorted),
                    },
                )
            )
            limitations.append(
                "Partial-period sum across non-contiguous quarters; missing intermediate quarters were not imputed."
            )

    period_label = f"{df_sorted.iloc[0]['period_id']}..{df_sorted.iloc[-1]['period_id']} ({len(df_sorted)}Q)"
    return AnalyticsResult(
        metric_id=metric_id,
        operation="time_sum",
        status="ok",
        value=float(df_sorted["canonical_value"].sum()),
        unit=unit,
        currency=currency,
        period=period_label,
        reporting_scope=scope,
        scope_group=s_group,
        formula="sum(V_t for t in periods) (additive flow_sum metrics only)",
        sources=extract_source_references(df_sorted),
        diagnostics=diags,
        limitations=limitations,
    )


def detect_metric_anomalies(
    *,
    metric_id: str,
    pct_threshold: float = 15.0,
    pp_threshold: float = 1.5,
    iqr_multiplier: float = 1.5,
    zscore_threshold: float | None = 2.0,
    observations_df: pd.DataFrame | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    raise_on_incompatible: bool = True,
) -> list[AnomalyDetectionResult]:
    """Flag large QoQ steps, Tukey `1.5*IQR`, and sample Z-score outliers without deleting."""
    df = _resolve_observations_df(
        observations_df,
        db=db,
        db_path=db_path,
        industry_id=industry_id,
        company_id=company_id,
        metric_id=metric_id,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
    )
    if df.empty:
        return []

    comp_diags = validate_comparability(
        df,
        require_single_metric=True,
        require_single_unit=True,
        require_single_currency=True,
        require_single_scope_group=True,
        raise_on_incompatible=raise_on_incompatible,
    )
    comp_diags.extend(
        _assert_no_duplicate_periods(
            df,
            context=f"anomaly detection ({metric_id})",
            raise_on_incompatible=raise_on_incompatible,
        )
    )
    if any(d.severity == "ERROR" for d in comp_diags):
        return [
            AnomalyDetectionResult(
                company_id=_first_meta(df, "company_id", ""),
                metric_id=metric_id,
                period=_first_meta(df, "period_id", ""),
                reporting_scope=_first_meta(df, "reporting_scope", ""),
                scope_group=_first_meta(df, "scope_group", ""),
                value=float(df.iloc[0]["canonical_value"]),
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                reason_flags=["comparability_blocked"],
                qoq_pct=None,
                qoq_pp=None,
                iqr_lower_fence=None,
                iqr_upper_fence=None,
                formula="Anomaly detection (blocked due to comparability violation)",
                status="blocked",
                sources=extract_source_references(df),
                diagnostics=comp_diags,
                z_score=None,
            )
        ]

    growth_rows = compute_growth_series(
        metric_id=metric_id,
        observations_df=df,
        raise_on_incompatible=True,
    )
    growth_by_key = {(g.company_id, g.reporting_scope, g.period): g for g in growth_rows}
    z_clause = f" or |z_score| >= {zscore_threshold}" if zscore_threshold is not None else ""
    formula = (
        f"Flagged if |QoQ%| >= {pct_threshold}% or |QoQ_pp| >= {pp_threshold}pp "
        f"or value outside [Q1 - {iqr_multiplier}*IQR, Q3 + {iqr_multiplier}*IQR]{z_clause} per series"
    )

    findings: list[AnomalyDetectionResult] = []
    for (comp, scope, s_group, _), grp in df.groupby(
        ["company_id", "reporting_scope", "scope_group", "metric_id"], sort=True
    ):
        grp_sorted = grp.sort_values("period_seq")
        vals = grp_sorted["canonical_value"].astype(float)
        val_list = vals.tolist()
        # The IQR fences and z-scores use every observation in this series.
        series_sources = extract_source_references(grp_sorted)
        lower_fence: float | None = None
        upper_fence: float | None = None
        zero_iqr = False
        if len(vals) >= 4:
            q1 = float(vals.quantile(0.25))
            q3 = float(vals.quantile(0.75))
            iqr = q3 - q1
            if iqr > 0.0:
                lower_fence = q1 - iqr_multiplier * iqr
                upper_fence = q3 + iqr_multiplier * iqr
            else:
                zero_iqr = True

        mu: float | None = None
        sd: float | None = None
        zero_std = False
        if zscore_threshold is not None and len(val_list) >= 3:
            mu = float(mean(val_list))
            sd = float(stdev(val_list))
            if sd == 0.0:
                zero_std = True

        for _, row in grp_sorted.iterrows():
            pid = str(row["period_id"])
            val = float(row["canonical_value"])
            unit = str(row["canonical_unit"])
            currency = str(row["default_currency"])
            g = growth_by_key.get((str(comp), str(scope), pid))
            flags: list[str] = []
            row_diags: list[DiagnosticMessage] = []

            z_val: float | None = None
            if mu is not None and sd is not None and sd > 0.0:
                z_val = (val - mu) / sd

            if g and g.qoq_pct is not None and abs(g.qoq_pct) >= pct_threshold:
                flags.append(f"qoq_pct_jump ({g.qoq_pct:+.2f}%)")
            if g and g.qoq_pp_change is not None and abs(g.qoq_pp_change) >= pp_threshold:
                flags.append(f"qoq_pp_shift ({g.qoq_pp_change:+.2f} pp)")
            if lower_fence is not None and val < lower_fence:
                flags.append(f"iqr_low_outlier (< {lower_fence:.2f})")
            if upper_fence is not None and val > upper_fence:
                flags.append(f"iqr_high_outlier (> {upper_fence:.2f})")
            if zscore_threshold is not None and z_val is not None and abs(z_val) >= zscore_threshold:
                flags.append(f"zscore_outlier (z={z_val:+.2f})")

            if flags:
                if zero_iqr or zero_std:
                    row_diags.append(
                        DiagnosticMessage(
                            code="ZERO_VARIANCE",
                            severity="INFO",
                            message=(
                                f"Series {comp}.{metric_id} ({scope}) has zero IQR/variance; "
                                "dispersion-based outlier check skipped safely."
                            ),
                        )
                    )
                findings.append(
                    AnomalyDetectionResult(
                        company_id=str(comp),
                        metric_id=metric_id,
                        period=pid,
                        reporting_scope=str(scope),
                        scope_group=str(s_group),
                        value=val,
                        unit=unit,
                        currency=currency,
                        reason_flags=flags,
                        qoq_pct=g.qoq_pct if g else None,
                        qoq_pp=g.qoq_pp_change if g else None,
                        iqr_lower_fence=lower_fence,
                        iqr_upper_fence=upper_fence,
                        formula=formula,
                        sources=series_sources.copy(),
                        diagnostics=row_diags,
                        limitations=[
                            "Statistical outlier or large sequential shift is preserved for review, never auto-removed."
                        ],
                        z_score=z_val,
                    )
                )
    return findings


detect_significant_changes = detect_metric_anomalies


# ---------------------------------------------------------------------------
# Centralized Read-Only Python Convenience Wrappers
# ---------------------------------------------------------------------------


def get_kpi_summary(
    company_id: str,
    metric_id: str,
    *,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
    industry_id: str | None = None,
    as_of_period_id: str | None = None,
    cagr_min_periods: int = 8,
    cagr_min_years: float = 2.0,
    ma_window: int = 4,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> AnalyticsResult:
    """Return a KPI summary for the requested quarter or the latest available quarter."""

    as_of_seq = _parse_period_seq(as_of_period_id) if as_of_period_id is not None else None
    if as_of_period_id is not None and as_of_seq is None:
        raise ValueError("as_of_period_id must be a calendar quarter in YYYY-Qn format.")

    def _run(ro_db: QuantourDatabase) -> AnalyticsResult:
        df = _resolve_observations_df(
            None,
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            company_id=company_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
        )
        if df.empty or (as_of_period_id is not None and not df["period_id"].eq(as_of_period_id).any()):
            return _check_empty_slice(
                df,
                metric_id=metric_id,
                operation="kpi_summary",
                period=as_of_period_id or "",
                reporting_scope=reporting_scope or "",
                scope_group=scope_group or "",
            )
        if as_of_seq is not None:
            df = df.loc[df["period_seq"] <= as_of_seq]

        comp_diags = validate_comparability(
            df,
            require_single_metric=True,
            require_single_unit=True,
            require_single_currency=True,
            require_single_scope_group=True,
            require_single_reporting_scope=True,
            raise_on_incompatible=False,
        )
        comp_diags.extend(
            _assert_no_duplicate_periods(
                df,
                context=f"kpi_summary ({company_id}.{metric_id})",
                raise_on_incompatible=False,
            )
        )
        if any(d.severity == "ERROR" for d in comp_diags):
            return AnalyticsResult(
                metric_id=metric_id,
                operation="kpi_summary",
                status="blocked",
                value=None,
                unit=_first_meta(df, "canonical_unit"),
                currency=_first_meta(df, "default_currency"),
                period=f"{df.sort_values('period_seq').iloc[0]['period_id']}..{df.sort_values('period_seq').iloc[-1]['period_id']}",
                reporting_scope=reporting_scope or _first_meta(df, "reporting_scope", ""),
                scope_group=scope_group or _first_meta(df, "scope_group", ""),
                formula="KPI summary bundle (blocked due to multi-scope or comparability violation)",
                sources=extract_source_references(df),
                diagnostics=comp_diags,
            )

        growth = compute_growth_series(
            metric_id=metric_id,
            observations_df=df,
            raise_on_incompatible=False,
        )
        cagr_res = compute_cagr(
            company_id=company_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope or str(df.iloc[0]["reporting_scope"]),
            scope_group=scope_group or str(df.iloc[0]["scope_group"]),
            min_periods=cagr_min_periods,
            min_years=cagr_min_years,
            observations_df=df,
            raise_on_incompatible=False,
        )
        ma_pts = compute_moving_average(
            metric_id=metric_id,
            window=ma_window,
            observations_df=df,
            raise_on_incompatible=False,
        )
        idx_pts = compute_indexed_trend(
            metric_id=metric_id,
            observations_df=df,
            raise_on_incompatible=False,
        )

        latest_g = growth[-1]
        latest_ma = ma_pts[-1] if ma_pts else None
        latest_idx = idx_pts[-1] if idx_pts else None
        first_period = growth[0].period
        last_period = latest_g.period

        all_diags = list(latest_g.diagnostics) + list(cagr_res.diagnostics)
        if latest_ma:
            all_diags.extend(latest_ma.diagnostics)
        if latest_idx:
            all_diags.extend(latest_idx.diagnostics)

        merged_sources = merge_source_refs(
            extract_source_references(df),
            cagr_res.sources,
            *(g.sources for g in growth),
        )
        limitations = sorted(set(latest_g.limitations + cagr_res.limitations))

        return AnalyticsResult(
            metric_id=metric_id,
            operation="kpi_summary",
            status="ok",
            value={
                "company_id": company_id,
                "latest_period": last_period,
                "latest_value": latest_g.value,
                "qoq_abs_change": latest_g.qoq_abs_change,
                "qoq_pct": latest_g.qoq_pct,
                "qoq_pp_change": latest_g.qoq_pp_change,
                "yoy_abs_change": latest_g.yoy_abs_change,
                "yoy_pct": latest_g.yoy_pct,
                "yoy_pp_change": latest_g.yoy_pp_change,
                "rolling_ma": latest_ma.moving_average if latest_ma else None,
                "rolling_ma_window": ma_window,
                "indexed_latest": latest_idx.indexed_value if latest_idx else None,
                "base_period": latest_idx.base_period if latest_idx else None,
                "cagr": cagr_res.to_dict(),
                "series_periods": [g.period for g in growth],
                "growth_series": [g.to_dict() for g in growth],
            },
            unit=latest_g.unit,
            currency=latest_g.currency,
            period=f"{first_period}..{last_period}",
            reporting_scope=latest_g.reporting_scope,
            scope_group=latest_g.scope_group,
            formula=(
                "Bundle of compute_growth_series, compute_moving_average, "
                "compute_indexed_trend, and gated compute_cagr"
            ),
            sources=merged_sources,
            diagnostics=all_diags,
            limitations=limitations,
        )

    return _with_readonly_db(db, db_path, _run)


def get_peer_benchmark_summary(
    metric_id: str,
    period_id: str,
    *,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    company_id: FilterValue = None,
    weight_metric_id: str | None = None,
    tie_method: Literal["min", "dense", "average"] = "min",
    higher_is_better: bool = True,
    include_sum: bool = False,
    industry_id: str | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> AnalyticsResult:
    """Return a JSON-safe peer ranking and aggregate benchmark summary over read-only DuckDB."""

    def _run(ro_db: QuantourDatabase) -> AnalyticsResult:
        rankings = compute_peer_ranking(
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            company_id=company_id,
            higher_is_better=higher_is_better,
            tie_method=tie_method,
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            raise_on_incompatible=False,
        )
        agg = compute_peer_aggregates(
            metric_id=metric_id,
            period_id=period_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            company_id=company_id,
            weight_metric_id=weight_metric_id,
            include_sum=include_sum,
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            raise_on_incompatible=False,
        )

        if agg.status == "blocked" or any(r.status == "blocked" for r in rankings):
            status: AnalyticsStatus = "blocked"
        elif agg.status == "insufficient_data" and not rankings:
            status = "insufficient_data"
        else:
            status = agg.status

        merged_sources = merge_source_refs(agg.sources, *(r.sources for r in rankings))
        diags = list(agg.diagnostics)
        for r in rankings:
            for d in r.diagnostics:
                if d not in diags:
                    diags.append(d)

        return AnalyticsResult(
            metric_id=metric_id,
            operation="peer_benchmark_summary",
            status=status,
            value={
                "rankings": [r.to_dict() for r in rankings],
                "aggregate": agg.to_dict(),
            },
            unit=agg.unit,
            currency=agg.currency,
            period=period_id,
            reporting_scope=agg.reporting_scope,
            scope_group=agg.scope_group,
            formula=f"Peer ranking ({tie_method}) + peer aggregate ({agg.formula})",
            sources=merged_sources,
            diagnostics=diags,
            limitations=list(agg.limitations),
        )

    return _with_readonly_db(db, db_path, _run)


def get_comparable_scopes(
    *,
    industry_id: str | None = None,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    company_id: FilterValue = None,
    metric_id: FilterValue = None,
    min_valid_periods: int | None = None,
    min_peer_companies: int | None = None,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> AnalyticsResult:
    """Query `v_comparable_peer_groups` read-only to enumerate valid comparable scopes."""

    def _run(ro_db: QuantourDatabase) -> AnalyticsResult:
        df = query_comparable_peer_groups(
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            scope_group=scope_group,
            reporting_scope=reporting_scope,
            company_id=company_id,
            metric_id=metric_id,
            min_valid_periods=min_valid_periods,
            min_peer_companies=min_peer_companies,
        )
        groups = df.to_dict(orient="records") if not df.empty else []
        distinct_scope_groups = (
            sorted({str(v) for v in df["scope_group"].dropna().unique()}) if not df.empty else []
        )
        peer_comparable = (
            int((df["peer_group_company_count"] >= 2).sum())
            if not df.empty and "peer_group_company_count" in df.columns
            else 0
        )
        status: AnalyticsStatus = "ok" if not df.empty else "insufficient_data"
        diags = (
            []
            if not df.empty
            else [
                DiagnosticMessage(
                    code="INSUFFICIENT_DATA",
                    severity="WARNING",
                    message="No comparable scope series matched the requested filters.",
                )
            ]
        )
        return AnalyticsResult(
            metric_id=metric_id if isinstance(metric_id, str) else "ALL",
            operation="comparable_scopes",
            status=status,
            value={
                "groups": groups,
                "total_series": len(groups),
                "peer_comparable_series": peer_comparable,
                "distinct_scope_groups": distinct_scope_groups,
            },
            unit="METADATA",
            currency="NONE",
            period="ALL_VALID",
            reporting_scope=reporting_scope if isinstance(reporting_scope, str) else "MULTIPLE",
            scope_group=scope_group if isinstance(scope_group, str) else "MULTIPLE",
            formula="SELECT * FROM v_comparable_peer_groups",
            sources=[],
            diagnostics=diags,
            limitations=[
                "Only series sharing identical scope_group, canonical_unit, and default_currency are peer-comparable."
            ],
        )

    return _with_readonly_db(db, db_path, _run)


def get_coverage_diagnostics(
    *,
    industry_id: str | None = None,
    company_id: FilterValue = None,
    period_id: FilterValue = None,
    metric_id: FilterValue = None,
    reporting_scope: FilterValue = None,
    scope_group: FilterValue = None,
    only_gaps: bool = False,
    db: DbHandleOrPath = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> AnalyticsResult:
    """Summarize data coverage, quarantined cells, and source provenance from read-only views."""

    def _run(ro_db: QuantourDatabase) -> AnalyticsResult:
        gaps_df = query_data_coverage_gaps(
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            company_id=company_id,
            period_id=period_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            only_gaps=only_gaps,
        )
        prov_df = query_source_provenance(
            db=ro_db,
            db_path=db_path,
            industry_id=industry_id,
            company_id=company_id,
            period_id=period_id,
        )

        counts_by_status: dict[str, int] = {}
        if not gaps_df.empty and "coverage_status" in gaps_df.columns:
            counts_by_status = {
                str(k): int(v) for k, v in gaps_df["coverage_status"].value_counts().to_dict().items()
            }

        diags: list[DiagnosticMessage] = []
        quarantined_cnt = counts_by_status.get("quarantined", 0)
        unrecorded_cnt = counts_by_status.get("unrecorded_gap", 0)
        if quarantined_cnt > 0:
            diags.append(
                DiagnosticMessage(
                    code="INSUFFICIENT_COVERAGE",
                    severity="WARNING",
                    message=f"{quarantined_cnt} quarantined cell(s) excluded from valid analytical views.",
                    details={"quarantined_count": quarantined_cnt},
                )
            )
        if unrecorded_cnt > 0:
            diags.append(
                DiagnosticMessage(
                    code="MISSING_PERIOD",
                    severity="INFO",
                    message=f"{unrecorded_cnt} unrecorded period/metric cell(s) detected in v_data_coverage_gaps.",
                    details={"unrecorded_gap_count": unrecorded_cnt},
                )
            )

        sources = extract_source_references(prov_df)
        rows = gaps_df.to_dict(orient="records") if not gaps_df.empty else []
        status: AnalyticsStatus = "ok" if (not gaps_df.empty or not prov_df.empty) else "insufficient_data"

        return AnalyticsResult(
            metric_id=metric_id if isinstance(metric_id, str) else "ALL",
            operation="coverage_diagnostics",
            status=status,
            value={
                "total_cells": len(rows),
                "only_gaps": only_gaps,
                "counts_by_status": counts_by_status,
                "source_provenance_count": len(prov_df),
                "gaps": rows,
            },
            unit="METADATA",
            currency="NONE",
            period=period_id if isinstance(period_id, str) else "ALL_PERIODS",
            reporting_scope=reporting_scope if isinstance(reporting_scope, str) else "ALL_SCOPES",
            scope_group=scope_group if isinstance(scope_group, str) else "ALL_GROUPS",
            formula="v_data_coverage_gaps JOIN/paired with v_source_provenance",
            sources=sources,
            diagnostics=diags,
            limitations=[
                "Quarantined and missing cells are surfaced explicitly and never imputed."
            ],
        )

    return _with_readonly_db(db, db_path, _run)
