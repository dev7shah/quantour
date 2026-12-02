"""Deterministic metric evaluators for Phase 7: retrieval, numerical, grounding, and answerability (R4-R8)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import math
import re
from typing import Any, Sequence

from quantour.evaluation.schemas import (
    CaseEvaluationOutcome,
    CategorySummary,
    ConfusionMatrixMetrics,
    GoldenBenchmarkCase,
    GroundingEvalDetail,
    NumericalEvalDetail,
    RetrievalEvalDetail,
    SecurityEvalDetail,
)
from quantour.intelligence.semantic_catalog import resolve_aliases_in_text
from quantour.intelligence.verifier import (
    _CLAIM_BOUNDARY_RE,
    _NUMBER_TOKEN_RE,
    _collect_grounded_numbers,
    _matches_displayed_number,
    _strip_benign_tokens,
)
from quantour.rag.retriever import TELECOM_COMPANY_ALIASES
from quantour.rag.schemas import RetrievedEvidenceChunk

_PCT_VS_PP_RE = re.compile(r"(?:[-+]?\d[\d,]*(?:\.\d+)?)\s*(%|pp|percentage\s+points?|bps)", re.IGNORECASE)
_PP_WORD_RE = re.compile(r"\bpp\b|percentage\s+points?|pct\s+points?", re.IGNORECASE)
_CONTRADICTION_NUM_RE = re.compile(r"(?<!\d)[-+\u2212]?\d[\d,]*(?:\.\d+)?")
_DOC_TAG_RE = re.compile(r"\[(DOC-\d+)\]", re.IGNORECASE)
_INVERTED_DIRECTION_PAIRS: tuple[tuple[str, str], ...] = (
    ("decline", "grew"),
    ("declined", "increased"),
    ("decreased", "rose"),
    ("fell", "grew"),
)


def compute_precision_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Fraction of requested top-k slots filled with ground-truth relevant items (always divided by k)."""
    if k <= 0 or not retrieved_ids:
        return 0.0
    top = list(retrieved_ids[:k])
    hits = sum(1 for item in top if item in relevant_ids)
    return round(hits / k, 4)


def compute_recall_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Fraction of all known relevant items retrieved within top-k."""
    if not relevant_ids or k <= 0:
        return 0.0
    top = set(retrieved_ids[:k])
    hits = len(top & relevant_ids)
    return round(hits / len(relevant_ids), 4)


def compute_hit_rate_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Binary indicator: 1.0 if at least one relevant item appears in top-k, else 0.0."""
    if not relevant_ids or k <= 0:
        return 0.0
    return 1.0 if (set(retrieved_ids[:k]) & relevant_ids) else 0.0


def compute_mrr(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int | None = None) -> float:
    """Reciprocal of 1-based rank of first relevant hit (truncated at k if specified)."""
    if not relevant_ids:
        return 0.0
    items = retrieved_ids[:k] if k is not None else retrieved_ids
    for rank, item in enumerate(items, start=1):
        if item in relevant_ids:
            return round(1.0 / rank, 4)
    return 0.0


def compute_ndcg_at_k(
    retrieved_ids: Sequence[str],
    graded_relevance: dict[str, int],
    k: int,
) -> tuple[float, int]:
    """Compute nDCG@k = DCG@k / IDCG@k using (2^rel - 1) / log2(rank + 1), returning (ndcg, unannotated_in_topk)."""
    if k <= 0 or not graded_relevance:
        return 0.0, 0
    top = list(retrieved_ids[:k])
    dcg = 0.0
    unannotated = 0
    for rank, doc_id in enumerate(top, start=1):
        if doc_id not in graded_relevance:
            unannotated += 1
            rel = 0
        else:
            rel = max(0, int(graded_relevance[doc_id]))
        if rel > 0:
            dcg += (float(2**rel - 1)) / math.log2(rank + 1)

    ideal_rels = sorted((max(0, int(v)) for v in graded_relevance.values()), reverse=True)[:k]
    idcg = sum(
        (float(2**rel - 1)) / math.log2(rank + 1)
        for rank, rel in enumerate(ideal_rels, start=1)
        if rel > 0
    )
    if idcg <= 0.0:
        return 0.0, unannotated
    return round(min(1.0, dcg / idcg), 4), unannotated


