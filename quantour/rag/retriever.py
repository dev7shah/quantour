"""Hybrid BM25 + FAISS retrieval, Reciprocal Rank Fusion, metadata filtering, and evidence quality rules (R6, R7, R11)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
import math
import re
import time
from typing import TYPE_CHECKING, Any

from quantour.industries.registry import list_supported_industries
from quantour.rag.embeddings import EmbeddingProvider
from quantour.rag.index_store import LoadedRAGIndex, tokenize_financial_text
from quantour.rag.schemas import (
    DocumentChunk,
    RetrievalConflict,
    RetrievalFilters,
    RetrievalMode,
    RetrievalResult,
    RetrievedEvidenceChunk,
)

if TYPE_CHECKING:
    from quantour.intelligence.semantic_catalog import SemanticCatalog

# Priority preference across official source types when scores tie or duplicates collide.
_SOURCE_TYPE_PRIORITY: dict[str, int] = {
    "regulator_report": 5,
    "regulator_press_release": 5,
    "investor_presentation": 4,
    "quarterly_report": 4,
    "financial_results": 3,
    "media_release": 2,
}

_QUALITY_PRIORITY: dict[str, int] = {
    "good": 3,
    "low_text": 2,
    "ocr_noisy": 1,
    "empty": 0,
    "inaccessible": 0,
}

# Qualitative financial domain aliases mapping natural language to canonical search cues.
_QUALITATIVE_QUERY_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bfwa\b|\bfixed\s+wireless\b", re.IGNORECASE), "AirFiber UBR fixed wireless access"),
    (re.compile(r"\bjio\s*airfiber\b|\bair\s*fiber\b", re.IGNORECASE), "AirFiber UBR FWA home broadband"),
    (re.compile(r"\bind[\s-]*as[\s-]*116\b", re.IGNORECASE), "Ind AS 116 lease cash EBITDA margin"),
    (re.compile(r"\btariff\s+(?:hike|increase|revision|repair)\b", re.IGNORECASE), "tariff revision ARPU realization mix"),
    (re.compile(r"\bagr\b|\badjusted\s+gross\s+revenue\b", re.IGNORECASE), "Adjusted Gross Revenue AGR license fee dues"),
    (re.compile(r"\b5g\b", re.IGNORECASE), "5G rollout True5G BTS sites data traffic"),
    (re.compile(r"\b5g\s+users?\b", re.IGNORECASE), "5G subscribers user base subscriber count"),
    (re.compile(r"\bfund\s*rais(?:ing|e)\b|\bequity\s+infusion\b|\bdebt\b", re.IGNORECASE), "equity infusion bank funding capex balance sheet"),
    (re.compile(r"\bhomes?\s+broadband\b|\bftth\b", re.IGNORECASE), "Homes FTTH fixed broadband AirFiber"),
    (re.compile(r"\bvi\s+protect\b|\banti[- ]?spam\b", re.IGNORECASE), "Vi Protect AI spam detection"),
    (re.compile(r"\bnim\b|\bnet\s+interest\s+margin\b", re.IGNORECASE), "Net Interest Margin NIM yield on advances cost of funds"),
    (re.compile(r"\bnii\b|\bnet\s+interest\s+income\b", re.IGNORECASE), "Net Interest Income NII interest earned expended"),
    (re.compile(r"\bgnpa\b|\bgross\s+npa\b|\basset\s+quality\b", re.IGNORECASE), "Gross NPA NNPA slippages asset quality provisions"),
    (re.compile(r"\bcasa\b", re.IGNORECASE), "CASA current savings account deposits granular retail"),
    (re.compile(r"\bcrar\b|\bcet1\b|\bbasel\s*(?:iii|3)\b", re.IGNORECASE), "Basel III Capital Adequacy CRAR CET1 Tier 1 buffer"),
    (re.compile(r"\bcapital\s+adequacy\b", re.IGNORECASE), "CRAR capital to risk weighted assets ratio"),
)

_REGULATOR_CUE_RE = re.compile(
    r"\b(?:trai|qpir|regulator(?:y)?|license\s+fee|press\s+release\s+no\.?\s*140|pr\s*140|m2m\s+connections?|rbi|financial\s+stability\s+report|bsr)\b",
    re.IGNORECASE,
)

_UNSUPPORTED_ENTITY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bbsnl\b", "BSNL"),
    (r"\bmtnl\b", "MTNL"),
    (r"\bstarlink\b", "Starlink"),
    (r"\bvodafone\s+uk\b", "Vodafone UK"),
    (r"\bt-?mobile\b", "T-Mobile"),
    (r"\bverizon\b", "Verizon"),
    (r"\bhdfc\b", "HDFC"),
    (r"\bicici\b", "ICICI"),
    (r"\binfosys\b", "Infosys"),
    (r"\btcs\b", "TCS"),
)

_BANKING_UNSUPPORTED_ENTITY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bsbi\b|\bstate\s+bank\b", "SBI"),
    (r"\bkotak\b", "Kotak Mahindra Bank"),
    (r"\bindusind\b", "IndusInd Bank"),
    (r"\byes\s+bank\b", "Yes Bank"),
    (r"\bpnb\b|\bpunjab\s+national\b", "Punjab National Bank"),
    (r"\bairtel\b|\bbharti\b", "Bharti Airtel"),
    (r"\bjio\b|\brjil\b|\bjpl\b", "Reliance Jio"),
    (r"\bvodafone\s+idea\b|\bvil\b", "Vodafone Idea"),
    (r"\binfosys\b", "Infosys"),
    (r"\btcs\b", "TCS"),
)

_DISCLAIMER_QUERY_RE = re.compile(
    r"\b(?:safe\s+harbor|forward[- ]looking\s+disclaimer|disclaimer|cautionary\s+statement)\b",
    re.IGNORECASE,
)

_HISTORICAL_VS_CURRENT_RE = re.compile(
    r"\b(?:latest|current|currently|today|recent|most\s+recent)\b",
    re.IGNORECASE,
)

_EXPLICIT_SCOPE_CUEMAP: tuple[tuple[re.Pattern[str], list[str]], ...] = (
    (re.compile(r"\brjil\s+standalone\b|\bjio\s+standalone\b", re.IGNORECASE), ["rjil_standalone"]),
    (re.compile(r"\bjpl\b|\bjio\s+platforms\s+consolidated\b|\bdigital\s+services\b", re.IGNORECASE), ["digital_services_jpl"]),
    (re.compile(r"\bairtel\s+(?:global|consolidated\s+group|group)\b|\bconsolidated\s+group\b", re.IGNORECASE), ["consolidated_group"]),
    (re.compile(r"\bindia\s+mobile\b", re.IGNORECASE), ["india_mobile"]),
    (re.compile(r"\bairtel\s+africa\b", re.IGNORECASE), ["airtel_africa"]),
    (re.compile(r"\bhomes?\s+services\b", re.IGNORECASE), ["homes_services"]),
    (re.compile(r"\bairtel\s+business\b|\bb2b\b", re.IGNORECASE), ["airtel_business"]),
    (re.compile(r"\bdigital\s+tv\b|\bdth\b", re.IGNORECASE), ["digital_tv"]),
)

_EXPLICIT_DOCTYPE_CUEMAP: tuple[tuple[re.Pattern[str], list[str]], ...] = (
    (re.compile(r"\bqpir\b|\bperformance\s+indicators\b", re.IGNORECASE), ["regulator_report"]),
    (re.compile(r"\b(?:sub(?:scription)?\s+pr|press\s+release\s+no\.?\s*140|pr\s*140)\b", re.IGNORECASE), ["regulator_press_release"]),
    (re.compile(r"\bir\s+pack\b|\binvestor\s+presentation\b|\bjpl\s+presentation\b", re.IGNORECASE), ["investor_presentation"]),
    (re.compile(r"\bmedia\s+release\b", re.IGNORECASE), ["media_release"]),
    (re.compile(r"\bquarterly\s+report\b", re.IGNORECASE), ["quarterly_report"]),
)

_DEFAULT_PERIOD_ALIASES: dict[str, str] = {
    "2025 q2": "2025-Q2",
    "q1 fy26": "2025-Q2",
    "q1fy26": "2025-Q2",
    "jun 25": "2025-Q2",
    "june 2025": "2025-Q2",
    "2025 q3": "2025-Q3",
    "q2 fy26": "2025-Q3",
    "q2fy26": "2025-Q3",
    "sep 25": "2025-Q3",
    "september 2025": "2025-Q3",
    "2025 q4": "2025-Q4",
    "q3 fy26": "2025-Q4",
    "q3fy26": "2025-Q4",
    "dec 25": "2025-Q4",
    "december 2025": "2025-Q4",
    "2026 q1": "2026-Q1",
    "q4 fy26": "2026-Q1",
    "q4fy26": "2026-Q1",
    "mar 26": "2026-Q1",
    "march 2026": "2026-Q1",
    "2026 q2": "2026-Q2",
    "q1 fy27": "2026-Q2",
    "q1fy27": "2026-Q2",
    "jun 26": "2026-Q2",
    "june 2026": "2026-Q2",
    "2026 q3": "2026-Q3",
    "q2 fy27": "2026-Q3",
    "q2fy27": "2026-Q3",
    "sep 26": "2026-Q3",
    "september 2026": "2026-Q3",
}

TELECOM_COMPANY_ALIASES: dict[str, str] = {
    "jio": "jio",
    "reliance jio": "jio",
    "reliance jio infocomm": "jio",
    "jio platforms": "jio",
    "rjil": "jio",
    "jpl": "jio",
    "airtel": "airtel",
    "bharti airtel": "airtel",
    "bharti": "airtel",
    "vi": "vi",
    "vodafone idea": "vi",
    "vil": "vi",
    "trai": "industry_regulator",
    "telecom regulatory authority of india": "industry_regulator",
}

BANKING_COMPANY_ALIASES: dict[str, str] = {
    "hdfc": "hdfc",
    "hdfc bank": "hdfc",
    "hdfcbank": "hdfc",
    "icici": "icici",
    "icici bank": "icici",
    "icicibank": "icici",
    "axis": "axis",
    "axis bank": "axis",
    "axisbank": "axis",
    "rbi": "industry_regulator",
    "reserve bank of india": "industry_regulator",
}

_CALENDAR_QUARTER = re.compile(r"\b((?:19|20)\d{2})[- /]?q([1-4])\b", re.I)
_QUARTER_THEN_YEAR = re.compile(r"\bq([1-4])[- /]+((?:19|20)\d{2})\b(?![- /]?q[1-4])", re.I)
_FISCAL_QUARTER = re.compile(r"\bq([1-4])\s*fy\s*(\d{4}|\d{2})\b", re.I)
_MIN_TOPIC_COVERAGE = 0.22
_QUERY_BOILERPLATE = frozenset("""
    s say said state stated disclose disclosed disclosures disclosure report reported reports
    announce announced management leadership commentary comment regarding according discuss
    tell explain describe summarize company filing filings quarterly quarter period pack ir
    investor presentation document documents latest please show make many much compare compared across
