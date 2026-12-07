"""Banking industry adapter: NSE XBRL XML + RBI XLSX + official IR PDF extraction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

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
)
from quantour.industries.banking.metrics import (
    get_banking_aliases,
    get_company_specs,
    get_industry_spec,
    get_metric_specs,
    get_period_specs,
    get_primary_analytical_scope_group,
    get_scope_groups,
)
from quantour.industries.banking.sources import get_banking_sources

DEFAULT_MANUAL_CSV = Path("data/staging/banking_manual_verified.csv")

PERIOD_BOUNDS: dict[str, tuple[str, str]] = {
    "2025-Q2": ("2025-04-01", "2025-06-30"),
    "2025-Q3": ("2025-07-01", "2025-09-30"),
    "2025-Q4": ("2025-10-01", "2025-12-31"),
    "2026-Q1": ("2026-01-01", "2026-03-31"),
    "2026-Q2": ("2026-04-01", "2026-06-30"),
    "2026-Q3": ("2026-07-01", "2026-09-30"),
}

PERIOD_SHORT_LABEL: dict[str, str] = {
    "2025-Q2": "Jun'25",
    "2025-Q3": "Sep'25",
    "2025-Q4": "Dec'25",
    "2026-Q1": "Mar'26",
    "2026-Q2": "Jun'26",
    "2026-Q3": "Sep'26",
}


def _load_staged_pages(json_path: Path) -> list[StagedPage]:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    return [StagedPage(**pg) for pg in payload.get("pages", [])]


def _make_obs(
    *,
    company_id: str,
    period_id: str,
    metric_id: str,
    source_id: str,
    raw_value: str | float | int | None,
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
    raw_str = None if raw_value is None else str(raw_value)
    numeric, null_reason = classify_value_state(raw_value)
    canonical_val, factor, note = normalize_value_with_metadata(
        numeric,
        raw_unit,
        canonical_unit,
    )
    if canonical_val is not None:
        validation_status = "quarantined" if review_status == "needs_review" else "valid"
        final_review = review_status
    else:
        validation_status = "missing"
        final_review = "missing"
    return ObservationRecord(
        observation_id=build_observation_id(
            company_id, period_id, metric_id, reporting_scope, source_id
        ),
        industry_id="banking",
        company_id=company_id,
        period_id=period_id,
        metric_id=metric_id,
        source_id=source_id,
        raw_value=raw_str,
        raw_unit=raw_unit,
        canonical_value=canonical_val,
        canonical_unit=canonical_unit,
        reporting_scope=reporting_scope,
        scope_group=scope_group,
        accounting_standard=accounting_standard,
        extraction_method=extraction_method,
        source_page_number=source_page_number,
        evidence_snippet=evidence_snippet,
        confidence_score=confidence_score,
        review_status=final_review,
        review_reason=review_reason,
        ingested_at=datetime.now(timezone.utc),
        null_reason_type=null_reason,
        transformation_factor=factor,
        transformation_note=note,
        validation_status=validation_status,
    )


def _read_xlsx_sheet_rows(xlsx_path: Path, sheet_index: int = 1) -> list[list[str]]:
    """Zero-dependency `.xlsx` worksheet reader using Python stdlib `zipfile` + XML."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall(f"{ns}si"):
                parts = [t.text or "" for t in si.iter(f"{ns}t")]
                shared_strings.append("".join(parts))

        sheet_name = f"xl/worksheets/sheet{sheet_index}.xml"
        if sheet_name not in zf.namelist():
            candidates = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet"))
            if not candidates:
                return []
            sheet_name = candidates[0]

        sheet_root = ET.fromstring(zf.read(sheet_name))
        rows: list[list[str]] = []
        for row_el in sheet_root.findall(f".//{ns}sheetData/{ns}row"):
            row_map: dict[int, str] = {}
            max_col = -1
            for cell in row_el.findall(f"{ns}c"):
                ref = cell.attrib.get("r", "")
                col_letters = "".join(ch for ch in ref if ch.isalpha())
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                col_idx = max(0, col_idx - 1)
                max_col = max(max_col, col_idx)
                ctype = cell.attrib.get("t", "")
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in cell.iter(f"{ns}t"))
                else:
                    v_el = cell.find(f"{ns}v")
                    raw_v = v_el.text if v_el is not None and v_el.text is not None else ""
                    if ctype == "s" and raw_v.isdigit():
                        idx = int(raw_v)
                        val = shared_strings[idx] if idx < len(shared_strings) else raw_v
                    else:
                        val = raw_v
                row_map[col_idx] = val.strip()
            if max_col >= 0:
                rows.append([row_map.get(i, "") for i in range(max_col + 1)])
        return rows


def extract_rbi_scb_benchmarks(raw_dir: str | Path = Path("data/raw")) -> pd.DataFrame:
    """Parse cached RBI WSS Table 4 `.xlsx` files into clean SCB system macro rows."""
    rbi_dir = Path(raw_dir) / "banking" / "rbi"
    period_file_hints = [
        ("2025-Q2", "2025-Q2_RBI_WSS_T4_Jun27_2025.xlsx", "rbi_wss_2025_q2"),
        ("2025-Q3", "2025-Q3_RBI_WSS_T4_Sep26_2025.xlsx", "rbi_wss_2025_q3"),
        ("2025-Q4", "2025-Q4_RBI_WSS_T4_Dec26_2025.xlsx", "rbi_wss_2025_q4"),
        ("2026-Q1", "2026-Q1_RBI_WSS_T4_Mar27_2026.xlsx", "rbi_wss_2026_q1"),
        ("2026-Q2", "2026-Q2_RBI_WSS_T4_Jun26_2026.xlsx", "rbi_wss_2026_q2"),
        ("2026-Q3", "2026-Q3_RBI_WSS_T4_Sep25_2026.xlsx", "rbi_wss_2026_q3"),
    ]
    records: list[dict[str, object]] = []
    for period_id, fname, source_id in period_file_hints:
        fpath = rbi_dir / fname
        if not fpath.exists():
            continue
        rows = _read_xlsx_sheet_rows(fpath)
        as_on_date = ""
        agg_deposits = None
        demand_deposits = None
        time_deposits = None
        bank_credit = None
        for r in rows:
            joined = " ".join(c for c in r if c).strip()
            m_dt = re.search(r"Outstanding\s*as\s*on\s+([A-Za-z]+\.?\s+\d{1,2},\s*\d{4})", joined, re.I)
            if m_dt and not as_on_date:
                as_on_date = m_dt.group(1)
            label = r[1] if len(r) > 1 else ""
            val_str = r[2] if len(r) > 2 else ""
            try:
                num_val = float(val_str.replace(",", "")) if val_str else None
            except ValueError:
                num_val = None
            if "2.1 Aggregate Deposits" in label and num_val is not None:
                agg_deposits = num_val
            elif "2.1.1 Demand" in label and num_val is not None:
                demand_deposits = num_val
            elif "2.1.2 Time" in label and num_val is not None:
                time_deposits = num_val
            elif label.strip().endswith("7 Bank Credit") and num_val is not None:
                bank_credit = num_val
        cd_ratio = (
            round((bank_credit / agg_deposits) * 100.0, 2)
            if bank_credit is not None and agg_deposits
            else None
        )
        records.append(
            {
                "period_id": period_id,
                "source_id": source_id,
                "reporting_date": as_on_date,
                "scb_aggregate_deposits_cr": agg_deposits,
                "scb_demand_deposits_cr": demand_deposits,
                "scb_time_deposits_cr": time_deposits,
                "scb_bank_credit_cr": bank_credit,
                "scb_cd_ratio_pct": cd_ratio,
            }
        )
    return pd.DataFrame(records)


