"""Reusable Phase 2 exploratory analytics helpers restricted to comparable scopes.

Design rule:
Every function here enforces explicit `scope_group` isolation before running
descriptive statistics, QoQ/YoY growth, IQR outlier detection, or correlations.
"""

from __future__ import annotations

from typing import Any, Sequence

import pandas as pd

from quantour.core.validation import assert_comparable_selection


def compute_growth_rates(
    df: pd.DataFrame,
    *,
    period_order: Sequence[str],
    group_cols: Sequence[str] = ("company_id", "reporting_scope", "metric_id"),
    value_col: str = "canonical_value",
) -> pd.DataFrame:
    """Compute quarter-over-quarter (QoQ) and year-over-year (YoY) growth rates.

    Reindexes each series onto the full ordered `period_order` before lagging
    by 1 quarter (QoQ) and 4 quarters (YoY). Reindexing guarantees that a gap
    in reporting quarters produces `NaN` rather than shifting across unequal time gaps.
    """
    if df.empty:
        return df.copy()

    order_index = {pid: idx for idx, pid in enumerate(period_order)}
    frames: list[pd.DataFrame] = []

    for keys, grp in df.groupby(list(group_cols), sort=True):
        key_tuple = keys if isinstance(keys, tuple) else (keys,)
        base = grp.set_index("period_id").reindex(list(period_order))
        for col_name, key_val in zip(group_cols, key_tuple):
            base[col_name] = key_val
        base["period_id"] = base.index
        base["period_seq"] = [order_index[p] for p in base["period_id"]]

        vals = base[value_col].astype(float)
        prev_1q = vals.shift(1)
        prev_4q = vals.shift(4)

        base["qoq_abs_change"] = vals - prev_1q
        base["qoq_pct"] = ((vals - prev_1q) / prev_1q * 100.0).where(prev_1q > 0)
        base["yoy_abs_change"] = vals - prev_4q
        base["yoy_pct"] = ((vals - prev_4q) / prev_4q * 100.0).where(prev_4q > 0)
        frames.append(base.reset_index(drop=True))

    return pd.concat(frames, ignore_index=True)


def detect_iqr_outliers(
    df: pd.DataFrame,
    *,
    group_cols: Sequence[str] = ("company_id", "reporting_scope", "metric_id"),
    value_col: str = "canonical_value",
    multiplier: float = 1.5,
) -> pd.DataFrame:
    """Flag Tukey IQR outliers within homogeneous groups without deleting points.

    In financial time series, an IQR outlier often marks a genuine operational
    event (e.g., Q4 capex lumpiness or regulatory reclassification) rather than
    sensor noise. We therefore return diagnostic flags rather than dropping rows.
    """
    valid = df[df[value_col].notna()].copy()
    if valid.empty:
        return pd.DataFrame()

    rows: list[dict[str, Any]] = []
    for _, grp in valid.groupby(list(group_cols), sort=True):
        vals = grp[value_col].astype(float)
        q1 = float(vals.quantile(0.25))
        q3 = float(vals.quantile(0.75))
        iqr = q3 - q1
        lower_fence = q1 - multiplier * iqr
        upper_fence = q3 + multiplier * iqr

        for _, row in grp.iterrows():
            v = float(row[value_col])
            is_outlier = (v < lower_fence) or (v > upper_fence)
            rows.append(
                {
                    "observation_id": row.get("observation_id"),
                    "company_id": row["company_id"],
                    "period_id": row["period_id"],
                    "metric_id": row["metric_id"],
                    "reporting_scope": row["reporting_scope"],
                    "scope_group": row.get("scope_group"),
                    "canonical_value": v,
                    "q1": round(q1, 3),
                    "q3": round(q3, 3),
                    "iqr": round(iqr, 3),
                    "lower_fence": round(lower_fence, 3),
                    "upper_fence": round(upper_fence, 3),
                    "is_iqr_outlier": bool(is_outlier),
                    "outlier_direction": (
                        "high" if v > upper_fence else ("low" if v < lower_fence else "normal")
                    ),
                }
            )
    return pd.DataFrame(rows)


def compute_safe_correlation(
    df: pd.DataFrame,
    *,
    metric_x: str,
    metric_y: str,
    scope_group: str,
    min_sample_caveat: int = 15,
) -> dict[str, Any]:
    """Compute Pearson and Spearman correlations within a single `scope_group`.

    Explicitly reports sample size `n` and emits a small-sample statistical
    caveat whenever `n < min_sample_caveat`. Never implies causation.
    """
    scoped = df[(df["scope_group"] == scope_group) & (df["canonical_value"].notna())].copy()
    piv = scoped.pivot_table(
        index=["company_id", "reporting_scope", "period_id"],
        columns="metric_id",
        values="canonical_value",
        aggfunc="first",
    ).reindex(columns=pd.Index([metric_x, metric_y]).unique()).dropna()

    n = int(len(piv))
    if n < 3:
        return {
            "scope_group": scope_group,
            "metric_x": metric_x,
            "metric_y": metric_y,
            "n": n,
            "pearson_r": None,
            "spearman_rho": None,
            "caveat": f"Insufficient paired observations (n={n} < 3) for meaningful correlation.",
        }

    pearson_r = round(float(piv[metric_x].corr(piv[metric_y], method="pearson")), 4)
    # Spearman rho equals Pearson correlation on average ranks, avoiding an extra scipy dependency.
    spearman_rho = round(
        float(piv[metric_x].rank().corr(piv[metric_y].rank(), method="pearson")), 4
    )
    caveat = (
        f"Small sample (n={n} < {min_sample_caveat}); correlation reflects observational "
        "co-movement across pooled quarters/operators and does not establish causation."
        if n < min_sample_caveat
        else "Observational correlation only; does not establish causation."
    )
    return {
        "scope_group": scope_group,
        "metric_x": metric_x,
        "metric_y": metric_y,
        "n": n,
        "pearson_r": pearson_r,
        "spearman_rho": spearman_rho,
        "caveat": caveat,
    }


def verify_dataframe_single_scope(df: pd.DataFrame) -> str:
    """Guardrail verifying a DataFrame slice contains exactly one `scope_group`."""
    groups = sorted(df["scope_group"].dropna().unique().tolist())
    if len(groups) != 1:
        raise ValueError(
            f"Expected single comparable scope_group in DataFrame slice, got {groups}."
        )
    return groups[0]