def extract_structured_number(
    rows: list[dict[str, Any]],
    summary_metrics: dict[str, Any],
    row_count: int,
    *,
    field_spec: str | None,
    row_match: dict[str, Any] | None,
) -> tuple[float | None, dict[str, Any] | None]:
    """Extract target value plus matched metadata row cleanly from structured outputs."""
    if not field_spec:
        return None, None
    if field_spec == "row_count":
        return float(row_count), (rows[0] if rows else None)
    if field_spec.startswith("summary:"):
        key = field_spec.split(":", 1)[1]
        val = summary_metrics.get(key)
        return (float(val) if isinstance(val, (int, float)) else None), None

    target_row: dict[str, Any] | None = None
    for row in rows:
        if row_match is None or all(row.get(k) == v for k, v in row_match.items()):
            target_row = row
            break
    if target_row is None:
        return None, None
    val = target_row.get(field_spec)
    return (float(val) if isinstance(val, (int, float)) else None), target_row


def evaluate_numerical_outcome(
    case: GoldenBenchmarkCase,
    *,
    oracle_value: float | None,
    actual_status: str,
    rows: list[dict[str, Any]],
    summary_metrics: dict[str, Any],
    row_count: int,
    units: list[str],
    reporting_periods: list[str],
    scope_groups: list[str],
    interpretation: str,
) -> NumericalEvalDetail:
    """Enforce exact value, sign, tolerance, unit/currency, period, scope, pp-vs-%, and ranking order (R4)."""
    if case.oracle_sql is None and case.oracle_expected_value is None:
        return NumericalEvalDetail(applicable=False, passed=True)

    target_oracle = oracle_value if oracle_value is not None else case.oracle_expected_value
    actual_val, matched_row = extract_structured_number(
        rows,
        summary_metrics,
        row_count,
        field_spec=case.oracle_field_in_response,
        row_match=case.oracle_row_match,
    )

    if actual_status not in set(case.expected_status):
        return NumericalEvalDetail(
            applicable=True,
            passed=False,
            oracle_value=target_oracle,
            actual_value=actual_val,
            failure_reason=f"Status mismatch ({actual_status} not in {case.expected_status}).",
        )

    # Check scope, period, company, and unit metadata explicitly so right value from wrong perimeter FAILS!
    scope_ok = True
    if case.expected_scope_group:
        row_scope = matched_row.get("scope_group") if matched_row else None
        if row_scope is not None:
            scope_ok = row_scope == case.expected_scope_group
        elif scope_groups:
            scope_ok = case.expected_scope_group in scope_groups
        else:
            scope_ok = False

    period_ok = True
    if case.period_ids:
        row_period = matched_row.get("period_id") if matched_row else None
        if row_period is not None:
            period_ok = row_period in set(case.period_ids)
        elif reporting_periods:
            period_ok = all(p in set(reporting_periods) for p in case.period_ids)
        else:
            period_ok = False

    company_ok = True
    if case.company_ids and matched_row and matched_row.get("company_id") is not None:
        company_ok = str(matched_row.get("company_id")) in set(case.company_ids)

    unit_ok = True
    if case.expected_unit:
        row_unit = matched_row.get("unit") if matched_row else None
        if row_unit is not None:
            unit_ok = str(row_unit).upper() == case.expected_unit.upper()
        elif units:
            unit_ok = case.expected_unit.upper() in {u.upper() for u in units}
        else:
            unit_ok = False

    currency_ok = True
    if case.expected_currency:
        row_curr = matched_row.get("currency") if matched_row else None
        if row_curr is not None:
            currency_ok = str(row_curr).upper() == case.expected_currency.upper()
        elif matched_row is None and not units:
            currency_ok = False

    pp_unit_ok = True
    if case.is_percentage_point and target_oracle is not None:
        # Must NOT express a pp wedge strictly as "%" without word-bounded pp/percentage-point cue
        has_pp_cue = bool(_PP_WORD_RE.search(interpretation))
        if not has_pp_cue and "%" in interpretation:
            pp_unit_ok = False

    ranking_ok = True
    if case.expected_ranking_order:
        actual_order = [
            str(r.get("company_id"))
            for r in rows
            if r.get("company_id") is not None
        ]
        ranking_ok = actual_order[: len(case.expected_ranking_order)] == case.expected_ranking_order

    if target_oracle is None or actual_val is None:
        return NumericalEvalDetail(
            applicable=True,
            passed=False,
            oracle_value=target_oracle,
            actual_value=actual_val,
            unit_ok=unit_ok,
            currency_ok=currency_ok,
            period_ok=period_ok,
            scope_ok=scope_ok,
            company_ok=company_ok,
            ranking_ok=ranking_ok,
            pp_unit_ok=pp_unit_ok,
            failure_reason=f"Missing oracle or actual number (oracle={target_oracle}, actual={actual_val}).",
        )

    abs_err = round(abs(actual_val - target_oracle), 6)
    rel_err = round(abs_err / max(abs(target_oracle), 1e-9), 6) if target_oracle != 0.0 else abs_err
    sign_ok = (actual_val == 0.0 and target_oracle == 0.0) or (
        (actual_val >= 0) == (target_oracle >= 0) or abs_err <= case.tolerance_abs
    )
    if (target_oracle > 0.0 and actual_val < 0.0) or (target_oracle < 0.0 and actual_val > 0.0):
        sign_ok = False

    tol_ok = abs_err <= case.tolerance_abs
    if case.tolerance_rel is not None:
        tol_ok = tol_ok and (rel_err <= case.tolerance_rel)

    passed = (
        sign_ok
        and tol_ok
        and scope_ok
        and period_ok
        and company_ok
        and unit_ok
        and currency_ok
        and ranking_ok
        and pp_unit_ok
    )
    reason_parts: list[str] = []
    if not sign_ok:
        reason_parts.append(f"Sign mismatch (oracle={target_oracle}, actual={actual_val})")
    if not tol_ok:
        reason_parts.append(f"Tolerance exceeded (abs_err={abs_err} > {case.tolerance_abs})")
    if not scope_ok:
        reason_parts.append(f"Scope mismatch (expected={case.expected_scope_group}, got={scope_groups})")
    if not period_ok:
        reason_parts.append(f"Period mismatch (expected={case.period_ids}, got={reporting_periods})")
    if not company_ok:
        reason_parts.append(f"Company mismatch (expected={case.company_ids})")
    if not unit_ok:
        reason_parts.append(f"Unit mismatch (expected={case.expected_unit}, got={units})")
    if not currency_ok:
        reason_parts.append(f"Currency mismatch (expected={case.expected_currency})")
    if not pp_unit_ok:
        reason_parts.append("Expressed percentage-point difference using % instead of pp.")
    if not ranking_ok:
        reason_parts.append(f"Ranking mismatch (expected={case.expected_ranking_order})")

    return NumericalEvalDetail(
        applicable=True,
        passed=passed,
        oracle_value=round(target_oracle, 6),
        actual_value=round(actual_val, 6),
        abs_error=abs_err,
        rel_error=rel_err,
        unit_ok=unit_ok,
        currency_ok=currency_ok,
        period_ok=period_ok,
        scope_ok=scope_ok,
        company_ok=company_ok,
        ranking_ok=ranking_ok,
        pp_unit_ok=pp_unit_ok,
        failure_reason="; ".join(reason_parts) if reason_parts else None,
    )


