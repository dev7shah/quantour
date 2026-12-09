"""Deterministic multi-label announcement classifier, period extractor, and scope detector."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Any

from quantour.corporate.models import (
    ClassificationStatus,
    MaterialityCategory,
    NormalizedCategory,
)
from quantour.corporate.registry import CorporateRegistry, get_corporate_registry

_INDIAN_FY_QUARTER_RE = re.compile(r"\bq([1-4])\s*(?:fy)?\s*['’]?(\d{2,4})\b", re.IGNORECASE)
_INDIAN_ALT_Q_RE = re.compile(r"\b([1-4])q\s*(?:fy)?\s*['’]?(\d{2,4})\b", re.IGNORECASE)
_ENDED_DATE_RE = re.compile(
    r"(?:quarter|six\s+months|nine\s+months|year)\s+ended\s+"
    r"(?:(\d{1,2})(?:st|nd|rd|th)?\s+)?(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"(?:\s+(\d{1,2}),)?\s*(\d{4})",
    re.IGNORECASE,
)
_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}

_REVISION_RE = re.compile(
    r"\b(?:revis(?:ed|ion)|corrigendum|addendum|restated|restatement|clarification\s+on\s+financial)\b",
    re.IGNORECASE,
)

_NORM_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class ClassificationDecision:
    primary_category: NormalizedCategory
    multi_label_categories: list[NormalizedCategory]
    classification_status: ClassificationStatus
    materiality: MaterialityCategory
    rule_version: str
    matched_rules: list[str]
    confidence: float
    reporting_period: str | None
    fiscal_quarter: str | None
    financial_year: str | None
    reporting_scope: str | None
    is_revision: bool


def normalize_announcement_title(raw_title: str) -> str:
    """Clean whitespace for comparison while never mutating original_title elsewhere."""
    text = str(raw_title or "").strip().lower()
    text = re.sub(r"^(?:re:|fwd:|sub:|subject:)\s*", "", text)
    text = _NORM_SPACE_RE.sub(" ", text)
    return text.strip(" -–—:.")


def indian_fy_to_calendar_period(fq: int, fy_end_year: int) -> tuple[str, str, str]:
    """Convert Indian Q[1-4] FY[YYYY] to `(calendar_period, fiscal_quarter, financial_year)`."""
    if fy_end_year < 100:
        fy_end_year += 2000
    if fq == 1:
        cal_year, cal_q = fy_end_year - 1, 2
    elif fq == 2:
        cal_year, cal_q = fy_end_year - 1, 3
    elif fq == 3:
        cal_year, cal_q = fy_end_year - 1, 4
    else:
        cal_year, cal_q = fy_end_year, 1
    return (
        f"{cal_year}-Q{cal_q}",
        f"Q{fq} FY{str(fy_end_year)[-2:]}",
        f"FY{fy_end_year - 1}-{str(fy_end_year)[-2:]}",
    )


def date_to_indian_period(d: date) -> tuple[str, str, str]:
    """Convert a quarter-end date into Quantour `(calendar_period, fiscal_quarter, financial_year)`."""
    cal_q = ((d.month - 1) // 3) + 1
    cal_period = f"{d.year}-Q{cal_q}"
    if d.month >= 4:
        fy_end = d.year + 1
        fq = ((d.month - 4) // 3) + 1
    else:
        fy_end = d.year
        fq = 4
    return cal_period, f"Q{fq} FY{str(fy_end)[-2:]}", f"FY{fy_end - 1}-{str(fy_end)[-2:]}"


def extract_period_and_scope(text: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Extract `(calendar_period, fiscal_quarter, financial_year, reporting_scope)` when explicitly stated."""
    raw = str(text or "")
    cal_period: str | None = None
    fiscal_q: str | None = None
    fy_label: str | None = None

    m = _INDIAN_FY_QUARTER_RE.search(raw) or _INDIAN_ALT_Q_RE.search(raw)
    if m and "fy" in m.group(0).lower():
        fq = int(m.group(1))
        yr = int(m.group(2))
        cal_period, fiscal_q, fy_label = indian_fy_to_calendar_period(fq, yr)
    else:
        dm = _ENDED_DATE_RE.search(raw)
        if dm:
            mon = _MONTH_MAP[dm.group(2).lower()]
            yr = int(dm.group(4))
            cal_period, fiscal_q, fy_label = date_to_indian_period(date(yr, mon, 1))

    low = raw.lower()
    has_cons = bool(re.search(r"\bconsolidated\b", low))
    has_stand = bool(re.search(r"\bstandalone\b|\bnon-consolidated\b", low))
    scope: str | None = None
    if has_cons and has_stand:
        scope = "standalone_and_consolidated"
    elif has_cons:
        scope = "consolidated"
    elif has_stand:
        scope = "standalone"

    return cal_period, fiscal_q, fy_label, scope


