"""Financial answer verification & deterministic rendering guard (anti-hallucination).

Checks LLM-synthesized prose against executed database rows and tool summaries:
1. Extracts quantitative tokens from generated narrative and verifies every financial
   figure against the executed tool/SQL output within display rounding tolerance.
2. Flags unsupported causal language (`caused by`, `because of`, `due to`, `resulted from`).
3. Verifies every cited `source_id` appears in verified execution sources.
4. Falls back deterministically to `render_deterministic_interpretation(...)` whenever
   verification fails or no external LLM is active.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import math
import re
from typing import Any

from quantour.analytics.schemas import DiagnosticMessage, SourceReference
from quantour.intelligence.semantic_catalog import SemanticCatalog, resolve_aliases_in_text

# Match signed/formatted numbers (excluding years inside ISO periods like 2026-Q3 or FY26/FY27)
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9-])[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)%?")
# A decimal point is part of the number, not a statement boundary.
_CLAIM_BOUNDARY_RE = re.compile(r"[;!?\n]+|\.(?!\d)")

_FORBIDDEN_CAUSAL_RE = re.compile(
    r"\b(?:caused by|because of|due to|resulting from|resulted from|led to a decline because|proved that)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VerificationReport:
    """Audit result of verifying generated financial prose against execution outputs."""

    passed: bool
    verified_numbers: list[float] = field(default_factory=list)
    ungrounded_numbers: list[float] = field(default_factory=list)
    causal_violations: list[str] = field(default_factory=list)
    invalid_citations: list[str] = field(default_factory=list)
    diagnostics: list[DiagnosticMessage] = field(default_factory=list)


def _collect_grounded_numbers(obj: Any, out: set[float]) -> None:
    if obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        fval = float(obj)
        if math.isfinite(fval):
            out.add(fval)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_grounded_numbers(v, out)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_grounded_numbers(item, out)
        return
    if isinstance(obj, str):
        norm = obj.replace("\u2212", "-").strip()
        if re.fullmatch(r"[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)%?", norm):
            try:
                f = float(norm.rstrip("%").replace(",", ""))
                if math.isfinite(f):
                    out.add(f)
            except ValueError:
                pass


def _strip_benign_tokens(text: str) -> str:
    # Normalize Unicode minus and negative currency prefixes (-₹100 / -INR 100) before masking
    cleaned = text.replace("\u2212", "-")
    cleaned = re.sub(r"\b(?:minus|negative)\s+(?=(?:₹|INR\s*)?\s*\d)", "-", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"([+-])\s*(?:₹|INR)\s*(?=\d)", r"\1", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?<!\w)([+-])\s+(?=\d)", r"\1", cleaned)
    # Mask period IDs (2025-Q2, 2026-Q3), fiscal codes (Q2 FY27, FY26), Ind AS 116, and dates
    cleaned = re.sub(r"\b20\d{2}-Q[1-4]\b", " PERIOD ", cleaned)
    cleaned = re.sub(r"\bQ[1-4]\s*FY\d{2}\b", " PERIOD ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bFY\d{2}\b", " FY ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bInd\s*AS\s*116\b", " INDAS ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b20\d{2}-\d{2}-\d{2}\b", " DATE ", cleaned)
    cleaned = re.sub(r"\bTop-\d+\b", " TOPK ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d-quarter\b", " QSPAN ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bpage\s*\d+\b", " PAGE ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _matches_displayed_number(value: Decimal, grounded: float) -> bool:
    actual = Decimal(str(grounded))
    if actual == value:
        return True
    if not actual or not value or actual.is_signed() != value.is_signed():
        return False
    half_display_unit = Decimal("0.5").scaleb(value.as_tuple().exponent)
    return abs(value - actual) <= half_display_unit


def verify_financial_prose(
    text: str,
    *,
    rows: list[dict[str, Any]],
    summary_metrics: dict[str, Any],
    sources: list[SourceReference],
    cited_source_ids: list[str] | None = None,
    company_aliases: dict[str, str] | None = None,
    tool_company_id: str | None = None,
) -> VerificationReport:
    """Verify every numeric figure, causal boundary, and citation in LLM prose."""
    if not text or not text.strip():
        return VerificationReport(
            passed=False,
            diagnostics=[
                DiagnosticMessage(
                    code="VERIFICATION_EMPTY_TEXT",
                    severity="WARNING",
                    message="Generated prose was empty; falling back to deterministic rendering.",
                )
            ],
        )

    aliases = dict(company_aliases or {})
    by_company: dict[str, set[float]] = {}
    for row in rows:
        owner = row.get("company_id") or tool_company_id or row.get("company_name")
        if owner:
            owner = str(owner).casefold()
            for name in (owner, row.get("company_name")):
                if name:
                    aliases[str(name).casefold()] = owner
            _collect_grounded_numbers(row, by_company.setdefault(owner, set()))

    # Tool summaries without an explicit owner can describe a peer group.
    # Only attach them to a company when the executed tool was scoped to it.
    if tool_company_id and by_company.keys() <= {tool_company_id}:
        _collect_grounded_numbers(summary_metrics, by_company.setdefault(tool_company_id, set()))

    all_values: set[float] = set()
    _collect_grounded_numbers(rows, all_values)
    _collect_grounded_numbers(summary_metrics, all_values)

    verified_nums: list[float] = []
    ungrounded_nums: list[float] = []
    for claim in _CLAIM_BOUNDARY_RE.split(_strip_benign_tokens(text)):
        companies = resolve_aliases_in_text(claim, aliases)
        if len(companies) == 1:
            candidates = by_company.get(companies[0], set())
        elif companies or len(by_company) > 1:
            # Numeric attribution is ambiguous. Let the deterministic renderer
            # present the comparison with its original row labels.
            candidates = set()
        else:
            candidates = all_values

        for match in _NUMBER_TOKEN_RE.finditer(claim):
            value = Decimal(match.group().rstrip("%").replace(",", ""))
            is_row_count = not companies and re.match(
                r"\s+(?:rows?|records?|observations?)\b", claim[match.end():], re.I
            )
            if is_row_count:
                matches = value == len(rows)
            else:
                matches = any(_matches_displayed_number(value, g) for g in candidates)
            if matches:
                verified_nums.append(float(value))
            else:
                ungrounded_nums.append(float(value))

    causal_hits = [m.group(0) for m in _FORBIDDEN_CAUSAL_RE.finditer(text)]
    valid_source_ids = {s.source_id for s in sources}
    bad_cites = [sid for sid in (cited_source_ids or []) if sid not in valid_source_ids]

    diags: list[DiagnosticMessage] = []
    if ungrounded_nums:
        diags.append(
            DiagnosticMessage(
                code="VERIFICATION_UNGROUNDED_NUMBERS",
                severity="WARNING",
                message=(
                    f"Blocked ungrounded figure(s) {ungrounded_nums} absent from executed Quantour results; using deterministic answer synthesis."
                ),
            )
        )
    if causal_hits:
        diags.append(
            DiagnosticMessage(
                code="VERIFICATION_CAUSAL_CLAIM_BLOCKED",
                severity="WARNING",
                message=(
                    f"Blocked unsupported causal phrasing ({causal_hits}); Quantour reports descriptive evidence only."
                ),
            )
        )
    if bad_cites:
        diags.append(
            DiagnosticMessage(
                code="VERIFICATION_INVALID_CITATION",
                severity="WARNING",
                message=f"Removed unexecuted source citations {bad_cites}.",
            )
        )

    passed = (len(ungrounded_nums) == 0) and (len(causal_hits) == 0) and (len(bad_cites) == 0)
    return VerificationReport(
        passed=passed,
        verified_numbers=verified_nums,
        ungrounded_numbers=ungrounded_nums,
        causal_violations=causal_hits,
        invalid_citations=bad_cites,
        diagnostics=diags,
    )


def _fmt_val(val: Any, unit: str = "") -> str:
    if val is None:
        return "N/A"
    if isinstance(val, (int, float)):
        u = unit.upper()
        if u == "INR_CRORE":
            return f"INR {val:,.2f} Cr"
        if u == "INR_PER_USER_MONTH":
            return f"INR {val:,.2f}"
        if u == "MILLION_SUBSCRIBERS":
            return f"{val:,.2f}M"
        if u == "PERCENT":
            return f"{val:.2f}%"
        return f"{val:,.2f}"
    return str(val)


def render_deterministic_interpretation(
    *,
    question: str,
    intent: str,
    status: str,
    rows: list[dict[str, Any]],
    summary_metrics: dict[str, Any],
    units: list[str],
    periods: list[str],
    scope_groups: list[str],
    limitations: list[str],
    abstention_reason: str | None = None,
    catalog: SemanticCatalog | None = None,
) -> str:
    """Render concise, strictly grounded executive interpretation without any LLM."""
    if status in {"abstained", "insufficient_data", "incompatible_scope"} or not rows:
        reason = abstention_reason or (limitations[0] if limitations else "Insufficient verified data to answer safely.")
        return (
            f"Quantour abstained from computing an unverified figure for this request. {reason}"
        )

    primary_unit = units[0] if units else ""
    scope_txt = ", ".join(scope_groups) if scope_groups else "validated scope"
    period_txt = (
        periods[0]
        if len(periods) == 1
        else (f"{periods[0]} to {periods[-1]}" if periods else "observed periods")
    )

    if intent == "revenue_decomposition" and summary_metrics:
        co = summary_metrics.get("company_name", "Operator")
        rev_chg = _fmt_val(summary_metrics.get("reported_revenue_change_inr_cr"), "INR_CRORE")
        arpu_eff = _fmt_val(summary_metrics.get("arpu_effect_inr_cr"), "INR_CRORE")
        sub_eff = _fmt_val(summary_metrics.get("subscriber_effect_inr_cr"), "INR_CRORE")
        inter_eff = _fmt_val(summary_metrics.get("interaction_effect_inr_cr"), "INR_CRORE")
        return (
            f"For {co} across {period_txt} (scope group `{scope_groups[0] if scope_groups else 'validated'}`), "
            f"reported revenue changed by {rev_chg}. Arithmetic identity decomposition attributes "
            f"{arpu_eff} to ARPU pricing, {sub_eff} to subscriber base change, and {inter_eff} to interaction effects."
        )

    if intent == "indas116_reconciliation" and summary_metrics:
        p = summary_metrics.get("latest_period", period_txt)
        post_m = _fmt_val(summary_metrics.get("post_indas116_margin_pct"), "PERCENT")
        cash_m = _fmt_val(summary_metrics.get("pre_indas116_cash_margin_pct"), "PERCENT")
        wedge_pp = summary_metrics.get("accounting_margin_wedge_pp")
        lease_cr = _fmt_val(summary_metrics.get("implied_lease_adjustment_cr"), "INR_CRORE")
        return (
            f"In {p}, post-Ind AS 116 reported EBITDA margin was {post_m} compared with pre-Ind AS 116 cash EBITDA margin of {cash_m}, "
            f"representing an accounting wedge of {wedge_pp:.2f} pp ({lease_cr} implied lease reclassification)."
            if wedge_pp is not None
            else f"Ind AS 116 vs Cash EBITDA reconciliation returned {len(rows)} audited period rows across {period_txt}."
        )

    if intent == "market_share_hhi" and summary_metrics:
        lp = summary_metrics.get("latest_valid_period", period_txt)
        cov = summary_metrics.get("covered_top3_share_pct")
        uncov = summary_metrics.get("uncovered_rest_share_pct")
        h_lo = summary_metrics.get("hhi_lower_bound")
        h_hi = summary_metrics.get("hhi_upper_bound")
        band = summary_metrics.get("concentration_band", "")
        lp_rows = [r for r in rows if r.get("period_id") == lp] or rows
        leader_row = lp_rows[0] if lp_rows else {}
        return (
            f"In {lp} under TRAI wireless disclosures (`trai_regulatory_wireless`), "
            f"{leader_row.get('company_name', 'Leader')} led with {leader_row.get('market_share_pct')}% share. "
            f"Covered top-3 operators accounted for {cov}% of wireless subscribers (leaving {uncov}% uncovered), "
            f"yielding an HHI range of {h_lo} to {h_hi} ({band})."
        )

    if intent in {"competitive_ranking", "peer_benchmarking"}:
        leader = rows[0]
        parts = [
            f"{r.get('company_name', r.get('company_id'))}: {_fmt_val(r.get('canonical_value'), r.get('unit') or primary_unit)}"
            for r in rows[:4]
        ]
        peer_mean = summary_metrics.get("peer_mean")
        mean_clause = (
            f" Covered-peer mean is {_fmt_val(peer_mean, primary_unit)}."
            if peer_mean is not None
            else ""
        )
        return (
            f"For {period_txt} within scope `{scope_txt}`, {leader.get('company_name')} ranked #1 "
            f"at {_fmt_val(leader.get('canonical_value'), primary_unit)}. Breakdown: {'; '.join(parts)}.{mean_clause}"
        )

    if intent == "deterministic_insights":
        headlines = [str(r.get("headline", "")) for r in rows[:3] if r.get("headline")]
        return (
            f"Retrieved {len(rows)} deterministic rule-based insights from Phase 3 analytics. "
            f"Key findings include: {'; '.join(headlines)}."
        )

    if intent == "historical_lookup" and len({row.get("metric_id") for row in rows if row.get("metric_id")}) > 1:
        latest_by_metric = {
            (row.get("company_id"), row["metric_id"], row.get("scope_group")): row
            for row in sorted(rows, key=lambda item: str(item.get("period_id") or ""))
            if row.get("metric_id") and row.get("canonical_value") is not None
        }
        facts = []
        for (_, metric_id, scope_group), row in latest_by_metric.items():
            metric = catalog.get_metric(metric_id) if catalog else None
            name = metric.metric_name if metric else metric_id
            if metric_id == "ebitda" and scope_group == "pre_indas116_cash":
                name = "Cash EBITDA"
            value = _fmt_val(row["canonical_value"], str(row.get("unit") or primary_unit))
            company = row.get("company_name") or row.get("company_id") or "the selected entity"
            facts.append(f"In {row['period_id']}, {company} recorded {name} of {value} (`{scope_group}`).")
        return " ".join(facts)

    # Generic grounded summary for historical_lookup, growth_qoq_yoy, capex_intensity, exploratory_sql
    sample = rows[-1] if intent in {"historical_lookup", "growth_qoq_yoy"} and len(rows) > 1 else rows[0]
    co_label = sample.get("company_name") or sample.get("company_id") or "selected entity"
    if "canonical_value" in sample and sample.get("canonical_value") is not None:
        val_txt = _fmt_val(sample["canonical_value"], str(sample.get("unit") or primary_unit))
        extra = ""
        if sample.get("qoq_pct") is not None:
            extra += f" (QoQ: {sample['qoq_pct']:+.2f}%)"
        elif sample.get("qoq_change") is not None:
            extra += f" (QoQ: {sample['qoq_change']:+.2f} {sample.get('qoq_unit', '')})".rstrip()
        elif sample.get("qoq_diff") is not None:
            q_unit = "pp" if str(sample.get("unit") or primary_unit).upper() == "PERCENT" else ""
            extra += f" (QoQ: {sample['qoq_diff']:+.2f} {q_unit})".rstrip()
        if sample.get("yoy_pct") is not None:
            extra += f" (YoY: {sample['yoy_pct']:+.2f}%)"
        elif sample.get("yoy_change") is not None:
            extra += f" (YoY: {sample['yoy_change']:+.2f} {sample.get('yoy_unit', '')})".rstrip()
        elif sample.get("yoy_diff") is not None:
            y_unit = "pp" if str(sample.get("unit") or primary_unit).upper() == "PERCENT" else ""
            extra += f" (YoY: {sample['yoy_diff']:+.2f} {y_unit})".rstrip()
        return (
            f"Executed verified analysis across {len(rows)} observation(s) covering {period_txt} (`{scope_txt}`). "
            f"Latest/headline point for {co_label} in {sample.get('period_id', period_txt)}: {val_txt}{extra}."
        )

    if "avg_value" in sample:
        val_col = sample.get("avg_value")
        return (
            f"Executed constrained read-only SQL across {len(rows)} grouped record(s) (`{scope_txt}`), "
            f"showing {co_label} mean { _fmt_val(val_col, str(sample.get('canonical_unit') or primary_unit)) }."
        )

    if "capex_intensity_pct" in sample:
        return (
            f"Computed scope-matched CAPEX intensity across {len(rows)} period observation(s) (`{scope_txt}`); "
            f"headline entry {co_label} ({sample.get('period_id')}): {sample.get('capex_intensity_pct')}%."
        )

    return (
        f"Executed verified analysis returning {len(rows)} row(s) across {period_txt} (`{scope_txt}`)."
    )


__all__ = [
    "VerificationReport",
    "render_deterministic_interpretation",
    "verify_financial_prose",
]