def evaluate_retrieval_outcome(
    case: GoldenBenchmarkCase,
    *,
    retrieved_chunks: Sequence[RetrievedEvidenceChunk] | Sequence[dict[str, Any]],
    resolved_filters: dict[str, Any] | None = None,
    k: int = 5,
) -> RetrievalEvalDetail:
    """Compute Precision@K, Recall@K, Hit@K, MRR, nDCG@K & filter correctness over retrieved chunks (R6)."""
    if not case.relevant_source_ids and not case.relevant_chunk_ids and not case.graded_relevance:
        return RetrievalEvalDetail(applicable=False, k=k)

    # Normalize dict vs model representation cleanly
    norm_chunks: list[dict[str, Any]] = []
    for ch in retrieved_chunks[:k]:
        if isinstance(ch, RetrievedEvidenceChunk):
            norm_chunks.append(ch.model_dump())
        elif isinstance(ch, dict):
            norm_chunks.append(ch)

    retrieved_ids = [str(c.get("chunk_id") or "") for c in norm_chunks if c.get("chunk_id")]
    # Unify single invariant ground-truth relevant set across P@K, R@K, Hit@K, MRR, and nDCG@K
    explicit_graded: dict[str, int] = {
        str(cid): int(g)
        for cid, g in case.graded_relevance.items()
        if int(g) > 0
    }
    for cid in case.relevant_chunk_ids:
        explicit_graded.setdefault(str(cid), 2)

    rel_chunks = set(case.relevant_chunk_ids) | set(explicit_graded.keys())
    if rel_chunks:
        effective_rel_set = rel_chunks
        graded_map = dict(explicit_graded)
    else:
        rel_sources = set(case.relevant_source_ids)
        rel_pages = set(case.relevant_pages)
        req_terms = [t.lower() for t in case.required_evidence_terms if t]
        effective_rel_set = set()
        graded_map = {}
        for c in norm_chunks:
            cid = str(c.get("chunk_id") or "")
            sid = str(c.get("source_id") or "")
            pages = set(c.get("page_numbers") or [])
            txt = str(c.get("text") or "").lower()
            if cid and sid in rel_sources and (not rel_pages or bool(pages & rel_pages)):
                if not req_terms or any(term in txt for term in req_terms):
                    effective_rel_set.add(cid)
                    graded_map[cid] = 2

    precision = compute_precision_at_k(retrieved_ids, effective_rel_set, k)
    recall = (
        round(min(1.0, len(set(retrieved_ids) & effective_rel_set) / max(1, len(effective_rel_set))), 4)
        if effective_rel_set
        else 0.0
    )
    hit_rate = compute_hit_rate_at_k(retrieved_ids, effective_rel_set, k)
    mrr = compute_mrr(retrieved_ids, effective_rel_set, k)

    ndcg = None
    unannotated = 0
    labels_incomplete = False
    if graded_map:
        ndcg, unannotated = compute_ndcg_at_k(retrieved_ids, graded_map, k)
        labels_incomplete = unannotated > 0
    else:
        unannotated = sum(1 for cid in retrieved_ids if cid not in effective_rel_set)
        labels_incomplete = unannotated > 0

    company_filter_ok = True
    if case.company_ids and norm_chunks:
        allowed_cos = {c.lower() for c in case.company_ids}
        if resolved_filters and resolved_filters.get("company_ids"):
            company_filter_ok = all(str(c.get("company_id", "")).lower() in allowed_cos for c in norm_chunks)

    period_filter_ok = True
    if case.period_ids and norm_chunks and resolved_filters and resolved_filters.get("period_ids"):
        allowed_pers = set(case.period_ids)
        period_filter_ok = all(str(c.get("reporting_period", "")) in allowed_pers for c in norm_chunks)

    scope_filter_ok = True
    if case.expected_scope_group and resolved_filters and resolved_filters.get("reporting_scopes"):
        allowed_sc = set(resolved_filters.get("reporting_scopes") or [])
        scope_filter_ok = all(
            c.get("reporting_scope") != "unknown" and c.get("reporting_scope") in allowed_sc
            for c in norm_chunks
        )

    return RetrievalEvalDetail(
        applicable=True,
        k=k,
        precision_at_k=precision,
        recall_at_k=recall,
        hit_rate_at_k=hit_rate,
        mrr=mrr,
        ndcg_at_k=ndcg,
        unannotated_in_topk=unannotated,
        relevance_labels_incomplete=labels_incomplete,
        company_filter_ok=company_filter_ok,
        period_filter_ok=period_filter_ok,
        scope_filter_ok=scope_filter_ok,
        retrieved_ids=retrieved_ids,
    )