class DeterministicAnnouncementClassifier:
    """Versioned zero-LLM announcement & disclosure classifier."""

    def __init__(self, registry: CorporateRegistry | None = None) -> None:
        self.registry = registry or get_corporate_registry()
        cfg = self.registry.classification_rules
        self.rule_version: str = str(cfg.get("version") or "1.0.0")
        self._rules: list[dict[str, Any]] = []
        for item in cfg.get("category_rules", []):
            compiled_patterns = [re.compile(p, re.IGNORECASE) for p in item.get("patterns", [])]
            descs = {str(d).strip().lower() for d in item.get("exchange_descs", [])}
            self._rules.append(
                {
                    "category": item["category"],
                    "materiality": item["materiality"],
                    "exchange_descs": descs,
                    "patterns": compiled_patterns,
                }
            )

    def classify(
        self,
        *,
        title: str,
        original_category: str = "",
        description: str = "",
        doc_type: str = "",
    ) -> ClassificationDecision:
        orig_cat_low = str(original_category or "").strip().lower()
        combined = " ".join(p for p in (title, original_category, description, doc_type) if p).strip()

        scores: dict[str, float] = {}
        materiality_by_cat: dict[str, MaterialityCategory] = {}
        matched_rules: list[str] = []

        for rule in self._rules:
            cat = rule["category"]
            mat = rule["materiality"]
            score = 0.0
            if orig_cat_low and orig_cat_low in rule["exchange_descs"]:
                score += 1.0
                matched_rules.append(f"desc:{cat}")
            for pat in rule["patterns"]:
                if pat.search(combined):
                    score += 0.85
                    matched_rules.append(f"pat:{cat}")
                    break
            if score > 0.0:
                scores[cat] = score
                materiality_by_cat[cat] = mat

        cal_period, fiscal_q, fy_label, scope = extract_period_and_scope(combined)
        is_rev = bool(_REVISION_RE.search(combined))

        if not scores:
            return ClassificationDecision(
                primary_category="other",
                multi_label_categories=[],
                classification_status="unresolved",
                materiality="unresolved",
                rule_version=self.rule_version,
                matched_rules=[],
                confidence=0.0,
                reporting_period=cal_period,
                fiscal_quarter=fiscal_q,
                financial_year=fy_label,
                reporting_scope=scope,
                is_revision=is_rev,
            )

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        primary_cat = ranked[0][0]  # type: ignore[assignment]
        multi_labels: list[NormalizedCategory] = [cat for cat, _ in ranked]  # type: ignore[misc]
        # Strong financial priority if board_outcome also carries financial results
        if "financial_results" in scores and primary_cat == "board_outcome":
            primary_cat = "financial_results"
        top_score = ranked[0][1]
        status: ClassificationStatus = "multi_label" if len(multi_labels) > 1 else "classified"
        mat_out = materiality_by_cat.get(primary_cat, "material_disclosure")

        return ClassificationDecision(
            primary_category=primary_cat,
            multi_label_categories=multi_labels,
            classification_status=status,
            materiality=mat_out,
            rule_version=self.rule_version,
            matched_rules=matched_rules,
            confidence=min(1.0, round(top_score / 1.85, 3)),
            reporting_period=cal_period,
            fiscal_quarter=fiscal_q,
            financial_year=fy_label,
            reporting_scope=scope,
            is_revision=is_rev,
        )
