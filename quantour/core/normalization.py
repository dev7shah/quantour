"""Unit normalization, identifier canonicalization, and scope-comparability helpers.

Why this module matters:
Financial disclosures across companies rarely share identical identifiers,
period labels, or reporting units. One telecom operator prints revenue in
INR Billion (`110.2 bn`), another in INR Million (`110,200 mn`), and statutory
filings use INR Crore (`11,020 Cr`). This module keeps all transformation rules
industry-agnostic (accepting adapter-provided alias tables) while preserving the
original raw values, transformation multipliers, and explicit semantic meaning
for zero vs. unknown vs. not-applicable cells.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import hashlib
import re
from typing import Callable, Iterable, Mapping, Sequence

from quantour.core.models import ObservationRecord, ValidationIssue

# Explicit unit conversion table grouped by canonical dimension.
# Each entry maps (raw_unit, canonical_unit) -> multiplicative factor.
UNIT_CONVERSION_FACTORS: dict[tuple[str, str], float] = {
    # Indian Rupee monetary scale -> INR_CRORE (1 Crore = 10 Million = 0.01 Billion)
    ("INR_CRORE", "INR_CRORE"): 1.0,
    ("INR_MILLION", "INR_CRORE"): 0.1,
    ("INR_BILLION", "INR_CRORE"): 100.0,
    ("INR_LAKH", "INR_CRORE"): 0.01,
    ("INR", "INR_CRORE"): 1e-7,
    # US Dollar monetary scale -> USD_MILLION / USD_BILLION
    ("USD", "USD_MILLION"): 1e-6,
    ("USD_THOUSAND", "USD_MILLION"): 0.001,
    ("USD_MILLION", "USD_MILLION"): 1.0,
    ("USD_BILLION", "USD_MILLION"): 1000.0,
    ("USD", "USD_BILLION"): 1e-9,
    ("USD_MILLION", "USD_BILLION"): 0.001,
    ("USD_BILLION", "USD_BILLION"): 1.0,
    # Subscriber counts -> MILLION_SUBSCRIBERS
    ("MILLION_SUBSCRIBERS", "MILLION_SUBSCRIBERS"): 1.0,
    ("CRORE_SUBSCRIBERS", "MILLION_SUBSCRIBERS"): 10.0,
    ("LAKH_SUBSCRIBERS", "MILLION_SUBSCRIBERS"): 0.1,
    ("THOUSAND_SUBSCRIBERS", "MILLION_SUBSCRIBERS"): 0.001,
    ("SUBSCRIBERS", "MILLION_SUBSCRIBERS"): 1e-6,
    # Percentages & Basis Points -> PERCENT / BASIS_POINTS
    ("PERCENT", "PERCENT"): 1.0,
    ("RATIO", "PERCENT"): 100.0,
    ("BASIS_POINTS", "PERCENT"): 0.01,
    ("BASIS_POINTS", "BASIS_POINTS"): 1.0,
    ("PERCENT", "BASIS_POINTS"): 100.0,
    ("RATIO", "BASIS_POINTS"): 10000.0,
    # Monthly ARPU -> INR_PER_USER_MONTH
    ("INR_PER_USER_MONTH", "INR_PER_USER_MONTH"): 1.0,
}

# Common unknown / not-disclosed placeholders found in PDF financial tables.
_UNKNOWN_TOKENS = {"", "-", "--", "—", "–", "n/a", "na", "nm", "not disclosed", "null", "unknown"}
_NOT_APPLICABLE_TOKENS = {"not applicable", "n.a.", "na (scope)", "structurally na"}


def _clean_alias_key(raw_label: str) -> str:
    """Normalize whitespace, punctuation, and case for table-driven alias lookup."""
    return re.sub(r"[^a-z0-9]+", " ", raw_label.strip().lower()).strip()


def canonicalize_identifier(
    raw_label: str,
    alias_map: Mapping[str, str],
    *,
    kind: str = "identifier",
) -> str:
    """Map an external company, metric, or period string to its canonical ID.

    Accepts a case/punctuation-insensitive lookup mapping provided by an industry
    adapter so the core transformation engine never hardcodes vertical names.
    """
    if not raw_label or not raw_label.strip():
        raise ValueError(f"Empty {kind} cannot be canonicalized.")

    normalized_lookup = {_clean_alias_key(k): v for k, v in alias_map.items()}
    key = _clean_alias_key(raw_label)
    if key in normalized_lookup:
        return normalized_lookup[key]
    raise ValueError(f"Unrecognized {kind}: {raw_label!r}")


def parse_numeric_string(raw_text: str | float | int | None) -> float | None:
    """Parse a printed financial number into a float without inventing values.

    Handles currency symbols (`₹`, `Rs.`), thousands separators, percent signs,
    and parenthetical negatives like `(123.4)`. Returns `None` for missing or
    non-numeric placeholders. Preserves explicit zero (`"0"`, `"0.0"`, `0`).
    """
    if raw_text is None:
        return None
    if isinstance(raw_text, (int, float)):
        return None if raw_text != raw_text else float(raw_text)

    cleaned = str(raw_text).strip()
    if cleaned.lower() in _UNKNOWN_TOKENS or cleaned.lower() in _NOT_APPLICABLE_TOKENS:
        return None

    is_negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        is_negative = True
        cleaned = cleaned[1:-1].strip()

    cleaned = re.sub(
        r"(?:₹|rs\.?|inr|%|cr\.?|crore|mn|million|bn|billion)",
        "",
        cleaned,
        flags=re.I,
    )
    cleaned = cleaned.replace(",", "").strip()

    match = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None

    value = float(match.group(0))
    return -value if is_negative and value > 0 else value


def classify_value_state(
    raw_text: str | float | int | None,
    *,
    is_applicable: bool = True,
) -> tuple[float | None, str | None]:
    """Explicitly distinguish zero, unknown, and structurally not-applicable values.

    Returns `(parsed_float_or_none, null_reason_type)`:
    - `(None, "not_applicable")` when `is_applicable=False` or raw text signals N/A by scope
    - `(None, "unknown_not_disclosed")` when a value is missing / unprinted
    - `(0.0, "zero")` when the value is genuinely zero
    - `(numeric, None)` for non-zero numbers
    """
    if not is_applicable:
        return None, "not_applicable"
    if isinstance(raw_text, str) and raw_text.strip().lower() in _NOT_APPLICABLE_TOKENS:
        return None, "not_applicable"

    parsed = parse_numeric_string(raw_text)
    if parsed is None:
        return None, "unknown_not_disclosed"
    if parsed == 0.0:
        return 0.0, "zero"
    return parsed, None


def normalize_value_with_metadata(
    value: float | None,
    raw_unit: str | None,
    canonical_unit: str,
) -> tuple[float | None, float | None, str]:
    """Convert `value` from `raw_unit` to `canonical_unit` and return audit metadata.

    Returns `(canonical_value, conversion_factor, transformation_note)`.
    Missing values (`None`) always remain `None`.
    """
    if value is None:
        return None, None, "missing_preserved_as_null"
    if raw_unit is None:
        raise ValueError(f"Cannot normalize non-null value {value!r} without raw_unit.")

    src_u = raw_unit.strip().upper()
    dst_u = canonical_unit.strip().upper()
    key = (src_u, dst_u)
    if key not in UNIT_CONVERSION_FACTORS:
        raise ValueError(
            f"Incompatible or unsupported unit conversion: {src_u} -> {dst_u}"
        )

    factor = UNIT_CONVERSION_FACTORS[key]
    canonical = round(value * factor, 4)
    note = (
        f"identity_scale ({src_u})"
        if factor == 1.0
        else f"scaled {src_u} -> {dst_u} (x{factor})"
    )
    return canonical, factor, note


def normalize_value(
    value: float | None,
    raw_unit: str | None,
    canonical_unit: str,
) -> float | None:
    """Convert `value` from `raw_unit` to `canonical_unit` (backwards-compatible helper)."""
    canonical, _, _ = normalize_value_with_metadata(value, raw_unit, canonical_unit)
    return canonical


def build_observation_id(
    company_id: str,
    period_id: str,
    metric_id: str,
    reporting_scope: str,
    source_id: str,
) -> str:
    """Construct a deterministic primary key for an observation row."""
    composite = f"{company_id}|{period_id}|{metric_id}|{reporting_scope}|{source_id}"
    digest = hashlib.sha1(composite.encode("utf-8")).hexdigest()[:12]
    return f"{company_id}_{period_id}_{metric_id}_{reporting_scope}_{digest}"


def check_scope_comparability(scope_groups: Iterable[str]) -> tuple[bool, list[str]]:
    """Verify whether a set of observations shares a single comparable scope group.

    Returns `(is_comparable, distinct_scope_groups)`.
    Analysts must filter to a single `scope_group` before benchmarking companies
    side by side (e.g., never mix `consolidated_group` with `india_mobile`).
    """
    distinct = sorted({group for group in scope_groups if group})
    return len(distinct) <= 1, distinct


def deduplicate_and_reconcile(
    observations: Sequence[ObservationRecord],
    *,
    source_rank_fn: Callable[[ObservationRecord], tuple[int, str]] | None = None,
) -> tuple[list[ObservationRecord], list[ObservationRecord], list[ValidationIssue]]:
    """Detect exact duplicates and cross-document value conflicts cleanly.

    Returns `(kept_observations, quarantined_duplicates_or_conflicts, issues)`:
    - Repeated IDs are quarantined once per storage key, with each occurrence in the audit log.
    - Same `(company_id, period_id, metric_id, reporting_scope)` across multiple
      sources with identical values keeps the highest-ranked source cleanly.
    - Differing non-null values across sources emit `VAL_CONFLICTING_SOURCES`. If
      `source_rank_fn` strictly prefers a newer restatement (higher numeric priority),
      the superseded original observation is quarantined with full provenance
      preserved and the authoritative row is retained with an explanatory note.
      Otherwise all conflicting records are quarantined for manual resolution.
    """
    issues: list[ValidationIssue] = []
    by_id: dict[str, list[ObservationRecord]] = defaultdict(list)
    for obs in observations:
        by_id[obs.observation_id].append(obs)

    quarantined: list[ObservationRecord] = []
    grouped: dict[tuple[str, str, str, str], list[ObservationRecord]] = defaultdict(list)
    for observation_id, occurrences in by_id.items():
        obs = occurrences[0]
        if len(occurrences) > 1:
            reason = f"Observation ID occurred {len(occurrences)} times during extraction."
            quarantined.append(replace(obs, validation_status="quarantined", review_reason=reason))
            issues.append(ValidationIssue(
                rule_id="VAL_DUPLICATE_ID",
                severity="ERROR",
                category="duplicate",
                entity_ref=observation_id,
                message=reason,
                details={"occurrences": [
                    {"source_id": item.source_id, "page": item.source_page_number,
                     "raw_value": item.raw_value, "raw_unit": item.raw_unit,
                     "value": item.canonical_value, "method": item.extraction_method,
                     "evidence": item.evidence_snippet}
                    for item in occurrences
                ]},
            ))
            continue
        grouped[(obs.company_id, obs.period_id, obs.metric_id, obs.reporting_scope)].append(obs)

    kept: list[ObservationRecord] = []
    base_rank = source_rank_fn or (lambda o: (0, o.source_id))
    ranker = lambda o: (1 if o.canonical_value is not None else 0, base_rank(o))

    for key, group in grouped.items():
        if len(group) == 1:
            kept.append(group[0])
            continue

        non_null_vals = {o.canonical_value for o in group if o.canonical_value is not None}
        ranked = sorted(group, key=ranker, reverse=True)

        if len(non_null_vals) <= 1:
            # All sources agree on the same value (or all missing); keep highest-ranked.
            kept.append(ranked[0])
            for redundant in ranked[1:]:
                quarantined.append(
                    replace(
                        redundant,
                        validation_status="quarantined",
                        review_reason=(
                            redundant.review_reason
                            or f"Superseded redundant duplicate of {ranked[0].source_id} (identical value)"
                        ),
                    )
                )
            continue

        # Genuine value conflict across official documents!
        details = {
            "sources": [
                {"source_id": o.source_id, "value": o.canonical_value, "page": o.source_page_number}
                for o in ranked
            ]
        }
        # The second field provides stable ordering, never evidence of authority.
        top_priority = base_rank(ranked[0])[0]
        second_priority = base_rank(ranked[1])[0]

        if top_priority > second_priority:
            winner = replace(
                ranked[0],
                review_reason=(
                    f"{ranked[0].review_reason}; reconciled cross-document restatement "
                    f"(superseded {[f'{o.source_id}={o.canonical_value}' for o in ranked[1:]]})"
                ).strip("; "),
            )
            kept.append(winner)
            for superseded in ranked[1:]:
                quarantined.append(
                    replace(
                        superseded,
                        validation_status="quarantined",
                        review_reason=(
                            f"Superseded by authoritative restatement in {winner.source_id} "
                            f"({superseded.canonical_value} -> {winner.canonical_value})"
                        ),
                    )
                )
            issues.append(
                ValidationIssue(
                    rule_id="VAL_CONFLICTING_SOURCES",
                    severity="WARNING",
                    category="duplicate",
                    entity_ref="|".join(key),
                    message=(
                        f"Cross-document value conflict detected ({sorted(non_null_vals)}); "
                        f"retained higher-ranked {winner.source_id}={winner.canonical_value} "
                        f"and quarantined superseded filing(s)."
                    ),
                    details=details,
                )
            )
        else:
            for item in ranked:
                quarantined.append(
                    replace(
                        item,
                        validation_status="quarantined",
                        review_reason=(
                            f"Unresolved cross-document conflict: {sorted(non_null_vals)}"
                        ),
                    )
                )
            issues.append(
                ValidationIssue(
                    rule_id="VAL_CONFLICTING_SOURCES",
                    severity="ERROR",
                    category="duplicate",
                    entity_ref="|".join(key),
                    message=f"Unresolved cross-document conflict quarantined: {sorted(non_null_vals)}",
                    details=details,
                )
            )

    return kept, quarantined, issues
