"""Reusable, industry-agnostic data profiling engine for Quantour.

Why profiling comes before cleaning & EDA:
Before drawing business conclusions, an analyst must verify the shape,
completeness, unit consistency, provenance coverage, and statistical distribution
of the dataset. Crucially, `profile_metric_distributions` always groups by
`(metric_id, scope_group, canonical_unit)` so descriptive statistics never pool
incompatible reporting perimeters.
"""

from __future__ import annotations

from typing import Any, Sequence

import pandas as pd


def profile_dataset_overview(df: pd.DataFrame) -> dict[str, Any]:
    """Return dimensions, memory footprint, and per-column data types & uniqueness."""
    col_records = [
        {
            "column": str(col),
            "dtype": str(df[col].dtype),
            "non_null_count": int(df[col].notna().sum()),
            "null_count": int(df[col].isna().sum()),
            "unique_count": int(df[col].nunique(dropna=True)),
        }
        for col in df.columns
    ]
    return {
        "row_count": int(len(df)),
        "column_count": int(len(df.columns)),
        "memory_bytes": int(df.memory_usage(deep=True).sum()),
        "columns": pd.DataFrame(col_records),
    }


def profile_missing_values(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Compute column-level missing counts/percentages and semantic null breakdown."""
    total = max(len(df), 1)
    col_missing = pd.DataFrame(
        [
            {
                "column": str(col),
                "missing_count": int(df[col].isna().sum()),
                "missing_pct": round(float(df[col].isna().sum()) / total * 100.0, 2),
            }
            for col in df.columns
        ]
    ).sort_values("missing_count", ascending=False, ignore_index=True)

    reason_rows: list[dict[str, Any]] = []
    if "null_reason_type" in df.columns and "canonical_value" in df.columns:
        non_null_nonzero = int(((df["canonical_value"].notna()) & (df["canonical_value"] != 0)).sum())
        explicit_zero = int(((df["canonical_value"].notna()) & (df["canonical_value"] == 0)).sum())
        unknown_cnt = int((df["null_reason_type"] == "unknown_not_disclosed").sum())
        na_cnt = int((df["null_reason_type"] == "not_applicable").sum())
        other_null = int(df["canonical_value"].isna().sum()) - unknown_cnt - na_cnt
        reason_rows = [
            {"value_state": "non_zero_present", "count": non_null_nonzero},
            {"value_state": "explicit_zero", "count": explicit_zero},
            {"value_state": "unknown_not_disclosed", "count": unknown_cnt},
            {"value_state": "not_applicable", "count": na_cnt},
            {"value_state": "unclassified_null", "count": max(other_null, 0)},
        ]

    return {
        "column_missing": col_missing,
        "value_state_breakdown": pd.DataFrame(reason_rows),
    }


def profile_duplicates(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Identify exact duplicate IDs and multi-source canonical key collisions."""
    if df.empty:
        return {
            "exact_id_duplicates": pd.DataFrame(),
            "canonical_key_collisions": pd.DataFrame(),
        }

    exact_dups = df[df.duplicated(subset=["observation_id"], keep=False)].copy()

    key_cols = ["company_id", "period_id", "metric_id", "reporting_scope"]
    grouped = (
        df.groupby(key_cols, dropna=False)
        .agg(
            record_count=("observation_id", "count"),
            distinct_non_null_values=("canonical_value", lambda s: int(s.dropna().nunique())),
            sources=("source_id", lambda s: ", ".join(sorted(set(map(str, s))))),
            values=("canonical_value", lambda s: ", ".join("NULL" if pd.isna(v) else str(float(v)) for v in s)),
        )
        .reset_index()
    )
    collisions = grouped[grouped["record_count"] > 1].copy()
    return {
        "exact_id_duplicates": exact_dups,
        "canonical_key_collisions": collisions,
    }


def profile_metric_distributions(df: pd.DataFrame) -> pd.DataFrame:
    """Compute scope-isolated descriptive statistics including IQR per metric & scope_group."""
    valid = df[df["canonical_value"].notna()].copy()
    if valid.empty:
        return pd.DataFrame()

    rows: list[dict[str, Any]] = []
    for (metric_id, scope_group, unit), grp in valid.groupby(
        ["metric_id", "scope_group", "canonical_unit"], sort=True
    ):
        vals = grp["canonical_value"].astype(float)
        q25 = float(vals.quantile(0.25))
        q75 = float(vals.quantile(0.75))
        rows.append(
            {
                "metric_id": metric_id,
                "scope_group": scope_group,
                "canonical_unit": unit,
                "count": int(vals.count()),
                "mean": round(float(vals.mean()), 2),
                "std": round(float(vals.std(ddof=1)), 2) if len(vals) > 1 else 0.0,
                "min": round(float(vals.min()), 2),
                "q25": round(q25, 2),
                "median": round(float(vals.median()), 2),
                "q75": round(q75, 2),
                "max": round(float(vals.max()), 2),
                "iqr": round(q75 - q25, 2),
            }
        )
    return pd.DataFrame(rows)


def profile_coverage_matrix(
    df: pd.DataFrame,
    companies: Sequence[str],
    periods: Sequence[str],
    metrics: Sequence[str],
) -> dict[str, pd.DataFrame]:
    """Compute non-null observation coverage by company, quarter, and metric."""
    present = df[df["canonical_value"].notna()].copy()

    company_metric_rows: list[dict[str, Any]] = []
    expected_quarters = max(len(periods), 1)
    for company_id in companies:
        for metric_id in metrics:
            sub = present[(present["company_id"] == company_id) & (present["metric_id"] == metric_id)]
            covered_periods = int(sub["period_id"].nunique())
            scopes = sorted(sub["reporting_scope"].unique().tolist())
            company_metric_rows.append(
                {
                    "company_id": company_id,
                    "metric_id": metric_id,
                    "covered_quarters": covered_periods,
                    "expected_quarters": expected_quarters,
                    "completeness_pct": round(covered_periods / expected_quarters * 100.0, 1),
                    "scopes_present": ", ".join(scopes) if scopes else "none",
                }
            )

    by_company = (
        present.groupby("company_id")
        .agg(
            non_null_observations=("observation_id", "count"),
            distinct_metrics=("metric_id", "nunique"),
            distinct_periods=("period_id", "nunique"),
        )
        .reindex(companies, fill_value=0)
        .reset_index()
    )

    by_period = (
        present.groupby("period_id")
        .agg(
            non_null_observations=("observation_id", "count"),
            distinct_companies=("company_id", "nunique"),
            distinct_metrics=("metric_id", "nunique"),
        )
        .reindex(periods, fill_value=0)
        .reset_index()
    )

    return {
        "by_company": by_company,
        "by_period": by_period,
        "by_company_metric": pd.DataFrame(company_metric_rows),
    }


def profile_provenance_completeness(
    df: pd.DataFrame, sources_df: pd.DataFrame
) -> dict[str, Any]:
    """Verify what share of non-null observations carries full PDF/URL lineage."""
    non_null = df[df["canonical_value"].notna()].copy()
    total = len(non_null)
    if total == 0:
        return {"non_null_count": 0, "summary": pd.DataFrame()}

    merged = non_null.merge(
        sources_df[["source_id", "document_url", "sha256_checksum"]],
        on="source_id",
        how="left",
        suffixes=("", "_src"),
    )
    url_col = "document_url_src" if "document_url_src" in merged.columns else "document_url"
    checks = {
        "has_source_id": int(merged["source_id"].notna().sum()),
        "has_valid_page_number": int((merged["source_page_number"].fillna(0) >= 1).sum()),
        "has_raw_value": int(merged["raw_value"].fillna("").astype(str).str.strip().ne("").sum()),
        "has_evidence_snippet": int(merged["evidence_snippet"].fillna("").astype(str).str.strip().ne("").sum()),
        "has_source_url": int(merged[url_col].fillna("").astype(str).str.startswith("https://").sum()),
        "has_sha256_checksum": int(merged["sha256_checksum"].fillna("").astype(str).str.len().eq(64).sum()),
    }
    summary = pd.DataFrame(
        [
            {
                "provenance_field": field,
                "present_count": cnt,
                "total_non_null": total,
                "completeness_pct": round(cnt / total * 100.0, 2),
            }
            for field, cnt in checks.items()
        ]
    )
    return {"non_null_count": total, "summary": summary}


def profile_scope_consistency(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize active reporting scopes, scope_groups, units, and standards."""
    if df.empty:
        return pd.DataFrame()
    return (
        df.groupby(
            ["metric_id", "reporting_scope", "scope_group", "canonical_unit", "accounting_standard"],
            dropna=False,
        )
        .agg(
            total_rows=("observation_id", "count"),
            non_null_rows=("canonical_value", lambda s: int(s.notna().sum())),
        )
        .reset_index()
        .sort_values(["metric_id", "scope_group", "reporting_scope"], ignore_index=True)
    )


def run_full_profile(
    observations_df: pd.DataFrame,
    sources_df: pd.DataFrame,
    *,
    companies: Sequence[str],
    periods: Sequence[str],
    metrics: Sequence[str],
) -> dict[str, Any]:
    """Execute the complete Phase 2 profiling suite on an observations dataset."""
    return {
        "overview": profile_dataset_overview(observations_df),
        "missing": profile_missing_values(observations_df),
        "duplicates": profile_duplicates(observations_df),
        "distributions": profile_metric_distributions(observations_df),
        "coverage": profile_coverage_matrix(observations_df, companies, periods, metrics),
        "provenance": profile_provenance_completeness(observations_df, sources_df),
        "scopes": profile_scope_consistency(observations_df),
    }