def _extract_xbrl_filing(
    source: SourceSpec,
    xml_path: Path,
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Extract quarterly flow and point-in-time metrics from SEBI Reg 33 Banking XBRL XML."""
    company_id = source.company_id or ""
    period_id = source.period_id
    is_consolidated = "_consolidated_" in source.source_id
    reporting_scope = f"{company_id}_{'consolidated' if is_consolidated else 'standalone'}"
    scope_group = "banking_consolidated" if is_consolidated else "banking_standalone"
    start_d, end_d = PERIOD_BOUNDS[period_id]

    root = ET.fromstring(xml_path.read_bytes())
    contexts: dict[str, tuple[str | None, str | None, str | None, bool]] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] == "context":
            p = el.find(".//{*}period")
            has_dims = (
                el.find(".//{*}segment") is not None
                or el.find(".//{*}scenario") is not None
            )
            contexts[el.attrib["id"]] = (
                p.findtext("{*}startDate") if p is not None else None,
                p.findtext("{*}endDate") if p is not None else None,
                p.findtext("{*}instant") if p is not None else None,
                has_dims,
            )

    raw_tags: dict[str, float] = {}
    for el in root:
        tag = el.tag.split("}")[-1]
        if not (el.text and el.text.strip()):
            continue
        ctx = contexts.get(el.attrib.get("contextRef", ""))
        if not ctx or ctx[3]:
            continue
        s_d, e_d, inst_d, _ = ctx
        # Enforce strict 3M flow boundary (exclude 6M/9M/FY YTD) and exact period-end instant
        if (s_d == start_d and e_d == end_d) or (inst_d == end_d):
            try:
                raw_tags[tag] = float(el.text.strip())
            except ValueError:
                continue

    observations: list[ObservationRecord] = []

    def _add_flow(metric_id: str, tag_name: str) -> None:
        if tag_name not in raw_tags:
            return
        val_inr = raw_tags[tag_name]
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id=metric_id,
                source_id=source.source_id,
                raw_value=val_inr,
                raw_unit="INR",
                canonical_unit=metric_units[metric_id],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (SEBI Reg 33 Banking)",
                extraction_method="automated_nse_xbrl",
                source_page_number=1,
                evidence_snippet=f"XBRL {tag_name} ({start_d}..{end_d}, {reporting_scope}): {val_inr:,.0f} INR ({val_inr/1e7:,.2f} Cr)",
                confidence_score=1.0,
                review_status="verified",
            )
        )

    _add_flow("interest_income", "InterestEarned")
    _add_flow("interest_expense", "InterestExpended")
    _add_flow("operating_profit", "OperatingProfitBeforeProvisionAndContingencies")
    _add_flow("profit_after_tax", "ProfitLossForThePeriod")

    # Derived NII, Operating Income, Cost-to-Income strictly from same-context XBRL flow tags
    if "InterestEarned" in raw_tags and "InterestExpended" in raw_tags:
        nii_inr = raw_tags["InterestEarned"] - raw_tags["InterestExpended"]
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id="net_interest_income",
                source_id=source.source_id,
                raw_value=nii_inr,
                raw_unit="INR",
                canonical_unit=metric_units["net_interest_income"],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (SEBI Reg 33 Banking)",
                extraction_method="derived_from_xbrl",
                source_page_number=1,
                evidence_snippet=f"Derived NII = InterestEarned ({raw_tags['InterestEarned']/1e7:,.2f} Cr) - InterestExpended ({raw_tags['InterestExpended']/1e7:,.2f} Cr) = {nii_inr/1e7:,.2f} Cr",
                confidence_score=1.0,
                review_status="verified",
            )
        )
        if "OtherIncome" in raw_tags:
            op_inc_inr = nii_inr + raw_tags["OtherIncome"]
            observations.append(
                _make_obs(
                    company_id=company_id,
                    period_id=period_id,
                    metric_id="operating_income",
                    source_id=source.source_id,
                    raw_value=op_inc_inr,
                    raw_unit="INR",
                    canonical_unit=metric_units["operating_income"],
                    reporting_scope=reporting_scope,
                    scope_group=scope_group,
                    accounting_standard="Indian GAAP (SEBI Reg 33 Banking)",
                    extraction_method="derived_from_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"Derived Net Operating Income = NII ({nii_inr/1e7:,.2f} Cr) + OtherIncome ({raw_tags['OtherIncome']/1e7:,.2f} Cr) = {op_inc_inr/1e7:,.2f} Cr",
                    confidence_score=1.0,
                    review_status="verified",
                )
            )
            if "OperatingExpenses" in raw_tags and op_inc_inr > 0:
                cti_pct = (raw_tags["OperatingExpenses"] / op_inc_inr) * 100.0
                c_note = ""
                if company_id == "hdfc" and period_id == "2025-Q2" and not is_consolidated:
                    c_note = "GAAP C/I includes one-time HDB Financial Services IPO stake-sale gain in OtherIncome (core C/I ex-gain was 39.6% per press release)."
                observations.append(
                    _make_obs(
                        company_id=company_id,
                        period_id=period_id,
                        metric_id="cost_to_income_ratio",
                        source_id=source.source_id,
                        raw_value=round(cti_pct, 2),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["cost_to_income_ratio"],
                        reporting_scope=reporting_scope,
                        scope_group=scope_group,
                        accounting_standard="Indian GAAP (SEBI Reg 33 Banking)",
                        extraction_method="derived_from_xbrl",
                        source_page_number=1,
                        evidence_snippet=f"Derived C/I = OperatingExpenses ({raw_tags['OperatingExpenses']/1e7:,.2f} Cr) / Net Operating Income ({op_inc_inr/1e7:,.2f} Cr) = {cti_pct:.2f}%",
                        confidence_score=1.0,
                        review_status="verified",
                        review_reason=c_note,
                    )
                )

    # Balance Sheet Stocks
    total_assets_inr = raw_tags.get("Assets") or raw_tags.get("NetSegmentAssets")
    if total_assets_inr:
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id="total_assets",
                source_id=source.source_id,
                raw_value=total_assets_inr,
                raw_unit="INR",
                canonical_unit=metric_units["total_assets"],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (SEBI Reg 33 Banking)",
                extraction_method="automated_nse_xbrl",
                source_page_number=1,
                evidence_snippet=f"XBRL Assets/NetSegmentAssets (as on {end_d}): {total_assets_inr/1e7:,.2f} Cr",
                confidence_score=1.0,
                review_status="verified",
            )
        )

    # Half-yearly / Annual statutory Balance Sheet (Sep & Mar) gives exact Deposits & Net Advances
    if "Deposits" in raw_tags and raw_tags["Deposits"] > 0:
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id="deposits",
                source_id=source.source_id,
                raw_value=raw_tags["Deposits"],
                raw_unit="INR",
                canonical_unit=metric_units["deposits"],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (SEBI Reg 33 Balance Sheet)",
                extraction_method="automated_nse_xbrl",
                source_page_number=1,
                evidence_snippet=f"XBRL Deposits (as on {end_d}): {raw_tags['Deposits']/1e7:,.2f} Cr",
                confidence_score=1.0,
                review_status="verified",
            )
        )
    if "Advances" in raw_tags and raw_tags["Advances"] > 0:
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id="advances",
                source_id=source.source_id,
                raw_value=raw_tags["Advances"],
                raw_unit="INR",
                canonical_unit=metric_units["advances"],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (SEBI Reg 33 Net Advances)",
                extraction_method="automated_nse_xbrl",
                source_page_number=1,
                evidence_snippet=f"XBRL Net Advances (as on {end_d}): {raw_tags['Advances']/1e7:,.2f} Cr",
                confidence_score=1.0,
                review_status="verified",
            )
        )
    if raw_tags.get("Deposits", 0) > 0 and raw_tags.get("Advances", 0) > 0:
        cd_pct = (raw_tags["Advances"] / raw_tags["Deposits"]) * 100.0
        observations.append(
            _make_obs(
                company_id=company_id,
                period_id=period_id,
                metric_id="credit_to_deposit_ratio",
                source_id=source.source_id,
                raw_value=round(cd_pct, 2),
                raw_unit="PERCENT",
                canonical_unit=metric_units["credit_to_deposit_ratio"],
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                accounting_standard="Indian GAAP (Derived Balance Sheet Ratio)",
                extraction_method="derived_from_xbrl",
                source_page_number=1,
                evidence_snippet=f"Derived CD Ratio = Net Advances ({raw_tags['Advances']/1e7:,.2f} Cr) / Deposits ({raw_tags['Deposits']/1e7:,.2f} Cr) = {cd_pct:.2f}%",
                confidence_score=1.0,
                review_status="verified",
            )
        )

    # Asset Quality (Explicitly distinguish missing 0.0 placeholder on HDFC consolidated!)
    is_hdfc_cons_placeholder = (
        company_id == "hdfc"
        and is_consolidated
        and raw_tags.get("PercentageOfGrossNpa", 0.0) == 0.0
    )
    if not is_hdfc_cons_placeholder:
        if "GrossNonPerformingAssets" in raw_tags and raw_tags["GrossNonPerformingAssets"] > 0:
            observations.append(
                _make_obs(
                    company_id=company_id,
                    period_id=period_id,
                    metric_id="gross_npa",
                    source_id=source.source_id,
                    raw_value=raw_tags["GrossNonPerformingAssets"],
                    raw_unit="INR",
                    canonical_unit=metric_units["gross_npa"],
                    reporting_scope=reporting_scope,
                    scope_group=scope_group,
                    accounting_standard="RBI IRAC Norms",
                    extraction_method="automated_nse_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"XBRL GrossNonPerformingAssets (as on {end_d}): {raw_tags['GrossNonPerformingAssets']/1e7:,.2f} Cr",
                    confidence_score=1.0,
                    review_status="verified",
                )
            )
        if "PercentageOfGrossNpa" in raw_tags and raw_tags["PercentageOfGrossNpa"] > 0:
            observations.append(
                _make_obs(
                    company_id=company_id,
                    period_id=period_id,
                    metric_id="gross_npa_ratio",
                    source_id=source.source_id,
                    raw_value=raw_tags["PercentageOfGrossNpa"],
                    raw_unit="RATIO",
                    canonical_unit=metric_units["gross_npa_ratio"],
                    reporting_scope=reporting_scope,
                    scope_group=scope_group,
                    accounting_standard="RBI IRAC Norms",
                    extraction_method="automated_nse_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"XBRL PercentageOfGrossNpa = {raw_tags['PercentageOfGrossNpa']*100:.2f}%",
                    confidence_score=1.0,
                    review_status="verified",
                )
            )
        if "PercentageOfNpa" in raw_tags and raw_tags["PercentageOfNpa"] > 0:
            observations.append(
                _make_obs(
                    company_id=company_id,
                    period_id=period_id,
                    metric_id="net_npa_ratio",
                    source_id=source.source_id,
                    raw_value=raw_tags["PercentageOfNpa"],
                    raw_unit="RATIO",
                    canonical_unit=metric_units["net_npa_ratio"],
                    reporting_scope=reporting_scope,
                    scope_group=scope_group,
                    accounting_standard="RBI IRAC Norms",
                    extraction_method="automated_nse_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"XBRL PercentageOfNpa (NNPA%) = {raw_tags['PercentageOfNpa']*100:.2f}%",
                    confidence_score=1.0,
                    review_status="verified",
                )
            )

    # Standalone ROA: ICICI and Axis report annualised ROA; HDFC reports non-annualised quarterly ROA
    if not is_consolidated and "ReturnOnAssets" in raw_tags and raw_tags["ReturnOnAssets"] > 0:
        if company_id in {"icici", "axis"}:
            observations.append(
                _make_obs(
                    company_id=company_id,
                    period_id=period_id,
                    metric_id="roa",
                    source_id=source.source_id,
                    raw_value=raw_tags["ReturnOnAssets"],
                    raw_unit="RATIO",
                    canonical_unit=metric_units["roa"],
                    reporting_scope=reporting_scope,
                    scope_group=scope_group,
                    accounting_standard="Annualised ROA (%)",
                    extraction_method="automated_nse_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"XBRL ReturnOnAssets (Annualised): {raw_tags['ReturnOnAssets']*100:.2f}%",
                    confidence_score=1.0,
                    review_status="verified",
                )
            )
        elif company_id == "hdfc":
            observations.append(_make_obs(
                company_id=company_id, period_id=period_id, metric_id="quarterly_roa",
                source_id=source.source_id, raw_value=raw_tags["ReturnOnAssets"], raw_unit="RATIO",
                canonical_unit=metric_units["quarterly_roa"], reporting_scope=reporting_scope,
                scope_group=scope_group, accounting_standard="Non-annualised quarterly return on average assets",
                extraction_method="automated_nse_xbrl", source_page_number=1,
                evidence_snippet=f"Standalone quarterly XBRL ReturnOnAssets: {raw_tags['ReturnOnAssets'] * 100:.2f}%.",
                confidence_score=1.0, review_status="verified",
            ))
            # Quarantine non-annualised quarterly ROA under dedicated scope so peers aren't distorted 4x
            observations.append(
                _make_obs(
                    company_id="hdfc",
                    period_id=period_id,
                    metric_id="roa",
                    source_id=source.source_id,
                    raw_value=raw_tags["ReturnOnAssets"],
                    raw_unit="RATIO",
                    canonical_unit=metric_units["roa"],
                    reporting_scope="hdfc_non_annualised_xbrl",
                    scope_group="hdfc_non_annualised_roa",
                    accounting_standard="Non-Annualised Quarterly ROA",
                    extraction_method="automated_nse_xbrl",
                    source_page_number=1,
                    evidence_snippet=f"XBRL ReturnOnAssets (Non-Annualised Quarterly): {raw_tags['ReturnOnAssets']*100:.2f}% (implied ~{raw_tags['ReturnOnAssets']*400:.2f}% annualised).",
                    confidence_score=0.80,
                    review_status="needs_review",
                    review_reason="HDFC Bank tags non-annualised quarterly ROA in SEBI XBRL whereas peers ICICI and Axis tag annualised ROA; quarantined under hdfc_non_annualised_roa.",
                )
            )

    return observations


def _extract_icici_consolidated_balance_sheet(
    source: SourceSpec, pdf_path: Path, metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Recover off-cycle consolidated stocks from ICICI's statutory results."""
    import pymupdf

    _, end = PERIOD_BOUNDS[source.period_id]
    date_label = datetime.fromisoformat(end).strftime("%B %d, %Y")
    with pymupdf.open(pdf_path) as pdf:
        for page in pdf:
            text = page.get_text(sort=True)
            header = " ".join(text.split()[:30])
            if not re.search(r"CONSOLIDATED BALANCE SHEET.*in crore", header, re.I):
                continue
            dates = re.findall(r"(?:March|June|September|December) \d{1,2},(?: \d{4})?", header)
            # The approved ICICI results put the current balance sheet in the leftmost value column.
            # June 2025's rendered middle date wraps onto two lines.
            short_date, year = date_label.rsplit(" ", 1)
            if not dates or dates[0] not in (date_label, short_date) or year not in header:
                continue
            deposit = re.search(r"^[ \t]*Deposit[ \t]*s[ \t]+([\d,]+\.\d{2})[ \t]+[\d,.]+", text, re.M)
            advances = re.search(r"^\s*Advances[ \t]+([\d,]+\.\d{2})[ \t]+[\d,.]+", text, re.M)
            if not deposit or not advances:
                continue
            deposits_cr = float(deposit[1].replace(",", ""))
            advances_cr = float(advances[1].replace(",", ""))
            if deposits_cr <= 0 or advances_cr <= 0:
                continue
            evidence = f"Summarised consolidated balance sheet at {date_label}: deposits ₹{deposit[1]} crore; advances ₹{advances[1]} crore."
            return [
                _make_obs(
                    company_id="icici", period_id=source.period_id, metric_id=metric, source_id=source.source_id,
                    raw_value=value, raw_unit=unit, canonical_unit=metric_units[metric],
                    reporting_scope="icici_consolidated", scope_group="banking_consolidated",
                    accounting_standard="Indian GAAP consolidated balance sheet",
                    extraction_method=method, source_page_number=page.number + 1, evidence_snippet=snippet,
                    confidence_score=0.98, review_status="verified",
                )
                for metric, value, unit, method, snippet in (
                    ("deposits", deposit[1], "INR_CRORE", "automated_pdf_text", evidence),
                    ("advances", advances[1], "INR_CRORE", "automated_pdf_text", evidence),
                    ("credit_to_deposit_ratio", round(100 * advances_cr / deposits_cr, 2), "PERCENT",
                     "derived_from_reported_metrics", evidence + " CD ratio = advances / deposits × 100."),
                )
            ]
    return []


def _extract_hdfc_disclosures(
    sources_by_id: dict[str, SourceSpec],
    staging_dir: Path,
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Extract HDFC Bank official PR / Key Parameters / Investor Presentation standalone disclosures."""
    obs: list[ObservationRecord] = []
    q_deposit_adv_needed = {"2025-Q2", "2025-Q4", "2026-Q2"}

    for period_id, qshort in PERIOD_SHORT_LABEL.items():
        qtag = period_id.lower().replace("-", "_")

        # 1. Press Release -> Total CRAR, CET1, CASA Ratio
        pr_sid = f"hdfc_pr_{qtag}"
        pr_json = staging_dir / f"{pr_sid}.json"
        if pr_json.exists() and pr_sid in sources_by_id:
            pages = _load_staged_pages(pr_json)
            for pg in pages[:5]:
                txt = " ".join(pg.text.split())
                if "capital adequacy ratio (car)" in txt.lower():
                    m_car = re.search(
                        r"Capital Adequacy Ratio \(CAR\) as per Basel III guidelines was at\s+([\d.]+)%",
                        txt,
                        re.I,
                    )
                    m_cet1 = re.search(
                        r"Common Equity Tier 1 Capital ratio was at\s+([\d.]+)%",
                        txt,
                        re.I,
                    )
                    if m_car:
                        obs.append(
                            _make_obs(
                                company_id="hdfc",
                                period_id=period_id,
                                metric_id="crar",
                                source_id=pr_sid,
                                raw_value=m_car.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["crar"],
                                reporting_scope="hdfc_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Basel III Capital Norms",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"HDFC PR: {m_car.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )
                    if m_cet1:
                        obs.append(
                            _make_obs(
                                company_id="hdfc",
                                period_id=period_id,
                                metric_id="cet1_ratio",
                                source_id=pr_sid,
                                raw_value=m_cet1.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["cet1_ratio"],
                                reporting_scope="hdfc_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Basel III Capital Norms",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"HDFC PR: {m_cet1.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )
                if "casa deposits comprising" in txt.lower():
                    m_casa = re.search(
                        r"CASA deposits comprising\s+([\d.]+)%\s+of total deposits",
                        txt,
                        re.I,
                    )
                    if m_casa:
                        obs.append(
                            _make_obs(
                                company_id="hdfc",
                                period_id=period_id,
                                metric_id="casa_ratio",
                                source_id=pr_sid,
                                raw_value=m_casa.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["casa_ratio"],
                                reporting_scope="hdfc_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Period-End MEB CASA",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"HDFC PR: {m_casa.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )

        # 2. Key Parameters Page 2 -> NIM (IEA) and Specific PCR
        kp_sid = f"hdfc_kp_{qtag}"
        kp_json = staging_dir / f"{kp_sid}.json"
        if kp_json.exists() and kp_sid in sources_by_id:
            pages = _load_staged_pages(kp_json)
            if len(pages) >= 2:
                kp2_txt = " | ".join(l.strip() for l in pages[1].text.splitlines() if l.strip())
                m_nim = re.search(
                    r"Net Interest Margin - interest earning assets \(%\)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)",
                    kp2_txt,
                    re.I,
                )
                if m_nim:
                    obs.append(
                        _make_obs(
                            company_id="hdfc",
                            period_id=period_id,
                            metric_id="net_interest_margin",
                            source_id=kp_sid,
                            raw_value=m_nim.group(3),
                            raw_unit="PERCENT",
                            canonical_unit=metric_units["net_interest_margin"],
                            reporting_scope="hdfc_standalone",
                            scope_group="banking_standalone",
                            accounting_standard="Annualised NIM on IEA",
                            extraction_method="automated_pdf_text",
                            source_page_number=2,
                            evidence_snippet=f"HDFC Key Parameters NIM (IEA): prev_yr={m_nim.group(1)}%, prev_q={m_nim.group(2)}%, current={m_nim.group(3)}%",
                            confidence_score=0.98,
                            review_status="verified",
                        )
                    )
                m_pcr = re.search(
                    r"Specific PCR\s*\|\s*([\d.]+)%\s*\|\s*([\d.]+)%\s*\|\s*([\d.]+)%",
                    kp2_txt,
                    re.I,
                )
                if m_pcr:
                    obs.append(
                        _make_obs(
                            company_id="hdfc",
                            period_id=period_id,
                            metric_id="provision_coverage_ratio",
                            source_id=kp_sid,
                            raw_value=m_pcr.group(3),
                            raw_unit="PERCENT",
                            canonical_unit=metric_units["provision_coverage_ratio"],
                            reporting_scope="hdfc_standalone",
                            scope_group="banking_standalone",
                            accounting_standard="Specific PCR (excl. TWO)",
                            extraction_method="automated_pdf_text",
                            source_page_number=2,
                            evidence_snippet=f"HDFC Key Parameters Specific PCR: current={m_pcr.group(3)}%",
                            confidence_score=0.98,
                            review_status="verified",
                        )
                    )

        # 3. Presentation Abridged Balance Sheet -> Q1/Q3 Standalone Net Advances (in INR Billion)
        ppt_sid = f"hdfc_ppt_{qtag}"
        ppt_json = staging_dir / f"{ppt_sid}.json"
        if period_id in q_deposit_adv_needed and ppt_json.exists() and ppt_sid in sources_by_id:
            pages = _load_staged_pages(ppt_json)
            adv_val_bn = None
            dep_val_bn = None
            for pg in pages[:10]:
                t = " | ".join(l.strip() for l in pg.text.splitlines() if l.strip())
                if "abridged balance sheet" in t.lower():
                    m_adv = re.search(
                        r"Net Advances\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)",
                        t,
                        re.I,
                    )
                    if m_adv:
                        adv_val_bn = float(m_adv.group(3).replace(",", ""))
                        obs.append(
                            _make_obs(
                                company_id="hdfc",
                                period_id=period_id,
                                metric_id="advances",
                                source_id=ppt_sid,
                                raw_value=adv_val_bn,
                                raw_unit="INR_BILLION",
                                canonical_unit=metric_units["advances"],
                                reporting_scope="hdfc_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Indian GAAP (Net Advances)",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"HDFC PPT Abridged Balance Sheet Net Advances ({qshort}): Rs {adv_val_bn:,.0f} bn",
                                confidence_score=0.96,
                                review_status="verified",
                            )
                        )
                if "growth in deposits" in t.lower() and "eop deposits" in t.lower():
                    nums = re.search(
                        r"([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*(?:Mar|Jun|Sep)",
                        t,
                    )
                    if nums:
                        dep_val_bn = float(nums.group(6).replace(",", ""))
                        obs.append(
                            _make_obs(
                                company_id="hdfc",
                                period_id=period_id,
                                metric_id="deposits",
                                source_id=ppt_sid,
                                raw_value=dep_val_bn,
                                raw_unit="INR_BILLION",
                                canonical_unit=metric_units["deposits"],
                                reporting_scope="hdfc_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Indian GAAP (Period-End Deposits)",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"HDFC PPT Growth in Deposits EOP ({qshort}): Rs {dep_val_bn:,.0f} bn",
                                confidence_score=0.96,
                                review_status="verified",
                            )
                        )
            if adv_val_bn and dep_val_bn:
                cd_pct = (adv_val_bn / dep_val_bn) * 100.0
                obs.append(
                    _make_obs(
                        company_id="hdfc",
                        period_id=period_id,
                        metric_id="credit_to_deposit_ratio",
                        source_id=ppt_sid,
                        raw_value=round(cd_pct, 2),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["credit_to_deposit_ratio"],
                        reporting_scope="hdfc_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Derived Balance Sheet Ratio (Net Advances / Deposits)",
                        extraction_method="derived_from_pdf_bs",
                        source_page_number=5,
                        evidence_snippet=f"Derived CD Ratio = Net Advances ({adv_val_bn*100:,.0f} Cr) / Deposits ({dep_val_bn*100:,.0f} Cr) = {cd_pct:.2f}%",
                        confidence_score=0.96,
                        review_status="verified",
                    )
                )

    return obs


def _extract_icici_disclosures(
    sources_by_id: dict[str, SourceSpec],
    staging_dir: Path,
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Extract ICICI Bank official Performance Review & Presentation disclosures."""
    obs: list[ObservationRecord] = []
    q_deposit_adv_needed = {"2025-Q2", "2025-Q4", "2026-Q2"}

    for period_id in PERIOD_SHORT_LABEL:
        qtag = period_id.lower().replace("-", "_")
        pr_sid = f"icici_pr_{qtag}"
        pr_json = staging_dir / f"{pr_sid}.json"
        if pr_json.exists() and pr_sid in sources_by_id:
            pages = _load_staged_pages(pr_json)
            for pg in pages[:5]:
                t = " ".join(pg.text.split())
                if "net interest margin was" in t.lower() and pg.page_number <= 3:
                    m_nim = re.search(r"Net interest margin was\s+([\d.]+)%", t, re.I)
                    if m_nim:
                        obs.append(
                            _make_obs(
                                company_id="icici",
                                period_id=period_id,
                                metric_id="net_interest_margin",
                                source_id=pr_sid,
                                raw_value=m_nim.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["net_interest_margin"],
                                reporting_scope="icici_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Annualised NIM on IEA",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"ICICI PR: {m_nim.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )
                if "casa) ratio was" in t.lower() and pg.page_number <= 3:
                    m_casa = re.search(r"CASA\)\s*ratio was\s+([\d.]+)%", t, re.I)
                    if m_casa:
                        obs.append(
                            _make_obs(
                                company_id="icici",
                                period_id=period_id,
                                metric_id="casa_ratio",
                                source_id=pr_sid,
                                raw_value=m_casa.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["casa_ratio"],
                                reporting_scope="icici_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Quarterly Average CASA (QAB)",
                                extraction_method="automated_pdf_text",
                                source_page_number=pg.page_number,
                                evidence_snippet=f"ICICI PR (Average CASA): {m_casa.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                                review_reason="ICICI Bank reports quarterly average (QAB) CASA ratio whereas HDFC and Axis headline period-end (MEB) CASA ratio.",
                            )
                        )
                if pg.page_number == 1 and "capital adequacy ratio was" in t.lower():
                    m_car = re.search(
                        r"total capital adequacy ratio was\s+([\d.]+)%\s+and CET-\s*1 ratio was\s+([\d.]+)%",
                        t,
                        re.I,
                    )
                    if m_car:
                        obs.append(
                            _make_obs(
                                company_id="icici",
                                period_id=period_id,
                                metric_id="crar",
                                source_id=pr_sid,
                                raw_value=m_car.group(1),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["crar"],
                                reporting_scope="icici_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Basel III Capital (incl. interim profits)",
                                extraction_method="automated_pdf_text",
                                source_page_number=1,
                                evidence_snippet=f"ICICI PR p1: {m_car.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )
                        obs.append(
                            _make_obs(
                                company_id="icici",
                                period_id=period_id,
                                metric_id="cet1_ratio",
                                source_id=pr_sid,
                                raw_value=m_car.group(2),
                                raw_unit="PERCENT",
                                canonical_unit=metric_units["cet1_ratio"],
                                reporting_scope="icici_standalone",
                                scope_group="banking_standalone",
                                accounting_standard="Basel III CET1 (incl. interim profits)",
                                extraction_method="automated_pdf_text",
                                source_page_number=1,
                                evidence_snippet=f"ICICI PR p1: {m_car.group(0)}",
                                confidence_score=0.98,
                                review_status="verified",
                            )
                        )

            # Summary Balance Sheet Page 6 -> Q1/Q3 Standalone Deposits & Net Advances
            if period_id in q_deposit_adv_needed:
                for pg in pages[4:7]:
                    if "summary balance sheet" in pg.text.lower():
                        t = " ".join(l.strip() for l in pg.text.splitlines() if l.strip())
                        # Last numeric column on the row corresponds to the latest reported quarter-end!
                        m_dep = re.search(r"Deposits\s+(?:[\d,]+\s+){1,4}([\d,]{5,9})\s+Borrowings", t)
                        m_adv = re.search(r"Advances\s+(?:[\d,]+\s+){1,4}([\d,]{5,9})\s+Fixed assets", t)
                        dep_cr = float(m_dep.group(1).replace(",", "")) if m_dep else None
                        adv_cr = float(m_adv.group(1).replace(",", "")) if m_adv else None
                        if dep_cr:
                            obs.append(
                                _make_obs(
                                    company_id="icici",
                                    period_id=period_id,
                                    metric_id="deposits",
                                    source_id=pr_sid,
                                    raw_value=dep_cr,
                                    raw_unit="INR_CRORE",
                                    canonical_unit=metric_units["deposits"],
                                    reporting_scope="icici_standalone",
                                    scope_group="banking_standalone",
                                    accounting_standard="Indian GAAP (Summary Balance Sheet)",
                                    extraction_method="automated_pdf_text",
                                    source_page_number=pg.page_number,
                                    evidence_snippet=f"ICICI PR p{pg.page_number} Summary Balance Sheet Deposits = {dep_cr:,.0f} Cr",
                                    confidence_score=0.98,
                                    review_status="verified",
                                )
                            )
                        if adv_cr:
                            obs.append(
                                _make_obs(
                                    company_id="icici",
                                    period_id=period_id,
                                    metric_id="advances",
                                    source_id=pr_sid,
                                    raw_value=adv_cr,
                                    raw_unit="INR_CRORE",
                                    canonical_unit=metric_units["advances"],
                                    reporting_scope="icici_standalone",
                                    scope_group="banking_standalone",
                                    accounting_standard="Indian GAAP (Summary Balance Sheet Net Advances)",
                                    extraction_method="automated_pdf_text",
                                    source_page_number=pg.page_number,
                                    evidence_snippet=f"ICICI PR p{pg.page_number} Summary Balance Sheet Advances = {adv_cr:,.0f} Cr",
                                    confidence_score=0.98,
                                    review_status="verified",
                                )
                            )
                        if dep_cr and adv_cr:
                            cd_pct = (adv_cr / dep_cr) * 100.0
                            obs.append(
                                _make_obs(
                                    company_id="icici",
                                    period_id=period_id,
                                    metric_id="credit_to_deposit_ratio",
                                    source_id=pr_sid,
                                    raw_value=round(cd_pct, 2),
                                    raw_unit="PERCENT",
                                    canonical_unit=metric_units["credit_to_deposit_ratio"],
                                    reporting_scope="icici_standalone",
                                    scope_group="banking_standalone",
                                    accounting_standard="Derived Balance Sheet Ratio (Net Advances / Deposits)",
                                    extraction_method="derived_from_pdf_bs",
                                    source_page_number=pg.page_number,
                                    evidence_snippet=f"Derived CD Ratio = Net Advances ({adv_cr:,.0f} Cr) / Deposits ({dep_cr:,.0f} Cr) = {cd_pct:.2f}%",
                                    confidence_score=0.98,
                                    review_status="verified",
                                )
                            )
                        break

        # ICICI Investor Presentation -> Specific PCR
        ppt_sid = f"icici_ppt_{qtag}"
        ppt_json = staging_dir / f"{ppt_sid}.json"
        if ppt_json.exists() and ppt_sid in sources_by_id:
            pages = _load_staged_pages(ppt_json)
            for pg in pages[:8]:
                t = " ".join(pg.text.split())
                m_pcr = re.search(r"Provision(?:ing)? coverage(?:\s+ratio)?\s+was\s+([\d.]+)%", t, re.I)
                if m_pcr:
                    obs.append(
                        _make_obs(
                            company_id="icici",
                            period_id=period_id,
                            metric_id="provision_coverage_ratio",
                            source_id=ppt_sid,
                            raw_value=m_pcr.group(1),
                            raw_unit="PERCENT",
                            canonical_unit=metric_units["provision_coverage_ratio"],
                            reporting_scope="icici_standalone",
                            scope_group="banking_standalone",
                            accounting_standard="Specific PCR (excl. TWO)",
                            extraction_method="automated_pdf_text",
                            source_page_number=pg.page_number,
                            evidence_snippet=f"ICICI PPT p{pg.page_number}: {m_pcr.group(0)}",
                            confidence_score=0.98,
                            review_status="verified",
                        )
                    )
                    break

    return obs


def _extract_axis_disclosures(
    sources_by_id: dict[str, SourceSpec],
    staging_dir: Path,
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Extract Axis Bank official Press Release & Investor Presentation disclosures."""
    obs: list[ObservationRecord] = []
    q_deposit_adv_needed = {"2025-Q2", "2025-Q4", "2026-Q2"}

    for period_id in PERIOD_SHORT_LABEL:
        qtag = period_id.lower().replace("-", "_")
        pr_sid = f"axis_pr_{qtag}"
        pr_json = staging_dir / f"{pr_sid}.json"
        if pr_json.exists() and pr_sid in sources_by_id:
            pages = _load_staged_pages(pr_json)
            txt_p1_5 = " ".join(" ".join(pg.text.split()) for pg in pages[:5])
            m_nim = re.search(r"Margin \(NIM\)[^.]{0,35}?(?:stood )?at\s+([\d.]+)%", txt_p1_5, re.I)
            if m_nim:
                obs.append(
                    _make_obs(
                        company_id="axis",
                        period_id=period_id,
                        metric_id="net_interest_margin",
                        source_id=pr_sid,
                        raw_value=m_nim.group(1),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["net_interest_margin"],
                        reporting_scope="axis_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Annualised NIM",
                        extraction_method="automated_pdf_text",
                        source_page_number=3,
                        evidence_snippet=f"Axis PR: {m_nim.group(0)}",
                        confidence_score=0.98,
                        review_status="verified",
                    )
                )

            m_casa = re.search(r"share of CASA deposits in total deposits stood at\s+([\d.]+)%", txt_p1_5, re.I)
            if m_casa:
                obs.append(
                    _make_obs(
                        company_id="axis",
                        period_id=period_id,
                        metric_id="casa_ratio",
                        source_id=pr_sid,
                        raw_value=m_casa.group(1),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["casa_ratio"],
                        reporting_scope="axis_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Period-End MEB CASA",
                        extraction_method="automated_pdf_text",
                        source_page_number=3,
                        evidence_snippet=f"Axis PR p3: {m_casa.group(0)}",
                        confidence_score=0.98,
                        review_status="verified",
                    )
                )

            m_car = re.search(
                r"Capital Adequacy Ratio \(CAR\) and CET1 ratio (?:was|stood at)\s+([\d.]+)%\s+and\s+([\d.]+)%",
                txt_p1_5,
                re.I,
            )
            if m_car:
                obs.append(
                    _make_obs(
                        company_id="axis",
                        period_id=period_id,
                        metric_id="crar",
                        source_id=pr_sid,
                        raw_value=m_car.group(1),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["crar"],
                        reporting_scope="axis_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Basel III Capital Norms",
                        extraction_method="automated_pdf_text",
                        source_page_number=5,
                        evidence_snippet=f"Axis PR p5: {m_car.group(0)}",
                        confidence_score=0.98,
                        review_status="verified",
                    )
                )
                obs.append(
                    _make_obs(
                        company_id="axis",
                        period_id=period_id,
                        metric_id="cet1_ratio",
                        source_id=pr_sid,
                        raw_value=m_car.group(2),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["cet1_ratio"],
                        reporting_scope="axis_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Basel III Capital Norms",
                        extraction_method="automated_pdf_text",
                        source_page_number=5,
                        evidence_snippet=f"Axis PR p5: {m_car.group(0)}",
                        confidence_score=0.98,
                        review_status="verified",
                    )
                )

            m_pcr = re.search(
                r"(?:provision coverage, as a proportion of Gross NPAs stood at|PCR healthy at)\s+([\d.]+)%",
                txt_p1_5,
                re.I,
            )
            if m_pcr:
                obs.append(
                    _make_obs(
                        company_id="axis",
                        period_id=period_id,
                        metric_id="provision_coverage_ratio",
                        source_id=pr_sid,
                        raw_value=m_pcr.group(1),
                        raw_unit="PERCENT",
                        canonical_unit=metric_units["provision_coverage_ratio"],
                        reporting_scope="axis_standalone",
                        scope_group="banking_standalone",
                        accounting_standard="Specific PCR (excl. TWO)",
                        extraction_method="automated_pdf_text",
                        source_page_number=5,
                        evidence_snippet=f"Axis PR: {m_pcr.group(0)}",
                        confidence_score=0.98,
                        review_status="verified",
                    )
                )

            if period_id in q_deposit_adv_needed:
                m_adv = re.search(
                    r"Bank.?s advances grew [^`₹]{0,40}[`₹]\s*([\d,]+)\s*crores",
                    txt_p1_5,
                    re.I,
                )
                adv_cr = float(m_adv.group(1).replace(",", "")) if m_adv else None
                if adv_cr:
                    obs.append(
                        _make_obs(
                            company_id="axis",
                            period_id=period_id,
                            metric_id="advances",
                            source_id=pr_sid,
                            raw_value=adv_cr,
                            raw_unit="INR_CRORE",
                            canonical_unit=metric_units["advances"],
                            reporting_scope="axis_standalone",
                            scope_group="banking_standalone",
                            accounting_standard="Indian GAAP (Net Advances)",
                            extraction_method="automated_pdf_text",
                            source_page_number=4,
                            evidence_snippet=f"Axis PR Net Advances = Rs {adv_cr:,.0f} Cr",
                            confidence_score=0.98,
                            review_status="verified",
                        )
                    )
                ppt_sid = f"axis_ppt_{qtag}"
                ppt_json = staging_dir / f"{ppt_sid}.json"
                dep_cr = None
                if ppt_json.exists() and ppt_sid in sources_by_id:
                    ppt_pages = _load_staged_pages(ppt_json)
                    for pg in ppt_pages[3:8]:
                        pt = " | ".join(l.strip() for l in pg.text.splitlines() if l.strip())
                        m_dep = re.search(r"Total Deposits\s*\|\s*([\d,]{5,10})\s*\|", pt)
                        if m_dep:
                            dep_cr = float(m_dep.group(1).replace(",", ""))
                            obs.append(
                                _make_obs(
                                    company_id="axis",
                                    period_id=period_id,
                                    metric_id="deposits",
                                    source_id=ppt_sid,
                                    raw_value=dep_cr,
                                    raw_unit="INR_CRORE",
                                    canonical_unit=metric_units["deposits"],
                                    reporting_scope="axis_standalone",
                                    scope_group="banking_standalone",
                                    accounting_standard="Indian GAAP (Period-End Deposits)",
                                    extraction_method="automated_pdf_text",
                                    source_page_number=pg.page_number,
                                    evidence_snippet=f"Axis PPT p{pg.page_number} Total Deposits = Rs {dep_cr:,.0f} Cr",
                                    confidence_score=0.98,
                                    review_status="verified",
                                )
                            )
                            break
                if adv_cr and dep_cr:
                    cd_pct = (adv_cr / dep_cr) * 100.0
                    obs.append(
                        _make_obs(
                            company_id="axis",
                            period_id=period_id,
                            metric_id="credit_to_deposit_ratio",
                            source_id=pr_sid,
                            raw_value=round(cd_pct, 2),
                            raw_unit="PERCENT",
                            canonical_unit=metric_units["credit_to_deposit_ratio"],
                            reporting_scope="axis_standalone",
                            scope_group="banking_standalone",
                            accounting_standard="Derived Balance Sheet Ratio (Net Advances / Deposits)",
                            extraction_method="derived_from_pdf_bs",
                            source_page_number=4,
                            evidence_snippet=f"Derived CD Ratio = Net Advances ({adv_cr:,.0f} Cr) / Deposits ({dep_cr:,.0f} Cr) = {cd_pct:.2f}%",
                            confidence_score=0.98,
                            review_status="verified",
                        )
                    )

    return obs


def _build_explicit_missing_observations(
    metric_units: dict[str, str],
) -> list[ObservationRecord]:
    """Explicit NULL disclosures preserving financial scope and annualisation rules (R5)."""
    missing_specs: list[tuple[str, str, str, str, str, str, str, str]] = [
        (
            "hdfc",
            pid,
            "roa",
            f"hdfc_xbrl_standalone_{pid.lower().replace('-', '_')}",
            "hdfc_standalone",
            "banking_standalone",
            "unknown_not_disclosed",
            "HDFC Bank statutory releases report quarterly non-annualised ROA (~0.45%-0.49% per quarter in XBRL) without a standardized decimal quarterly annualised ROA table; raw XBRL ROA is quarantined under hdfc_non_annualised_roa.",
        )
        for pid in PERIOD_BOUNDS
    ] + [
        (
            "hdfc",
            pid,
            mid,
            f"hdfc_xbrl_consolidated_{pid.lower().replace('-', '_')}",
            "hdfc_consolidated",
            "banking_consolidated",
            "not_applicable",
            "Structurally N/A: HDFC Bank consolidated SEBI Reg 33 XBRL reports 0.0 placeholder for consolidated NPA ratios across bank + insurance/NBFC subsidiaries; evaluate asset quality at banking_standalone.",
        )
        for pid in PERIOD_BOUNDS
        for mid in ("gross_npa", "gross_npa_ratio", "net_npa_ratio")
    ]
    return [
        ObservationRecord(
            observation_id=build_observation_id(cid, pid, mid, scope, sid),
            industry_id="banking",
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


@dataclass
class BankingAdapter:
    """Modular adapter for the Indian Banking vertical."""

    industry_id: str = "banking"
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
        return get_banking_sources()

    def get_scope_groups(self) -> dict[str, list[str]]:
        return get_scope_groups()

    def get_primary_analytical_scope_group(self) -> str:
        return get_primary_analytical_scope_group()

    def get_aliases(self) -> dict[str, dict[str, str]]:
        return get_banking_aliases()

    def get_table_keywords(self) -> list[str]:
        return [
            "interest earned",
            "interest expended",
            "net interest income",
            "net interest margin",
            "operating profit",
            "profit after tax",
            "gross npa",
            "net npa",
            "non-performing",
            "provision coverage",
            "advances",
            "deposits",
            "casa",
            "capital adequacy",
            "crar",
            "cet1",
            "return on assets",
            "return on equity",
            "cost to income",
            "cost-to-income",
            "balance sheet",
            "scheduled commercial banks",
        ]

    def source_rank(self, obs: ObservationRecord) -> tuple[int, str]:
        """Prioritize authoritative SEBI Reg 33 XBRL over derived/PDF disclosures on ties."""
        method_rank = {
            "automated_nse_xbrl": 4,
            "derived_from_xbrl": 3,
            "automated_pdf_text": 2,
            "derived_from_pdf_bs": 2,
            "manual_verified_from_pdf": 1,
        }
        return method_rank.get(obs.extraction_method, 0), obs.source_id

    def extract_observations(
        self,
        sources: list[SourceSpec],
        download_records: dict[str, DownloadRecord],
        staging_dir: Path,
    ) -> list[ObservationRecord]:
        """Extract all banking observations: NSE XBRL first + official PDF fallback + explicit gaps."""
        metric_units = {m.metric_id: m.canonical_unit for m in self.get_metrics()}
        sources_by_id = {s.source_id: s for s in sources}
        all_obs: list[ObservationRecord] = []

        for src in sources:
            if src.source_type != "nse_xbrl_filing":
                continue
            dl = download_records.get(src.source_id)
            if not dl or dl.download_status not in {"downloaded", "cached"} or not dl.local_path:
                continue
            xml_path = Path(dl.local_path)
            if xml_path.exists():
                all_obs.extend(_extract_xbrl_filing(src, xml_path, metric_units))

        all_obs.extend(_extract_hdfc_disclosures(sources_by_id, staging_dir, metric_units))
        all_obs.extend(_extract_icici_disclosures(sources_by_id, staging_dir, metric_units))
        all_obs.extend(_extract_axis_disclosures(sources_by_id, staging_dir, metric_units))
        recorded = {(o.company_id, o.period_id, o.reporting_scope, o.metric_id) for o in all_obs
                    if o.validation_status == "valid"}
        for period in ("2025-Q2", "2025-Q4", "2026-Q2"):
            sid = f"icici_fr_{period.lower().replace('-', '_')}"
            dl = download_records.get(sid)
            if dl and dl.download_status in {"downloaded", "cached"} and dl.local_path:
                pdf_rows = _extract_icici_consolidated_balance_sheet(sources_by_id[sid], Path(dl.local_path), metric_units)
                all_obs.extend(o for o in pdf_rows if (o.company_id, o.period_id, o.reporting_scope, o.metric_id) not in recorded)
        all_obs.extend(_build_explicit_missing_observations(metric_units))
        return all_obs
