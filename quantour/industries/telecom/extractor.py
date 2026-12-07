"""Telecom industry adapter and PDF-to-observation extraction pipeline.

Design principles demonstrated here:
1. Automated extraction uses staged page text & tables (`data/staging/telecom/`)
   rather than re-opening raw PDFs, guaranteeing deterministic page provenance.
2. When automated parsing encounters non-extractable formats (e.g., Airtel's
   rasterized Q3 FY26 India Mobile tables, Jio's slide bar charts, or Vi's
   mixed-unit narrative MD&A Capex), observations come from an audited manual
   staging CSV (`data/staging/telecom_manual_verified.csv`) carrying page-level
   evidence snippets.
3. Missing disclosures remain explicit SQL NULLs (`canonical_value=None`,
   `review_status="missing"`).
4. Multi-annexure or structurally broken series (such as TRAI's Dec 2025 M2M
   reclassification or Sep 2026 FWA combination) are flagged `needs_review`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Callable, Iterable, Sequence

import pandas as pd

from quantour.core.models import (
    CompanySpec,
    DownloadRecord,
    IndustrySpec,
    MetricSpec,
    ObservationRecord,
    PeriodSpec,
    SourceSpec,
    StagedPage,
)
from quantour.core.normalization import (
    build_observation_id,
    classify_value_state,
    normalize_value_with_metadata,
    parse_numeric_string,
)
from quantour.industries.telecom.metrics import (
    get_company_specs,
    get_industry_spec,
    get_metric_specs,
    get_period_specs,
    get_scope_groups,
    get_telecom_aliases,
)
from quantour.industries.telecom.sources import get_telecom_sources

logger = logging.getLogger(__name__)

DEFAULT_MANUAL_CSV = Path("data/staging/telecom_manual_verified.csv")

PERIOD_TO_AIRTEL_TAG = {
    "2025-Q2": "Jun-25",
    "2025-Q3": "Sep-25",
    "2025-Q4": "Dec-25",
    "2026-Q1": "Mar-26",
    "2026-Q2": "Jun-26",
    "2026-Q3": "Sep-26",
}

PERIOD_TO_VI_TAG = {
    "2025-Q2": "Q1FY26",
    "2025-Q3": "Q2FY26",
    "2025-Q4": "Q3FY26",
    "2026-Q1": "Q4FY26",
    "2026-Q2": "Q1FY27",
    "2026-Q3": "Q2FY27",
}


def load_staged_pages(staging_json_path: Path) -> list[StagedPage]:
    """Load extracted per-page JSON from `data/staging/`."""
    payload = json.loads(staging_json_path.read_text(encoding="utf-8"))
    return [StagedPage(**page_dict) for page_dict in payload.get("pages", [])]


def _clean_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _make_obs(
    *,
    company_id: str,
    period_id: str,
    metric_id: str,
    source_id: str,
    raw_value: str | None,
    raw_unit: str | None,
    canonical_unit: str,
    reporting_scope: str,
    scope_group: str,
    accounting_standard: str,
    extraction_method: str,
    source_page_number: int | None,
    evidence_snippet: str | None,
    confidence_score: float,
    review_status: str,
    review_reason: str = "",
) -> ObservationRecord:
    numeric, null_reason = classify_value_state(raw_value)
    canonical, factor, t_note = normalize_value_with_metadata(numeric, raw_unit, canonical_unit)
    return ObservationRecord(
        observation_id=build_observation_id(
            company_id, period_id, metric_id, reporting_scope, source_id
        ),
        industry_id="telecom",
        company_id=company_id,
        period_id=period_id,
        metric_id=metric_id,
        source_id=source_id,
        raw_value=raw_value,
        raw_unit=raw_unit,
        canonical_value=canonical,
        canonical_unit=canonical_unit,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        accounting_standard=accounting_standard,
        extraction_method=extraction_method,
        source_page_number=source_page_number,
        evidence_snippet=evidence_snippet,
        confidence_score=confidence_score,
        review_status=review_status,
        review_reason=review_reason,
        ingested_at=datetime.now(timezone.utc),
        null_reason_type=null_reason,
        transformation_factor=factor,
        transformation_note=t_note,
        validation_status="pending",
    )


def _extract_numeric_tokens_after_label(
    lines: Sequence[str],
    label_matcher: Callable[[str], bool],
    expected_count: int,
    *,
    skip_tokens: set[str] | None = None,
) -> tuple[list[str], str] | None:
    """Locate a metric label in `lines` and collect the next `expected_count` numeric cells."""
    skips = {s.lower() for s in (skip_tokens or set())}
    for idx, line in enumerate(lines):
        if not label_matcher(line):
            continue
        collected: list[str] = []
        cursor = idx + 1
        while cursor < len(lines) and len(collected) < expected_count:
            candidate = lines[cursor]
            if candidate.lower() in skips:
                cursor += 1
                continue
            if re.fullmatch(r"[\(\)0-9,.\-+%]+", candidate):
                collected.append(candidate)
                cursor += 1
            else:
                break
        if len(collected) == expected_count:
            snippet = f"{line}: {' | '.join(collected)}"
            return collected, snippet
    return None


# ---------------------------------------------------------------------------
# 1. Bharti Airtel Automated Extractor
# ---------------------------------------------------------------------------

def _extract_airtel_ir_pack(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    observations: list[ObservationRecord] = []
    q_tag = PERIOD_TO_AIRTEL_TAG[source.period_id]

    # A. Section 1: Consolidated Performance at a Glance
    for pg in pages:
        lower = pg.text.lower()
        if "section 1" in lower and "performance at a glance" in lower and "consolidated" in lower:
            lines = _clean_lines(pg.text)
            if q_tag not in lines:
                continue
            # Section 1 has 8 columns: 3 full-year columns + 5 quarterly columns; target quarter is last (index 7).
            col_idx = 7
            specs = [
                ("revenue", lambda s: s.lower() == "total revenues", "INR_MILLION", "Rs Mn"),
                ("ebitda", lambda s: s.lower() == "ebitda", "INR_MILLION", "Rs Mn"),
                ("ebitda_margin", lambda s: s.lower() == "ebitda margin", "PERCENT", "%"),
                ("capex", lambda s: s.lower() == "capex", "INR_MILLION", "Rs Mn"),
                ("subscribers", lambda s: s.lower() == "total customer base", "THOUSAND_SUBSCRIBERS", "000’s"),
            ]
            for metric_id, matcher, raw_unit, unit_lbl in specs:
                res = _extract_numeric_tokens_after_label(
                    lines, matcher, 8, skip_tokens={"Rs Mn", "000’s", "000's", "%"}
                )
                if res:
                    vals, snippet = res
                    observations.append(
                        _make_obs(
                            company_id="airtel",
                            period_id=source.period_id,
                            metric_id=metric_id,
                            source_id=source.source_id,
                            raw_value=vals[col_idx],
                            raw_unit=raw_unit,
                            canonical_unit=metric_units[metric_id],
                            reporting_scope="consolidated_group",
                            scope_group="airtel_consolidated_group",
                            accounting_standard="Ind AS 116",
                            extraction_method="automated_pdf_text",
                            source_page_number=pg.page_number,
                            evidence_snippet=f"Section 1 Consolidated ({q_tag}): {snippet}",
                            confidence_score=0.95,
                            review_status="verified",
                        )
                    )
            break

    # B. Section 9.2: Mobile Services India Financials (5 quarterly columns; target is index 0)
    for pg in pages:
        lower = pg.text.lower()
        if "mobile services india" in lower and "operating free cash flow" in lower and q_tag.lower() in lower:
            lines = _clean_lines(pg.text)
            # Scope to the Mobile Services India block before Homes Services starts.
            stop_idx = next(
                (i for i, l in enumerate(lines) if l.lower().startswith("homes services")),
                len(lines),
            )
            sub_lines = lines[:stop_idx]
            specs = [
                ("revenue", lambda s: s.lower() == "total revenues", "INR_MILLION"),
                ("ebitda", lambda s: s.lower() == "ebitda", "INR_MILLION"),
                ("ebitda_margin", lambda s: s.lower() == "ebitda / total revenues", "PERCENT"),
                ("capex", lambda s: s.lower() == "capex", "INR_MILLION"),
            ]
            for metric_id, matcher, raw_unit in specs:
                res = _extract_numeric_tokens_after_label(sub_lines, matcher, 5)
                if res:
                    vals, snippet = res
                    observations.append(
                        _make_obs(
                            company_id="airtel",
                            period_id=source.period_id,
                            metric_id=metric_id,
                            source_id=source.source_id,
                            raw_value=vals[0],
                            raw_unit=raw_unit,
                            canonical_unit=metric_units[metric_id],
                            reporting_scope="india_mobile",
                            scope_group="india_operator_reported",
                            accounting_standard="Ind AS 116",
                            extraction_method="automated_pdf_text",
                            source_page_number=pg.page_number,
                            evidence_snippet=f"9.2 Mobile Services India ({q_tag}): {snippet}",
                            confidence_score=0.95,
                            review_status="verified",
                        )
                    )
            break

    # C. Section 9.4: Operational Performance - India (5 quarterly columns; target is index 0)
    for pg in pages:
        lower = pg.text.lower()
        if (
            re.search(r"\b9\.4\s+operational performance\s*[–-]\s*india\b", lower)
            and "average revenue per user (arpu)" in lower
        ):
            lines = _clean_lines(pg.text)
            sub_res = _extract_numeric_tokens_after_label(
                lines, lambda s: s.lower() == "customer base", 5, skip_tokens={"000's", "000’s"}
            )
            if sub_res:
                vals, snippet = sub_res
                observations.append(
                    _make_obs(
                        company_id="airtel",
                        period_id=source.period_id,
                        metric_id="subscribers",
                        source_id=source.source_id,
                        raw_value=vals[0],
                        raw_unit="THOUSAND_SUBSCRIBERS",
                        canonical_unit=metric_units["subscribers"],
                        reporting_scope="india_mobile",
                        scope_group="india_operator_reported",
                        accounting_standard="Operational KPI",
                        extraction_method="automated_pdf_text",
                        source_page_number=pg.page_number,
                        evidence_snippet=f"9.4 Mobile Services India ({q_tag}): {snippet}",
                        confidence_score=0.95,
                        review_status="verified",
                    )
                )

            arpu_res = _extract_numeric_tokens_after_label(
                lines, lambda s: s.lower() == "average revenue per user (arpu)", 5, skip_tokens={"Rs"}
            )
            if arpu_res:
                vals, snippet = arpu_res
                observations.append(
                    _make_obs(
                        company_id="airtel",
                        period_id=source.period_id,
                        metric_id="arpu",
                        source_id=source.source_id,
                        raw_value=vals[0],
                        raw_unit="INR_PER_USER_MONTH",
                        canonical_unit=metric_units["arpu"],
                        reporting_scope="india_mobile",
                        scope_group="india_operator_reported",
                        accounting_standard="Operational KPI",
                        extraction_method="automated_pdf_text",
                        source_page_number=pg.page_number,
                        evidence_snippet=f"9.4 Mobile Services India ({q_tag}): {snippet}",
                        confidence_score=0.95,
                        review_status="verified",
                    )
                )
            break

    return observations


# ---------------------------------------------------------------------------
# 2. Reliance Jio / Jio Platforms Automated Extractor (RIL Media Releases)
# ---------------------------------------------------------------------------

def _extract_ril_jpl_release(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    observations: list[ObservationRecord] = []

    # Financial Results table on "CONSOLIDATED JIO PLATFORMS LIMITED" page.
    for pg in pages[:8]:
        if "consolidated jio platforms limited" not in pg.text.lower():
            continue
        # Merge broken multi-line labels like "Revenue from\nOperations" for matching.
        raw_lines = _clean_lines(pg.text)
        joined_text = "\n".join(raw_lines)

        patterns = [
            ("revenue", r"Revenue from\s+Operations\s*\n\s*([\d,]+)", "INR_CRORE", "JPL Revenue from Operations"),
            ("ebitda", r"\bEBITDA\s*\n\s*([\d,]+)", "INR_CRORE", "JPL EBITDA"),
            ("ebitda_margin", r"EBITDA Margin\s*\(%\)\*?\s*\n\s*([\d.]+)", "PERCENT", "JPL EBITDA Margin (%)"),
        ]
        for metric_id, pattern, raw_unit, desc in patterns:
            m = re.search(pattern, joined_text, flags=re.I)
            if m:
                val = m.group(1)
                observations.append(
                    _make_obs(
                        company_id="jio",
                        period_id=source.period_id,
                        metric_id=metric_id,
                        source_id=source.source_id,
                        raw_value=val,
                        raw_unit=raw_unit,
                        canonical_unit=metric_units[metric_id],
                        reporting_scope="digital_services_jpl",
                        scope_group="jpl_digital_consolidated",
                        accounting_standard="Ind AS 116",
                        extraction_method="automated_pdf_text",
                        source_page_number=pg.page_number,
                        evidence_snippet=f"CONSOLIDATED JPL Financial Results: {desc} = {val}",
                        confidence_score=0.95,
                        review_status="verified",
                    )
                )

    # Operational Update table on the adjacent page ("Customer Base" & "ARPU").
    for pg in pages[:8]:
        lower = pg.text.lower()
        if "operational update" not in lower or ("arpu" not in lower):
            continue
        if "jio" not in lower and "5g" not in lower and "subscribers" not in lower and "customer engagement" not in lower:
            continue
        raw_lines = _clean_lines(pg.text)
        joined_text = "\n".join(raw_lines)

        m_sub = re.search(
            r"Customer\s+Base\s*\n\s*Million\s*\n\s*([\d,.]+)", joined_text, flags=re.I
        )
        if m_sub:
            val = m_sub.group(1)
            observations.append(
                _make_obs(
                    company_id="jio",
                    period_id=source.period_id,
                    metric_id="subscribers",
                    source_id=source.source_id,
                    raw_value=val,
                    raw_unit="MILLION_SUBSCRIBERS",
                    canonical_unit=metric_units["subscribers"],
                    reporting_scope="digital_services_jpl",
                    scope_group="jpl_digital_consolidated",
                    accounting_standard="Operational KPI",
                    extraction_method="automated_pdf_text",
                    source_page_number=pg.page_number,
                    evidence_snippet=f"JPL B. Operational Update: Customer Base (Million) = {val}",
                    confidence_score=0.95,
                    review_status="verified",
                )
            )

        m_arpu = re.search(
            r"(?:Monthly\s+)?ARPU\s*\n\s*(?:₹\s*per subscriber\s*\n\s*per month|₹)\s*\n\s*([\d,.]+)",
            joined_text,
            flags=re.I,
        )
        if m_arpu:
            val = m_arpu.group(1)
            observations.append(
                _make_obs(
                    company_id="jio",
                    period_id=source.period_id,
                    metric_id="arpu",
                    source_id=source.source_id,
                    raw_value=val,
                    raw_unit="INR_PER_USER_MONTH",
                    canonical_unit=metric_units["arpu"],
                    reporting_scope="digital_services_jpl",
                    scope_group="jpl_digital_consolidated",
                    accounting_standard="Operational KPI",
                    extraction_method="automated_pdf_text",
                    source_page_number=pg.page_number,
                    evidence_snippet=f"JPL B. Operational Update: ARPU (Rs/month) = {val}",
                    confidence_score=0.95,
                    review_status="verified",
                )
            )
        break

    return observations


# ---------------------------------------------------------------------------
# 3. Vodafone Idea Automated Extractor
# ---------------------------------------------------------------------------

def _extract_vi_for_period(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
    target_period_id: str,
    *,
    confidence: float = 0.95,
    review_status: str = "verified",
    review_reason: str = "",
) -> list[ObservationRecord]:
    """Extract Vi P&L and KPI metrics for `target_period_id` from a Vi Quarterly Report."""
    observations: list[ObservationRecord] = []
    vi_tag = PERIOD_TO_VI_TAG[target_period_id]

    # A. Profit & Loss Account
    for pg in pages:
        lower = pg.text.lower()
        if "profit & loss account" not in lower and "profit and loss account" not in lower:
            continue
        lines = _clean_lines(pg.text)
        # Identify the 5 quarter column headers.
        q_cols = [l for l in lines if re.fullmatch(r"Q[1-4]FY2[5-8]", l)]
        if len(q_cols) < 5 or vi_tag not in q_cols[:5]:
            continue
        col_idx = q_cols[:5].index(vi_tag)
        is_million = "(rs mn)" in lower or "rs mn" in lower[:300]
        money_unit = "INR_MILLION" if is_million else "INR_CRORE"

        pnl_specs = [
            ("revenue", lambda s: s.lower() == "revenue from operations", money_unit, "consolidated_india", "india_operator_reported", "Ind AS 116"),
            ("ebitda", lambda s: s.lower() == "ebitda", money_unit, "consolidated_india", "india_operator_reported", "Ind AS 116"),
            ("ebitda_margin", lambda s: s.lower() == "ebitda margin", "PERCENT", "consolidated_india", "india_operator_reported", "Ind AS 116"),
            ("ebitda", lambda s: s.lower().startswith("cash ebitda (pre-indas"), money_unit, "cash_ebitda_pre_indas116", "pre_indas116_cash", "Pre-Ind AS 116"),
            ("ebitda_margin", lambda s: s.lower().startswith("cash ebitda margin"), "PERCENT", "cash_ebitda_pre_indas116", "pre_indas116_cash", "Pre-Ind AS 116"),
        ]
        for metric_id, matcher, raw_unit, scope, scope_grp, std in pnl_specs:
            res = _extract_numeric_tokens_after_label(lines, matcher, 5)
            if res:
                vals, snippet = res
                observations.append(
                    _make_obs(
                        company_id="vi",
                        period_id=target_period_id,
                        metric_id=metric_id,
                        source_id=source.source_id,
                        raw_value=vals[col_idx],
                        raw_unit=raw_unit,
                        canonical_unit=metric_units[metric_id],
                        reporting_scope=scope,
                        scope_group=scope_grp,
                        accounting_standard=std,
                        extraction_method="automated_pdf_text",
                        source_page_number=pg.page_number,
                        evidence_snippet=f"Vi P&L ({vi_tag}, {raw_unit}): {snippet}",
                        confidence_score=confidence,
                        review_status=review_status,
                        review_reason=review_reason,
                    )
                )
        break

    # B. Key Performance Indicators (Subscribers & Customer ARPU)
    for pg in pages:
        lower = pg.text.lower()
        if "key performance indicators" not in lower or "customer arpu" not in lower:
            continue
        lines = _clean_lines(pg.text)
        q_cols = [l for l in lines if re.fullmatch(r"Q[1-4]FY2[5-8]", l)]
        if len(q_cols) < 5 or vi_tag not in q_cols[:5]:
            continue
        col_idx = q_cols[:5].index(vi_tag)

        kpi_specs = [
            ("subscribers", lambda s: s.lower() == "subscriber base (eop)", "MILLION_SUBSCRIBERS", {"mn"}),
            ("arpu", lambda s: s.lower().startswith("customer arpu (excluding m2m)"), "INR_PER_USER_MONTH", {"INR"}),
        ]
        for metric_id, matcher, raw_unit, skips in kpi_specs:
            res = _extract_numeric_tokens_after_label(lines, matcher, 5, skip_tokens=skips)
            if res:
                vals, snippet = res
                observations.append(
                    _make_obs(
                        company_id="vi",
                        period_id=target_period_id,
                        metric_id=metric_id,
                        source_id=source.source_id,
                        raw_value=vals[col_idx],
                        raw_unit=raw_unit,
                        canonical_unit=metric_units[metric_id],
                        reporting_scope="consolidated_india",
                        scope_group="india_operator_reported",
                        accounting_standard="Operational KPI",
                        extraction_method="automated_pdf_text",
                        source_page_number=pg.page_number,
                        evidence_snippet=f"Vi KPI ({vi_tag}): {snippet}",
                        confidence_score=confidence,
                        review_status=review_status,
                        review_reason=review_reason,
                    )
                )
        break

    return observations


def _extract_vi_quarterly_report(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    results = _extract_vi_for_period(source, pages, metric_units, source.period_id)

    # Note: Vi's Q4 FY26 Quarterly Report (2026-Q1) carries pre-Ind AS 116 Cash EBITDA
    # for Q1FY26 (2025-Q2) and Cash EBITDA Margin % for Q1FY26..Q3FY26 in its P&L table
    # (which earlier reports did not print as a margin row), and Q2 FY27 QR (2026-Q3)
    # backfills Q1FY27 (2026-Q2) where no standalone Q1FY27 QR PDF was statically hosted.
    if source.period_id == "2026-Q1":
        for hist_period in ("2025-Q2", "2025-Q3", "2025-Q4"):
            hist_obs = _extract_vi_for_period(source, pages, metric_units, hist_period)
            for o in hist_obs:
                if o.reporting_scope != "cash_ebitda_pre_indas116":
                    continue
                if hist_period == "2025-Q2" or o.metric_id == "ebitda_margin":
                    results.append(o)
    elif source.period_id == "2026-Q3":
        results.extend(
            _extract_vi_for_period(
                source,
                pages,
                metric_units,
                "2026-Q2",
                confidence=0.92,
                review_status="verified",
                review_reason="Cross-populated from Q2 FY27 Quarterly Report 5-quarter comparison column (Q1FY27)",
            )
        )
        # Also extract comparative Q3FY26 (2025-Q4) consolidated_india EBITDA & margin
        # to surface Vi's 2 Cr restatement (4,816 Cr in Q3FY26 QR -> 4,818 Cr in Q2FY27 QR).
        restated_q3 = _extract_vi_for_period(
            source,
            pages,
            metric_units,
            "2025-Q4",
            confidence=0.95,
            review_status="verified",
            review_reason="Comparative Q3FY26 figure from Q2 FY27 Quarterly Report (audited comparative)",
        )
        results.extend(
            [
                o
                for o in restated_q3
                if o.reporting_scope == "consolidated_india"
                and o.metric_id in {"ebitda", "ebitda_margin"}
            ]
        )
    return results


# ---------------------------------------------------------------------------
# 4. TRAI Regulator Automated Extractor
# ---------------------------------------------------------------------------

def _extract_trai_qpir(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Read national, mobile-only and rural subscriber tables without mixing their denominators."""
    observations: list[ObservationRecord] = []
    operators = (
        ("jio", r"Reliance\s+Jio(?:\s+Infocomm?\s+Ltd\.?)?"),
        ("airtel", r"\*?Bharti\s+Airtel(?:\s+Ltd\.?)?"),
        ("vi", r"Vodafone\s+Idea\s+Ltd\.?"),
    )
    tables = (
        ("1.11", "growth in wireless subscriber base", "trai_wireless_total", "trai_regulatory_wireless",
         "Mobile + FWA"),
        ("1.17", "rural wireless subscriber base", "trai_rural_wireless", "trai_regulatory_rural_wireless",
         "Rural Mobile + FWA"),
        ("1.19", "growth in wireless (mobile) subscriber base", "trai_mobile_only", "trai_regulatory_mobile",
         "Mobile only"),
    )
    count = r"([\d,.]+)"
    percent = r"([\d.]+%)"
    signed_number = r"[-+\d,.]+"
    for table, title, scope, scope_group, perimeter in tables:
        caption = f"table {table}: {title}"
        for page in pages[:60]:
            text = " ".join(page.text.casefold().split())
            if caption not in text:
                continue
            joined = "\n".join(_clean_lines(page.text))
            # Growth tables show prior/current, additions, growth and prior/current share.
            # The rural table shows national total, rural total, rural mix and rural share.
            rural = table == "1.17"
            columns = (count, count, percent, percent) if rural else (
                count, count, signed_number, f"{signed_number}%", percent, percent,
            )
            before_table = len(observations)
            for company_id, operator in operators:
                row = re.search(
                    rf"^{operator}\s*\n\s*" + r"\s*\n\s*".join(columns) + r"\s*(?=\n|$)",
                    joined,
                    flags=re.I | re.M,
                )
                if not row:
                    continue
                values = [("subscribers", row[2]), ("market_share", row[4])]
                if rural:
                    values.append(("rural_wireless_mix", row[3]))
                break_period = company_id == "airtel" and source.period_id == "2025-Q4"
                reason = (
                    "Structural break in Dec 2025: TRAI marked *Bharti Airtel (+71.72M) after M2M cellular connections consolidation."
                    if break_period else ""
                )
                for metric, raw in values:
                    raw_unit = "MILLION_SUBSCRIBERS" if metric == "subscribers" else "PERCENT"
                    if table == "1.11" and metric == "subscribers":
                        evidence = f"TRAI Table 1.11 ({company_id}): Curr Sub={row[2]} Mn, Market Share={row[4]}"
                    elif table == "1.11":
                        evidence = f"TRAI Table 1.11 ({company_id}): Market Share={raw}"
                    else:
                        evidence = f"TRAI Table {table} ({company_id}, {perimeter}): {metric}={raw}"
                    observations.append(_make_obs(
                        company_id=company_id,
                        period_id=source.period_id,
                        metric_id=metric,
                        source_id=source.source_id,
                        raw_value=raw,
                        raw_unit=raw_unit,
                        canonical_unit=metric_units[metric],
                        reporting_scope=scope,
                        scope_group=scope_group,
                        accounting_standard=f"TRAI Regulatory ({perimeter})",
                        extraction_method="automated_pdf_text",
                        source_page_number=page.page_number,
                        evidence_snippet=evidence,
                        confidence_score=0.80 if break_period else 0.96,
                        review_status="needs_review" if break_period else "verified",
                        review_reason=reason,
                    ))
            if len(observations) > before_table:
                break
    return observations