""".split())


def _explicit_quarters(query: str) -> list[str]:
    periods = [f"{year}-Q{quarter}" for year, quarter in _CALENDAR_QUARTER.findall(query)]
    periods.extend(f"{year}-Q{quarter}" for quarter, year in _QUARTER_THEN_YEAR.findall(query))
    for quarter, year in _FISCAL_QUARTER.findall(query):
        end_year = int(year) if len(year) == 4 else 2000 + int(year)
        q = int(quarter)
        periods.append(f"{end_year if q == 4 else end_year - 1}-Q{q % 4 + 1}")
    return periods


RerankScoreFn = Callable[[str, DocumentChunk, float], float]


def _normalize_whitespace_and_unicode(text: str) -> str:
    cleaned = (
        text.replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_and_expand_query(
    query: str,
    *,
    catalog: SemanticCatalog | None = None,
) -> tuple[str, dict[str, Any]]:
    """Normalize query punctuation and expand telecom/financial abbreviations for BM25 & dense search."""
    clean_q = _normalize_whitespace_and_unicode(query or "")
    q_low = clean_q.lower()

    from quantour.intelligence.semantic_catalog import (
        resolve_aliases_in_text,
        resolve_companies_from_text,
        resolve_periods_from_text,
    )

    expansions: list[str] = []
    if catalog is not None:
        companies = resolve_companies_from_text(clean_q, catalog)
        periods = resolve_periods_from_text(clean_q, catalog)
    else:
        companies = resolve_aliases_in_text(clean_q, {**TELECOM_COMPANY_ALIASES, **BANKING_COMPANY_ALIASES})
        periods = resolve_aliases_in_text(clean_q, _DEFAULT_PERIOD_ALIASES)

    if _REGULATOR_CUE_RE.search(clean_q) and "industry_regulator" not in companies:
        companies.append("industry_regulator")

    for pid in periods:
        if pid.lower() not in q_low:
            expansions.append(pid)

    company_display = {
        "airtel": "Bharti Airtel",
        "jio": "Reliance Jio Platforms RJIL",
        "vi": "Vodafone Idea VIL",
        "hdfc": "HDFC Bank",
        "icici": "ICICI Bank",
        "axis": "Axis Bank",
        "industry_regulator": "TRAI RBI",
    }
    for cid in companies:
        label = company_display.get(cid, "")
        if label and cid not in q_low:
            expansions.append(label)

    for pattern, extra_terms in _QUALITATIVE_QUERY_EXPANSIONS:
        if pattern.search(clean_q):
            expansions.append(extra_terms)

    # Deduplicate added tokens so we keep query concise and focused.
    seen_terms: set[str] = set(tokenize_financial_text(clean_q))
    extra_parts: list[str] = []
    for block in expansions:
        for tok in block.split():
            low = tok.lower()
            if low not in seen_terms:
                seen_terms.add(low)
                extra_parts.append(tok)

    expanded = f"{clean_q} {' '.join(extra_parts)}".strip() if extra_parts else clean_q
    cues = {
        "resolved_companies": companies,
        "resolved_periods": periods,
        "added_terms": extra_parts,
    }
    return expanded, cues


def _detect_unsupported_or_unpublished_target(
    query: str,
    resolved_filters: RetrievalFilters,
    loaded_index: LoadedRAGIndex,
) -> str | None:
    """Detect unsupported entities or explicitly inaccessible/unpublished filings before searching."""
    ind_norm = resolved_filters.industry_id.strip().lower()
    if ind_norm == "banking":
        patterns = _BANKING_UNSUPPORTED_ENTITY_PATTERNS
        covered_patterns = (
            r"\bhdfc\b",
            r"\bicici\b",
            r"\baxis\b",
            r"\brbi\b",
            r"\breserve\s+bank\b",
        )
        coverage_desc = "HDFC Bank, ICICI Bank, Axis Bank, and RBI"
    else:
        patterns = _UNSUPPORTED_ENTITY_PATTERNS
        covered_patterns = (
            r"\bairtel\b",
            r"\bjio\b",
            r"\brjil\b",
            r"\bjpl\b",
            r"\bvi\b",
            r"\bvodafone\s+idea\b",
            r"\btrai\b",
        )
        coverage_desc = "Bharti Airtel, Reliance Jio/RIL Digital Services, Vodafone Idea, and TRAI"

    for pat, display_name in patterns:
        if re.search(pat, query, re.IGNORECASE):
            covered_present = any(re.search(p, query, re.IGNORECASE) for p in covered_patterns)
            if not covered_present:
                return (
                    f"Entity '{display_name}' is outside Quantour's indexed {ind_norm} disclosure corpus "
                    f"(currently covers {coverage_desc})."
                )

    industry_periods = {
        ch.reporting_period
        for ch in loaded_index.chunks
        if ch.industry_id.lower() == ind_norm
    }
    unavailable = set(resolved_filters.period_ids) - industry_periods
    if unavailable:
        return f"No indexed {ind_norm} disclosures for requested quarter(s): {', '.join(sorted(unavailable))}."

    inaccessible = set(loaded_index.manifest.inaccessible_sources)
    for sid in resolved_filters.source_ids:
        if sid in inaccessible:
            return (
                f"Requested source document '{sid}' is marked inaccessible/not_published in the corpus manifest "
                f"and has zero indexed passages."
            )

    if (
        "regulator_report" in resolved_filters.document_types
        and "2026-Q3" in resolved_filters.period_ids
        and "trai_qpir_2026_q3" in inaccessible
    ):
        return (
            "TRAI QPIR for 2026-Q3 (`trai_qpir_2026_q3`) is unavailable in this document index."
        )

    return None


def derive_retrieval_filters(
    query: str,
    *,
    explicit_filters: RetrievalFilters | None = None,
    catalog: SemanticCatalog | None = None,
) -> tuple[RetrievalFilters, str | None]:
    """Combine caller-supplied filters with explicit metadata restrictions inferred from query text."""
    base = explicit_filters.model_copy(deep=True) if explicit_filters else RetrievalFilters()
    clean_q = _normalize_whitespace_and_unicode(query or "")

    # 1. Company filter merging + conflict check
    from quantour.intelligence.semantic_catalog import (
        extract_out_of_coverage_periods,
        resolve_aliases_in_text,
        resolve_companies_from_text,
        resolve_periods_from_text,
    )

    ind_norm = base.industry_id.strip().lower()
    if catalog is not None:
        inferred_companies = resolve_companies_from_text(clean_q, catalog, industry_id=ind_norm)
        inferred_periods = resolve_periods_from_text(clean_q, catalog)
        uncovered_periods = extract_out_of_coverage_periods(clean_q, catalog)
    else:
        alias_map = BANKING_COMPANY_ALIASES if ind_norm == "banking" else TELECOM_COMPANY_ALIASES
        inferred_companies = resolve_aliases_in_text(clean_q, alias_map)
        inferred_periods = resolve_aliases_in_text(clean_q, _DEFAULT_PERIOD_ALIASES)
        uncovered_periods = _explicit_quarters(clean_q)

    if _REGULATOR_CUE_RE.search(clean_q) and "industry_regulator" not in inferred_companies:
        inferred_companies.append("industry_regulator")

    if base.company_ids:
        norm_explicit_cos = [c.strip().lower() for c in base.company_ids if c.strip()]
        base.company_ids = norm_explicit_cos
        if inferred_companies and set(inferred_companies).isdisjoint(base.company_ids):
            return base, "The company named in the question conflicts with the selected company filter."
        if inferred_companies:
            base.company_ids = [c for c in base.company_ids if c in inferred_companies]
    elif inferred_companies and not base.source_ids:
        # A named company can be the subject of an explicitly selected regulator
        # or exchange filing without being its registered publisher.
        base.company_ids = inferred_companies

    # Preserve explicit quarters even when the catalog has no observations for them.
    requested = list(dict.fromkeys([*inferred_periods, *uncovered_periods]))
    if base.period_ids:
        base.period_ids = [p.strip() for p in base.period_ids if p.strip()]
        if requested and not set(requested).issubset(base.period_ids):
            return base, "The requested quarter conflicts with the selected period filter."
        if requested:
            base.period_ids = requested
    else:
        base.period_ids = requested

    # 3. Explicit scope restriction only when explicitly specified by caller or unambiguously named
    if not base.reporting_scopes:
        for pat, scopes in _EXPLICIT_SCOPE_CUEMAP:
            if pat.search(clean_q):
                for s in scopes:
                    if s not in base.reporting_scopes:
                        base.reporting_scopes.append(s)

    # 4. Explicit document-type restriction
    if not base.document_types:
        for pat, doc_types in _EXPLICIT_DOCTYPE_CUEMAP:
            if pat.search(clean_q):
                for dt in doc_types:
                    if dt not in base.document_types:
                        base.document_types.append(dt)

    if _DISCLAIMER_QUERY_RE.search(clean_q):
        base.exclude_disclaimers = False

    # Validate explicit industry boundary
    supported = {s.lower() for s in list_supported_industries()}
    if base.industry_id.strip().lower() not in supported:
        return base, (
            f"Industry '{base.industry_id}' is not indexed in the document corpus; supported industries: {sorted(supported)}."
        )

    return base, None


def filter_candidate_positions(
    chunks: Sequence[DocumentChunk],
    filters: RetrievalFilters,
) -> tuple[set[int], dict[str, int]]:
    """Return allowed chunk index positions strictly enforcing ALL active metadata filters."""
    allowed: set[int] = set()
    exclusion_reasons: dict[str, int] = defaultdict(int)

    allowed_companies = {c.lower() for c in filters.company_ids}
    allowed_periods = set(filters.period_ids)
    allowed_scopes = set(filters.reporting_scopes)
    allowed_doc_types = set(filters.document_types)
    allowed_sources = set(filters.source_ids)

    for idx, ch in enumerate(chunks):
        if ch.industry_id.lower() != filters.industry_id.lower():
            exclusion_reasons["industry_mismatch"] += 1
            continue
        if allowed_companies and ch.company_id.lower() not in allowed_companies:
            exclusion_reasons["company_mismatch"] += 1
            continue
        if allowed_periods and ch.reporting_period not in allowed_periods:
            exclusion_reasons["period_mismatch"] += 1
            continue
        if allowed_scopes:
            # R3/R6: unknown scope must NEVER match an explicit reporting_scope filter!
            if ch.reporting_scope == "unknown" or ch.reporting_scope not in allowed_scopes:
                exclusion_reasons["scope_mismatch"] += 1
                continue
        if allowed_doc_types and ch.document_type not in allowed_doc_types:
            exclusion_reasons["document_type_mismatch"] += 1
            continue
        if allowed_sources and ch.source_id not in allowed_sources:
            exclusion_reasons["source_mismatch"] += 1
            continue
        if filters.exclude_disclaimers and ch.chunk_type == "disclaimer_forward_looking":
            exclusion_reasons["excluded_disclaimer"] += 1
            continue
        if filters.exclude_ocr_noisy and ch.extraction_quality_status == "ocr_noisy":
            exclusion_reasons["excluded_ocr_noisy"] += 1
            continue
        if filters.only_management_commentary and not ch.is_management_commentary:
            exclusion_reasons["non_commentary"] += 1
            continue
        allowed.add(idx)

    return allowed, dict(exclusion_reasons)


def _jaccard_similarity(text_a: str, text_b: str) -> float:
    toks_a = set(tokenize_financial_text(text_a))
    toks_b = set(tokenize_financial_text(text_b))
    if not toks_a or not toks_b:
        return 0.0
    return len(toks_a & toks_b) / len(toks_a | toks_b)


def _format_excerpt(text: str, max_chars: int = 440) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_chars:
        return clean
    cutoff = clean.rfind(" ", 0, max_chars)
    if cutoff < int(max_chars * 0.6):
        cutoff = max_chars
    return clean[:cutoff].rstrip(" ,;:-") + "…"


def _chunk_warnings(chunk: DocumentChunk, query: str) -> list[str]:
    warnings: list[str] = []
    if chunk.extraction_quality_status == "ocr_noisy":
        warnings.append(
            "Extracted from a noisy scanned/OCR PDF page; verify exact figures against structured DB or official filing."
        )
    elif chunk.extraction_quality_status == "low_text":
        warnings.append("Low extracted character density on this PDF page; visual slide context may be partial.")

    if chunk.contains_forward_looking:
        warnings.append(
            "Passage contains forward-looking commentary/plans/expectations; must not be treated as historical actuals."
        )
    if chunk.is_management_commentary:
        warnings.append(
            "Management/issuer commentary: represents management-attributed perspective rather than independently audited proof."
        )
    if chunk.reporting_scope_confidence == "unknown":
        warnings.append(
            "Reporting scope for this passage is unspecified (`unknown`); verify legal/segment boundary before peer comparison."
        )
    if (
        chunk.company_id == "jio"
        and "ril_media_release" in chunk.source_id
        and chunk.reporting_scope == "unknown"
        and "ril" not in query.lower()
    ):
        warnings.append(
            "Excerpt originates from Reliance Industries parent media release; verify whether context refers to RIL consolidated vs Jio Digital Services."
        )
    return warnings


def _detect_conflicts(
    selected: Sequence[RetrievedEvidenceChunk],
    *,
    query: str,
) -> list[RetrievalConflict]:
    conflicts: list[RetrievalConflict] = []
    if not selected:
        return conflicts

    # 1. Forward-looking vs actuals check
    fwd_ids = [c.citation_id for c in selected if c.contains_forward_looking]
    non_fwd_ids = [c.citation_id for c in selected if not c.contains_forward_looking]
    if fwd_ids and non_fwd_ids:
        conflicts.append(
            RetrievalConflict(
                conflict_type="forward_looking_vs_actual",
                severity="INFO",
                citation_ids=fwd_ids,
                message=(
                    f"Retrieved set includes forward-looking statements ({', '.join(fwd_ids)}) alongside "
                    "historical disclosures; distinguish plans/guidance from realized results."
                ),
            )
        )

    # 2. Multi-period shift check
    periods = sorted({c.reporting_period for c in selected})
    if len(periods) > 1:
        historical_cue = bool(_HISTORICAL_VS_CURRENT_RE.search(query))
        conflicts.append(
            RetrievalConflict(
                conflict_type="multi_period_shift",
                severity="WARNING" if historical_cue else "INFO",
                citation_ids=[c.citation_id for c in selected],
                message=(
                    f"Evidence spans multiple reporting periods ({', '.join(periods)}); "
                    "preserve publication and period dates when interpreting historical vs current conditions."
                ),
            )
        )

    # 3. Cross-source divergence (same company & period covered by different document types)
    by_co_per: dict[tuple[str, str], list[RetrievedEvidenceChunk]] = defaultdict(list)
    for c in selected:
        by_co_per[(c.company_id, c.reporting_period)].append(c)
    for (cid, pid), group in by_co_per.items():
        doc_types = {g.document_type for g in group}
        scopes = {g.reporting_scope for g in group if g.reporting_scope != "unknown"}
        if len(doc_types) >= 2 and len(scopes) >= 2:
            conflicts.append(
                RetrievalConflict(
                    conflict_type="cross_source_divergence",
                    severity="WARNING",
                    citation_ids=[g.citation_id for g in group],
                    message=(
                        f"Multiple source types ({', '.join(sorted(doc_types))}) and reporting scopes "
                        f"({', '.join(sorted(scopes))}) retrieved for {cid} in {pid}; verify perimeter alignment."
                    ),
                )
            )

    # 4. Extraction quality caveats
    noisy_ids = [
        c.citation_id
        for c in selected
        if c.extraction_quality_status in {"ocr_noisy", "low_text"}
    ]
    if noisy_ids:
        conflicts.append(
            RetrievalConflict(
                conflict_type="extraction_quality_caveat",
                severity="WARNING",
                citation_ids=noisy_ids,
                message=(
                    f"Passage(s) {', '.join(noisy_ids)} come from lower-confidence/OCR-noisy PDF pages; "
                    "treat extracted numerals with caution."
                ),
            )
        )

    return conflicts


def default_salience_reranker(query: str, chunk: DocumentChunk, base_rrf: float) -> float:
    """Lightweight transparent metadata & lexical coverage rerank score (optional, R6)."""
    q_toks = set(tokenize_financial_text(query))
    if not q_toks:
        return base_rrf
    heading_toks = set(tokenize_financial_text(chunk.section_heading))
    text_toks = set(tokenize_financial_text(chunk.text))
    heading_overlap = len(q_toks & heading_toks) / len(q_toks)
    text_coverage = len(q_toks & text_toks) / len(q_toks)
    quality_bonus = 0.002 * _QUALITY_PRIORITY.get(chunk.extraction_quality_status, 1)
    commentary_bonus = 0.001 if chunk.is_management_commentary else 0.0
    return base_rrf + (0.008 * heading_overlap) + (0.006 * text_coverage) + quality_bonus + commentary_bonus


class HybridRetriever:
    """Hybrid BM25 + FAISS retrieval orchestrator enforcing R6 & R7 rules."""

    def __init__(
        self,
        index: LoadedRAGIndex,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        catalog: SemanticCatalog | None = None,
        rrf_k: int = 60,
        bm25_weight: float = 1.0,
        vector_weight: float = 1.0,
        reranker: RerankScoreFn | None = None,
    ) -> None:
        self.index = index
        self.embedding_provider = embedding_provider
        self.catalog = catalog
        self.rrf_k = max(1, int(rrf_k))
        self.bm25_weight = float(bm25_weight)
        self.vector_weight = float(vector_weight)
        self.reranker = reranker

    def _topic_matches(self, query: str, positions: list[int]) -> list[int]:
        """Require passage content to cover the subject, independently of metadata and rank."""
        if not positions:
            return []
        query = _QUARTER_THEN_YEAR.sub(" ", query)
        subject = _FISCAL_QUARTER.sub(" ", _CALENDAR_QUARTER.sub(" ", query))
        aliases = self.catalog.company_aliases if self.catalog else {**TELECOM_COMPANY_ALIASES, **BANKING_COMPANY_ALIASES}
        for alias in sorted(aliases, key=len, reverse=True):
            subject = re.sub(rf"\b{re.escape(alias)}\b", " ", subject, flags=re.I)
        terms = set(tokenize_financial_text(subject)) - _QUERY_BOILERPLATE
        if not terms:
            # A metadata-only request browses the already filtered candidate set.
            return positions

        # Rare and unseen terms carry more information than common filing language.
        # Unknown terms must count in the denominator, even with a dense nearest neighbour.
        bm25 = self.index.bm25
        max_weight = math.log1p(len(self.index.chunks))
        weights = {term: max(1.0, bm25.idf.get(term, max_weight)) for term in terms}
        minimum = _MIN_TOPIC_COVERAGE * sum(weights.values())
        alternatives = {
            term: set(tokenize_financial_text(expansion))
            for pattern, expansion in _QUALITATIVE_QUERY_EXPANSIONS
            for term in terms if pattern.fullmatch(term)
        }
        matches = []
        for pos in positions:
            chunk = self.index.chunks[pos]
            words = set(tokenize_financial_text(f"{chunk.section_heading} {chunk.text}"))
            coverage = sum(
                weight for term, weight in weights.items()
                if term in words or words.intersection(alternatives.get(term, ()))
            )
            if coverage >= minimum:
                matches.append(pos)
        return matches

    def retrieve(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
        mode: str = "auto",
        top_k: int = 6,
        bm25_candidates: int = 25,
        vector_candidates: int = 25,
        dedup_jaccard_threshold: float = 0.78,
        use_reranker: bool = False,
    ) -> RetrievalResult:
        """Execute filter-enforced hybrid retrieval returning citation-ready evidence chunks."""
        t0 = time.perf_counter()
        stage_ms: dict[str, float] = {}
        diags: list[dict[str, Any]] = []

        t_norm = time.perf_counter()
        normalized_query, expand_cues = normalize_and_expand_query(
            query, catalog=self.catalog
        )
        resolved_filters, filter_conflict = derive_retrieval_filters(
            query, explicit_filters=filters, catalog=self.catalog
        )
        stage_ms["normalize_and_filter_parse"] = round((time.perf_counter() - t_norm) * 1000.0, 3)

        norm_mode = str(mode or "auto").strip().lower()
        if norm_mode == "disabled":
            return RetrievalResult(
                query=query,
                normalized_query=normalized_query,
                resolved_filters=resolved_filters,
                insufficient_evidence=True,
                insufficiency_reason="Document retrieval is disabled (`mode='disabled'`).",
                retrieval_mode="disabled",
                index_version=self.index.manifest.index_version,
                dataset_version=self.index.manifest.dataset_version,
                embedding_model_id=self.index.manifest.embedding_model_id,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                stage_timings_ms=stage_ms,
            )

        unsupported_reason = _detect_unsupported_or_unpublished_target(
            query, resolved_filters, self.index
        )
        if filter_conflict or unsupported_reason:
            reason = filter_conflict or unsupported_reason
            diags.append(
                {
                    "code": "RETRIEVAL_FILTER_UNSUPPORTED_OR_UNPUBLISHED",
                    "severity": "INFO",
                    "message": reason,
                }
            )
            return RetrievalResult(
                query=query,
                normalized_query=normalized_query,
                resolved_filters=resolved_filters,
                filter_conflict_reason=reason,
                insufficient_evidence=True,
                insufficiency_reason=reason,
                retrieval_mode="insufficient",
                index_version=self.index.manifest.index_version,
                dataset_version=self.index.manifest.dataset_version,
                embedding_model_id=self.index.manifest.embedding_model_id,
                diagnostics=diags,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                stage_timings_ms=stage_ms,
            )

        t_mask = time.perf_counter()
        allowed_positions, exclusion_counts = filter_candidate_positions(
            self.index.chunks, resolved_filters
        )
        stage_ms["metadata_filter"] = round((time.perf_counter() - t_mask) * 1000.0, 3)

        if not allowed_positions:
            msg = (
                "No indexed document chunks matched the strict metadata filters "
                f"(companies={resolved_filters.company_ids or 'any'}, "
                f"periods={resolved_filters.period_ids or 'any'}, "
                f"scopes={resolved_filters.reporting_scopes or 'any'}, "
                f"doc_types={resolved_filters.document_types or 'any'}). "
                "Quantour abstains rather than silently broadening metadata scope."
            )
            diags.append(
                {
                    "code": "RETRIEVAL_EMPTY_AFTER_FILTERS",
                    "severity": "INFO",
                    "message": msg,
                    "exclusions": exclusion_counts,
                }
            )
            return RetrievalResult(
                query=query,
                normalized_query=normalized_query,
                resolved_filters=resolved_filters,
                filter_conflict_reason=msg,
                insufficient_evidence=True,
                insufficiency_reason=msg,
                retrieval_mode="insufficient",
                index_version=self.index.manifest.index_version,
                dataset_version=self.index.manifest.dataset_version,
                embedding_model_id=self.index.manifest.embedding_model_id,
                total_candidates_after_filter=0,
                diagnostics=diags,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                stage_timings_ms=stage_ms,
            )

        # Determine active retrieval execution mode with R11 BM25 fallback
        fallback_reason: str | None = None
        can_use_vector = (
            self.index.vector_ready
            and self.embedding_provider is not None
            and self.embedding_provider.is_available()
            and self.embedding_provider.model_id == self.index.manifest.embedding_model_id
        )

        effective_mode: RetrievalMode
        if norm_mode == "bm25_only":
            effective_mode = "bm25_only"
        elif norm_mode == "vector_only":
            if not can_use_vector:
                msg = (
                    "Vector-only retrieval requested, but dense FAISS index or matching query "
                    f"embedding model ('{self.index.manifest.embedding_model_id}') is unavailable."
                )
                diags.append({"code": "VECTOR_UNAVAILABLE", "severity": "ERROR", "message": msg})
                return RetrievalResult(
                    query=query,
                    normalized_query=normalized_query,
                    resolved_filters=resolved_filters,
                    insufficient_evidence=True,
                    insufficiency_reason=msg,
                    retrieval_mode="insufficient",
                    fallback_reason=msg,
                    index_version=self.index.manifest.index_version,
                    dataset_version=self.index.manifest.dataset_version,
                    embedding_model_id=self.index.manifest.embedding_model_id,
                    total_candidates_after_filter=len(allowed_positions),
                    diagnostics=diags,
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    stage_timings_ms=stage_ms,
                )
            effective_mode = "vector_only"
        else:
            # hybrid or auto
            if can_use_vector:
                effective_mode = "hybrid"
            else:
                effective_mode = "bm25_only"
                if self.embedding_provider is None or not self.embedding_provider.is_available():
                    fallback_reason = (
                        "Semantic embedding model unavailable; fell back cleanly to BM25-only lexical retrieval (R11)."
                    )
                elif not self.index.vector_ready:
                    fallback_reason = "FAISS index unavailable; fell back cleanly to BM25-only lexical retrieval."
                else:
                    fallback_reason = (
                        f"Runtime embedder '{self.embedding_provider.model_id}' != index model "
                        f"'{self.index.manifest.embedding_model_id}'; fell back to BM25-only retrieval."
                    )
                diags.append(
                    {"code": "RAG_BM25_FALLBACK", "severity": "WARNING", "message": fallback_reason}
                )

        bm25_hits: list[tuple[int, float]] = []
        vector_hits: list[tuple[int, float]] = []

        if effective_mode in {"hybrid", "bm25_only"}:
            t_bm25 = time.perf_counter()
            bm25_hits = self.index.search_bm25(
                normalized_query,
                top_k=max(top_k, bm25_candidates),
                allowed_positions=allowed_positions,
            )
            stage_ms["bm25_search"] = round((time.perf_counter() - t_bm25) * 1000.0, 3)

        if effective_mode in {"hybrid", "vector_only"} and self.embedding_provider is not None:
            t_vec = time.perf_counter()
            try:
                q_vec = self.embedding_provider.embed_query(normalized_query)
                vector_hits = self.index.search_vector(
                    q_vec,
                    top_k=max(top_k, vector_candidates),
                    allowed_positions=allowed_positions,
                )
            except Exception as exc:
                if norm_mode == "vector_only":
                    raise
                effective_mode = "bm25_only"
                fallback_reason = (
                    f"Dense query encoding/FAISS failed ({type(exc).__name__}); "
                    "fell back cleanly to BM25-only retrieval."
                )
                diags.append(
                    {"code": "RAG_BM25_FALLBACK", "severity": "WARNING", "message": fallback_reason}
                )
                if "bm25_search" not in stage_ms:
                    bm25_hits = self.index.search_bm25(
                        normalized_query,
                        top_k=max(top_k, bm25_candidates),
                        allowed_positions=allowed_positions,
                    )
            stage_ms["vector_search"] = round((time.perf_counter() - t_vec) * 1000.0, 3)

        # Fuse rankings via Reciprocal Rank Fusion (RRF)
        t_fuse = time.perf_counter()
        bm25_map: dict[int, tuple[int, float]] = {
            pos: (rank, score) for rank, (pos, score) in enumerate(bm25_hits, 1)
        }
        vec_map: dict[int, tuple[int, float]] = {
            pos: (rank, score) for rank, (pos, score) in enumerate(vector_hits, 1)
        }

        candidate_positions = sorted(set(bm25_map.keys()) | set(vec_map.keys()))
        candidate_positions = self._topic_matches(query, candidate_positions)
        if not candidate_positions:
            reason = (
                "No indexed passage matched the subject of the question within the selected filters."
            )
            diags.append({"code": "RETRIEVAL_NO_RELEVANT_HITS", "severity": "INFO", "message": reason})
            return RetrievalResult(
                query=query,
                normalized_query=normalized_query,
                resolved_filters=resolved_filters,
                insufficient_evidence=True,
                insufficiency_reason=reason,
                retrieval_mode="insufficient",
                fallback_reason=fallback_reason,
                index_version=self.index.manifest.index_version,
                dataset_version=self.index.manifest.dataset_version,
                embedding_model_id=self.index.manifest.embedding_model_id,
                total_candidates_after_filter=len(allowed_positions),
                diagnostics=diags,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                stage_timings_ms=stage_ms,
            )

        scored_candidates: list[tuple[float, float, int]] = []
        for pos in candidate_positions:
            rrf = 0.0
            if pos in bm25_map:
                rrf += self.bm25_weight / (self.rrf_k + bm25_map[pos][0])
            if pos in vec_map:
                rrf += self.vector_weight / (self.rrf_k + vec_map[pos][0])

            # Tiny quality/official-source tie-breaker (1e-6 scale) so genuine rank ties break cleanly
            ch = self.index.chunks[pos]
            tie_pri = (
                _QUALITY_PRIORITY.get(ch.extraction_quality_status, 1) * 1e-6
                + _SOURCE_TYPE_PRIORITY.get(ch.document_type, 1) * 1e-7
            )
            reranked = rrf
            if use_reranker:
                fn = self.reranker or default_salience_reranker
                reranked = fn(query, ch, rrf)
            scored_candidates.append((reranked + tie_pri, rrf, pos))

        scored_candidates.sort(
            key=lambda item: (
                -item[0],
                self.index.chunks[item[2]].source_id,
                self.index.chunks[item[2]].page_start,
                self.index.chunks[item[2]].chunk_index_in_source,
            )
        )

        # Duplicate passage removal + build RetrievedEvidenceChunk list
        selected_raw: list[tuple[float, float | None, int]] = []
        duplicates_removed = 0
        for final_score, base_rrf, pos in scored_candidates:
            cand_chunk = self.index.chunks[pos]
            is_dup = False
            for _, _, prev_pos in selected_raw:
                prev_chunk = self.index.chunks[prev_pos]
                if cand_chunk.content_hash == prev_chunk.content_hash:
                    is_dup = True
                    break
                if (
                    cand_chunk.company_id == prev_chunk.company_id
                    and _jaccard_similarity(cand_chunk.text, prev_chunk.text) >= dedup_jaccard_threshold
                ):
                    is_dup = True
                    break
            if is_dup:
                duplicates_removed += 1
                continue
            selected_raw.append((base_rrf, final_score if use_reranker else None, pos))
            if len(selected_raw) >= top_k:
                break

        stage_ms["rrf_and_dedup"] = round((time.perf_counter() - t_fuse) * 1000.0, 3)

        evidence: list[RetrievedEvidenceChunk] = []
        for idx, (base_rrf, rerank_val, pos) in enumerate(selected_raw, 1):
            ch = self.index.chunks[pos]
            b_rank, b_score = bm25_map.get(pos, (None, None))
            v_rank, v_score = vec_map.get(pos, (None, None))
            page_lbl = (
                f"p.{ch.page_start}"
                if ch.page_start == ch.page_end
                else f"pp.{ch.page_start}-{ch.page_end}"
            )
            matched_map = {
                "company_id": ch.company_id,
                "reporting_period": ch.reporting_period,
                "reporting_scope": ch.reporting_scope,
                "document_type": ch.document_type,
                "query_cues": expand_cues,
            }
            evidence.append(
                RetrievedEvidenceChunk(
                    citation_id=f"DOC-{idx}",
                    chunk_id=ch.chunk_id,
                    source_id=ch.source_id,
                    title=ch.document_title,
                    document_url=ch.document_url,
                    publisher=ch.publisher,
                    company_id=ch.company_id,
                    company_name=ch.company_name,
                    reporting_period=ch.reporting_period,
                    publication_date=ch.publication_date,
                    reporting_scope=ch.reporting_scope,
                    reporting_scope_confidence=ch.reporting_scope_confidence,
                    section_heading=ch.section_heading,
                    document_type=ch.document_type,
                    chunk_type=ch.chunk_type,
                    page_numbers=list(ch.page_numbers),
                    page_range_label=page_lbl,
                    extraction_quality_status=ch.extraction_quality_status,
                    contains_forward_looking=ch.contains_forward_looking,
                    is_management_commentary=ch.is_management_commentary,
                    bm25_score=round(b_score, 6) if b_score is not None else None,
                    bm25_rank=b_rank,
                    vector_score=round(v_score, 6) if v_score is not None else None,
                    vector_rank=v_rank,
                    rrf_score=round(base_rrf, 6),
                    rerank_score=round(rerank_val, 6) if rerank_val is not None else None,
                    matched_filters=matched_map,
                    excerpt=_format_excerpt(ch.text),
                    text=ch.text,
                    evidence_warnings=_chunk_warnings(ch, query),
                )
            )

        conflicts = _detect_conflicts(evidence, query=query)
        diags.append(
            {
                "code": "RAG_RETRIEVAL_TRACE",
                "severity": "INFO",
                "message": (
                    f"Mode={effective_mode}: {len(allowed_positions)} candidate chunks after metadata filter, "
                    f"BM25={len(bm25_hits)}, Vector={len(vector_hits)}, returned={len(evidence)}, "
                    f"dedup_removed={duplicates_removed}."
                ),
            }
        )

        return RetrievalResult(
            query=query,
            normalized_query=normalized_query,
            resolved_filters=resolved_filters,
            insufficient_evidence=False,
            retrieval_mode=effective_mode,
            fallback_reason=fallback_reason,
            index_version=self.index.manifest.index_version,
            dataset_version=self.index.manifest.dataset_version,
            embedding_model_id=self.index.manifest.embedding_model_id,
            total_candidates_after_filter=len(allowed_positions),
            duplicates_removed=duplicates_removed,
            evidence=evidence,
            conflicts=conflicts,
            diagnostics=diags,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            stage_timings_ms=stage_ms,
        )


def retrieve_evidence(
    query: str,
    *,
    index: LoadedRAGIndex,
    embedding_provider: EmbeddingProvider | None = None,
    catalog: SemanticCatalog | None = None,
    filters: RetrievalFilters | None = None,
    mode: str = "auto",
    top_k: int = 6,
    bm25_candidates: int = 25,
    vector_candidates: int = 25,
    rrf_k: int = 60,
    use_reranker: bool = False,
) -> RetrievalResult:
    """Convenience functional wrapper around `HybridRetriever.retrieve(...)`."""
    retriever = HybridRetriever(
        index,
        embedding_provider=embedding_provider,
        catalog=catalog,
        rrf_k=rrf_k,
    )
    return retriever.retrieve(
        query,
        filters=filters,
        mode=mode,
        top_k=top_k,
        bm25_candidates=bm25_candidates,
        vector_candidates=vector_candidates,
        use_reranker=use_reranker,
    )


__all__ = [
    "HybridRetriever",
    "RerankScoreFn",
    "default_salience_reranker",
    "derive_retrieval_filters",
    "filter_candidate_positions",
    "normalize_and_expand_query",
    "retrieve_evidence",
]
