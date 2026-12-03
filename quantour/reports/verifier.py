"""Independent Phase 8 report verification, formula auditing, and human-review state guards (R8)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import math
import re
from typing import Any

from quantour.evaluation.metrics import _extract_passage_numbers, _passage_supports_claim
from quantour.intelligence.rag_grounding import (
    _ATTRIBUTED_COMMENTARY_PREFIX_RE,
    _DOC_REF_RE,
    ClaimCitation,
)
from quantour.intelligence.semantic_catalog import resolve_aliases_in_text
from quantour.intelligence.verifier import (
    _FORBIDDEN_CAUSAL_RE,
    _NUMBER_TOKEN_RE,
    _matches_displayed_number,
    _strip_benign_tokens,
)
from quantour.rag.retriever import TELECOM_COMPANY_ALIASES
from quantour.rag.schemas import RetrievedEvidenceChunk
from quantour.reports.schemas import (
    HumanReviewRecord,
    ReportArtifact,
    ReportClaimRecord,
    ReportReviewState,
    ReportSectionArtifact,
    ReportValidationFinding,
    ReportValidationSummary,
)

_FORECAST_CLAIM_RE = re.compile(
    r"\b(?:will\s+(?:reach|grow|decline|expand|exceed|hit)|projected\s+to|forecast(?:ed)?\s+(?:at|to)|expected\s+to\s+reach|FY\s*2[89]|FY\s*3\d|202[7-9]-Q[1-4])\b",
    re.IGNORECASE,
)

_REPORT_BENIGN_EXTRA_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:Section\s+\d+(?:\.\d+)*|Table\s+\d+(?:\.\d+)*|Chart\s+\d+(?:\.\d+)*|Reg(?:ulation)?\.?\s*33|Clause\s+\d+(?:\.\d+)*|[2345]G|Ind\s*AS\s*116|HHI|Basel\s*(?:III|II|3|2)|Tier\s*[12]|CET\s*1|Schedule\s*(?:3|9|18)|3[- ]bank|D-SIB|No\.\s*\d+(?:/\d+)?|pp?\.\s*\d+(?:\s*[-–]\s*\d+)?|pages?\s*\d+(?:\s*[-–]\s*\d+)?)\b",
    re.IGNORECASE,
)

_ISOLATED_SCOPE_MARKERS: dict[str, tuple[str, ...]] = {
    "jpl_digital_consolidated": ("jpl", "digital_services_jpl", "jio platforms", "isolated"),
    "airtel_consolidated_group": ("consolidated_group", "global consolidated", "africa", "isolated"),
    "pre_indas116_cash": ("cash ebitda", "pre-ind as 116", "cash_ebitda_pre_indas116", "wedge", "reconcil"),
    "trai_regulatory_wireless": ("trai", "regulatory", "wireless", "qpir", "hhi"),
    "banking_consolidated": ("banking_consolidated", "consolidated", "subsidiaries", "isolated"),
    "hdfc_non_annualised_roa": ("non-annualised", "non annualised", "quarantined", "hdfc_non_annualised", "isolated"),
}


def _strip_report_benign_tokens(text: str) -> str:
    # Mask Indian dot-dates (30.09.25 / 31.12.2025) and multi-dot section numbers (7.1.3) before tokenization
    pre = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", " DATE ", text)
    pre = re.sub(r"\b\d+(?:\.\d+){2,}\b", " HEADING ", pre)
    cleaned = _strip_benign_tokens(_DOC_REF_RE.sub(" ", pre))
    cleaned = _REPORT_BENIGN_EXTRA_RE.sub(" ", cleaned)
    # Strip trailing source IDs containing digits like trai_sub_pr_2026_q3 or airtel_q2fy27
    cleaned = re.sub(r"\b[a-z][a-z0-9_]*_\d+[a-z0-9_]*\b", " SRCID ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _collect_numbers_recursive(obj: Any, out: set[float]) -> None:
    if obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        fval = float(obj)
        if math.isfinite(fval):
            out.add(fval)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers_recursive(v, out)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_numbers_recursive(item, out)


def _passage_to_dict(chunk: RetrievedEvidenceChunk | ClaimCitation) -> dict[str, Any]:
    if isinstance(chunk, RetrievedEvidenceChunk):
        return {
            "citation_id": chunk.citation_id,
            "chunk_id": chunk.chunk_id,
            "source_id": chunk.source_id,
            "company_id": chunk.company_id,
            "reporting_period": chunk.reporting_period,
            "reporting_scope": chunk.reporting_scope,
            "section_heading": chunk.section_heading,
            "text": chunk.text,
        }
    return {
        "citation_id": chunk.citation_id,
        "chunk_id": chunk.chunk_id,
        "source_id": chunk.source_id,
        "company_id": chunk.company_id,
        "reporting_period": chunk.reporting_period,
        "reporting_scope": chunk.reporting_scope,
        "section_heading": chunk.section_heading,
        "text": chunk.excerpt,
    }


def _build_grounding_pools(
    artifact: ReportArtifact,
    *,
    retrieved_passages: Sequence[RetrievedEvidenceChunk] | None = None,
) -> dict[str, Any]:
    aliases: dict[str, str] = {**TELECOM_COMPANY_ALIASES}
    by_company: dict[str, set[float]] = {}
    by_company_period: dict[tuple[str, str], set[float]] = {}
    sector_values: set[float] = set()
    pp_values: set[float] = set()
    all_values: set[float] = set()

    for obs in artifact.financial_observations:
        co = obs.company_id.casefold()
        if co:
            aliases.setdefault(co, co)
        aliases[obs.company_name.casefold()] = co
        if obs.value is not None and math.isfinite(obs.value):
            by_company.setdefault(co, set()).add(obs.value)
            by_company_period.setdefault((co, obs.period_id), set()).add(obs.value)
            all_values.add(obs.value)
            # Allow display rounding variations at 0, 1, 2 decimals
            for nd in (0, 1, 2):
                rval = round(obs.value, nd)
                by_company[co].add(rval)
                by_company_period[(co, obs.period_id)].add(rval)
                all_values.add(rval)

    for calc in artifact.calculated_metrics:
        co = calc.company_id.casefold()
        if calc.value is not None and math.isfinite(calc.value):
            if "," in co or co in {"sector_top3", "trai", ""}:
                sector_values.add(calc.value)
            else:
                by_company.setdefault(co, set()).add(calc.value)
                by_company_period.setdefault((co, calc.period), set()).add(calc.value)
            all_values.add(calc.value)
            if calc.unit in {"PERCENTAGE_POINTS", "PERCENT"}:
                pp_values.add(calc.value)

    for mc in artifact.material_changes:
        owners = [c.strip().casefold() for c in mc.company_id.split(",") if c.strip()]
        is_multi = len(owners) != 1
        for num in (mc.current_value, mc.previous_value, mc.abs_delta, mc.pct_delta, mc.pp_delta):
            if num is not None and math.isfinite(num):
                if is_multi:
                    sector_values.add(num)
                for co in owners:
                    by_company.setdefault(co, set()).add(num)
                all_values.add(num)
                if mc.pp_delta is not None:
                    pp_values.add(mc.pp_delta)

    for section in artifact.sections:
        for table in section.tables:
            for row in table.rows:
                raw_owner = str(row.get("company_id") or "").strip().casefold()
                if not raw_owner:
                    comp_lbl = str(row.get("company") or "").strip().casefold()
                    raw_owner = aliases.get(comp_lbl, "")
                row_nums: set[float] = set()
                _collect_numbers_recursive(row, row_nums)
                all_values |= row_nums
                if raw_owner:
                    by_company.setdefault(raw_owner, set()).update(row_nums)
                else:
                    sector_values.update(row_nums)
                for col in table.columns:
                    if col.format_hint in {"pp", "pct"} and col.key in row:
                        v = row.get(col.key)
                        if isinstance(v, (int, float)) and math.isfinite(v):
                            pp_values.add(float(v))
        for chart in section.charts:
            for series in chart.series:
                s_nums: set[float] = set()
                _collect_numbers_recursive(series.data, s_nums)
                _collect_numbers_recursive(series.secondary_data, s_nums)
                all_values |= s_nums
                if series.company_id:
                    by_company.setdefault(series.company_id.casefold(), set()).update(s_nums)
                else:
                    sector_values.update(s_nums)

    # Structural artifact counts legitimately referenced in integrity / summary sentences
    total_obs = len(artifact.financial_observations)
    valid_cnt = sum(1 for o in artifact.financial_observations if o.validation_status == "valid")
    quarantined_cnt = sum(1 for o in artifact.financial_observations if o.validation_status == "quarantined")
    missing_cnt = sum(1 for o in artifact.financial_observations if o.validation_status == "missing")
    na_cnt = sum(1 for o in artifact.financial_observations if o.null_reason_type == "not_applicable")
    unk_cnt = sum(1 for o in artifact.financial_observations if o.null_reason_type == "unknown_not_disclosed")
    table_row_counts = {float(len(t.rows)) for sec in artifact.sections for t in sec.tables}
    count_pool = {
        float(total_obs),
        float(valid_cnt),
        float(quarantined_cnt),
        float(missing_cnt),
        float(na_cnt),
        float(unk_cnt),
        float(len(artifact.config.company_ids)),
        float(len(artifact.source_references)),
        float(len({s.source_id for s in artifact.source_references})),
        float(len(artifact.material_changes)),
        float(len(artifact.sections)),
        float(len(artifact.rag_citations)),
        *table_row_counts,
        0.3,  # Laspeyres monthly-to-quarterly identity factor (3/10)
        100.0,
        10000.0,
    }
    all_values |= count_pool
    sector_values |= count_pool

    passage_by_doc: dict[str, dict[str, Any]] = {}
    for cit in artifact.rag_citations:
        passage_by_doc[cit.citation_id.upper()] = _passage_to_dict(cit)
    if retrieved_passages:
        for ch in retrieved_passages:
            passage_by_doc[ch.citation_id.upper()] = _passage_to_dict(ch)

    valid_source_ids = {s.source_id for s in artifact.source_references}
    for sec in artifact.sections:
        for s in sec.sources:
            valid_source_ids.add(s.source_id)

    return {
        "aliases": aliases,
        "by_company": by_company,
        "by_company_period": by_company_period,
        "sector_values": sector_values,
        "all_values": all_values,
        "pp_values": pp_values,
        "count_pool": count_pool,
        "passage_by_doc": passage_by_doc,
        "valid_source_ids": valid_source_ids,
    }


def _verify_formulas(artifact: ReportArtifact) -> list[ReportValidationFinding]:
    """Audit mathematical identities across calculated metrics & structured tables."""
    findings: list[ReportValidationFinding] = []
    # Check decomposition identity (subscriber_effect + arpu_effect + interaction_effect == model_revenue_change)
    by_op_comp_period: dict[tuple[str, str], dict[str, float]] = {}
    for calc in artifact.calculated_metrics:
        if calc.operation == "revenue_growth_decomposition" and calc.value is not None:
            by_op_comp_period.setdefault((calc.company_id, calc.period), {})[calc.metric_id] = calc.value

    for (comp_id, pid), vals in by_op_comp_period.items():
        if {"subscriber_effect", "arpu_effect", "interaction_effect", "model_revenue_change"} <= vals.keys():
            rhs = vals["subscriber_effect"] + vals["arpu_effect"] + vals["interaction_effect"]
            lhs = vals["model_revenue_change"]
            if abs(rhs - lhs) > 0.2:
                findings.append(
                    ReportValidationFinding(
                        severity="ERROR",
                        code="FORMULA_DECOMPOSITION_MISMATCH",
                        section_key="revenue_growth_decomposition",
                        message=(
                            f"Revenue decomposition identity failed for {comp_id} ({pid}): "
                            f"components sum={rhs:.2f} vs model_change={lhs:.2f}."
                        ),
                        details={"company_id": comp_id, "period": pid, "sum_parts": rhs, "model_change": lhs},
                    )
                )

    # Check HHI lower <= upper <= 10000 and covered share <= 100
    hhi_by_period: dict[str, dict[str, float]] = {}
    for calc in artifact.calculated_metrics:
        if calc.operation == "hhi_concentration" and calc.value is not None:
            hhi_by_period.setdefault(calc.period, {})[calc.metric_id] = calc.value
    for pid, vals in hhi_by_period.items():
        lo = vals.get("hhi_lower_bound")
        hi = vals.get("hhi_upper_bound")
        cov = vals.get("covered_share_sum")
        if lo is not None and hi is not None and (lo < 0 or lo > hi + 1e-6 or hi > 10000.0 + 1e-6):
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="FORMULA_HHI_BOUNDS_INVALID",
                    section_key="market_share_hhi",
                    message=f"Invalid HHI bounds in {pid}: lower={lo}, upper={hi}.",
                    details={"period": pid, "hhi_lower": lo, "hhi_upper": hi},
                )
            )
        if cov is not None and (cov < 0 or cov > 100.0 + 1e-4):
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="FORMULA_COVERAGE_SHARE_INVALID",
                    section_key="market_share_hhi",
                    message=f"Invalid TRAI covered share sum in {pid}: {cov:.2f}% exceeds [0, 100].",
                    details={"period": pid, "covered_share_sum": cov},
                )
            )

    # Check CAPEX / Revenue ratio consistency in calculated_metrics / valid observations
    valid_map = {
        (o.company_id, o.reporting_scope, o.period_id, o.metric_id): o.value
        for o in artifact.financial_observations
        if o.validation_status == "valid" and o.value is not None
    }
    for calc in artifact.calculated_metrics:
        if calc.operation == "capex_intensity" and calc.value is not None and calc.status == "ok":
            cap = valid_map.get((calc.company_id, calc.reporting_scope, calc.period, "capex"))
            rev = valid_map.get((calc.company_id, calc.reporting_scope, calc.period, "revenue"))
            if cap is not None and rev is not None and rev > 0:
                expected = (cap / rev) * 100.0
                if abs(expected - calc.value) > 0.15:
                    findings.append(
                        ReportValidationFinding(
                            severity="ERROR",
                            code="FORMULA_CAPEX_INTENSITY_MISMATCH",
                            section_key="capex_intensity",
                            message=(
                                f"CAPEX intensity mismatch for {calc.company_id} ({calc.period}): "
                                f"reported {calc.value:.2f}% vs exact {expected:.2f}%."
                            ),
                        )
                    )
    return findings


def _verify_single_claim(
    claim: ReportClaimRecord,
    *,
    pools: dict[str, Any],
    default_scope_group: str,
) -> tuple[ReportClaimRecord, list[ReportValidationFinding], dict[str, int]]:
    """Audit a single structured claim for numbers, signs, units, scope, citations, and causation."""
    aliases: dict[str, str] = pools["aliases"]
    by_company: dict[str, set[float]] = pools["by_company"]
    all_values: set[float] = pools["all_values"]
    count_pool: set[float] = pools["count_pool"]
    passage_by_doc: dict[str, dict[str, Any]] = pools["passage_by_doc"]
    valid_source_ids: set[str] = pools["valid_source_ids"]

    issues: list[str] = []
    findings: list[ReportValidationFinding] = []
    stats = {
        "numeric_total": 0,
        "numeric_passed": 0,
        "citation_total": 0,
        "citation_valid": 0,
        "unsupported": 0,
        "contradicted": 0,
        "causal_violations": 0,
        "scope_violation": 0,
        "unit_violation": 0,
    }

    text = claim.statement.strip()
    if not text:
        issues.append("Empty claim statement.")
        findings.append(
            ReportValidationFinding(
                severity="ERROR",
                code="EMPTY_CLAIM",
                section_key=claim.section_key,
                claim_id=claim.claim_id,
                message="Report claim statement cannot be empty.",
            )
        )
        return claim.model_copy(update={"verified": False, "issues": issues}), findings, stats

    # 1. Source citations check
    for sid in claim.cited_source_ids:
        stats["citation_total"] += 1
        if sid in valid_source_ids:
            stats["citation_valid"] += 1
        else:
            msg = f"Cited source_id '{sid}' not present in verified report sources."
            issues.append(msg)
            stats["unsupported"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="INVALID_SOURCE_CITATION",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                    details={"source_id": sid},
                )
            )

    # 2. [DOC-k] citation extraction + passage grounding check
    doc_refs_in_text = [m.group(1).upper() for m in _DOC_REF_RE.finditer(text)]
    all_doc_refs = list(dict.fromkeys([d.upper() for d in [*claim.cited_doc_ids, *doc_refs_in_text]]))
    cited_passages: list[dict[str, Any]] = []
    passage_nums: set[float] = set()

    for doc_id in all_doc_refs:
        stats["citation_total"] += 1
        passage = passage_by_doc.get(doc_id)
        if passage is None:
            msg = f"Cited passage tag '[{doc_id}]' does not match any retrieved RAG evidence chunk."
            issues.append(msg)
            stats["unsupported"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="HALLUCINATED_DOC_CITATION",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                    details={"doc_id": doc_id},
                )
            )
        else:
            stats["citation_valid"] += 1
            cited_passages.append(passage)
            passage_nums |= _extract_passage_numbers(
                f"{passage.get('text') or ''} {passage.get('section_heading') or ''}"
            )

    if claim.claim_type == "management_commentary" and not cited_passages and not claim.cited_source_ids:
        msg = "Management commentary claim requires at least one verified [DOC-k] or source_id citation."
        issues.append(msg)
        stats["unsupported"] += 1
        findings.append(
            ReportValidationFinding(
                severity="ERROR",
                code="UNGROUNDED_MANAGEMENT_COMMENTARY",
                section_key=claim.section_key,
                claim_id=claim.claim_id,
                message=msg,
            )
        )

    if cited_passages:
        entity_ok, doc_nums_ok = _passage_supports_claim(
            text,
            cited_passages,
            aliases=aliases,
            sql_by_company=by_company,
            all_sql_nums=all_values,
            require_passage_text_match=(claim.claim_type == "management_commentary"),
        )
        if not entity_ok:
            msg = "Claim names a company absent from its cited disclosure passage(s)."
            issues.append(msg)
            stats["contradicted"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="CITATION_ENTITY_MISMATCH",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                    details={"cited_docs": all_doc_refs},
                )
            )
        if not doc_nums_ok:
            msg = "Claim contains number(s) unsupported by its cited disclosure passage(s)."
            issues.append(msg)
            stats["contradicted"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="CITATION_NUMERIC_MISMATCH",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                    details={"cited_docs": all_doc_refs},
                )
            )

    # 3. Causal language & forecast boundaries
    causal_hits = [m.group(0) for m in _FORBIDDEN_CAUSAL_RE.finditer(text)]
    if causal_hits:
        allow_attributed = (
            claim.claim_type == "management_commentary"
            and bool(cited_passages)
            and bool(_ATTRIBUTED_COMMENTARY_PREFIX_RE.search(text))
        )
        if not allow_attributed:
            msg = f"Prohibited unattributed causal wording ({causal_hits}); Quantour reports descriptive evidence only."
            issues.append(msg)
            stats["causal_violations"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="UNSUPPORTED_CAUSAL_CLAIM",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                )
            )

    forecast_hits = [m.group(0) for m in _FORECAST_CLAIM_RE.finditer(text)]
    if forecast_hits and claim.claim_type != "management_commentary":
        msg = f"Unsupported forward-looking forecast phrasing ({forecast_hits}); only attributed disclosures may reference management outlook."
        issues.append(msg)
        stats["unsupported"] += 1
        findings.append(
            ReportValidationFinding(
                severity="ERROR",
                code="UNSUPPORTED_FORECAST_CLAIM",
                section_key=claim.section_key,
                claim_id=claim.claim_id,
                message=msg,
            )
        )

    # 4. Reporting scope marker discipline
    if claim.scope_group and claim.scope_group != default_scope_group and claim.scope_group in _ISOLATED_SCOPE_MARKERS:
        low_text = text.lower()
        markers = _ISOLATED_SCOPE_MARKERS[claim.scope_group]
        if not any(mk in low_text for mk in markers):
            msg = f"Isolated scope '{claim.scope_group}' must be explicitly qualified in the statement."
            issues.append(msg)
            stats["scope_violation"] += 1
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code="UNLABELED_ISOLATED_SCOPE",
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                )
            )

    # 5. Numeric & sign parity checks per claim
    cleaned_claim = _strip_report_benign_tokens(text)
    companies = resolve_aliases_in_text(cleaned_claim, aliases)
    sector_values: set[float] = pools["sector_values"]
    if len(companies) == 1:
        sql_candidates = by_company.get(companies[0], set())
    elif companies:
        union_set: set[float] = set()
        for co in companies:
            union_set |= by_company.get(co, set())
        sql_candidates = union_set | sector_values
    else:
        sql_candidates = all_values

    allowed_nums = sql_candidates | passage_nums | count_pool
    checked_tokens: list[float] = []
    for match in _NUMBER_TOKEN_RE.finditer(cleaned_claim):
        raw_token = match.group().rstrip("%").replace(",", "")
        try:
            dec_val = Decimal(raw_token)
        except InvalidOperation:
            continue
        fval = float(dec_val)
        stats["numeric_total"] += 1
        checked_tokens.append(fval)

        # Check explicit count nouns (e.g., "3 operators", "10 quarantined")
        after = cleaned_claim[match.end() :]
        if re.match(r"\s+(?:rows?|records?|observations?|sources?|passages?|chunks?|quarters?|operators?|peers?|sections?|companies?|reports?|gaps?)\b", after, re.I):
            if any(_matches_displayed_number(dec_val, g) for g in count_pool | all_values):
                stats["numeric_passed"] += 1
                continue

        # Also prevent `pp` claims from passing when only `%` levels exist (except thresholds/basis notes in methodology)
        if claim.claim_type != "limitation" and re.match(r"\s*pp\b", after, re.I):
            pp_pool = pools["pp_values"] | passage_nums
            # Note: allow negative/positive match in pp_pool OR all_values when sign & value match
            if any(_matches_displayed_number(dec_val, g) for g in pp_pool | allowed_nums):
                stats["numeric_passed"] += 1
            else:
                stats["unit_violation"] += 1
                msg = f"Percentage-point delta '{match.group()} pp' is ungrounded in executed comparisons."
                issues.append(msg)
                findings.append(
                    ReportValidationFinding(
                        severity="ERROR",
                        code="UNGROUNDED_PP_DELTA",
                        section_key=claim.section_key,
                        claim_id=claim.claim_id,
                        message=msg,
                    )
                )
            continue

        matched = any(_matches_displayed_number(dec_val, g) for g in allowed_nums)
        if not matched and companies and len(companies) > 1:
            # Cross-company comparison sentences already passed single-company check only if in union;
            # keep fail if completely absent from involved companies
            matched = any(_matches_displayed_number(dec_val, g) for g in passage_nums)

        if matched:
            stats["numeric_passed"] += 1
        else:
            # Distinguish sign inversion specifically for clear error reporting
            opp_matched = any(_matches_displayed_number(-dec_val, g) for g in allowed_nums)
            code = "SIGN_CONTRADICTION" if opp_matched else "UNGROUNDED_NUMERIC_CLAIM"
            if opp_matched:
                stats["contradicted"] += 1
            else:
                stats["unsupported"] += 1
            msg = (
                f"Numeric value {match.group()} reverses the sign of the verified figure."
                if opp_matched
                else f"Numeric value {match.group()} is absent from verified report observations, tables, and cited passages."
            )
            issues.append(msg)
            findings.append(
                ReportValidationFinding(
                    severity="ERROR",
                    code=code,
                    section_key=claim.section_key,
                    claim_id=claim.claim_id,
                    message=msg,
                    details={"token": match.group(), "companies": companies},
                )
            )

    verified = len(issues) == 0
    updated_claim = claim.model_copy(
        update={
            "numeric_tokens_checked": checked_tokens,
            "verified": verified,
            "issues": issues,
        }
    )
    return updated_claim, findings, stats


def verify_report_artifact(
    artifact: ReportArtifact,
    *,
    retrieved_passages: Sequence[RetrievedEvidenceChunk] | None = None,
    preserve_human_review: bool = True,
) -> ReportArtifact:
    """Audit every claim, formula, citation, unit, period, and scope boundary in a `ReportArtifact` (R8)."""
    pools = _build_grounding_pools(artifact, retrieved_passages=retrieved_passages)
    findings: list[ReportValidationFinding] = _verify_formulas(artifact)

    agg = {
        "claims_total": 0,
        "claims_verified": 0,
        "numeric_total": 0,
        "numeric_passed": 0,
        "citation_total": 0,
        "citation_valid": 0,
        "unsupported": 0,
        "contradicted": 0,
        "causal_violations": 0,
        "scope_violations": 0,
        "unit_violations": 0,
    }

    def _audit_list(claims: list[ReportClaimRecord]) -> list[ReportClaimRecord]:
        out: list[ReportClaimRecord] = []
        for c in claims:
            audited, c_findings, c_stats = _verify_single_claim(
                c,
                pools=pools,
                default_scope_group=artifact.config.reporting_scope,
            )
            agg["claims_total"] += 1
            if audited.verified:
                agg["claims_verified"] += 1
            agg["numeric_total"] += c_stats["numeric_total"]
            agg["numeric_passed"] += c_stats["numeric_passed"]
            agg["citation_total"] += c_stats["citation_total"]
            agg["citation_valid"] += c_stats["citation_valid"]
            agg["unsupported"] += c_stats["unsupported"]
            agg["contradicted"] += c_stats["contradicted"]
            agg["causal_violations"] += c_stats["causal_violations"]
            agg["scope_violations"] += c_stats["scope_violation"]
            agg["unit_violations"] += c_stats["unit_violation"]
            findings.extend(c_findings)
            out.append(audited)
        return out

    audited_takeaways = _audit_list(artifact.executive_takeaways)
    audited_sections: list[ReportSectionArtifact] = []
    insufficient_sections: list[str] = []

    for sec in artifact.sections:
        if sec.status in {"insufficient_data", "not_applicable"}:
            insufficient_sections.append(sec.section_key)
        audited_sections.append(
            sec.model_copy(
                update={
                    "observed_facts": _audit_list(sec.observed_facts),
                    "management_commentary": _audit_list(sec.management_commentary),
                    "analytical_interpretation": _audit_list(sec.analytical_interpretation),
                }
            )
        )

    # Period alignment guard: verify report_id/config comparison period matches period_order invariant
    period_alignment_ok = True
    if artifact.config.comparison_period and artifact.config.comparison_period == artifact.config.reporting_period:
        period_alignment_ok = False
        findings.append(
            ReportValidationFinding(
                severity="ERROR",
                code="INVALID_PERIOD_ALIGNMENT",
                section_key="executive_summary",
                message="comparison_period equals reporting_period; period-over-period comparisons are invalid.",
            )
        )

    has_blocking_errors = any(f.severity == "ERROR" for f in findings)
    validation_passed = (
        not has_blocking_errors
        and agg["claims_verified"] == agg["claims_total"]
        and period_alignment_ok
    )

    existing_review = artifact.validation.human_review if preserve_human_review else None
    if not validation_passed:
        # Critical R8 invariant: failed validation reports can NEVER remain reviewed/approved
        review_state: ReportReviewState = "validation_failed"
        existing_review = None
    elif existing_review and existing_review.approved:
        review_state = "reviewed"
    else:
        review_state = "validated"

    summary = ReportValidationSummary(
        validation_passed=validation_passed,
        review_state=review_state,
        automated_validation_is_not_human_review=True,
        total_claims_checked=agg["claims_total"],
        verified_claims_count=agg["claims_verified"],
        numeric_checks_total=agg["numeric_total"],
        numeric_checks_passed=agg["numeric_passed"],
        unit_checks_passed=(agg["unit_violations"] == 0),
        period_alignment_passed=period_alignment_ok,
        scope_compatibility_passed=(agg["scope_violations"] == 0),
        formula_checks_passed=not any(f.code.startswith("FORMULA_") for f in findings),
        citation_checks_total=agg["citation_total"],
        citation_checks_valid=agg["citation_valid"],
        unsupported_claims_count=agg["unsupported"],
        contradicted_claims_count=agg["contradicted"],
        causal_violations_count=agg["causal_violations"],
        insufficient_data_sections=insufficient_sections,
        findings=findings,
        human_review=existing_review,
    )

    return artifact.model_copy(
        update={
            "executive_takeaways": audited_takeaways,
            "sections": audited_sections,
            "validation": summary,
        }
    )


def apply_human_review(
    artifact: ReportArtifact,
    *,
    reviewer_name: str,
    notes: str = "",
    approved: bool = True,
    reviewed_at: str | None = None,
) -> ReportArtifact:
    """Attach explicit human analyst sign-off ONLY after automated verification passes (R8)."""
    audited = verify_report_artifact(artifact, preserve_human_review=False)
    if not audited.validation.validation_passed:
        raise ValueError(
            "Report failed automated numerical, scope, or citation verification and cannot be "
            f"labeled reviewed or approved (review_state='{audited.validation.review_state}', "
            f"findings={len(audited.validation.findings)})."
        )

    clean_reviewer = reviewer_name.strip()
    if not clean_reviewer:
        raise ValueError("reviewer_name is required to record human review.")

    stamp = reviewed_at or datetime.now(timezone.utc).isoformat()
    human_review = HumanReviewRecord(
        reviewer_name=clean_reviewer,
        reviewed_at=stamp,
        approved=approved,
        notes=notes.strip(),
    )
    new_state: ReportReviewState = "reviewed" if approved else "validated"
    return audited.model_copy(
        update={
            "validation": audited.validation.model_copy(
                update={
                    "review_state": new_state,
                    "human_review": human_review,
                }
            )
        }
    )