def _extract_vi_bse_transcript_capex(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Use the realised quarterly spend in Vi's exchange-filed CFO remarks."""
    for page in pages:
        text = " ".join(page.text.split())
        match = re.search(r"capex investment for the quarter was Rs\.\s*([\d,.]+)\s+Crore", text, re.I)
        if match:
            return [_make_obs(
                company_id="vi", period_id=source.period_id, metric_id="capex",
                source_id=source.source_id, raw_value=match[1], raw_unit="INR_CRORE",
                canonical_unit=metric_units["capex"], reporting_scope="consolidated_india",
                scope_group="india_operator_reported", accounting_standard="Ind AS 116",
                extraction_method="automated_pdf_text", source_page_number=page.page_number,
                evidence_snippet=match[0], confidence_score=0.96, review_status="verified",
            )]
    return []


def _extract_trai_pr140(
    source: SourceSpec,
    pages: list[StagedPage],
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Extract Sep 2026 wireless subscribers & market share from TRAI PR No. 140/2026."""
    observations: list[ObservationRecord] = []
    page_text = {page.page_number: page.text for page in pages}

    def total_row(page_number: int, width: int) -> list[str]:
        lines = _clean_lines(page_text.get(page_number, ""))
        for i, line in enumerate(lines):
            if line.casefold() == "total":
                cells = lines[i + 1:i + 1 + width]
                # A lost cell shifts the operator columns. Reject the whole row
                # unless all column positions are present, including printed dashes.
                if len(cells) == width and all(
                    re.fullmatch(r"[0-9,]+|[-–—]+|N/A", cell, re.I) for cell in cells
                ):
                    return cells
        return []

    mobile = total_row(20, 15)
    fwa_5g = total_row(24, 6)
    fwa_ubr = total_row(25, 2)

    # Match the national wireless figure specifically. The same paragraph
    # also gives urban and rural totals for the same month.
    national = re.search(
        r"wireless\s*\(mobile\s*\+\s*Fixed\s+Wireless\s+Access\)\s+subscribers"
        r"\s+increased\s+from\s+[\d,.]+\s+million\s+at\s+the\s+end\s+of\s+August\s+2026"
        r"\s+to\s+((?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?)\s+million\s+at\s+the\s+end\s+of\s+September\s+2026",
        page_text.get(6, ""), re.I,
    )
    total_wireless_mn = parse_numeric_string(national[1]) if national else None

    # Only Airtel and Jio appear in the 5G FWA annexure. Only Jio appears in UBR.
    inputs_by_company = {
        "jio": [(20, mobile, 11), (24, fwa_5g, 3), (25, fwa_ubr, 1)],
        "airtel": [(20, mobile, 1), (24, fwa_5g, 1)],
        "vi": [(20, mobile, 5)],
    }
    for company_id, inputs in inputs_by_company.items():
        counts = []
        missing_pages = []
        for number, cells, column in inputs:
            raw = cells[column] if cells else None
            if raw is not None and re.fullmatch(r"\d+|\d{1,3}(?:,\d{3})+", raw):
                counts.append(int(raw.replace(",", "")))
            else:
                missing_pages.append(str(number))

        subs_mn = None if missing_pages else sum(counts) / 1e6
        missing_reason = "Unreadable subscriber input on PDF page(s) " + ", ".join(missing_pages)
        evidence = "PR140 September totals: " + " + ".join(
            f"p.{page} {cells[col]}" for page, cells, col in inputs if cells
        )
        share_pct = None
        if subs_mn is None:
            share_reason = missing_reason
        elif total_wireless_mn is None or total_wireless_mn <= 0:
            share_reason = "Missing or invalid national wireless total on PDF page 6."
        else:
            share_pct = 100 * subs_mn / total_wireless_mn
            share_reason = "Calculated market share pending Q2 FY27 QPIR."
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=source.period_id,
                metric_id="subscribers",
                source_id=source.source_id,
                raw_value=f"{subs_mn:.2f}" if subs_mn is not None else None,
                raw_unit="MILLION_SUBSCRIBERS",
                canonical_unit=metric_units["subscribers"],
                reporting_scope="trai_wireless_total",
                scope_group="trai_regulatory_wireless",
                accounting_standard="TRAI Regulatory (Mobile + FWA)",
                extraction_method="automated_pdf_text",
                source_page_number=20,
                evidence_snippet=evidence,
                confidence_score=0.80 if subs_mn is not None else 0.0,
                review_status="needs_review" if subs_mn is not None else "missing",
                review_reason=missing_reason if missing_pages else "Annexure totals pending Q2 FY27 QPIR.",
            )
        )
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=source.period_id,
                metric_id="market_share",
                source_id=source.source_id,
                raw_value=f"{share_pct:.2f}%" if share_pct is not None else None,
                raw_unit="PERCENT",
                canonical_unit=metric_units["market_share"],
                reporting_scope="trai_wireless_total",
                scope_group="trai_regulatory_wireless",
                accounting_standard="TRAI Regulatory (Mobile + FWA)",
                extraction_method="automated_pdf_text",
                source_page_number=6,
                evidence_snippet=f"{evidence}; p.6 national total {total_wireless_mn} million"
                if share_pct is not None else None,
                confidence_score=0.80 if share_pct is not None else 0.0,
                review_status="needs_review" if share_pct is not None else "missing",
                review_reason=share_reason,
            )
        )

    return observations


# ---------------------------------------------------------------------------
# 5. Manual Verified Staging Loader & Explicit Missing Markers
# ---------------------------------------------------------------------------

def _load_manual_verified_csv(
    csv_path: Path,
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Load audited manually verified observations from `data/staging/`."""
    if not csv_path.exists():
        logger.warning("Manual verified CSV not found at %s", csv_path)
        return []

    df = pd.read_csv(csv_path, dtype=str).fillna("")
    records: list[ObservationRecord] = []
    for _, row in df.iterrows():
        metric_id = row["metric_id"].strip()
        records.append(
            _make_obs(
                company_id=row["company_id"].strip(),
                period_id=row["period_id"].strip(),
                metric_id=metric_id,
                source_id=row["source_id"].strip(),
                raw_value=row["raw_value"].strip() or None,
                raw_unit=row["raw_unit"].strip() or None,
                canonical_unit=metric_units[metric_id],
                reporting_scope=row["reporting_scope"].strip(),
                scope_group=row["scope_group"].strip(),
                accounting_standard=row["accounting_standard"].strip(),
                extraction_method="manual_verified_from_pdf",
                source_page_number=int(row["source_page_number"]) if row["source_page_number"] else None,
                evidence_snippet=row["evidence_snippet"].strip() or None,
                confidence_score=float(row["confidence_score"]),
                review_status=row["review_status"].strip(),
                review_reason=row["review_reason"].strip(),
            )
        )
    return records


def _build_explicit_missing_observations(
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Record explicitly verified non-disclosures and N/A cells as NULL rows."""
    # (company_id, period_id, metric_id, source_id, scope, scope_group, null_reason_type, reason)
    missing_specs: list[tuple[str, str, str, str, str, str, str, str]] = [
        (
            "jio",
            period_id,
            "capex",
            f"ril_media_release_{period_id.lower().replace('-', '_')}",
            "digital_services_jpl",
            "jpl_digital_consolidated",
            "unknown_not_disclosed",
            "Jio Platforms quarterly standalone capex is not broken out in RIL quarterly Media Releases (only RIL Group Capex is reported).",
        )
        for period_id in ("2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3")
    ] + [
        (
            "jio",
            period_id,
            "ebitda_margin",
            "jio_presentation_2026_q3",
            "rjil_standalone",
            "india_operator_reported",
            "unknown_not_disclosed",
            "Slide 16 bar chart prints RJIL EBITDA margin percentage only for Sep-25 (56.1%) and Sep-26 (58.1%); Jun-25 (56.0%) comes from Q1 FY26 presentation.",
        )
        for period_id in ("2025-Q4", "2026-Q1", "2026-Q2")
    ] + [
        (
            "vi",
            "2026-Q2",
            "capex",
            "vi_bse_fin_2026_q2",
            "consolidated_india",
            "india_operator_reported",
            "unknown_not_disclosed",
            "Primary BSE Reg 33 filing omits Capex; Q1 FY27 standalone Quarterly Report PDF is not statically exposed on portal.",
        ),
    ] + [
        (
            "airtel",
            period_id,
            "arpu",
            f"airtel_ir_pack_{period_id.lower().replace('-', '_')}",
            "consolidated_group",
            "airtel_consolidated_group",
            "not_applicable",
            "Structurally N/A: Bharti Airtel does not compute a single multi-currency global consolidated ARPU across India + 14 African markets.",
        )
        for period_id in ("2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3")
    ]

    return [
        ObservationRecord(
            observation_id=build_observation_id(cid, pid, mid, scope, sid),
            industry_id="telecom",
            company_id=cid,
            period_id=pid,
            metric_id=mid,
            source_id=sid,
            raw_value=None,
            raw_unit=None,
            canonical_value=None,
            canonical_unit=metric_units[mid],
            reporting_scope=scope,
            scope_group=scope_grp,
            accounting_standard="Not Applicable" if null_reason == "not_applicable" else "Not Disclosed",
            extraction_method="missing_disclosed_gap",
            source_page_number=None,
            evidence_snippet=None,
            confidence_score=1.0,
            review_status="missing",
            review_reason=reason,
            ingested_at=datetime.now(timezone.utc),
            null_reason_type=null_reason,
            transformation_factor=None,
            transformation_note=null_reason,
            validation_status="missing",
        )
        for cid, pid, mid, sid, scope, scope_grp, null_reason, reason in missing_specs
    ]


def _derive_rjil_margins(manual: list[ObservationRecord], metric_units: dict[str, str]) -> list[ObservationRecord]:
    """Use only same-page, same-quarter RJIL EBITDA and operating revenue."""
    source_id = "jio_presentation_2026_q3"
    rows = {(o.period_id, o.metric_id): o for o in manual if (
        o.source_id == source_id and o.reporting_scope == "rjil_standalone" and o.review_status == "verified"
    )}
    margins = []
    for period in ("2025-Q4", "2026-Q1", "2026-Q2"):
        ebitda, revenue = rows.get((period, "ebitda")), rows.get((period, "revenue"))
        if (
            not ebitda or not revenue or ebitda.canonical_value is None or not revenue.canonical_value
            or ebitda.source_page_number != revenue.source_page_number
        ):
            continue
        margins.append(_make_obs(
            company_id="jio", period_id=period, metric_id="ebitda_margin", source_id=source_id,
            raw_value=f"{100 * ebitda.canonical_value / revenue.canonical_value:.2f}", raw_unit="PERCENT",
            canonical_unit=metric_units["ebitda_margin"], reporting_scope=revenue.reporting_scope,
            scope_group=revenue.scope_group, accounting_standard=revenue.accounting_standard,
            extraction_method="derived_from_reported_metrics", source_page_number=revenue.source_page_number,
            evidence_snippet=(
                f"RJIL EBITDA {ebitda.canonical_value:,.0f} / operating revenue {revenue.canonical_value:,.0f}"
                " (both INR crore) × 100."
            ),
            confidence_score=min(ebitda.confidence_score, revenue.confidence_score),
            review_status="verified", review_reason="Calculated from the two reported figures on the same slide.",
        ))
    return margins


@dataclass
class TelecomAdapter:
    """Modular adapter for the Indian Telecommunications vertical."""

    industry_id: str = "telecom"
    manual_csv_path: Path = DEFAULT_MANUAL_CSV

    def get_industry(self) -> IndustrySpec:
        return get_industry_spec()

    def get_companies(self) -> list[CompanySpec]:
        return get_company_specs()

    def get_periods(self) -> list[PeriodSpec]:
        return get_period_specs()

    def get_metrics(self) -> list[MetricSpec]:
        return get_metric_specs()

    def get_sources(self) -> list[SourceSpec]:
        return get_telecom_sources()

    def get_scope_groups(self) -> dict[str, list[str]]:
        return get_scope_groups()

    def get_primary_analytical_scope_group(self) -> str:
        """Return the primary peer-comparable analytical scope group for Telecom."""
        return "india_operator_reported"

    def get_aliases(self) -> dict[str, dict[str, str]]:
        return get_telecom_aliases()

    def source_rank(self, obs: ObservationRecord) -> tuple[int, str]:
        """Rank later comparative restatements above older preliminary releases."""
        priority_overrides = {
            "trai_qpir_2026_q3": 2,
            "vi_bse_qr_2026_q3": 3,
            "vi_qr_2026_q1": 2,
            "vi_qr_2025_q4": 1,
        }
        return priority_overrides.get(obs.source_id, 1), obs.source_id

    def extract_observations(
        self,
        sources: list[SourceSpec],
        download_records: dict[str, DownloadRecord],
        staging_dir: Path,
    ) -> list[ObservationRecord]:
        """Extract all telecom observations from staged PDFs and manual overrides."""
        metric_units = {m.metric_id: m.canonical_unit for m in self.get_metrics()}
        dispatch: list[tuple[Callable[[SourceSpec], bool], Callable[[SourceSpec, list[StagedPage], dict[str, str]], list[ObservationRecord]]]] = [
            (lambda s: s.source_id.startswith("airtel_ir_pack_"), _extract_airtel_ir_pack),
            (lambda s: s.source_id.startswith("ril_media_release_"), _extract_ril_jpl_release),
            (lambda s: s.source_id.startswith("vi_qr_") or s.source_id.startswith("vi_bse_qr_"), _extract_vi_quarterly_report),
            (lambda s: s.source_id == "vi_bse_transcript_2026_q2", _extract_vi_bse_transcript_capex),
            (lambda s: s.source_id.startswith("trai_qpir_"), _extract_trai_qpir),
            (lambda s: s.source_id.startswith("trai_sub_pr_"), _extract_trai_pr140),
        ]

        all_obs: list[ObservationRecord] = []
        for src in sources:
            dl = download_records.get(src.source_id)
            if not dl or dl.download_status not in {"downloaded", "cached"}:
                continue
            staged_file = staging_dir / f"{src.source_id}.json"
            if not staged_file.exists():
                continue
            pages = load_staged_pages(staged_file)
            for predicate, handler in dispatch:
                if predicate(src):
                    extracted = handler(src, pages, metric_units)
                    all_obs.extend(extracted)
                    break

        manual = _load_manual_verified_csv(self.manual_csv_path, metric_units)
        all_obs.extend(manual)
        verified_manual = [o for o in manual
                           if o.source_id in download_records and download_records[o.source_id].sha256_checksum]
        all_obs.extend(_derive_rjil_margins(verified_manual, metric_units))
        verified_keys = {(o.company_id, o.period_id, o.metric_id, o.reporting_scope) for o in all_obs
                         if o.canonical_value is not None and o.review_status == "verified"}
        all_obs.extend(o for o in _build_explicit_missing_observations(metric_units)
                       if (o.company_id, o.period_id, o.metric_id, o.reporting_scope) not in verified_keys)

        return all_obs
