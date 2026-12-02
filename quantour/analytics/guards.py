"""Comparability, additivity, zero-denominator, and missing-period guards.

Why this module exists:
Financial ratios silently go wrong when pipelines compare INR Crore against INR
Million, mix global consolidated revenue with India-only mobility revenue, sum
ARPU across quarters, or divide by zero / negative bases. Centralizing these
checks guarantees that every analytical function either blocks unsafe operations
with `ComparabilityError` or emits explicit machine-readable `DiagnosticMessage`s.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Sequence

import pandas as pd

from quantour.analytics.schemas import ComparabilityError, DiagnosticMessage

AggregationOp = Literal["time_sum", "peer_sum", "peer_mean", "peer_weighted_mean"]
VALID_AGGREGATION_METHODS = frozenset({"flow_sum", "point_in_time", "ratio", "share_percent"})

_NON_PEER_SUMMABLE_UNITS = frozenset({
    "INR_PER_USER_MONTH",
    "PERCENT",
    "PCT",
    "PERCENTAGE",
    "SHARE_PERCENT",
    "BPS",
    "BASIS_POINTS",
    "RATIO",
    "INDEX",
    "DAYS",
    "MULTIPLE",
})

_CURRENCY_PREFIXES = ("INR", "USD", "EUR", "GBP", "JPY", "AUD", "CAD", "SGD")


def _is_non_peer_summable_unit(unit: str) -> bool:
    u = unit.strip().upper()
    if not u:
        return True
    if u in _NON_PEER_SUMMABLE_UNITS:
        return True
    if "_PER_" in u or u.startswith("PER_") or "/" in u:
        return True
    return False


def _infer_currency_from_unit(unit_val: Any) -> str | None:
    if unit_val is None or pd.isna(unit_val):
        return None
    u = str(unit_val).strip().upper()
    for prefix in _CURRENCY_PREFIXES:
        if u == prefix or u.startswith(f"{prefix}_") or u.startswith(f"{prefix}/"):
            return prefix
    return None


def _normalized_distinct_values(series: pd.Series) -> list[str]:
    values: set[str] = set()
    for v in series.tolist():
        if v is None or v is pd.NA or v is pd.NaT:
            values.add("<MISSING>")
            continue
        try:
            if pd.isna(v):
                values.add("<MISSING>")
                continue
        except (TypeError, ValueError):
            pass
        s = str(v).strip()
        values.add(s if s else "<MISSING>")
    return sorted(values)


def validate_comparability(
    df: pd.DataFrame,
    *,
    require_single_metric: bool = True,
    require_single_unit: bool = True,
    require_single_currency: bool = True,
    require_single_scope_group: bool = True,
    require_single_period: bool = False,
    require_single_reporting_scope: bool = False,
    require_single_accounting_standard: bool = False,
    require_single_aggregation_method: bool = False,
    allow_missing_columns: bool = True,
    raise_on_incompatible: bool = True,
) -> list[DiagnosticMessage]:
    """Verify that an observation slice shares compatible dimensions before calculations."""
    diagnostics: list[DiagnosticMessage] = []
    if df is None or df.empty:
        return diagnostics

    checks: list[tuple[bool, str, str, str]] = [
        (require_single_metric, "metric_id", "INCOMPATIBLE_METRIC", "Cannot mix multiple metrics in one calculation"),
        (require_single_unit, "canonical_unit", "INCOMPATIBLE_UNIT", "Cannot combine incompatible canonical units"),
        (require_single_currency, "default_currency", "INCOMPATIBLE_CURRENCY", "Cannot combine incompatible currencies"),
        (require_single_scope_group, "scope_group", "INCOMPATIBLE_SCOPE", "Cannot compare or aggregate across distinct scope_groups"),
        (require_single_reporting_scope, "reporting_scope", "INCOMPATIBLE_SCOPE", "Operation requires a single reporting_scope"),
        (require_single_period, "period_id", "INCOMPATIBLE_PERIOD", "Cross-sectional peer operation cannot mix reporting periods"),
        (require_single_accounting_standard, "accounting_standard", "INCOMPATIBLE_ACCOUNTING_STANDARD", "Cannot combine observations across distinct accounting standards"),
        (require_single_aggregation_method, "aggregation_method", "NON_ADDITIVE_AGGREGATION", "Cannot mix multiple aggregation_methods in one calculation"),
    ]

    for enabled, col, code, prefix in checks:
        if not enabled:
            continue

        if col == "default_currency":
            def_vals: set[str] | None = None
            cur_vals: set[str] | None = None

            if "default_currency" in df.columns:
                def_distinct = _normalized_distinct_values(df["default_currency"])
                if len(def_distinct) > 1 or "<MISSING>" in def_distinct:
                    diagnostics.append(
                        DiagnosticMessage(
                            code="INCOMPATIBLE_CURRENCY",
                            severity="ERROR",
                            message=f"{prefix}: found {def_distinct}.",
                            details={"column": "default_currency", "distinct_values": def_distinct},
                        )
                    )
                def_vals = {v.upper() for v in def_distinct if v != "<MISSING>"}

            if "currency" in df.columns:
                cur_distinct = _normalized_distinct_values(df["currency"])
                if len(cur_distinct) > 1 or "<MISSING>" in cur_distinct:
                    diagnostics.append(
                        DiagnosticMessage(
                            code="INCOMPATIBLE_CURRENCY",
                            severity="ERROR",
                            message=f"{prefix}: found {cur_distinct}.",
                            details={"column": "currency", "distinct_values": cur_distinct},
                        )
                    )
                cur_vals = {v.upper() for v in cur_distinct if v != "<MISSING>"}

            if def_vals and cur_vals and def_vals != cur_vals:
                diagnostics.append(
                    DiagnosticMessage(
                        code="INCOMPATIBLE_CURRENCY",
                        severity="ERROR",
                        message=(
                            f"Contradictory currency metadata between default_currency={sorted(def_vals)} "
                            f"and currency={sorted(cur_vals)}."
                        ),
                        details={
                            "column": "default_currency,currency",
                            "default_currency": sorted(def_vals),
                            "currency": sorted(cur_vals),
                        },
                    )
                )

            if "canonical_unit" in df.columns:
                inferred = df["canonical_unit"].map(_infer_currency_from_unit)
                inferred_non_null = sorted({str(v).upper() for v in inferred.dropna().tolist()})
                if "default_currency" not in df.columns and "currency" not in df.columns:
                    if inferred_non_null:
                        inf_distinct = _normalized_distinct_values(inferred)
                        if len(inf_distinct) > 1 or "<MISSING>" in inf_distinct:
                            diagnostics.append(
                                DiagnosticMessage(
                                    code="INCOMPATIBLE_CURRENCY",
                                    severity="ERROR",
                                    message=f"{prefix}: found {inf_distinct}.",
                                    details={
                                        "column": "canonical_unit(inferred_currency)",
                                        "distinct_values": inf_distinct,
                                    },
                                )
                            )
                    elif not allow_missing_columns:
                        diagnostics.append(
                            DiagnosticMessage(
                                code="MISSING_METADATA",
                                severity="ERROR",
                                message="Required comparability column 'default_currency' (or 'currency') is missing.",
                                details={"column": "default_currency"},
                            )
                        )
                else:
                    if len(inferred_non_null) > 1:
                        diagnostics.append(
                            DiagnosticMessage(
                                code="INCOMPATIBLE_CURRENCY",
                                severity="ERROR",
                                message=(
                                    f"Incompatible currencies inferred from canonical_unit: found {inferred_non_null}."
                                ),
                                details={
                                    "column": "canonical_unit(inferred_currency)",
                                    "distinct_values": inferred_non_null,
                                },
                            )
                        )
                    elif len(inferred_non_null) == 1:
                        inf_c = inferred_non_null[0]
                        if (def_vals and def_vals != {inf_c}) or (cur_vals and cur_vals != {inf_c}):
                            diagnostics.append(
                                DiagnosticMessage(
                                    code="INCOMPATIBLE_CURRENCY",
                                    severity="ERROR",
                                    message=(
                                        f"Unit-inferred currency '{inf_c}' contradicts explicit currency metadata "
                                        f"(default_currency={sorted(def_vals) if def_vals else None}, "
                                        f"currency={sorted(cur_vals) if cur_vals else None})."
                                    ),
                                    details={
                                        "column": "canonical_unit(inferred_currency)",
                                        "inferred_currency": inf_c,
                                        "default_currency": sorted(def_vals) if def_vals else [],
                                        "currency": sorted(cur_vals) if cur_vals else [],
                                    },
                                )
                            )
            elif "default_currency" not in df.columns and "currency" not in df.columns:
                if not allow_missing_columns:
                    diagnostics.append(
                        DiagnosticMessage(
                            code="MISSING_METADATA",
                            severity="ERROR",
                            message="Required comparability column 'default_currency' (or 'currency') is missing.",
                            details={"column": "default_currency"},
                        )
                    )
            continue

        if col not in df.columns:
            if not allow_missing_columns:
                diagnostics.append(
                    DiagnosticMessage(
                        code="MISSING_METADATA",
                        severity="ERROR",
                        message=f"Required comparability column '{col}' is missing.",
                        details={"column": col},
                    )
                )
            continue

        distinct = _normalized_distinct_values(df[col])
        if len(distinct) > 1 or "<MISSING>" in distinct:
            diagnostics.append(
                DiagnosticMessage(
                    code=code,
                    severity="ERROR",
                    message=f"{prefix}: found {distinct}.",
                    details={"column": col, "distinct_values": distinct},
                )
            )

    if not require_single_reporting_scope and "reporting_scope" in df.columns:
        distinct = _normalized_distinct_values(df["reporting_scope"])
        if "<MISSING>" in distinct:
            diagnostics.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_SCOPE",
                    severity="ERROR",
                    message=f"reporting_scope contains missing or blank values: {distinct}.",
                    details={"column": "reporting_scope", "distinct_values": distinct},
                )
            )

    if not require_single_period and "period_id" in df.columns:
        distinct = _normalized_distinct_values(df["period_id"])
        if "<MISSING>" in distinct:
            diagnostics.append(
                DiagnosticMessage(
                    code="INCOMPATIBLE_PERIOD",
                    severity="ERROR",
                    message=f"period_id contains missing or blank values: {distinct}.",
                    details={"column": "period_id", "distinct_values": distinct},
                )
            )

    if "company_id" in df.columns:
        distinct = _normalized_distinct_values(df["company_id"])
        if "<MISSING>" in distinct:
            diagnostics.append(
                DiagnosticMessage(
                    code="MISSING_METADATA",
                    severity="ERROR",
                    message=f"company_id contains missing or blank values: {distinct}.",
                    details={"column": "company_id", "distinct_values": distinct},
                )
            )

    if not require_single_aggregation_method and "aggregation_method" in df.columns:
        distinct = _normalized_distinct_values(df["aggregation_method"])
        if len(distinct) > 1 or "<MISSING>" in distinct:
            diagnostics.append(
                DiagnosticMessage(
                    code="NON_ADDITIVE_AGGREGATION",
                    severity="ERROR",
                    message=f"Cannot mix multiple or missing aggregation_methods: found {distinct}.",
                    details={"column": "aggregation_method", "distinct_values": distinct},
                )
            )

    if diagnostics and raise_on_incompatible:
        combined = " | ".join(d.message for d in diagnostics)
        raise ComparabilityError(combined, diagnostics=diagnostics)
    return diagnostics


def enforce_aggregation_rule(
    aggregation_method: str,
    operation: AggregationOp,
    *,
    canonical_unit: str | None = None,
    values: Sequence[float] | None = None,
    weight_aggregation_method: str | None = None,
    weight_unit: str | None = None,
    raise_on_violation: bool = True,
) -> list[DiagnosticMessage]:
    """Enforce additive (`flow_sum`) vs non-additive (`point_in_time`, `ratio`, `share_percent`) rules."""
    if operation not in {"time_sum", "peer_sum", "peer_mean", "peer_weighted_mean"}:
        raise ValueError(f"Unsupported aggregation operation: {operation!r}")

    diagnostics: list[DiagnosticMessage] = []
    method = (aggregation_method or "").strip().lower()
    unit = (canonical_unit or "").strip().upper()

    if method not in VALID_AGGREGATION_METHODS:
        diagnostics.append(
            DiagnosticMessage(
                code="NON_ADDITIVE_AGGREGATION",
                severity="ERROR",
                message=(
                    f"Unknown or unspecified aggregation_method='{aggregation_method}' is not permitted "
                    f"for operation='{operation}'; expected one of {sorted(VALID_AGGREGATION_METHODS)}."
                ),
                details={
                    "aggregation_method": aggregation_method,
                    "canonical_unit": unit,
                    "operation": operation,
                },
            )
        )
    elif operation == "time_sum":
        if method != "flow_sum":
            diagnostics.append(
                DiagnosticMessage(
                    code="NON_ADDITIVE_AGGREGATION",
                    severity="ERROR",
                    message=(
                        f"Metrics with aggregation_method='{aggregation_method}' cannot be summed "
                        f"across time periods (only 'flow_sum' metrics are additive over time)."
                    ),
                    details={"aggregation_method": aggregation_method, "operation": operation},
                )
            )
    elif operation == "peer_sum":
        if method == "ratio":
            diagnostics.append(
                DiagnosticMessage(
                    code="NON_ADDITIVE_AGGREGATION",
                    severity="ERROR",
                    message=(
                        f"Non-additive metric (aggregation_method='{aggregation_method}', unit='{unit}') "
                        f"cannot be summed across peers; compute unweighted or weighted mean instead."
                    ),
                    details={
                        "aggregation_method": aggregation_method,
                        "canonical_unit": unit,
                        "operation": operation,
                    },
                )
            )
        elif method == "point_in_time" and _is_non_peer_summable_unit(unit):
            diagnostics.append(
                DiagnosticMessage(
                    code="NON_ADDITIVE_AGGREGATION",
                    severity="ERROR",
                    message=(
                        f"Per-unit, rate, or unspecified-unit point-in-time metric ('{unit or 'NONE'}') "
                        f"cannot be summed across peers."
                    ),
                    details={"aggregation_method": aggregation_method, "canonical_unit": unit},
                )
            )
    elif operation == "peer_weighted_mean" and weight_aggregation_method is not None:
        w_method = weight_aggregation_method.strip().lower()
        w_unit = (weight_unit or "").strip().upper()
        if (
            w_method not in VALID_AGGREGATION_METHODS
            or w_method in {"ratio", "share_percent"}
            or (w_method == "point_in_time" and _is_non_peer_summable_unit(w_unit))
        ):
            diagnostics.append(
                DiagnosticMessage(
                    code="NON_ADDITIVE_AGGREGATION",
                    severity="ERROR",
                    message=(
                        f"Weight metric (aggregation_method='{weight_aggregation_method}', unit='{w_unit or 'NONE'}') "
                        f"is not peer-summable and cannot serve as peer_weighted_mean weights."
                    ),
                    details={
                        "weight_aggregation_method": weight_aggregation_method,
                        "weight_unit": w_unit,
                        "operation": operation,
                    },
                )
            )

    if (
        method == "share_percent"
        and values is not None
        and operation in {"peer_sum", "peer_mean", "peer_weighted_mean"}
    ):
        fvals = [float(v) for v in values]
        if any((not math.isfinite(v)) or v < 0.0 for v in fvals):
            diagnostics.append(
                DiagnosticMessage(
                    code="INVALID_SHARE_TOTAL",
                    severity="ERROR",
                    message="Covered peer market shares contain negative or non-finite values.",
                    details={"values": fvals},
                )
            )
        else:
            total = sum(fvals)
            if total > 100.0 + 1e-6:
                diagnostics.append(
                    DiagnosticMessage(
                        code="INVALID_SHARE_TOTAL",
                        severity="ERROR",
                        message=f"Covered peer market shares sum to {total:.2f}%, exceeding 100%.",
                        details={"covered_share_sum": round(total, 4)},
                    )
                )
            elif total < 100.0 - 1e-6:
                diagnostics.append(
                    DiagnosticMessage(
                        code="PARTIAL_MARKET_COVERAGE",
                        severity="WARNING",
                        message=(
                            f"Covered operators account for {total:.2f}% of the market "
                            f"({100.0 - total:.2f}% uncovered); never treat covered-company sum as 100% total market."
                        ),
                        details={"covered_share_sum": round(total, 4), "uncovered_share": round(100.0 - total, 4)},
                    )
                )

    errors = [d for d in diagnostics if d.severity == "ERROR"]
    if errors and raise_on_violation:
        raise ComparabilityError(" | ".join(d.message for d in errors), diagnostics=diagnostics)
    return diagnostics


def check_period_adjacency(
    current_seq: int,
    prior_seq: int | None,
    *,
    expected_lag: int,
    current_period: str = "",
    prior_period: str | None = None,
    has_earlier_observations: bool = False,
    context: str = "comparison",
) -> DiagnosticMessage | None:
    """Centralized adjacency check distinguishing `NON_ADJACENT_PERIOD` from leading-edge `None`."""
    if prior_seq is not None:
        actual_lag = current_seq - prior_seq
        if actual_lag != expected_lag:
            return DiagnosticMessage(
                code="NON_ADJACENT_PERIOD",
                severity="WARNING",
                message=(
                    f"Prior period {prior_period or f'seq={prior_seq}'} before {current_period} "
                    f"has lag={actual_lag} != expected_lag={expected_lag} in {context}; "
                    "change suppressed rather than bridged across missing periods."
                ),
                details={
                    "current_period": current_period,
                    "prior_period": prior_period,
                    "actual_lag": actual_lag,
                    "expected_lag": expected_lag,
                },
            )
        return None

    if has_earlier_observations:
        return DiagnosticMessage(
            code="NON_ADJACENT_PERIOD",
            severity="WARNING",
            message=(
                f"Expected prior period (lag={expected_lag}, seq={current_seq - expected_lag}) is missing "
                f"before {current_period} in {context}; change is suppressed rather than bridged across missing quarters."
            ),
            details={
                "current_period": current_period,
                "expected_lag": expected_lag,
                "target_seq": current_seq - expected_lag,
            },
        )
    return None


def safe_pct_change(
    current: float | None,
    prior: float | None,
    *,
    context: str = "growth",
) -> tuple[float | None, DiagnosticMessage | None]:
    """Compute `(current - prior) / prior * 100.0`, explicitly guarding zero/negative/missing bases."""
    if current is None or prior is None or (isinstance(current, float) and not math.isfinite(current)) or (isinstance(prior, float) and not math.isfinite(prior)):
        return None, DiagnosticMessage(
            code="MISSING_PERIOD",
            severity="INFO",
            message=f"Missing base or current value for {context}; percentage change kept NULL.",
        )
    if prior == 0.0:
        return None, DiagnosticMessage(
            code="ZERO_DENOMINATOR",
            severity="WARNING",
            message=f"Zero prior-period denominator ({prior}) encountered for {context}; percentage change kept NULL.",
            details={"current": current, "prior": prior},
        )
    if prior < 0.0:
        return None, DiagnosticMessage(
            code="NEGATIVE_BASE",
            severity="WARNING",
            message=(
                f"Negative prior-period base ({prior}) encountered for {context}; percentage change "
                f"suppressed to avoid sign inversion distortion (inspect abs_change instead)."
            ),
            details={"current": current, "prior": prior},
        )
    return ((current - prior) / prior) * 100.0, None


def compute_change_metrics(
    current: float | None,
    prior: float | None,
    *,
    unit: str,
    aggregation_method: str | None = None,
    context: str = "delta",
) -> tuple[float | None, float | None, float | None, float | None, list[DiagnosticMessage]]:
    """Compute `(abs_change, pct_change, pp_change, bps_change, diagnostics)` consistently."""
    diagnostics: list[DiagnosticMessage] = []
    if (
        current is None
        or prior is None
        or (isinstance(current, float) and not math.isfinite(current))
        or (isinstance(prior, float) and not math.isfinite(prior))
    ):
        diagnostics.append(
            DiagnosticMessage(
                code="MISSING_PERIOD",
                severity="INFO",
                message=f"Missing value in {context}; delta metrics kept NULL.",
            )
        )
        return None, None, None, None, diagnostics

    abs_change = float(current) - float(prior)
    pct_change, pct_diag = safe_pct_change(float(current), float(prior), context=context)
    if pct_diag is not None:
        diagnostics.append(pct_diag)

    pp_change: float | None = None
    bps_change: float | None = None
    norm_unit = (unit or "").strip().upper()
    norm_method = (aggregation_method or "").strip().lower()
    if norm_unit == "PERCENT":
        pp_change = abs_change
        bps_change = abs_change * 100.0
    elif norm_unit == "RATIO":
        pp_change = abs_change * 100.0
        bps_change = abs_change * 10000.0
    elif norm_method in {"ratio", "share_percent"} and norm_unit in {"", "PCT", "PERCENTAGE", "SHARE_PERCENT"}:
        pp_change = abs_change
        bps_change = abs_change * 100.0

    return abs_change, pct_change, pp_change, bps_change, diagnostics
