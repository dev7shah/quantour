"""Reproducible Phase 2 Data Quality Report generator.

Builds `docs/data_quality_report.md` directly from the live DuckDB database,
profiling results, and validation audit findings so metrics never drift out of
sync with code or data.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

import pandas as pd

from quantour.core.database import QuantourDatabase
from quantour.core.profiling import run_full_profile


def _df_to_markdown(df: pd.DataFrame) -> str:
    if df.empty:
        return "_None._"
    cols = list(df.columns)
    header = "| " + " | ".join(str(c) for c in cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    rows = []
    for _, row in df.iterrows():
        cells = []
        for c in cols:
            val = row[c]
            if val is None or (isinstance(val, float) and pd.isna(val)):
                cells.append("`NULL`")
            else:
                cells.append(str(val).replace("|", "\\|").replace("\n", " "))
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join([header, sep, *rows])


def _default_industry_header_and_notes(industry_id: str | None) -> tuple[str, str, list[str]]:
    if (industry_id or "telecom").lower() == "banking":
        return (
            "Quantour Phase 9 — Banking Data Quality & Profiling Report",
            "Indian Private Sector Banking (`hdfc`, `icici`, `axis`) + RBI SCB Context (`rbi`) across `2025-Q2`–`2026-Q3`",
            [
                "1. **Standalone vs. Consolidated Scope Isolation:** Never mix `banking_standalone` (bank entity Indian GAAP) with `banking_consolidated` (includes insurance, AMC, broking, and NBFC subsidiaries) or `banking_rbi_system` (system-wide SCB totals).",
                "2. **Gross vs. Net Advances Distinction:** Balance sheet statutory filings (`NSE XBRL Advances`, `ICICI Summary Balance Sheet`, `Axis PR`) report **Net Advances**, whereas HDFC Bank press releases headline **Gross Advances** separately from Abridged Balance Sheet **Net Advances**.",
                "3. **Annualised vs. Non-Annualised Ratios:** In NSE XBRL `ReturnOnAssets`, HDFC Bank tags non-annualised quarterly ROA (`~0.45%–0.49%`) whereas ICICI Bank and Axis Bank tag annualised ROA (`~1.23%–2.49%`). Analytical views harmonize on annualised ratios and block incompatible comparisons.",
                "4. **SEBI Reg 33 Balance Sheet Cadence & Hybrid Structured+PDF Extraction:** NSE Integrated Filing XBRL provides 100% structured P&L, GNPA/NNPA, and Total Assets across all 6 quarters, plus half-yearly (`Sep`, `Mar`) Deposits/Advances, while Q1/Q3 Deposits/Advances and bank-reported NIM/CASA/CRAR ratios fall back cleanly to official bank disclosures.",
                "5. **RBI System Benchmarks vs. Covered Peers:** `rbi` system-wide Scheduled Commercial Bank metrics (from official RBI WSS `.XLSX` and Financial Stability Report / Trend & Progress) serve as macro reference only and are never summed with covered private banks or mislabeled as peer totals.",
            ],
        )
    return (
        "Quantour Phase 2 — Data Quality & Profiling Report",
        "Indian Telecommunications (`jio`, `airtel`, `vi`, `trai`) across `2025-Q2`–`2026-Q3`",
        [
            "1. **Company Perimeter Differences:** Never compare `airtel_consolidated_group` (global India + Africa + Indus Towers) directly against `india_operator_reported` (`india_mobile` / `vi` `consolidated_india` / `jio` `rjil_standalone`), or `jpl_digital_consolidated` against pure-play telecom EBITDA without accounting for digital platform revenue.",
            "2. **Ind AS 116 Lease Accounting:** Vodafone Idea reports both post-Ind AS 116 EBITDA (`india_operator_reported`) and Cash EBITDA excluding lease rentals (`pre_indas116_cash`). Mixing these scopes understates/overstates EBITDA margin by ~20 percentage points.",
            "3. **TRAI Structural Break (`2025-Q4`):** Bharti Airtel's Dec 2025 TRAI wireless subscriber base reflects M2M cellular connection consolidation (`+71.72M` QoQ); quarantined for analyst adjustment prior to QoQ share modeling.",
            "4. **TRAI Q2 FY27 Pending QPIR (`2026-Q3`):** Sep 2026 subscriber shares are derived from `PR No. 140/2026` Annexures II+V+VI and remain quarantined until TRAI releases the official Q2 FY27 Performance Indicators Report.",
            "5. **Small Sample Horizon (`n = 6` quarters):** Only 5 QoQ transitions and 2 YoY comparisons (`2026-Q2`, `2026-Q3`) exist in Phase 1 data; statistical correlations must be treated as descriptive, not causal.",
        ],
    )


def generate_data_quality_report(
    db_path: str | Path,
    output_path: str | Path,
    *,
    companies: Sequence[str],
    periods: Sequence[str],
    metrics: Sequence[str],
    industry_id: str | None = None,
) -> Path:
    """Query `db_path`, profile observations, and write an industry-scoped Data Quality Report."""
    active_ind = industry_id or (
        "banking" if any(c in {"hdfc", "icici", "axis", "rbi"} for c in companies) else "telecom"
    )
    with QuantourDatabase(db_path, read_only=True) as db:
        obs_df = db.query_df(
            "SELECT * FROM observations WHERE industry_id = ? ORDER BY company_id, period_id, metric_id",
            [active_ind],
        )
        sources_df = db.query_df(
            "SELECT * FROM sources WHERE industry_id = ? ORDER BY source_id",
            [active_ind],
        )
        issues_df = db.query_df(
            "SELECT severity, category, rule_id, entity_ref, message FROM validation_issues WHERE industry_id = ? ORDER BY issue_seq",
            [active_ind],
        )

    profile = run_full_profile(
        obs_df,
        sources_df,
        companies=companies,
        periods=periods,
        metrics=metrics,
    )

    total_obs = len(obs_df)
    status_counts = obs_df["validation_status"].value_counts().to_dict() if not obs_df.empty else {}
    valid_cnt = int(status_counts.get("valid", 0))
    quarantined_cnt = int(status_counts.get("quarantined", 0))
    missing_cnt = int(status_counts.get("missing", 0))
    needs_review_cnt = int((obs_df["review_status"] == "needs_review").sum())
    error_cnt = int((issues_df["severity"] == "ERROR").sum()) if not issues_df.empty else 0
    warning_cnt = int((issues_df["severity"] == "WARNING").sum()) if not issues_df.empty else 0
    info_cnt = int((issues_df["severity"] == "INFO").sum()) if not issues_df.empty else 0

    missing_breakdown = profile["missing"]["value_state_breakdown"]
    completeness_df = profile["coverage"]["by_company_metric"]
    prov_df = profile["provenance"]["summary"]
    dist_df = profile["distributions"]
    scope_df = profile["scopes"]
    collisions_df = profile["duplicates"]["canonical_key_collisions"]

    quarantined_df = obs_df[obs_df["validation_status"] == "quarantined"][
        [
            "company_id",
            "period_id",
            "metric_id",
            "reporting_scope",
            "canonical_value",
            "source_id",
            "review_status",
            "review_reason",
        ]
    ]
    missing_df = obs_df[obs_df["validation_status"] == "missing"][
        [
            "company_id",
            "period_id",
            "metric_id",
            "reporting_scope",
            "null_reason_type",
            "review_reason",
        ]
    ]
    rule_summary_df = (
        issues_df.groupby(["severity", "category", "rule_id"], as_index=False)
        .size()
        .rename(columns={"size": "count"})
        .sort_values(["severity", "rule_id"])
        if not issues_df.empty
        else pd.DataFrame(columns=["severity", "category", "rule_id", "count"])
    )

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    report_title, scope_subtitle, limitation_bullets = _default_industry_header_and_notes(active_ind)
    quarantined_csv_path = f"data/processed/{active_ind}_quarantined_observations.csv"
    lines = [
        f"# {report_title}",
        "",
        f"**Generated:** {generated_at}  ",
        f"**Database:** `{Path(db_path).as_posix()}`  ",
        f"**Industry Scope:** {scope_subtitle}",
        "",
        "---",
        "",
        "## 1. Executive Summary Counts",
        "",
        "| Category | Count | Share of Total | Definition |",
        "| :--- | ---: | ---: | :--- |",
        f"| **Total Observations Stored** | {total_obs} | 100.0% | All valid, quarantined, and explicit missing rows in `observations` |",
        f"| **Valid Observations (`validation_status='valid'`)** | {valid_cnt} | {valid_cnt / max(total_obs, 1) * 100:.1f}% | Clean, verified, provenance-complete numeric values in `v_valid_observations` |",
        f"| **Quarantined / Unresolved (`validation_status='quarantined'`)** | {quarantined_cnt} | {quarantined_cnt / max(total_obs, 1) * 100:.1f}% | Flagged `needs_review` anomalies or superseded conflicting filings in `v_quarantined_observations` |",
        f"| **Missing / N/A (`validation_status='missing'`)** | {missing_cnt} | {missing_cnt / max(total_obs, 1) * 100:.1f}% | Preserved SQL `NULL` disclosures in `v_missing_observations` |",
        f"| **Unverified / Review-Flagged (`review_status='needs_review'`)** | {needs_review_cnt} | {needs_review_cnt / max(total_obs, 1) * 100:.1f}% | Structural breaks or multi-annexure sums awaiting analyst confirmation |",
        f"| **Schema / FK / Range Validation Errors (`ERROR`)** | {error_cnt} | — | Critical integrity failures |",
        f"| **Validation Warnings (`WARNING`)** | {warning_cnt} | — | Quarantined review flags & resolved cross-filing restatements |",
        f"| **Informational Audit Notices (`INFO`)** | {info_cnt} | — | Explicit missing disclosures & multi-scope guard alerts |",
        "",
        "---",
        "",
        "## 2. Value State Breakdown (Zero vs. Unknown vs. Not Applicable)",
        "",
        _df_to_markdown(missing_breakdown),
        "",
        "---",
        "",
        "## 3. Completeness by Company & Metric (Non-Null Quarters / 6 Expected)",
        "",
        _df_to_markdown(completeness_df),
        "",
        "---",
        "",
        "## 4. Source Lineage & Provenance Completeness (Non-Null Observations)",
        "",
        _df_to_markdown(prov_df),
        "",
        "---",
        "",
        "## 5. Duplicate Records & Cross-Document Conflicts",
        "",
        f"- **Observation IDs repeated during extraction:** `{issues_df.loc[issues_df['rule_id'] == 'VAL_DUPLICATE_ID', 'entity_ref'].nunique()}`",
        f"- **Multi-source canonical key collisions `(company, period, metric, scope)`:** `{len(collisions_df)}`",
        "",
        _df_to_markdown(collisions_df),
        "",
        "---",
        "",
        "## 6. Quarantined & Unresolved Observations (`v_quarantined_observations`)",
        "",
        f"These rows remain auditable in `observations` and `{quarantined_csv_path}`, but are excluded from `v_valid_observations` and default EDA comparisons unless explicitly requested:",
        "",
        _df_to_markdown(quarantined_df),
        "",
        "---",
        "",
        "## 7. Explicit Missing & Structurally N/A Disclosures (`v_missing_observations`)",
        "",
        _df_to_markdown(missing_df),
        "",
        "---",
        "",
        "## 8. Scope Consistency & Comparability Limitations",
        "",
        *limitation_bullets,
        "",
        "### Active Metric × Scope Matrix",
        "",
        _df_to_markdown(scope_df),
        "",
        "### Scope-Isolated Descriptive Distributions",
        "",
        _df_to_markdown(dist_df),
        "",
        "---",
        "",
        "## 9. Validation Rule Summary",
        "",
        _df_to_markdown(rule_summary_df),
        "",
    ]

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