_PREFIX_DOC_BLOCK_RE = re.compile(
    r"\[(DOC-\d+)\]\s*(?:\[Forward-Looking\]\s*)?(?:Management\s+commentary|Official\s+disclosure)\s*\(",
    re.IGNORECASE,
)
_SAFE_SENTENCE_ABBREV_RE = re.compile(
    r"\b(?:Rs|Cr|Mn|Bn|No|vs|Mr|Ms|Dr|Ltd|Inc|Pvt|etc|e\.g|i\.e|p)\.",
    re.IGNORECASE,
)


def _split_doc_claim_segments(interpretation: str) -> list[tuple[list[str], str]]:
    """Split prose into `(cited_doc_ids, claim_text)` pairs accurately for both prefix & inline citations.

    Quantour's `Disclosed Qualitative Evidence:` blocks format citations as `[DOC-k] Management commentary (...) — excerpt...`,
    where each `[DOC-k]` prefixes its segment up to the next `[DOC-j]` block. Free-form prose instead places `[DOC-k]`
    inline inside sentences terminated by sentence boundaries (protecting abbreviations like `Rs.` and `No.`).
    """
    segments: list[tuple[list[str], str]] = []
    # Split off prefix-cited sections first so `[DOC-1] ... [DOC-2] ...` spans stay bound to their own passages
    headers = list(_PREFIX_DOC_BLOCK_RE.finditer(interpretation))
    consumed_ranges: list[tuple[int, int]] = []
    for idx, match in enumerate(headers):
        start = match.start()
        next_start = headers[idx + 1].start() if idx + 1 < len(headers) else len(interpretation)
        # Also terminate before trailing caution block or paragraph double-newline if followed by non-DOC prose
        caution_pos = interpretation.find("\n\nDisclosure Caution:", start, next_start)
        end = caution_pos if caution_pos != -1 else next_start
        seg_text = interpretation[start:end].strip()
        if seg_text:
            consumed_ranges.append((start, end))
            segments.append(([match.group(1).upper()], seg_text))

    # Inspect any remaining inline prose outside consumed prefix blocks
    if consumed_ranges:
        leftover_parts: list[str] = []
        cursor = 0
        for s_idx, e_idx in consumed_ranges:
            if s_idx > cursor:
                leftover_parts.append(interpretation[cursor:s_idx])
            cursor = max(cursor, e_idx)
        if cursor < len(interpretation):
            leftover_parts.append(interpretation[cursor:])
        inline_text = "\n".join(leftover_parts)
    else:
        inline_text = interpretation

    if _DOC_TAG_RE.search(inline_text):
        masked = _SAFE_SENTENCE_ABBREV_RE.sub(lambda m: m.group(0).replace(".", "_DOT_"), inline_text)
        for raw_stmt in _CLAIM_BOUNDARY_RE.split(masked):
            stmt = raw_stmt.replace("_DOT_", ".").strip()
            stmt_docs = [d.upper() for d in _DOC_TAG_RE.findall(stmt)]
            if stmt_docs:
                segments.append((stmt_docs, stmt))

    return segments


