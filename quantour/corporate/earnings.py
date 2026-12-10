"""Earnings intelligence: calendar assembly, standalone/consolidated tracking, XBRL staging/extraction, and digests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

from quantour.core.sql_queries import DEFAULT_DB_PATH, query_valid_observations
from quantour.corporate.models import CorporateEntitySpec, EarningsCalendarEventRecord, EarningsReleaseRecord
from quantour.corporate.providers.base import CorporateProviderError, assert_allowed_url, compute_sha256, validate_xml_no_dtd
from quantour.corporate.service import CorporateService

_CALENDAR_SCOPE_NOTE = (
    "Confirmed exchange board meeting / filing dates come from official NSE disclosures; "
    "tentative dates come from third-party schedules and await official confirmation."
)

# Standard Ind-AS (SEBI Reg 33 general corporates / telecom) XBRL tag -> canonical metric mapping
_INDAS_XBRL_MAP: tuple[tuple[str, str, str], ...] = (
    ("RevenueFromOperations", "revenue", "flow"),
    ("IncomeFromOperations", "revenue", "flow"),
    ("TotalIncome", "total_income", "flow"),
    ("ProfitBeforeTax", "profit_before_tax", "flow"),
    ("ProfitLossForPeriod", "profit_after_tax", "flow"),
    ("ProfitLossFromContinuingOperations", "profit_after_tax", "flow"),
    ("DepreciationDepletionAndAmortisationExpense", "depreciation_and_amortisation", "flow"),
    ("FinanceCosts", "finance_costs", "flow"),
    ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "basic_eps", "ratio"),
    ("BasicEarningsLossPerShareFromContinuingOperations", "basic_eps", "ratio"),
    ("Assets", "total_assets", "stock"),
    ("Equity", "total_equity", "stock"),
    ("Liabilities", "total_liabilities", "stock"),
)


def parse_indian_xbrl_facts(
    xml_bytes: bytes,
    *,
    entity: CorporateEntitySpec,
    reporting_scope: str = "standalone",
    source_url: str | None = None,
) -> dict[str, Any]:
    """Parse XBRL XML safely (DTD/XXE-checked), enforcing strict quarterly vs instant context boundaries."""
    validate_xml_no_dtd(xml_bytes)
    root = ET.fromstring(xml_bytes)

    contexts: dict[str, tuple[str | None, str | None, str | None, bool]] = {}
    units: dict[str, str] = {}
    for el in root.iter():
        local = el.tag.split("}")[-1]
        if local == "context" and "id" in el.attrib:
            p = el.find(".//{*}period")
            has_dims = el.find(".//{*}segment") is not None or el.find(".//{*}scenario") is not None
            contexts[el.attrib["id"]] = (
                p.findtext("{*}startDate") if p is not None else None,
                p.findtext("{*}endDate") if p is not None else None,
                p.findtext("{*}instant") if p is not None else None,
                has_dims,
            )
        elif local == "unit" and "id" in el.attrib:
            measures = [
                sub.text.strip()
                for sub in el.iter()
                if sub.tag.split("}")[-1] == "measure" and sub.text and sub.text.strip()
            ]
            units[el.attrib["id"]] = "*".join(measures) or el.attrib["id"]

    # Determine dominant quarterly period window (65..110 days) from non-dimensional flow contexts
    flow_windows: list[tuple[date, date, int]] = []
    instant_dates: list[date] = []
    for s_str, e_str, inst_str, has_dims in contexts.values():
        if has_dims:
            continue
        if s_str and e_str:
            try:
                sd = date.fromisoformat(s_str[:10])
                ed = date.fromisoformat(e_str[:10])
                days = (ed - sd).days
                if 65 <= days <= 110:
                    flow_windows.append((sd, ed, days))
            except ValueError:
                pass
        elif inst_str:
            try:
                instant_dates.append(date.fromisoformat(inst_str[:10]))
            except ValueError:
                pass

    target_start: str | None = None
    target_end: str | None = None
    if flow_windows:
        # Select most recent quarterly flow context ending latest
        best_sd, best_ed, _ = max(flow_windows, key=lambda x: (x[1], -x[2]))
        target_start = best_sd.isoformat()
        target_end = best_ed.isoformat()
    elif instant_dates:
        target_end = max(instant_dates).isoformat()

    raw_facts: list[dict[str, Any]] = []
    taxonomy_uri = ""
    for el in root:
        tag = el.tag.split("}")[-1]
        if not taxonomy_uri and "}" in el.tag:
            ns = el.tag.rpartition("}")[0].lstrip("{")
            if "sebi" in ns.lower() or "xbrl" in ns.lower():
                taxonomy_uri = ns
        if not (el.text and el.text.strip()):
            continue
        ctx = contexts.get(el.attrib.get("contextRef", ""))
        if not ctx or ctx[3]:
            continue
        s_d, e_d, inst_d, _ = ctx
        is_target_flow = bool(target_start and target_end and s_d and e_d and s_d[:10] == target_start and e_d[:10] == target_end)
        is_target_instant = bool(target_end and inst_d and inst_d[:10] == target_end)
        if not (is_target_flow or is_target_instant):
            continue
        try:
            num_val = float(el.text.strip())
        except ValueError:
            continue
        raw_unit = units.get(el.attrib.get("unitRef", ""), el.attrib.get("unitRef", "UNKNOWN"))
        raw_facts.append(
            {
                "concept": tag,
                "value": num_val,
                "unit": raw_unit,
                "period_type": "instant" if is_target_instant else "duration",
                "period_start": s_d[:10] if s_d else None,
                "period_end": (inst_d or e_d or "")[:10] or None,
                "context_id": el.attrib.get("contextRef"),
            }
        )

    fact_map = {f["concept"]: f for f in raw_facts}
    mapped_summary: dict[str, Any] = {}
    if "InterestEarned" in fact_map:
        # SEBI Reg 33 Banking XBRL tags
        for cname, key in (
            ("InterestEarned", "interest_income"),
            ("InterestExpended", "interest_expense"),
            ("OtherIncome", "other_income"),
            ("OperatingExpenses", "operating_expenses"),
            ("OperatingProfitBeforeProvisionAndContingencies", "operating_profit"),
            ("ProfitLossForThePeriod", "profit_after_tax"),
            ("Deposits", "deposits"),
            ("Advances", "advances"),
            ("Assets", "total_assets"),
            ("PercentageOfGrossNpa", "gross_npa_ratio"),
            ("PercentageOfNpa", "net_npa_ratio"),
        ):
            if cname in fact_map:
                f = fact_map[cname]
                val = f["value"]
                if "inr" in f["unit"].lower() and "ratio" not in key:
                    mapped_summary[key] = {"value_inr_crore": round(val / 1e7, 2), "raw_inr": val, "concept": cname}
                else:
                    mapped_summary[key] = {
                        "value_pct": round(val * 100.0, 2) if val <= 1.0 else round(val, 2),
                        "concept": cname,
                    }
        if "InterestEarned" in fact_map and "InterestExpended" in fact_map:
            nii_inr = fact_map["InterestEarned"]["value"] - fact_map["InterestExpended"]["value"]
            mapped_summary["net_interest_income"] = {"value_inr_crore": round(nii_inr / 1e7, 2), "raw_inr": nii_inr}
    else:
        for cname, metric_id, mkind in _INDAS_XBRL_MAP:
            if cname in fact_map and metric_id not in mapped_summary:
                f = fact_map[cname]
                val = f["value"]
                if "inr" in f["unit"].lower() and metric_id != "basic_eps":
                    mapped_summary[metric_id] = {"value_inr_crore": round(val / 1e7, 2), "raw_inr": val, "concept": cname}
                else:
                    mapped_summary[metric_id] = {"value": val, "unit": f["unit"], "concept": cname, "kind": mkind}

    return {
        "entity_id": entity.entity_id,
        "display_name": entity.display_name,
        "reporting_scope": reporting_scope,
        "taxonomy": taxonomy_uri or ("in-gaap-banking" if "InterestEarned" in fact_map else "in-indas"),
        "period_start": target_start,
        "period_end": target_end,
        "source_url": source_url,
        "sha256": compute_sha256(xml_bytes),
        "raw_fact_count": len(raw_facts),
        "mapped_metrics": mapped_summary,
    }


def extract_and_stage_nse_xbrl(
    service: CorporateService,
    *,
    entity_key: str,
    xml_path: Path | None = None,
    xbrl_url: str | None = None,
    reporting_scope: str = "standalone",
    period_end: date | None = None,
    stage_to_ledger: bool = True,
    ledger_db_path: Path | None = None,
    cache_dir: Path | None = None,
    reconcile_against_db: Path | None = None,
    approve_and_promote_to_db: Path | None = None,
    deployment_policy: str = "strict_licensing",
) -> dict[str, Any]:
    """Extract newly acquired XBRL filing, optionally stage into IngestionLedger & test promotion cleanly."""
    ent = service.registry.require(entity_key)
    nse_prov = service.providers["nse_corporate"]

    local_file = xml_path
    resolved_url = xbrl_url
    if local_file is not None:
        raw_bytes = local_file.read_bytes()
    elif resolved_url:
        assert_allowed_url(resolved_url, service.registry.provider("nse_corporate").allowed_hosts)
        raw_bytes, sha = nse_prov.download_document_bytes(resolved_url, is_xml=True)
        out_dir = Path("data/provider_cache/corporate/xbrl") / ent.entity_id
        out_dir.mkdir(parents=True, exist_ok=True)
        local_file = out_dir / f"{sha[:16]}.xml"
        local_file.write_bytes(raw_bytes)
    else:
        raise CorporateProviderError("Provide either xml_path or xbrl_url for XBRL extraction.")

    parsed = parse_indian_xbrl_facts(
        raw_bytes,
        entity=ent,
        reporting_scope=reporting_scope,
        source_url=resolved_url,
    )
    eff_period_end = period_end or (date.fromisoformat(parsed["period_end"]) if parsed.get("period_end") else None)

    staging_report: dict[str, Any] | None = None
    reconcile_report: dict[str, Any] | None = None
    promotion_report: dict[str, Any] | None = None

    if stage_to_ledger and ent.fundamental_company_id and eff_period_end is not None:
        import dataclasses
        from quantour.ingestion.promotion import approve_observations, promote_observations
        from quantour.ingestion.reconciler import reconcile_staged_observations
        from quantour.ingestion.registry import load_ingestion_registry
        from quantour.ingestion.staging import DEFAULT_LEDGER_PATH, IngestionLedger, stage_provider_acquisition
        from quantour.providers.cache import ProviderCache
        from quantour.providers.nse import NseXbrlProvider

        reg = load_ingestion_registry()
        cache = ProviderCache(cache_dir or Path("data/provider_cache"))
        nse_xbrl = NseXbrlProvider(cache)
        fallback_name = local_file.name if local_file.suffix.lower() in {".xml", ".xbrl"} else f"{local_file.stem}.xml"
        filing_url = resolved_url or f"https://nsearchives.nseindia.com/corporate/xbrl/{parsed['sha256'][:16]}_{fallback_name}"
        filing_meta = {
            "entity_id": ent.fundamental_company_id,
            "symbol": ent.nse_symbol or ent.fundamental_company_id.upper(),
            "period_end": eff_period_end.isoformat(),
            "scope": reporting_scope,
            "filing_url": filing_url,
            "filed_at": datetime.now(UTC).isoformat(),
            "local_path": str(local_file),
            "catalog_sha256": parsed["sha256"],
            "checksum_sha256": parsed["sha256"],
            "sha256": parsed["sha256"],
        }
        acq = nse_xbrl.facts(filing_meta, path=local_file, offline=False, refresh=True)
        ledger = IngestionLedger(ledger_db_path or DEFAULT_LEDGER_PATH)
        st_res = stage_provider_acquisition(
            ledger,
            acq,
            reg,
            company_identifier=ent.fundamental_company_id,
            source_key=f"nse:{ent.fundamental_company_id}:{filing_url}",
        )
        staging_report = dataclasses.asdict(st_res)
        rec_target = approve_and_promote_to_db or reconcile_against_db or DEFAULT_DB_PATH
        rec_res = reconcile_staged_observations(
            ledger,
            reg,
            company_id=ent.fundamental_company_id,
            target_db_path=rec_target if Path(rec_target).exists() else None,
            allow_restricted_internal=True,
        )
        reconcile_report = dataclasses.asdict(rec_res)
        batch_counts: dict[str, int] = {
            "total": 0,
            "valid_total": 0,
            "reconciled_match": 0,
            "primary_wins": 0,
            "single_source_verified": 0,
            "restatement_pending": 0,
            "quarantined_conflict": 0,
            "agreement_without_authority_blocked": 0,
        }
        resolved_target_scope = (
            _CONSOLIDATED_SCOPE_BY_CO.get(ent.fundamental_company_id or "", "consolidated")
            if reporting_scope == "consolidated"
            else _STANDALONE_SCOPE_BY_CO.get(ent.fundamental_company_id or "", "standalone")
            if reporting_scope == "standalone"
            else reporting_scope
        )
        if ent.entity_id == "rjil":
            resolved_target_scope = "rjil_standalone"
        with ledger.connect() as lconn:
            if st_res.skipped_unchanged:
                q_rows = lconn.execute(
                    """
                    SELECT reconciliation_status, validation_status, COUNT(*) AS cnt
                    FROM staged_observations
                    WHERE company_id = ? AND period_id = ? AND reporting_scope = ? AND source_url = ?
                    GROUP BY reconciliation_status, validation_status
                    """,
                    [
                        ent.fundamental_company_id,
                        f"{eff_period_end.year}-Q{(eff_period_end.month - 1) // 3 + 1}",
                        resolved_target_scope,
                        filing_url,
                    ],
                ).fetchall()
            else:
                q_rows = lconn.execute(
                    """
                    SELECT reconciliation_status, validation_status, COUNT(*) AS cnt
                    FROM staged_observations
                    WHERE batch_id = ?
                    GROUP BY reconciliation_status, validation_status
                    """,
                    [st_res.batch_id],
                ).fetchall()
            for row in q_rows:
                cnt = int(row["cnt"])
                batch_counts["total"] += cnt
                if row["validation_status"] in {"valid", "quarantined"}:
                    batch_counts["valid_total"] += cnt
                r_st = str(row["reconciliation_status"] or "")
                if r_st in batch_counts:
                    batch_counts[r_st] += cnt
        reconcile_report["batch_id"] = st_res.batch_id
        reconcile_report["batch_reconciliation"] = batch_counts

        if approve_and_promote_to_db is not None:
            app_res = approve_observations(
                ledger,
                company_id=ent.fundamental_company_id,
                approver="part2_corporate_pipeline",
                note="Automated XBRL verification test/workflow",
                allow_restatement=True,
                deployment_policy=deployment_policy,
            )
            prom_res = promote_observations(
                ledger,
                reg,
                target_db_path=approve_and_promote_to_db,
                company_id=ent.fundamental_company_id,
                dry_run=False,
                operator="part2_corporate_pipeline",
                allow_restatement=True,
                deployment_policy=deployment_policy,
            )
            promotion_report = {
                "approved": dataclasses.asdict(app_res),
                "promoted": dataclasses.asdict(prom_res),
            }

    return {
        "parsed": parsed,
        "local_path": str(local_file),
        "staging": staging_report,
        "reconciliation": reconcile_report,
        "promotion": promotion_report,
    }


_STANDALONE_SCOPE_BY_CO: dict[str, str] = {
    "hdfc": "hdfc_standalone",
    "icici": "icici_standalone",
    "axis": "axis_standalone",
    "airtel": "airtel_standalone",
    "jio": "jpl_standalone",
    "rjil": "rjil_standalone",
    "vi": "vi_standalone",
}

_CONSOLIDATED_SCOPE_BY_CO: dict[str, str] = {
    "hdfc": "hdfc_consolidated",
    "icici": "icici_consolidated",
    "axis": "axis_consolidated",
    "airtel": "consolidated_group",
    "jio": "digital_services_jpl",
    "vi": "consolidated_india",
}


def _prev_calendar_period(period_id: str) -> str | None:
    """Return the chronologically adjacent prior calendar quarter (`2026-Q1` -> `2025-Q4`), or None."""
    m = re.fullmatch(r"(\d{4})-Q([1-4])", period_id.strip())
    if not m:
        return None
    yr, q = int(m.group(1)), int(m.group(2))
    return f"{yr - 1}-Q4" if q == 1 else f"{yr}-Q{q - 1}"


def _compare_xbrl_to_warehouse(
    parsed: dict[str, Any],
    wh_metrics: dict[str, float],
) -> dict[str, Any]:
    """Compare parsed XBRL mapped metrics directly against verified warehouse metric values."""
    matched: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    for mid, val_obj in (parsed.get("mapped_metrics") or {}).items():
        if mid not in wh_metrics or not isinstance(val_obj, dict):
            continue
        if "value_inr_crore" in val_obj:
            x_val = float(val_obj["value_inr_crore"])
        elif "value_pct" in val_obj:
            x_val = float(val_obj["value_pct"])
        elif "value" in val_obj and isinstance(val_obj["value"], (int, float)):
            x_val = float(val_obj["value"])
        else:
            continue
        w_val = float(wh_metrics[mid])
        abs_diff = abs(x_val - w_val)
        rel_diff = abs_diff / max(abs(w_val), 1e-9)
        entry = {
            "metric_id": mid,
            "xbrl_value": round(x_val, 4),
            "warehouse_value": round(w_val, 4),
            "abs_diff": round(abs_diff, 4),
            "rel_diff": round(rel_diff, 6),
        }
        if abs_diff <= 1.0 or rel_diff <= 0.015:
            matched.append(entry)
        else:
            mismatches.append(entry)
    return {
        "comparable_count": len(matched) + len(mismatches),
        "matched_count": len(matched),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def _resolve_digest_scope(company_id: str, industry: str, requested_scope: str | None) -> str | None:
    """Resolve user-supplied scope or alias without cross-contaminating standalone vs consolidated KPIs."""
    if not requested_scope:
        return None
    raw = str(requested_scope).strip().lower()
    if raw in {"consolidated", "banking_consolidated", "consolidated_group"}:
        return _CONSOLIDATED_SCOPE_BY_CO.get(company_id, raw)
    if raw in {"standalone", "banking_standalone"}:
        return _STANDALONE_SCOPE_BY_CO.get(company_id, raw)
    return raw


def process_earnings_releases(
    service: CorporateService,
    *,
    entity_key: str | None = None,
    download_xbrl: bool = True,
    stage_to_ledger: bool = True,
    ledger_db_path: Path | None = None,
    target_db_path: Path | None = None,
    cache_dir: Path | None = None,
    xbrl_dir: Path | None = None,
    limit: int = 120,
    only_pending: bool = True,
) -> dict[str, Any]:
    """Advance earnings releases past discovery via warehouse verification & automated XBRL staging."""
    if service.read_only:
        raise PermissionError("Cannot process earnings releases on a read-only CorporateService.")
    service.ensure_initialized()
    eid = service.registry.require(entity_key).entity_id if entity_key else None
    candidates = service.store.query_earnings_releases(
        entity_id=eid, only_pending=only_pending, limit=limit,
    )
    if not candidates:
        return {
            "evaluated": 0,
            "updated": 0,
            "xbrl_staged": 0,
            "staging_batch_ids": [],
            "verified_in_warehouse": 0,
            "statuses": {},
        }

    docs_list = service.store.query_documents(entity_id=eid, limit=500)
    docs_by_id = {d.document_id: d for d in docs_list}
    docs_by_url = {d.source_url: d for d in docs_list if d.source_url}
    db_file = target_db_path or DEFAULT_DB_PATH
    warehouse_periods_cache: dict[str, set[str]] = {}
    warehouse_scopes_cache: dict[str, set[tuple[str, str]]] = {}
    warehouse_values_cache: dict[str, dict[tuple[str, str], dict[str, float]]] = {}

    def _warehouse_lookup(
        fund_cid: str | None,
    ) -> tuple[set[str], set[tuple[str, str]], dict[tuple[str, str], dict[str, float]]]:
        if not fund_cid or not Path(db_file).exists():
            return set(), set(), {}
        if fund_cid not in warehouse_periods_cache:
            try:
                obs_df = query_valid_observations(db=None, db_path=db_file, company_id=fund_cid)
                if obs_df.empty:
                    warehouse_periods_cache[fund_cid] = set()
                    warehouse_scopes_cache[fund_cid] = set()
                    warehouse_values_cache[fund_cid] = {}
                else:
                    warehouse_periods_cache[fund_cid] = {str(p) for p in obs_df["period_id"].dropna().unique()}
                    warehouse_scopes_cache[fund_cid] = {
                        (str(row["period_id"]), str(row["reporting_scope"]))
                        for _, row in obs_df[["period_id", "reporting_scope"]].drop_duplicates().iterrows()
                    }
                    vals_map: dict[tuple[str, str], dict[str, float]] = {}
                    for _, row in obs_df.iterrows():
                        if row["canonical_value"] is None or str(row["canonical_value"]) == "nan":
                            continue
                        try:
                            fval = float(row["canonical_value"])
                        except (TypeError, ValueError):
                            continue
                        key = (str(row["period_id"]), str(row["reporting_scope"]))
                        vals_map.setdefault(key, {})[str(row["metric_id"])] = fval
                    warehouse_values_cache[fund_cid] = vals_map
            except Exception:
                warehouse_periods_cache[fund_cid] = set()
                warehouse_scopes_cache[fund_cid] = set()
                warehouse_values_cache[fund_cid] = {}
        return warehouse_periods_cache[fund_cid], warehouse_scopes_cache[fund_cid], warehouse_values_cache[fund_cid]

    updated_releases: list[EarningsReleaseRecord] = []
    updated_docs = []
    staging_batch_ids: set[str] = set()
    xbrl_staged_cnt = 0
    verified_wh_cnt = 0
    status_counts: dict[str, int] = {}
    nse_prov = service.providers.get("nse_corporate")
    out_xbrl_root = xbrl_dir or Path("data/provider_cache/corporate/xbrl")

    for rel in candidates:
        ent = service.registry.require(rel.entity_id)
        wh_periods, wh_scope_pairs, wh_vals_by_key = _warehouse_lookup(ent.fundamental_company_id)
        expected_scope = _resolve_digest_scope(ent.fundamental_company_id or ent.entity_id, ent.industry, rel.reporting_scope)
        scope_candidates = [
            s
            for s in (
                expected_scope,
                _CONSOLIDATED_SCOPE_BY_CO.get(ent.fundamental_company_id or "") if rel.reporting_scope == "consolidated" else None,
                _STANDALONE_SCOPE_BY_CO.get(ent.fundamental_company_id or "") if rel.reporting_scope == "standalone" else None,
            )
            if s
        ]
        matched_wh_scope = next((sc for sc in scope_candidates if (rel.calendar_period, sc) in wh_scope_pairs), None)
        in_warehouse = matched_wh_scope is not None
        wh_metrics = wh_vals_by_key.get((rel.calendar_period, matched_wh_scope), {}) if matched_wh_scope else {}

        # Inspect associated document states (RAG indexing + local XBRL path)
        assoc_docs = [docs_by_id[did] for did in rel.associated_document_ids if did in docs_by_id]
        rag_status = rel.rag_indexing_status
        if any(d.lifecycle_status == "indexed" for d in assoc_docs):
            rag_status = "indexed"
        elif any(d.lifecycle_status == "chunked" for d in assoc_docs):
            rag_status = "chunked"

        xbrl_url: str | None = None
        xbrl_doc = next((d for d in assoc_docs if d.file_format in {"xbrl", "xml"} and d.source_url), None)
        if xbrl_doc is not None:
            xbrl_url = xbrl_doc.source_url
        if not xbrl_url:
            for prov_entry in rel.source_provenance:
                if isinstance(prov_entry, dict) and prov_entry.get("xbrl"):
                    xbrl_url = str(prov_entry["xbrl"]).strip() or None
                    if xbrl_url:
                        break
        if xbrl_url and xbrl_doc is None:
            xbrl_doc = docs_by_url.get(xbrl_url)

        ext_status = rel.extraction_status
        ing_status = rel.ingestion_status
        prov_list = list(rel.source_provenance)

        is_gov_xbrl = bool(xbrl_url and "GOVERNANCE" in xbrl_url.upper())
        if is_gov_xbrl:
            ext_status = "non_financial_xbrl"
            ing_status = "skipped_non_financial"
        elif xbrl_url or (xbrl_doc and xbrl_doc.local_path and Path(xbrl_doc.local_path).is_file()):
            local_xml: Path | None = (
                Path(xbrl_doc.local_path)
                if (xbrl_doc and xbrl_doc.local_path and Path(xbrl_doc.local_path).is_file())
                else None
            )
            if local_xml is None and xbrl_url and download_xbrl and nse_prov is not None:
                try:
                    raw_xml, xml_sha = nse_prov.download_document_bytes(xbrl_url, is_xml=True)
                    ent_dir = out_xbrl_root / ent.entity_id
                    ent_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"{xbrl_doc.document_id}.xml" if xbrl_doc else f"{xml_sha[:16]}.xml"
                    local_xml = ent_dir / fname
                    local_xml.write_bytes(raw_xml)
                    if xbrl_doc is not None:
                        updated_docs.append(
                            xbrl_doc.model_copy(
                                update={
                                    "local_path": str(local_xml.resolve()),
                                    "sha256": xml_sha,
                                    "file_size_bytes": len(raw_xml),
                                    "lifecycle_status": (
                                        xbrl_doc.lifecycle_status
                                        if xbrl_doc.lifecycle_status in {"extracted", "chunked", "indexed"}
                                        else "checksum_verified"
                                    ),
                                    "acquired_at_utc": xbrl_doc.acquired_at_utc or datetime.now(UTC),
                                }
                            )
                        )
                except Exception as exc:
                    ext_status = "xbrl_download_failed"
                    ing_status = "download_failed"
                    download_error = {
                        "pipeline_stage": "xbrl_download_failed",
                        "pipeline_note": f"XBRL download failed: {str(exc)[:180]}",
                    }
                    # Keep repeated timeouts from pushing the original filing URL out of provenance.
                    if prov_list and prov_list[-1].get("pipeline_stage") == "xbrl_download_failed":
                        prov_list[-1] = download_error
                    else:
                        prov_list.append(download_error)

            if local_xml is not None and local_xml.is_file():
                try:
                    stage_out = extract_and_stage_nse_xbrl(
                        service,
                        entity_key=rel.entity_id,
                        xml_path=local_xml,
                        xbrl_url=xbrl_url,
                        reporting_scope=rel.reporting_scope,
                        period_end=rel.period_end,
                        stage_to_ledger=stage_to_ledger,
                        ledger_db_path=ledger_db_path,
                        cache_dir=cache_dir,
                        reconcile_against_db=db_file if Path(db_file).exists() else None,
                        approve_and_promote_to_db=None,
                    )
                    parsed = stage_out["parsed"]
                    st_info = stage_out.get("staging") or {}
                    if st_info.get("batch_id"):
                        staging_batch_ids.add(st_info["batch_id"])
                    rec_info = stage_out.get("reconciliation") or {}
                    batch_rec = rec_info.get("batch_reconciliation") or {}
                    wh_cmp = _compare_xbrl_to_warehouse(parsed, wh_metrics)
                    ext_status = "xbrl_extracted"

                    if rec_info:
                        rec_matches = int(batch_rec["reconciled_match"]) if batch_rec else int(rec_info.get("reconciled_matches", 0))
                        rec_restatements = int(batch_rec["restatement_pending"]) if batch_rec else int(rec_info.get("restatements_detected", 0))
                        rec_conflicts = int(batch_rec["quarantined_conflict"]) if batch_rec else int(rec_info.get("quarantined_conflicts", 0))
                    else:
                        rec_matches = wh_cmp["matched_count"]
                        rec_restatements = 0
                        rec_conflicts = wh_cmp["mismatch_count"]

                    prov_entry = {
                        "pipeline_stage": "xbrl_processed",
                        "taxonomy": parsed.get("taxonomy"),
                        "raw_fact_count": parsed.get("raw_fact_count"),
                        "mapped_metrics": sorted(parsed.get("mapped_metrics", {}).keys()),
                        "staged_valid_count": st_info.get("valid_count"),
                        "reconciled_matches": rec_matches,
                        "warehouse_matched_count": wh_cmp["matched_count"],
                        "warehouse_mismatch_count": wh_cmp["mismatch_count"],
                        "warehouse_mismatches": wh_cmp["mismatches"][:5],
                        "processed_at_utc": datetime.now(UTC).isoformat(),
                    }
                    scoped_conflicts = [
                        c
                        for c in (rec_info.get("conflict_details") or [])
                        if isinstance(c, dict)
                        and c.get("period_id") == rel.calendar_period
                        and c.get("reporting_scope") in {matched_wh_scope, expected_scope}
                    ]
                    if ent.fundamental_company_id is None:
                        prov_entry["pipeline_note"] = (
                            f"Reference disclosure for {ent.display_name}; outside 6-company fundamental warehouse perimeter."
                        )

                    if not (
                        prov_list
                        and isinstance(prov_list[-1], dict)
                        and prov_list[-1].get("pipeline_stage") == "xbrl_processed"
                        and prov_list[-1].get("reconciled_matches") == rec_matches
                        and prov_list[-1].get("warehouse_mismatch_count") == wh_cmp["mismatch_count"]
                        and prov_list[-1].get("warehouse_matched_count") == wh_cmp["matched_count"]
                    ):
                        prov_list.append(prov_entry)

                    if wh_cmp["mismatch_count"] > 0 or rec_restatements > 0 or bool(scoped_conflicts):
                        ing_status = "restatement_or_conflict_needs_review"
                        xbrl_staged_cnt += 1
                    elif rec_info:
                        staged_valid = int(st_info.get("valid_count") or 0)
                        if batch_rec:
                            staged_valid = max(
                                staged_valid,
                                int(batch_rec.get("reconciled_match", 0))
                                + int(batch_rec.get("primary_wins", 0))
                                + int(batch_rec.get("single_source_verified", 0)),
                            )
                        if rec_matches > 0 and rec_conflicts == 0:
                            ing_status = "verified_in_warehouse"
                        elif staged_valid > 0 or rec_conflicts > 0:
                            ing_status = "staged_needs_review"
                            xbrl_staged_cnt += 1
                        elif parsed.get("raw_fact_count", 0) > 0:
                            ing_status = "extracted_needs_review"
                            xbrl_staged_cnt += 1
                        else:
                            ing_status = "xbrl_empty"
                    else:
                        if wh_cmp["matched_count"] > 0 and in_warehouse:
                            ing_status = "verified_in_warehouse"
                        elif parsed.get("raw_fact_count", 0) > 0:
                            ing_status = "extracted_needs_review"
                            xbrl_staged_cnt += 1
                        else:
                            ing_status = "xbrl_empty"
                except Exception as exc:
                    # Fallback to safe standalone XML parse without failing whole release queue
                    try:
                        parsed_only = parse_indian_xbrl_facts(
                            local_xml.read_bytes(),
                            entity=ent,
                            reporting_scope=rel.reporting_scope,
                            source_url=xbrl_url,
                        )
                        wh_cmp = _compare_xbrl_to_warehouse(parsed_only, wh_metrics)
                        ext_status = "xbrl_parsed"
                        ing_status = (
                            "restatement_or_conflict_needs_review"
                            if wh_cmp["mismatch_count"] > 0
                            else "validation_review_needed"
                        )
                        prov_list.append(
                            {
                                "pipeline_stage": "xbrl_parsed_with_warning",
                                "warning": str(exc)[:180],
                                "raw_fact_count": parsed_only.get("raw_fact_count"),
                                "warehouse_matched_count": wh_cmp["matched_count"],
                                "warehouse_mismatch_count": wh_cmp["mismatch_count"],
                            }
                        )
                    except Exception as inner_exc:
                        ext_status = "xbrl_parse_failed"
                        ing_status = "failed"
                        prov_list.append({"pipeline_note": f"XBRL parse failed: {str(inner_exc)[:180]}"})
            elif ext_status == "discovered":
                ext_status = "xbrl_pending_download"
                ing_status = "awaiting_download"
        else:
            # Integrated PDF fallback summary when a financial release lacks an XBRL filing
            pdf_docs = [d for d in assoc_docs if d.file_format == "pdf" and d.local_path and Path(d.local_path).is_file()]
            pdf_note: dict[str, Any] | None = None
            if pdf_docs:
                try:
                    import pymupdf
                    pfile = Path(pdf_docs[0].local_path or "")
                    with pymupdf.open(pfile) as pdf:
                        pages_preview = "\n".join((pdf[i].get_text() or "")[:1500] for i in range(min(3, len(pdf))))
                    pdf_note = {
                        "pipeline_stage": "pdf_text_scanned",
                        "document_id": pdf_docs[0].document_id,
                        "title": pdf_docs[0].title,
                        "has_numeric_tables": bool(re.search(r"\b\d[\d,]{2,}(?:\.\d+)?\b", pages_preview)),
                    }
                    prov_list.append(pdf_note)
                except Exception:
                    pdf_note = None
            if in_warehouse and rel.revision_status != "revised":
                ext_status = "warehouse_backed"
                ing_status = "verified_in_warehouse"
            elif pdf_note is not None or any(d.lifecycle_status in {"indexed", "chunked", "extracted"} for d in assoc_docs):
                ext_status = "document_extracted"
                ing_status = "document_review_pending"
            else:
                ext_status = "no_xbrl_attachment"
                ing_status = "manual_review_needed"

        if ing_status == "verified_in_warehouse":
            verified_wh_cnt += 1
        status_counts[ing_status] = status_counts.get(ing_status, 0) + 1

        if (
            ext_status != rel.extraction_status
            or ing_status != rel.ingestion_status
            or rag_status != rel.rag_indexing_status
            or prov_list != rel.source_provenance
        ):
            updated_releases.append(
                rel.model_copy(
                    update={
                        "extraction_status": ext_status,
                        "ingestion_status": ing_status,
                        "rag_indexing_status": rag_status,
                        "source_provenance": prov_list[-6:],
                    }
                )
            )

    if updated_docs:
        service.store.upsert_documents(updated_docs)
    if updated_releases:
        service.store.upsert_earnings_releases(updated_releases)

    return {
        "evaluated": len(candidates),
        "updated": len(updated_releases),
        "xbrl_staged": xbrl_staged_cnt,
        "staging_batch_ids": sorted(staging_batch_ids),
        "verified_in_warehouse": verified_wh_cnt,
        "statuses": status_counts,
    }


def refresh_calendar_statuses(events: list[EarningsCalendarEventRecord], *, as_of: date | None = None) -> list[dict[str, Any]]:
    """Annotate calendar events with confirmation clarity without fabricating unverified outcomes."""
    today = as_of or date.today()
    out: list[dict[str, Any]] = []
    for ev in events:
        status = ev.confirmation_status
        status_note = ev.methodology_note or ""
        if ev.scheduled_date < today and status == "tentative":
            status_note = (status_note + " Past tentative date; awaiting official exchange confirmation/results.").strip()
        elif ev.scheduled_date < today and status == "confirmed" and ev.event_type == "board_meeting":
            status = "completed"
        out.append(
            {
                **ev.model_dump(mode="json"),
                "effective_status": status,
                "is_upcoming": ev.scheduled_date >= today and ev.cancellation_status != "cancelled",
                "status_note": status_note or None,
            }
        )
    return out


def build_earnings_calendar(
    service: CorporateService,
    *,
    entity_key: str | None = None,
    industry: str | None = None,
    upcoming_only: bool = False,
    limit: int = 100,
) -> dict[str, Any]:
    """Assemble earnings calendar combining confirmed board meetings, tentative windows, and completed dates."""
    if entity_key:
        ent = service.registry.require(entity_key)
        raw = service.list_calendar(entity_key=ent.entity_id, upcoming_only=upcoming_only, limit=limit)
    else:
        raw = service.list_calendar(upcoming_only=upcoming_only, limit=limit * 2)
        if industry:
            allowed_eids = {e.entity_id for e in service.registry.entities(industry=industry)}
            raw = [c for c in raw if c.entity_id in allowed_eids]
        raw = raw[:limit]

    items = refresh_calendar_statuses(raw)
    items.sort(key=lambda x: x["scheduled_date"], reverse=not upcoming_only)
    return {
        "total": len(items),
        "upcoming_count": sum(1 for i in items if i["is_upcoming"]),
        "confirmed_count": sum(1 for i in items if i["effective_status"] in {"confirmed", "completed"}),
        "tentative_count": sum(1 for i in items if i["effective_status"] == "tentative"),
        "methodology_note": _CALENDAR_SCOPE_NOTE,
        "items": items,
    }


def summarize_earnings_releases(
    service: CorporateService,
    entity_key: str,
    *,
    limit: int = 24,
) -> dict[str, Any]:
    """Track earnings releases per quarter separated cleanly into standalone vs consolidated scopes."""
    ent = service.registry.require(entity_key)
    releases = service.list_earnings_releases(entity_key=ent.entity_id, limit=limit * 2)

    by_period: dict[str, dict[str, Any]] = {}
    for rel in releases:
        bucket = by_period.setdefault(
            rel.calendar_period,
            {
                "calendar_period": rel.calendar_period,
                "financial_year": rel.financial_year,
                "fiscal_quarter": rel.fiscal_quarter,
                "period_end": str(rel.period_end) if rel.period_end else None,
                "announcement_date": str(rel.announcement_date) if rel.announcement_date else None,
                "accounting_standard": rel.accounting_standard,
                "scopes": {},
                "available_scopes": [],
            },
        )
        bucket["scopes"][rel.reporting_scope] = rel.model_dump(mode="json")
        if rel.reporting_scope not in bucket["available_scopes"]:
            bucket["available_scopes"].append(rel.reporting_scope)

    ordered = sorted(by_period.values(), key=lambda b: b["calendar_period"], reverse=True)[:limit]
    return {
        "entity_id": ent.entity_id,
        "display_name": ent.display_name,
        "available_scopes": ent.available_scopes,
        "accounting_standard": ent.accounting_standard,
        "period_count": len(ordered),
        "periods": ordered,
        "relationships": [r.model_dump(mode="json") for r in service.registry.relationships_for(ent.entity_id)],
    }


def build_earnings_digest(
    service: CorporateService,
    entity_key: str,
    *,
    reporting_scope: str | None = None,
    fundamental_db_path: Path | None = None,
    corporate_index_dir: Path | None = None,
    base_index_dir: Path | None = None,
) -> dict[str, Any]:
    """Synthesize quantitative KPI performance + QoQ/YoY deltas + disclosure changes + evidence citations."""
    ent = service.registry.require(entity_key)
    db_path = fundamental_db_path or DEFAULT_DB_PATH
    releases_summary = summarize_earnings_releases(service, ent.entity_id, limit=12)

    # Pull verified fundamental KPIs from warehouse if mapped (`fundamental_company_id`: jio, airtel, vi, hdfc, icici, axis)
    kpis: list[dict[str, Any]] = []
    entity_note: str | None = None
    if ent.entity_id == "jio":
        entity_note = (
            "Jio Platforms Limited (JPL) listed Oct 2026 (Sep 2026 Q2 FY27 integrated XBRL filings acquired). "
            "Historical fundamental warehouse rows under `jio` represent Reliance Jio Infocomm Ltd (RJIL, subsidiary)."
        )
    elif ent.entity_id == "reliance":
        entity_note = (
            "Reliance Industries Limited (RELIANCE) is covered as corporate disclosure entity (nse_corporate/IR/actions); "
            "stand-alone RIL conglomerate fundamentals are not stored under the telecom/banking fundamental table."
        )

    fund_cid = ent.fundamental_company_id
    primary_scope: str | None = None
    undisclosed_in_scope: list[str] = []
    if fund_cid and Path(db_path).exists():
        try:
            df = query_valid_observations(db=None, db_path=db_path, company_id=fund_cid)
            if not df.empty:
                from quantour.reports.orchestrator import INDIA_PRIMARY_SCOPES

                primary_scope = _resolve_digest_scope(fund_cid, ent.industry, reporting_scope) or INDIA_PRIMARY_SCOPES.get(fund_cid)
                target_metrics = (
                    ["net_interest_income", "profit_after_tax", "net_interest_margin", "gross_npa_ratio", "net_npa_ratio", "cet1_ratio", "roa", "deposits", "advances"]
                    if ent.industry == "banking"
                    else ["revenue", "ebitda", "ebitda_margin", "arpu", "subscribers", "capex"]
                )
                for mid in target_metrics:
                    sub = df[df["metric_id"] == mid]
                    if primary_scope:
                        # Strictly isolate requested scope; NEVER fall back to standalone/other scopes!
                        sub = sub[sub["reporting_scope"] == primary_scope]
                    elif not sub.empty:
                        for pref in ("standalone", "consolidated"):
                            cand = sub[sub["reporting_scope"] == pref]
                            if not cand.empty:
                                sub = cand
                                break
                    sub = sub.dropna(subset=["canonical_value"])
                    if sub.empty:
                        undisclosed_in_scope.append(mid)
                        continue
                    sub = sub.sort_values("period_id")
                    latest = sub.iloc[-1]
                    # Strictly compare QoQ against the chronologically adjacent prior quarter (never skip missing quarters)
                    lat_p = str(latest["period_id"])
                    prev_p = _prev_calendar_period(lat_p)
                    prev = None
                    if prev_p:
                        prev_sub = sub[sub["period_id"] == prev_p]
                        if not prev_sub.empty:
                            prev = prev_sub.iloc[-1]
                    # YoY match: same quarter last year
                    yoy_row = None
                    if re.match(r"^\d{4}-Q[1-4]$", lat_p):
                        yoy_p = f"{int(lat_p[:4]) - 1}{lat_p[4:]}"
                        yoy_sub = sub[sub["period_id"] == yoy_p]
                        if not yoy_sub.empty:
                            yoy_row = yoy_sub.iloc[-1]

                    lat_val = float(latest["canonical_value"]) if latest["canonical_value"] is not None else None
                    prev_val = float(prev["canonical_value"]) if prev is not None and prev["canonical_value"] is not None else None
                    yoy_val = float(yoy_row["canonical_value"]) if yoy_row is not None and yoy_row["canonical_value"] is not None else None

                    qoq_pct = round(((lat_val - prev_val) / abs(prev_val)) * 100.0, 2) if (lat_val is not None and prev_val) else None
                    yoy_pct = round(((lat_val - yoy_val) / abs(yoy_val)) * 100.0, 2) if (lat_val is not None and yoy_val) else None
                    qoq_diff = round(lat_val - prev_val, 2) if (lat_val is not None and prev_val is not None) else None

                    kpis.append(
                        {
                            "metric_id": mid,
                            "latest_period": lat_p,
                            "latest_value": lat_val,
                            "unit": str(latest["canonical_unit"]),
                            "reporting_scope": str(latest["reporting_scope"]),
                            "source_id": str(latest["source_id"]),
                            "qoq_baseline_period": prev_p if prev is not None else None,
                            "qoq_change_pct": qoq_pct,
                            "qoq_change_abs": qoq_diff,
                            "yoy_change_pct": yoy_pct,
                        }
                    )
        except Exception:
            pass

    # Detect key qualitative disclosure events / revisions around earnings
    events, _ = service.store.query_events(entity_id=ent.entity_id, limit=40)
    revisions = [
        ev.model_dump(mode="json")
        for ev in events
        if any(tok in ev.canonical_title.lower() for tok in ("revis", "corrigend", "addend", "clarification"))
    ]
    significant_updates = [
        {
            "event_id": ev.event_id,
            "date": str(ev.event_date or ev.publication_timestamp_utc.date()),
            "category": ev.primary_category,
            "title": ev.canonical_title,
            "materiality": ev.materiality,
        }
        for ev in events
        if ev.primary_category in {"financial_results", "earnings_call", "investor_presentation", "management_change", "dividend", "acquisition", "credit_rating"}
    ][:12]

    # Pull management commentary / evidence passages via RAG if available
    evidence_citations: list[dict[str, Any]] = []
    try:
        from quantour.corporate.documents import search_corporate_and_base_rag

        rag_hits = search_corporate_and_base_rag(
            f"{ent.display_name} quarterly financial performance management commentary outlook margin growth",
            entity_key=ent.entity_id,
            top_k=4,
            corporate_index_dir=corporate_index_dir,
            base_index_dir=base_index_dir,
        )
        evidence_citations = rag_hits.get("citations", [])
    except Exception:
        evidence_citations = []

    return {
        "entity_id": ent.entity_id,
        "display_name": ent.display_name,
        "industry": ent.industry,
        "reporting_scope": primary_scope,
        "undisclosed_in_scope": undisclosed_in_scope,
        "entity_note": entity_note,
        "latest_releases": releases_summary["periods"][:4],
        "kpi_changes": kpis,
        "revisions_detected": revisions,
        "significant_recent_disclosures": significant_updates,
        "evidence_citations": evidence_citations,
        "calendar": build_earnings_calendar(service, entity_key=ent.entity_id, upcoming_only=True, limit=5)["items"],
    }