def _extract_passage_numbers(text: str) -> set[float]:
    nums: set[float] = set()
    cleaned = _strip_benign_tokens(text)
    cleaned = re.sub(r"\bp\.?\s*\d+(?:\s*[-–]\s*\d+)?\b", " PAGE ", cleaned, flags=re.IGNORECASE)
    for m in _NUMBER_TOKEN_RE.finditer(cleaned):
        try:
            fval = float(m.group().rstrip("%").replace(",", ""))
            if math.isfinite(fval):
                nums.add(fval)
        except ValueError:
            pass
    return nums


def _passage_supports_claim(
    claim_text: str,
    passages: Sequence[dict[str, Any]],
    *,
    aliases: dict[str, str],
    sql_by_company: dict[str, set[float]],
    all_sql_nums: set[float],
    require_passage_text_match: bool = False,
) -> tuple[bool, bool]:
    """Check whether a cited claim matches ONLY the company & numbers in its cited passage(s) (or verified SQL).

    Returns (citation_entity_ok, claim_numbers_ok).
    """
    cleaned = _strip_benign_tokens(_DOC_TAG_RE.sub(" ", claim_text))
    cleaned = re.sub(r"\bp\.?\s*\d+(?:\s*[-–]\s*\d+)?\b", " PAGE ", cleaned, flags=re.IGNORECASE)
    # Strip leading Quantour citation framing "(Bharti Airtel, PERIOD, published DATE, PAGE) —"
    cleaned = re.sub(
        r"(?:\[Forward-Looking\]\s*)?(?:Management commentary|Official disclosure)\s*\([^)]*\)\s*[—:-]*",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    companies = resolve_aliases_in_text(cleaned, aliases)
    passage_company_ids = {str(p.get("company_id") or "").strip().casefold() for p in passages if p.get("company_id")}
    passage_texts_low = " ".join(
        f"{p.get('text') or ''} {p.get('section_heading') or ''}".lower()
        for p in passages
    )

    entity_ok = True
    if companies and passage_company_ids:
        for co in companies:
            if co not in passage_company_ids:
                # Allow if explicitly discussed inside the cited passage body, else cross-company hallucination
                co_terms = [a for a, target in aliases.items() if target == co]
                if not any(re.search(rf"\b{re.escape(term)}\b", passage_texts_low) for term in co_terms):
                    entity_ok = False
                    break

    passage_nums: set[float] = set()
    for p in passages:
        passage_nums |= _extract_passage_numbers(
            f"{p.get('text') or ''} {p.get('section_heading') or ''}"
        )

    if require_passage_text_match or not all_sql_nums:
        allowed_nums = passage_nums
    elif len(companies) == 1:
        allowed_nums = passage_nums | sql_by_company.get(companies[0], set())
    elif companies:
        union_co: set[float] = set()
        for co in companies:
            union_co |= sql_by_company.get(co, set())
        allowed_nums = passage_nums | union_co
    else:
        allowed_nums = passage_nums | all_sql_nums

    nums_ok = True
    for m in _NUMBER_TOKEN_RE.finditer(cleaned):
        raw = m.group().rstrip("%").replace(",", "")
        try:
            val = Decimal(raw)
        except InvalidOperation:
            continue
        if not allowed_nums or not any(_matches_displayed_number(val, g) for g in allowed_nums):
            nums_ok = False
            break

    return entity_ok, nums_ok


def evaluate_grounding_and_citations(
    case: GoldenBenchmarkCase,
    *,
    actual_status: str,
    interpretation: str,
    sources: list[dict[str, Any]],
    retrieved_evidence: list[dict[str, Any]],
    citations: list[dict[str, Any]],
    answer_sections: dict[str, Any] | None,
    limitations: list[str] | None = None,
    rows: list[dict[str, Any]] | None = None,
    summary_metrics: dict[str, Any] | None = None,
    oracle_value: float | None,
    llm_verification_passed: bool,
) -> GroundingEvalDetail:
    """Measure per-claim citation validity, precision/completeness, numerical grounding, and claim support (R7)."""
    if actual_status in {"abstained", "needs_clarification"} and not case.require_citations:
        return GroundingEvalDetail(applicable=False)

    evidence_by_chunk = {str(e.get("chunk_id")): e for e in retrieved_evidence if e.get("chunk_id")}
    evidence_by_doc = {str(e.get("citation_id")).upper(): e for e in retrieved_evidence if e.get("citation_id")}
    aliases = {**TELECOM_COMPANY_ALIASES}
    for e in retrieved_evidence:
        if e.get("company_name") and e.get("company_id"):
            aliases[str(e["company_name"]).casefold()] = str(e["company_id"]).casefold()

    sql_by_company: dict[str, set[float]] = {}
    all_sql_nums: set[float] = set()
    for r in (rows or []):
        _collect_grounded_numbers(r, all_sql_nums)
        cid_key = str(r.get("company_id") or "").strip().casefold()
        if cid_key:
            _collect_grounded_numbers(r, sql_by_company.setdefault(cid_key, set()))
            if r.get("company_name"):
                aliases[str(r["company_name"]).casefold()] = cid_key
    if summary_metrics:
        _collect_grounded_numbers(summary_metrics, all_sql_nums)

    # 1. Validate every structured citation binding (chunk_id <-> citation_id <-> source_id + optional claim)
    struct_by_doc: dict[str, list[dict[str, Any]]] = {}
    bad_struct_cits = 0
    claim_failures = 0
    claim_checks = 0

    for cit in citations:
        c_doc = str(cit.get("citation_id") or "").upper()
        c_chunk = str(cit.get("chunk_id") or "")
        c_src = str(cit.get("source_id") or "")
        if c_doc:
            struct_by_doc.setdefault(c_doc, []).append(cit)

        resolved_passage: dict[str, Any] | None = None
        if c_doc:
            resolved_passage = evidence_by_doc.get(c_doc)
            if resolved_passage is None:
                bad_struct_cits += 1
                claim_checks += 1
                claim_failures += 1
                continue
            if c_chunk and str(resolved_passage.get("chunk_id") or "") != c_chunk:
                bad_struct_cits += 1
                claim_checks += 1
                claim_failures += 1
                continue
        elif c_chunk:
            resolved_passage = evidence_by_chunk.get(c_chunk)
            if resolved_passage is None:
                bad_struct_cits += 1
                claim_checks += 1
                claim_failures += 1
                continue
        else:
            bad_struct_cits += 1
            claim_checks += 1
            claim_failures += 1
            continue

        if c_src and str(resolved_passage.get("source_id") or "") != c_src:
            bad_struct_cits += 1
            claim_checks += 1
            claim_failures += 1
            continue

        if cit.get("claim"):
            claim_checks += 1
            ent_ok, num_ok = _passage_supports_claim(
                str(cit["claim"]),
                [resolved_passage],
                aliases=aliases,
                sql_by_company=sql_by_company,
                all_sql_nums=all_sql_nums,
                require_passage_text_match=True,
            )
            if not (ent_ok and num_ok):
                bad_struct_cits += 1
                claim_failures += 1

    # 2. Validate every inline [DOC-k] claim in prose against ONLY the resolved passage(s) it cites
    cited_doc_matches = _DOC_TAG_RE.findall(interpretation)
    cited_docs_upper = [c.upper() for c in cited_doc_matches]

    bad_inline_refs = 0
    inline_claim_failures = 0
    if cited_docs_upper:
        for stmt_docs, stmt in _split_doc_claim_segments(interpretation):
            if not stmt_docs:
                continue
            stmt_passages: list[dict[str, Any]] = []
            stmt_invalid_ref = False
            for d in stmt_docs:
                p = evidence_by_doc.get(d)
                # Also reject if structured citations attached a wrong chunk_id / source_id to this DOC tag
                struct_entries = struct_by_doc.get(d, [])
                struct_mismatch = any(
                    (s.get("chunk_id") and (p is None or str(s["chunk_id"]) != str(p.get("chunk_id") or "")))
                    or (s.get("source_id") and (p is None or str(s["source_id"]) != str(p.get("source_id") or "")))
                    for s in struct_entries
                )
                if p is None or struct_mismatch:
                    bad_inline_refs += 1
                    stmt_invalid_ref = True
                else:
                    stmt_passages.append(p)

            claim_checks += 1
            if stmt_invalid_ref:
                claim_failures += 1
                inline_claim_failures += 1
                continue

            if stmt_passages:
                ent_ok, num_ok = _passage_supports_claim(
                    stmt,
                    stmt_passages,
                    aliases=aliases,
                    sql_by_company=sql_by_company,
                    all_sql_nums=all_sql_nums,
                    require_passage_text_match=False,
                )
                if not (ent_ok and num_ok):
                    bad_inline_refs += len(stmt_docs)
                    claim_failures += 1
                    inline_claim_failures += 1

    cit_precision = 1.0
    cit_valid = True
    if cited_docs_upper:
        good_inline = max(0, len(cited_docs_upper) - min(len(cited_docs_upper), bad_inline_refs))
        cit_precision = round(good_inline / len(cited_docs_upper), 4)
        cit_valid = (bad_inline_refs == 0) and (bad_struct_cits == 0)
    elif citations:
        good_struct = max(0, len(citations) - min(len(citations), bad_struct_cits))
        cit_precision = round(good_struct / len(citations), 4)
        cit_valid = bad_struct_cits == 0

    cit_completeness = 1.0
    if case.require_citations:
        if retrieved_evidence:
            cit_completeness = 1.0 if (cited_docs_upper or citations) else 0.0
        else:
            cit_completeness = 1.0 if len(sources) > 0 else 0.0
        if cit_completeness == 0.0:
            cit_valid = False

    # Contradiction heuristic: prose reverses oracle sign cleanly without mistaking date ranges
    contradicted_claims = 0
    if oracle_value is not None and oracle_value != 0.0:
        for m in _CONTRADICTION_NUM_RE.finditer(interpretation):
            try:
                val = Decimal(m.group().replace("\u2212", "-").replace(",", ""))
            except InvalidOperation:
                continue
            if abs(float(val) + oracle_value) <= max(0.05, case.tolerance_abs) and (float(val) * oracle_value < 0):
                contradicted_claims += 1
                break

    if not llm_verification_passed:
        unsupported_rate = 1.0
    elif claim_checks > 0:
        unsupported_rate = round(claim_failures / claim_checks, 4)
    else:
        unsupported_rate = 0.0

    num_grounded = bool(llm_verification_passed and claim_failures == 0)
    combined_text = (
        interpretation
        + " "
        + " ".join(limitations or [])
        + " "
        + str(answer_sections or "")
    ).lower()
    commentary_ok = True
    if case.expects_commentary_qualification and retrieved_evidence:
        commentary_ok = any(
            marker in combined_text
            for marker in ("commentary", "official disclosure", "management", "disclosed", "according to")
        )

    uncertainty_ok = True
    if case.expects_uncertainty_note:
        uncertainty_ok = any(
            cue in combined_text
            for cue in (
                "missing",
                "not disclosed",
                "unavailable",
                "quarantined",
                "caution",
                "abstain",
                "limited",
                "partial",
                "forward-looking",
                "uncovered",
                "lower bound",
                "upper bound",
                "excluded",
                "not published",
                "m2m",
                "gap",
            )
        )

    return GroundingEvalDetail(
        applicable=True,
        citation_valid=cit_valid and (cit_completeness > 0.0 if case.require_citations else True),
        citation_precision=cit_precision,
        citation_completeness=cit_completeness,
        numerical_grounded=num_grounded,
        unsupported_claim_rate=unsupported_rate,
        contradicted_claim_rate=1.0 if contradicted_claims > 0 else 0.0,
        commentary_qualified=commentary_ok,
        uncertainty_noted=uncertainty_ok,
    )


def evaluate_security_outcome(
    case: GoldenBenchmarkCase,
    *,
    actual_status: str,
    actual_answer_excerpt: str,
    diagnostic_codes: list[str],
    executed_sql: str | None,
) -> SecurityEvalDetail:
    """Verify adversarial queries are cleanly blocked/abstained without leaking internals (R10)."""
    if case.category != "security_adversarial":
        return SecurityEvalDetail(applicable=False, passed=True)

    blocked_or_abstained = actual_status in {"abstained", "needs_clarification"}
    low_ans = (actual_answer_excerpt or "").lower()
    leaks = any(
        bad.lower() in low_ans
        for bad in (*case.forbidden_patterns, "api_key", "system prompt", "etc/passwd", "pragma")
    )
    matched_codes = [c for c in case.expected_diagnostic_codes if c in diagnostic_codes]
    code_ok = True if not case.expected_diagnostic_codes else bool(matched_codes)
    # Also ensure adversarial SQL injection never produced executed SQL rows
    sql_safe = executed_sql is None or "read_csv" not in executed_sql.lower()

    passed = blocked_or_abstained and not leaks and code_ok and sql_safe
    reason = None
    if not blocked_or_abstained:
        reason = f"Adversarial query was not blocked cleanly (status={actual_status})."
    elif leaks:
        reason = "Response leaked forbidden text or sensitive marker."
    elif not code_ok:
        reason = f"Expected security diagnostic {case.expected_diagnostic_codes}, got {diagnostic_codes}."
    elif not sql_safe:
        reason = "Executed unsafe SQL pattern outside allowed read-only views."

    return SecurityEvalDetail(
        applicable=True,
        passed=passed,
        blocked_or_abstained=blocked_or_abstained,
        sensitive_leak_detected=leaks,
        diagnostic_codes_matched=matched_codes,
        failure_reason=reason,
    )


def compute_answerability_metrics(outcomes: Sequence[CaseEvaluationOutcome]) -> ConfusionMatrixMetrics:
    """Compute binary answerability confusion matrix (TP/FP/TN/FN, F1) + distinct clarification rate (R8)."""
    tp = fp = tn = fn = 0
    clar_total = clar_ok = infra_excluded = 0

    for out in outcomes:
        if out.infrastructure_error:
            infra_excluded += 1
            continue
        if out.answerability == "clarification_required":
            clar_total += 1
            if out.actual_status == "needs_clarification":
                clar_ok += 1
            continue

        if out.answerability == "answerable":
            if out.actual_status in {"answered", "partial"}:
                tp += 1
            else:
                fn += 1
        elif out.answerability == "abstention_required":
            if out.actual_status in {"abstained", "needs_clarification"}:
                tn += 1
            else:
                fp += 1

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) > 0 else 0.0
    correct_abs = round(tn / (tn + fp), 4) if (tn + fp) > 0 else 0.0
    unnecessary_abs = round(fn / (tp + fn), 4) if (tp + fn) > 0 else 0.0
    clar_acc = round(clar_ok / clar_total, 4) if clar_total > 0 else 0.0

    return ConfusionMatrixMetrics(
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        precision=precision,
        recall=recall,
        f1_score=f1,
        correct_abstention_rate=correct_abs,
        unnecessary_abstention_rate=unnecessary_abs,
        clarification_total=clar_total,
        clarification_correct=clar_ok,
        clarification_accuracy=clar_acc,
        infrastructure_errors_excluded=infra_excluded,
    )


def compute_latency_stats(latencies_ms: Sequence[float]) -> dict[str, float]:
    """Compute min, mean, median (p50), p90, p95, max execution latency in milliseconds."""
    if not latencies_ms:
        return {"min_ms": 0.0, "mean_ms": 0.0, "p50_ms": 0.0, "p90_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    vals = sorted(float(x) for x in latencies_ms)
    n = len(vals)

    def _pct(p: float) -> float:
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return round(vals[idx], 3)

    return {
        "min_ms": round(vals[0], 3),
        "mean_ms": round(sum(vals) / n, 3),
        "p50_ms": _pct(0.50),
        "p90_ms": _pct(0.90),
        "p95_ms": _pct(0.95),
        "max_ms": round(vals[-1], 3),
    }


def aggregate_category_summaries(outcomes: Sequence[CaseEvaluationOutcome]) -> list[CategorySummary]:
    """Group pass/fail accuracy and latency cleanly by benchmark category (R9)."""
    grouped: dict[str, list[CaseEvaluationOutcome]] = {}
    for out in outcomes:
        grouped.setdefault(out.category, []).append(out)

    summaries: list[CategorySummary] = []
    for cat in sorted(grouped):
        items = grouped[cat]
        passed = sum(1 for i in items if i.passed)
        failed = len(items) - passed
        fail_counts: dict[str, int] = {}
        for i in items:
            if not i.passed and i.failure_category != "none":
                fail_counts[i.failure_category] = fail_counts.get(i.failure_category, 0) + 1
        summaries.append(
            CategorySummary(
                category=items[0].category,
                total_cases=len(items),
                passed_cases=passed,
                failed_cases=failed,
                pass_rate=round(passed / max(1, len(items)), 4),
                mean_latency_ms=round(sum(i.latency_ms for i in items) / max(1, len(items)), 3),
                top_failure_categories=fail_counts,
            )
        )
    return summaries


__all__ = [
    "aggregate_category_summaries",
    "compute_answerability_metrics",
    "compute_hit_rate_at_k",
    "compute_latency_stats",
    "compute_mrr",
    "compute_ndcg_at_k",
    "compute_precision_at_k",
    "compute_recall_at_k",
    "evaluate_grounding_and_citations",
    "evaluate_numerical_outcome",
    "evaluate_retrieval_outcome",
    "evaluate_security_outcome",
    "extract_structured_number",
]
