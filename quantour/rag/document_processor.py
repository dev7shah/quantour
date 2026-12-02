"""Offline financial & regulatory PDF document processor for Quantour Phase 6 RAG.

Capabilities:
1. Read-only PyMuPDF extraction with bounding-box margin analysis (`top 12%` /
   `bottom 12%`) to strip repeating running headers/footers without removing
   financial table column headers or section titles.
2. Hybrid table preservation: reuses checksum-verified staged tables when
   available and runs selective `page.find_tables()` otherwise, formatting
   clean Markdown pipe tables with captions, units hints, and period hints.
3. Section-heading detection with continuation carry-forward, page-level quality
   scoring (`good`, `ocr_noisy`, `low_text`, `empty`, `inaccessible`), Safe
   Harbor / commentary classification, and exact/near-duplicate tracking.
4. Deterministic JSON persistence under `<processed_dir>/<industry_id>/` with
   schema/processor-version and SHA-256 cache validation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any, Iterable, Sequence

import pymupdf as fitz

from quantour.core.ingestion import compute_sha256, is_valid_pdf
from quantour.core.models import SourceSpec
from quantour.industries.registry import get_adapter
from quantour.rag.schemas import (
    RAG_SCHEMA_VERSION,
    DocumentProcessingReport,
    DocumentStatus,
    ExtractedTable,
    PageQualityStatus,
    ProcessedDocument,
    ProcessedPage,
)

logger = logging.getLogger(__name__)

DOCUMENT_PROCESSOR_VERSION = "docproc-v1"

TOP_MARGIN_MAX_Y_RATIO = 0.12
TOP_MARGIN_MAX_Y1_RATIO = 0.165
BOTTOM_MARGIN_MIN_Y_RATIO = 0.88
MARGIN_MIN_PAGES = 3
MARGIN_MIN_RATIO = 0.40

LARGE_REGULATORY_PAGE_LIMIT = 60
LARGE_REGULATORY_TABLE_CUTOFF = 40

TABLE_INDICATOR_KEYWORDS: tuple[str, ...] = (
    "particulars",
    "revenue",
    "ebitda",
    "arpu",
    "subscriber",
    "capex",
    "quarter ended",
    "year ended",
    "six months ended",
    "full year ended",
    "uom",
    "rs. cr",
    "rs cr",
    "rs. mn",
    "rs mn",
    "amount in rs",
    "market share",
    "gross revenue",
    "balance sheet",
    "profit and loss",
    "snapshot",
    "annexure",
    "q1fy",
    "q2fy",
    "q3fy",
    "q4fy",
    "1q fy",
    "2q fy",
    "3q fy",
    "4q fy",
)

PROTECTED_CONTENT_RE = re.compile(
    r"(?:"
    r"\bparticulars\b|\bamount\s+in\s+rs\b|\brs\.?\s*(?:cr|mn|bn)\b|\buom\b|\bunit\b|"
    r"\bquarter\s+ended\b|\byear\s+ended\b|\bsix\s+months?\s+ended\b|\bfull\s+year\s+ended\b|"
    r"\bq[1-4]\s*fy\d{2,4}\b|\b[1-4]q\s*fy\d{2,4}\b|"
    r"\bsection\s+\d+|\bchapter\s+\d+|\bannexure\b|"
    r"\bfinancial\s+highlights\b|\boperational\s+highlights\b|\bmanagement\s+discussion\b|"
    r"\bkey\s+performance\s+indicators\b|\bsupplemental\s+disclosures\b|\bsafe\s+harbor\b|"
    r"\buse\s+of\s+non-gaap\b|\brevenue\s+from\s+operations\b|\bebitda\b|\barpu\b|"
    r"\bprofit\s+and\s+loss\b|\bbalance\s+sheet\b|\bindia\s+sa\b|\bconsolidated\b"
    r")",
    re.IGNORECASE,
)

KNOWN_MARGIN_BOILERPLATE_RE = re.compile(
    r"(?:"
    r"^page\s+\d+\s+of\s+\d+$|"
    r"^media\s+release$|"
    r"^registered\s+office\s*:?.*|"
    r"^corporate\s+communications\s*:?.*|"
    r"^maker\s+chambers\s+iv.*|"
    r"^tele(?:phone|fax)\s*:?.*|"
    r"^internet\s*:?.*|"
    r"^cin\s*:?.*|"
    r"^(?:3rd|9th)\s+floor,\s*222,\s*nariman\s+point$|"
    r"^mumbai\s+400\s*021,\s*india$|"
    r"^:\s*\(\+?91\s*22\)\s*3555.*|"
    r"^:\s*www\.ril\.com.*|"
    r"^:\s*l17110mh1973plc\d+$|"
    r"^c1\s*[-–—]\s*vodafone\s+idea\s+external$|"
    r"^quarterly\s+report\s+[a-z]{3}[’']\d{2}$|"
    r"^rp-\d+/\d+/\(\d+\)/\d+-nsl-ii.*|"
    r"^i/\d{4,}/\d{4}$"
    r")",
    re.IGNORECASE,
)

ROMAN_NUMERAL_RE = re.compile(r"^(?=[ivxlcdm]+$)[ivxlcdm]{1,6}$", re.IGNORECASE)

HEADING_EXACT_OR_PREFIX_RE = re.compile(
    r"^(?:"
    r"section\s+\d+(?:\s*[-:–—.]\s*.*)?|"
    r"chapter\s+\d+(?:\s*[-:–—.]\s*.*)?|"
    r"annexure(?:\s+[a-z0-9.\-]+)?(?:\s*[-:–—]\s*.*)?|"
    r"table\s+of\s+contents|"
    r"supplemental\s+disclosures|"
    r"safe\s+harbor|"
    r"forward[- ]looking\s+statements?|"
    r"disclaimer|"
    r"executive\s+summary|"
    r"trends\s+at\s+a\s+glance|"
    r"snapshot|"
    r"introduction|"
    r"management\s+discussion\s*(?:&|and)\s*analysis|"
    r"financial\s+highlights(?:\s+as\s+per\s+ind[- ]?as)?|"
    r"operational\s+highlights|"
    r"operating\s+highlights|"
    r"key\s+highlights|"
    r"key\s+performance\s+indicators|"
    r"kpi\s+definitions?|"
    r"use\s+of\s+non[- ]?gaap\s+financial\s+information|"
    r"key\s+accounting\s+policies(?:\s+as\s+per\s+ind[- ]?as)?|"
    r"detailed\s+financial\s+and\s+related\s+information|"
    r"region\s+wise\s+cost\s+schedules|"
    r"trends\s+and\s+ratio\s+analysis|"
    r"stock\s+market\s+highlights|"
    r"india\s+sa(?:\s*\(.*\))?|"
    r"mobile\s+services(?:\s*[-–—]\s*india)?|"
    r"homes\s+services|"
    r"digital\s+tv\s+services|"
    r"airtel\s+business|"
    r"passive\s+infrastructure\s+services|"
    r"airtel\s+africa(?:\s*[-–—:].*)?|"
    r"africa:\s+in\s+(?:inr|usd).*|"
    r"consolidated\s+jio\s+platforms\s+limited.*|"
    r"consolidated\s+results\s+for\s+.*|"
    r"operational\s+and\s+financial\s+highlights.*|"
    r"quarterly\s+performance\s*\(.*\)|"
    r"unaudited\s+(?:consolidated\s+)?financial\s+results\s+for\s+.*|"
    r"independent\s+auditor'?s\s+review\s+report.*|"
    r"notes\s+to\s+segment\s+information.*|"
    r"glossary|"
    r"corporate\s+structure"
    r")$",
    re.IGNORECASE,
)

NUMBERED_SUBSECTION_RE = re.compile(r"^(\d+(?:\.\d+)+)\s+([A-Z].{2,90})$")
TOP_NUMBERED_HEADING_RE = re.compile(r"^(\d+|[IVXLCDM]+|[A-Z])\.\s+([A-Z].{2,85})$")
NON_HEADING_SENTENCE_START_RE = re.compile(
    r"^(?:the|we|our|as|in|on|at|for|by|with|pursuant|based|during|this|these|there|"
    r"previous|any|no|all|below|above|following|subsequent|accordingly|further|however|"
    r"vodafone|bharti|reliance|note)\b",
    re.IGNORECASE,
)
SUBSIDIARY_LIST_LINE_RE = re.compile(
    r"(?:\blimited\b|\bltd\.?\b|\bllp\b|\btechnolog\w*\b|\binfrastructur\w*\b|\bprivate\b)",
    re.IGNORECASE,
)
NUMERIC_ROW_TRAIL_RE = re.compile(r"(?:\d[\d,]*\.?\d*\s*%?\s+){2,}$")

PERIOD_HINT_RE = re.compile(
    r"\b(?:"
    r"20\d{2}-Q[1-4]|"
    r"Q[1-4]\s*FY\s*\d{2,4}|"
    r"[1-4]Q\s*FY\s*\d{2,4}|"
    r"[12]H\s*FY\s*\d{2,4}|"
    r"FY\s*\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[-’'\s]+(?:\d{1,2},?\s+)?20\d{2}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[-’']\d{2}|"
    r"\d{1,2}-(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-\d{2,4}"
    r")\b",
    re.IGNORECASE,
)

UNIT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bRs\.?\s*Mn\b|\bINR\s*Mn\b", re.IGNORECASE), "Rs. Mn"),
    (re.compile(r"\bRs\.?\s*Cr\b|\bINR\s*Cr\b|₹\s*(?:in\s+)?crore", re.IGNORECASE), "Rs. Cr"),
    (re.compile(r"\bRs\.?\s*Bn\b", re.IGNORECASE), "Rs. Bn"),
    (re.compile(r"\bUS\$\s*Mn\b|\$\s*million", re.IGNORECASE), "US$ Mn"),
    (re.compile(r"\bUS\$\s*Bn\b|\$\s*billion", re.IGNORECASE), "US$ Bn"),
    (re.compile(r"\bPb/day\b|\bPB\b", re.IGNORECASE), "PB"),
    (re.compile(r"\bMillion\b|\bMn\b", re.IGNORECASE), "Mn"),
    (re.compile(r"\b000[’']?s\b", re.IGNORECASE), "000's"),
    (re.compile(r"%"), "%"),
)

VALID_MIXED_CODE_RE = re.compile(
    r"^(?:"
    r"[Qq][1-4](?:[Ff][Yy]\d{2,4})?|[Ff][Yy]\d{2,4}|[12][Hh]|[2345][Gg]|"
    r"[Mm]2[Mm]|[Oo]2[Cc]|[Bb]2[BbCc]|"
    r"\d+(?:st|nd|rd|th)|[A-Z]{1,4}\d+[A-Z0-9]*|v\d+(?:\.\d+)?|"
    r"IndAS|iD\+|[A-Za-z]{1,2}\d{1,2}|L\d+[A-Z0-9]+|\d+[A-Z]/[A-Z]\d+"
    r")$"
)

CORRUPT_TOKEN_RE = re.compile(
    r"(?:"
    r"[A-Za-z][~□!°<>\\|][A-Za-z]|"
    r"(?:^|[(\[])[~□!°<>\\][A-Za-z]{2,}|"
    r"\d[~□!°<>\\][A-Za-z0-9]|"
    r"[a-z]{2,}\d[a-z]{2,}|"
    r"[a-z],[a-z]|"
    r"\d[A-Z]\d{2,}|"
    r"\d+,[oO]\d+"
    r")"
)

BROKEN_OCR_RE = re.compile(
    r"(?:"
    r"\buditor'?|\bonsolidat[ce]d|\bre\s+ulation\b|\bparticu[~!1l]rs\b|"
    r"\btatemen[c]\b|\bohligations\b|\blmaudited\b|\bbatuboi|\bbatuoo|\bbatllt|"
    r"\bmi\s+statement\b|\bdisclo\s+ed\b|\bha\s+e\b|\bsi\s+reel\b|\bf,oor\b|"
    r"\boll?ice\s*:\s*\.\?\d|\brefernote\b|\bofits\w+|\bregu~|\bexceotional|"
    r"\botheroperatinq|\bother(?:equil|equi)\b|\beaming[s]?\b|\blndian\b|\bltems\b|"
    r"\bdefe~ed\b|\bdiscounling\b|\bsubsidiaiy\b|"
    r";r<|!lumba|•\s*o'\s*•|o'\s*•"
    r")",
    re.IGNORECASE,
)

WEIRD_PUNCT_SINGLETON_RE = re.compile(r"^[;~^\\!?`'•]+$")
SINGLE_LOWERCASE_RE = re.compile(r"^[bcdfghjklmnpqrstvwyz]$")

FORWARD_LOOKING_HEADING_RE = re.compile(
    r"(?:safe\s+harbor|forward[- ]looking\s+statements?|disclaimer|cautionary\s+(?:note|statement))",
    re.IGNORECASE,
)
FORWARD_LOOKING_BODY_RE = re.compile(
    r"(?:safe\s+harbor|forward[- ]looking\s+statements?|no\s+warranty,\s+representation|"
    r"actual\s+results\s+(?:may|could)\s+(?:vary|differ)\s+materially|do\s+not\s+intend\s+to,\s+update)",
    re.IGNORECASE,
)

MANAGEMENT_COMMENTARY_HEADING_RE = re.compile(
    r"(?:"
    r"management\s+discussion|md&a|key\s+highlights|financial\s+highlights|"
    r"operational\s+highlights|operating\s+highlights|quarterly\s+performance|"
    r"result\s+of\s+operation|executive\s+summary|strategic|outlook|"
    r"performance\s+at\s+a\s+glance|india\b|africa\b"
    r")",
    re.IGNORECASE,
)
MANAGEMENT_COMMENTARY_BODY_RE = re.compile(
    r"\b(?:"
    r"yoy|y-o-y|qoq|q-o-q|arpu|ebitda|capex|subscriber|5g\s+(?:rollout|coverage|network)|"
    r"broadband|tariffs?|margin|free\s+cash\s+flow|revenue\s+growth|monetization|"
    r"chairman|managing\s+director|ceo|highlights|commentary"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _LineEntry:
    """Single extracted text line with normalized bounding-box vertical ratios."""

    text: str
    y0_ratio: float
    y1_ratio: float
    y_mid_pt: float


def _clean_pdf_text(text: str) -> str:
    """Normalize PDF glyph artifacts (Wingdings bullets, NBSP, NULs) cleanly."""
    cleaned = text.replace("\x00", "").replace("\u200b", "").replace("\xa0", " ")
    for bullet in ("\uf0b7", "\uf0a7", "\uf076", "\uf0d8"):
        cleaned = cleaned.replace(bullet, "• ")
    return cleaned


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def _normalize_margin_pattern(text: str) -> str:
    """Normalize digits and standalone Roman page numbers for cross-page frequency checks."""
    collapsed = _normalize_whitespace(text).lower()
    if not collapsed:
        return ""
    if ROMAN_NUMERAL_RE.match(collapsed) or re.fullmatch(r"\d+", collapsed):
        return "<page_num>"
    normalized = re.sub(r"\d+", "<n>", collapsed)
    normalized = re.sub(r"quarterly report [a-z]{3}[’']<n>", "quarterly report <period>", normalized)
    return normalized


def _is_protected_content(text: str) -> bool:
    """Return True if a line looks like a real table header or section title."""
    stripped = _normalize_whitespace(text)
    if not stripped:
        return False
    if KNOWN_MARGIN_BOILERPLATE_RE.match(stripped):
        return False
    return bool(PROTECTED_CONTENT_RE.search(stripped))


def _resolve_company_identity(
    source: SourceSpec,
    company_name_map: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Resolve non-empty `company_id` and `company_name` for `ProcessedDocument`."""
    cid = source.company_id or "industry_regulator"
    if company_name_map and cid in company_name_map:
        return cid, company_name_map[cid]
    if source.company_id is None:
        return cid, source.publisher
    return cid, (source.publisher or cid)


def _find_staged_json_path(source: SourceSpec, staging_dir: Path | None) -> Path | None:
    """Locate `<staging_dir>/<industry_id>/<source_id>.json` (or flat fallback)."""
    if staging_dir is None:
        return None
    nested = staging_dir / source.industry_id / f"{source.source_id}.json"
    if nested.exists():
        return nested
    flat = staging_dir / f"{source.source_id}.json"
    if flat.exists():
        return flat
    return None


def score_page_quality(
    text: str,
    *,
    page_number: int = 1,
    char_count: int | None = None,
) -> tuple[PageQualityStatus, float, list[str]]:
    """Score extracted page text quality (`good`, `ocr_noisy`, `low_text`, `empty`)."""
    del page_number  # kept in signature for caller provenance symmetry
    collapsed = _normalize_whitespace(_clean_pdf_text(text))
    effective_chars = char_count if char_count is not None else len(collapsed)
    notes: list[str] = []

    if effective_chars < 20 or len(collapsed) == 0:
        score = 0.0 if effective_chars == 0 else 0.1
        notes.append(f"Empty or cover/image page ({effective_chars} chars < 20).")
        return "empty", score, notes

    if effective_chars < 80:
        notes.append(f"Low-text page ({effective_chars} chars in 20-79 range).")
        return "low_text", 0.35, notes

    tokens = collapsed.split()
    corrupt_tokens = [
        tok
        for tok in tokens
        if CORRUPT_TOKEN_RE.search(tok)
        and not VALID_MIXED_CODE_RE.match(tok.strip(".,:;()[]\"'"))
    ]
    broken_hits = BROKEN_OCR_RE.findall(collapsed)
    weird_punct = [tok for tok in tokens if WEIRD_PUNCT_SINGLETON_RE.match(tok) and tok != "•"]
    single_lc = [tok for tok in tokens if SINGLE_LOWERCASE_RE.match(tok)]

    # Single lowercase letters alone can occur in wrapped narrow table headers (e.g. TRAI);
    # only treat them as OCR noise when paired with corrupt/broken tokens or weird punctuation.
    extra_lc_penalty = len(single_lc) if (corrupt_tokens or broken_hits or weird_punct) else 0
    signal_score = len(corrupt_tokens) + 2 * len(broken_hits) + len(weird_punct) + extra_lc_penalty
    signal_ratio = signal_score / max(len(tokens), 1)

    is_noisy = (
        len(broken_hits) >= 2
        or len(corrupt_tokens) >= 3
        or (signal_score >= 4 and signal_ratio >= 0.015)
        or (signal_ratio >= 0.04 and signal_score >= 3)
    )
    if is_noisy:
        examples = (corrupt_tokens[:3] + broken_hits[:3] + weird_punct[:2])[:5]
        quality_score = round(max(0.25, min(0.65, 0.72 - signal_ratio * 3.5)), 3)
        notes.append(
            f"OCR noise detected (signals={signal_score}, ratio={signal_ratio:.3f}, "
            f"examples={examples})."
        )
        return "ocr_noisy", quality_score, notes

    if signal_score > 0:
        score = round(max(0.82, 0.98 - signal_ratio * 2.0), 3)
        notes.append(f"Minor extraction artifacts ({signal_score} low-severity tokens).")
        return "good", score, notes

    return "good", 1.0, notes


def _detect_headings(lines: Sequence[str]) -> list[str]:
    """Identify structural section headings on a page while rejecting prose sentences."""
    headings: list[str] = []
    seen: set[str] = set()

    for raw in lines:
        line = _normalize_whitespace(raw)
        if not line or len(line) < 3 or len(line) > 105:
            continue
        if KNOWN_MARGIN_BOILERPLATE_RE.match(line):
            continue
        if NUMERIC_ROW_TRAIL_RE.search(line):
            continue
        if CORRUPT_TOKEN_RE.search(line) or BROKEN_OCR_RE.search(line):
            continue

        matched = False
        if HEADING_EXACT_OR_PREFIX_RE.match(line):
            matched = True
        elif NUMBERED_SUBSECTION_RE.match(line) and not line.endswith("."):
            matched = True
        else:
            top_match = TOP_NUMBERED_HEADING_RE.match(line)
            if top_match:
                body = top_match.group(2).strip()
                words = body.split()
                if (
                    len(words) <= 10
                    and not body.endswith(".")
                    and not NON_HEADING_SENTENCE_START_RE.match(body)
                    and not SUBSIDIARY_LIST_LINE_RE.search(body)
                ):
                    matched = True

        if matched and line not in seen:
            seen.add(line)
            headings.append(line)

    return headings


def _combine_page_heading(
    detected: list[str],
    active_section: str,
) -> tuple[str, str]:
    """Choose the page's primary `section_heading` and update carry-forward `active_section`."""
    if not detected:
        return active_section, active_section

    primary = detected[0]
    if re.fullmatch(r"(?:SECTION|CHAPTER)\s+\d+", primary, re.IGNORECASE) and len(detected) > 1:
        primary = f"{primary}: {detected[1]}"

    next_active = detected[-1]
    if re.fullmatch(r"table\s+of\s+contents", next_active, re.IGNORECASE):
        next_active = active_section
    elif re.fullmatch(r"(?:SECTION|CHAPTER)\s+\d+", next_active, re.IGNORECASE):
        next_active = primary
    elif re.fullmatch(r"operating\s+highlights", next_active, re.IGNORECASE) and re.search(
        r"performance\s+at\s+a\s+glance", primary, re.IGNORECASE
    ):
        next_active = primary

    return primary, next_active


def _classify_page_semantics(
    cleaned_text: str,
    section_heading: str,
    detected_headings: Sequence[str],
    quality_status: PageQualityStatus,
) -> tuple[bool, bool]:
    """Return `(is_forward_looking_page, has_management_commentary)`."""
    if quality_status in ("empty", "inaccessible"):
        return False, False

    combined_heading = " | ".join([section_heading, *detected_headings])
    lower_len = len(cleaned_text)
    is_forward_looking = False
    if FORWARD_LOOKING_HEADING_RE.search(combined_heading):
        is_forward_looking = True
    elif FORWARD_LOOKING_BODY_RE.search(cleaned_text):
        is_forward_looking = True
    elif len(re.findall(r"forward[- ]looking", cleaned_text, re.IGNORECASE)) >= 2:
        is_forward_looking = True

    is_boilerplate_or_reference = bool(
        re.search(
            r"(?:table\s+of\s+contents|glossary|key\s+accounting\s+policies|"
            r"independent\s+auditor|safe\s+harbor|disclaimer|forward[- ]looking\s+statement)",
            combined_heading,
            re.IGNORECASE,
        )
    )
    has_commentary = False
    if not is_boilerplate_or_reference and lower_len >= 120:
        if MANAGEMENT_COMMENTARY_HEADING_RE.search(combined_heading):
            has_commentary = True
        elif len(MANAGEMENT_COMMENTARY_BODY_RE.findall(cleaned_text)) >= 3:
            # Ensure prose density (not just a dense numeric schedule)
            alpha_chars = sum(1 for ch in cleaned_text if ch.isalpha())
            if alpha_chars >= 200 and alpha_chars / max(lower_len, 1) >= 0.45:
                has_commentary = True

    return is_forward_looking, has_commentary


def _is_footer_boilerplate_table(grid: Sequence[Sequence[str]]) -> bool:
    """Reject margin/footer boxes mistakenly detected as tables (e.g. RIL footer)."""
    non_empty_cells = [
        _normalize_whitespace(cell)
        for row in grid
        for cell in row
        if _normalize_whitespace(cell)
    ]
    if not non_empty_cells:
        return True
    boilerplate_hits = 0
    for cell in non_empty_cells:
        for part in cell.splitlines():
            p = _normalize_whitespace(part)
            if p and KNOWN_MARGIN_BOILERPLATE_RE.match(p):
                boilerplate_hits += 1
                break
        else:
            low = cell.lower()
            if any(
                kw in low
                for kw in (
                    "registered office",
                    "corporate communications",
                    "maker chambers iv",
                    "nariman point",
                    "investor.relations@ril.com",
                    "c1 – vodafone idea external",
                )
            ):
                boilerplate_hits += 1
    return boilerplate_hits >= max(1, (len(non_empty_cells) + 1) // 2)


def _drop_empty_rows_and_cols(raw_grid: Sequence[Sequence[Any]]) -> list[list[str]]:
    """Trim empty cells, blank rows, and all-empty spacer columns."""
    cleaned_rows: list[list[str]] = []
    max_cols = 0
    for row in raw_grid:
        cells = [_clean_pdf_text("" if c is None else str(c)).strip() for c in row]
        if any(_normalize_whitespace(c) for c in cells):
            cleaned_rows.append(cells)
            max_cols = max(max_cols, len(cells))

    if not cleaned_rows or max_cols == 0:
        return []

    padded = [r + [""] * (max_cols - len(r)) for r in cleaned_rows]
    keep_cols = [
        col_idx
        for col_idx in range(max_cols)
        if any(_normalize_whitespace(r[col_idx]) for r in padded)
    ]
    if len(keep_cols) < 2:
        return []
    return [[r[col_idx] for col_idx in keep_cols] for r in padded]


def _maybe_unstack_table_grid(grid: list[list[str]]) -> list[list[str]]:
    """Expand aligned newline-stacked table blocks (e.g. Vi/Airtel line-sparse tables)."""
    if not grid:
        return grid

    ncols = len(grid[0])
    # Strategy A: whole-table column unstacking when row 0 stacks multiple rows
    col_lines: list[list[str]] = []
    for c_idx in range(ncols):
        lines: list[str] = []
        for row in grid:
            cell = row[c_idx].strip()
            if cell:
                lines.extend(
                    _normalize_whitespace(part)
                    for part in cell.splitlines()
                    if _normalize_whitespace(part)
                )
        col_lines.append(lines)

    line_counts = [len(cl) for cl in col_lines]
    max_lines = max(line_counts) if line_counts else 0
    if max_lines > len(grid) and line_counts[0] == max_lines and line_counts[1] == max_lines:
        if all(max_lines - 2 <= cnt <= max_lines for cnt in line_counts):
            return [
                [col_lines[c_idx][r_idx] if r_idx < len(col_lines[c_idx]) else "" for c_idx in range(ncols)]
                for r_idx in range(max_lines)
            ]

    # Strategy B: per-row unstacking when all non-empty cells split evenly into k lines
    expanded: list[list[str]] = []
    for row in grid:
        split_cells = [
            [_normalize_whitespace(p) for p in cell.splitlines() if _normalize_whitespace(p)]
            for cell in row
        ]
        non_empty_counts = {len(parts) for parts in split_cells if parts}
        if len(non_empty_counts) == 1:
            k = next(iter(non_empty_counts))
            if k > 1:
                for i in range(k):
                    expanded.append([parts[i] if parts else "" for parts in split_cells])
                continue
        expanded.append([_normalize_whitespace(cell) for cell in row])
    return expanded


def _looks_like_data_row(row: Sequence[str]) -> bool:
    """Heuristic check so numeric data rows aren't merged into column headers."""
    non_empty = [c for c in row if c]
    if not non_empty:
        return False
    numeric_cells = sum(
        1
        for c in non_empty[1:]
        if re.fullmatch(r"[\(\)\-+₹$.,%\d\s]+", c) and not re.fullmatch(r"(?:20\d{2}|19\d{2})", c.strip())
    )
    return numeric_cells >= 2


def _extract_caption_above_table(
    page_lines: Sequence[str],
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    section_heading: str,
) -> str:
    """Find the closest descriptive caption/title line above the table if available."""
    skip_re = re.compile(
        r"^(?:\(?Rs\.?\s*(?:Cr|Mn|Bn)\)?|yoy|qoq|uom|unit|total|particulars|unaudited|audited)$",
        re.IGNORECASE,
    )
    first_cell = next((c for c in [*headers, *(rows[0] if rows else [])] if c), "")
    if first_cell:
        for idx, line in enumerate(page_lines):
            if first_cell[:20].lower() in line.lower():
                for back in range(idx - 1, max(-1, idx - 4), -1):
                    cand = _normalize_whitespace(page_lines[back])
                    if (
                        cand
                        and len(cand) >= 6
                        and sum(1 for ch in cand if ch.isalpha()) >= 4
                        and not KNOWN_MARGIN_BOILERPLATE_RE.match(cand)
                        and not skip_re.match(cand)
                        and not PERIOD_HINT_RE.fullmatch(cand)
                        and len(cand) <= 120
                    ):
                        return cand
                break
    return section_heading if section_heading != "General Disclosure" else ""


def _detect_units_and_periods(
    caption: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    page_text: str,
) -> tuple[str | None, list[str]]:
    """Extract `units_hint` and deduplicated `periods_hint` for a table."""
    sample_cells = " | ".join(
        [caption, *headers, *(" | ".join(r[:3]) for r in rows[:12])]
    )
    units_hint: str | None = None
    # Check primary currency/volume units inside table first, then page header preamble,
    # before falling back to `%` (which often appears in margin rows of P&L tables).
    for pat, label in UNIT_PATTERNS[:-1]:
        if pat.search(sample_cells):
            units_hint = label
            break
    if units_hint is None:
        for pat, label in UNIT_PATTERNS[:5]:
            if pat.search(page_text[:800]):
                units_hint = label
                break
    if units_hint is None and UNIT_PATTERNS[-1][0].search(sample_cells):
        units_hint = UNIT_PATTERNS[-1][1]

    periods: list[str] = []
    seen_p: set[str] = set()
    period_source = " | ".join([caption, *headers])
    for match in PERIOD_HINT_RE.finditer(period_source):
        token = _normalize_whitespace(match.group(0))
        norm_key = token.lower()
        if norm_key not in seen_p:
            seen_p.add(norm_key)
            periods.append(token)
    return units_hint, periods


def _format_markdown_pipe_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Render clean Markdown pipe table with escaped pipes."""
    def _esc(val: str) -> str:
        return _normalize_whitespace(val).replace("|", "\\|")

    hdr_line = "| " + " | ".join(_esc(h) for h in headers) + " |"
    sep_line = "| " + " | ".join("---" for _ in headers) + " |"
    body_lines = ["| " + " | ".join(_esc(c) for c in row) + " |" for row in rows]
    return "\n".join([hdr_line, sep_line, *body_lines])


def _build_extracted_table(
    raw_grid: Sequence[Sequence[Any]],
    *,
    table_index: int,
    page_lines: Sequence[str],
    page_text: str,
    section_heading: str,
) -> ExtractedTable | None:
    """Convert raw PyMuPDF/staged table grid into a clean `ExtractedTable`."""
    grid = _drop_empty_rows_and_cols(raw_grid)
    if len(grid) < 2 or _is_footer_boilerplate_table(grid):
        return None

    grid = _maybe_unstack_table_grid(grid)
    if len(grid) < 2:
        return None

    banner_captions: list[str] = []
    while len(grid) > 2:
        non_empty = [c for c in grid[0] if c]
        if len(non_empty) == 1 and len(grid[0]) >= 2:
            banner_captions.append(non_empty[0])
            grid = grid[1:]
        else:
            break

    if len(grid) < 2:
        return None

    headers = list(grid[0])
    data_start = 1

    # Merge a second sub-header row ONLY when row 0 has group-span blanks or row 1 has period/unit markers
    if len(grid) >= 3 and not _looks_like_data_row(grid[1]):
        row1 = grid[1]
        row0_has_blanks = any(c == "" for c in headers) and any(c != "" for c in row1)
        row1_is_subheader = any(
            PERIOD_HINT_RE.search(c)
            or re.search(
                r"^(?:unaudited|audited|refer\s+note.*|total|unit|uom|india\s+sa|africa|eliminations.*)$",
                c,
                re.IGNORECASE,
            )
            for c in row1
            if c
        )
        if row0_has_blanks or row1_is_subheader:
            filled_row0 = list(headers)
            last_group = ""
            for idx, cell in enumerate(filled_row0):
                if cell:
                    last_group = cell
                elif row1[idx] and last_group and idx > 0:
                    filled_row0[idx] = last_group
            headers = [
                f"{filled_row0[i]} {row1[i]}".strip()
                if row1[i] and filled_row0[i] != row1[i]
                else (filled_row0[i] or row1[i])
                for i in range(len(headers))
            ]
            data_start = 2

    rows = [list(r) for r in grid[data_start:] if any(c for c in r)]
    if not rows:
        return None

    headers = [h if h else f"Col {idx + 1}" for idx, h in enumerate(headers)]
    ncols = len(headers)
    norm_rows = [(r + [""] * (ncols - len(r)))[:ncols] for r in rows]

    caption = " - ".join(banner_captions) if banner_captions else _extract_caption_above_table(
        page_lines, headers, norm_rows, section_heading
    )
    units_hint, periods_hint = _detect_units_and_periods(caption, headers, norm_rows, page_text)
    markdown_text = _format_markdown_pipe_table(headers, norm_rows)

    return ExtractedTable(
        table_index=table_index,
        caption=caption,
        headers=headers,
        rows=norm_rows,
        units_hint=units_hint,
        periods_hint=periods_hint,
        markdown_text=markdown_text,
    )


def _should_run_find_tables(page_text: str, page_number: int, total_pages: int) -> bool:
    """Fast heuristic deciding whether to invoke geometric `page.find_tables()`."""
    if total_pages > LARGE_REGULATORY_PAGE_LIMIT and page_number > LARGE_REGULATORY_TABLE_CUTOFF:
        return False
    if len(page_text.strip()) < 40:
        return False
    low = page_text.lower()
    return any(kw in low for kw in TABLE_INDICATOR_KEYWORDS)


def _extract_pdf_page_lines_and_tables(
    pdf_path: Path,
    staged_tables_by_page: dict[int, list[list[list[str]]]] | None,
) -> tuple[list[list[_LineEntry]], dict[int, list[list[list[str]]]]]:
    """Read PyMuPDF blocks (fast) and collect tables from staging or selective `find_tables()`."""
    all_page_lines: list[list[_LineEntry]] = []
    raw_tables_by_page: dict[int, list[list[list[str]]]] = {}

    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        for idx, page in enumerate(doc):
            page_no = idx + 1
            height = float(page.rect.height) or 1.0
            blocks = page.get_text("blocks")
            entries: list[_LineEntry] = []

            for block in blocks:
                if len(block) < 7 or block[6] != 0:
                    continue
                x0, y0, x1, y1, raw_txt = float(block[0]), float(block[1]), float(block[2]), float(block[3]), str(block[4])
                cleaned_blk = _clean_pdf_text(raw_txt)
                lines = [ln.strip() for ln in cleaned_blk.splitlines() if ln.strip()]
                if not lines:
                    continue
                n_lines = len(lines)
                blk_h = max(y1 - y0, 1.0)
                line_step = blk_h / n_lines
                for l_idx, ln in enumerate(lines):
                    ly0 = y0 + l_idx * line_step
                    ly1 = ly0 + line_step
                    entries.append(
                        _LineEntry(
                            text=ln,
                            y0_ratio=ly0 / height,
                            y1_ratio=ly1 / height,
                            y_mid_pt=(ly0 + ly1) * 0.5,
                        )
                    )
            all_page_lines.append(entries)

            if staged_tables_by_page is not None:
                raw_tables_by_page[page_no] = staged_tables_by_page.get(page_no, [])
                continue

            page_flat_text = "\n".join(e.text for e in entries)
            if _should_run_find_tables(page_flat_text, page_no, total_pages):
                page_tables: list[list[list[str]]] = []
                try:
                    found = page.find_tables()
                    for tab in found.tables:
                        ty0, ty1 = float(tab.bbox[1]), float(tab.bbox[3])
                        if ty0 / height >= BOTTOM_MARGIN_MIN_Y_RATIO or ty1 / height <= TOP_MARGIN_MAX_Y_RATIO:
                            continue
                        grid = tab.extract()
                        page_tables.append(
                            [[("" if c is None else str(c).strip()) for c in row] for row in grid]
                        )
                except Exception as exc:  # pragma: no cover - defensive per-page fallback
                    logger.debug("Table detection skipped on %s p.%s: %s", pdf_path.name, page_no, exc)
                raw_tables_by_page[page_no] = page_tables
            else:
                raw_tables_by_page[page_no] = []

    return all_page_lines, raw_tables_by_page


def _has_vertical_sibling(entry: _LineEntry, all_entries: Sequence[_LineEntry]) -> bool:
    """Return True if another text line shares roughly the same baseline (`<= 4.5pt`)."""
    for other in all_entries:
        if other is entry:
            continue
        if abs(other.y_mid_pt - entry.y_mid_pt) <= 4.5 and other.text != entry.text:
            return True
    return False


def _identify_repeating_margin_patterns(
    all_page_lines: Sequence[Sequence[_LineEntry]],
) -> tuple[set[str], set[str]]:
    """Detect top-12% and bottom-12% normalized margin patterns repeating across pages."""
    n_pages = len(all_page_lines)
    if n_pages < MARGIN_MIN_PAGES:
        return set(), set()

    threshold = max(MARGIN_MIN_PAGES, int(MARGIN_MIN_RATIO * n_pages + 0.9999))
    top_counts: Counter[str] = Counter()
    bot_counts: Counter[str] = Counter()

    for page_entries in all_page_lines:
        seen_top: set[str] = set()
        seen_bot: set[str] = set()
        for entry in page_entries:
            if _is_protected_content(entry.text):
                continue
            norm = _normalize_margin_pattern(entry.text)
            if not norm:
                continue
            if norm == "<page_num>" and _has_vertical_sibling(entry, page_entries):
                continue
            if entry.y0_ratio <= TOP_MARGIN_MAX_Y_RATIO and entry.y1_ratio <= TOP_MARGIN_MAX_Y1_RATIO:
                if norm not in seen_top:
                    top_counts[norm] += 1
                    seen_top.add(norm)
            elif entry.y0_ratio >= BOTTOM_MARGIN_MIN_Y_RATIO or entry.y1_ratio >= 0.91:
                if norm not in seen_bot:
                    bot_counts[norm] += 1
                    seen_bot.add(norm)

    top_patterns = {p for p, c in top_counts.items() if c >= threshold}
    bot_patterns = {p for p, c in bot_counts.items() if c >= threshold}
    return top_patterns, bot_patterns


def _strip_margin_lines_from_page(
    page_entries: Sequence[_LineEntry],
    top_patterns: set[str],
    bot_patterns: set[str],
) -> tuple[list[str], list[str]]:
    """Strip repeating header/footer lines on a single PDF page while guarding table headers."""
    kept: list[str] = []
    removed: list[str] = []

    for entry in page_entries:
        norm = _normalize_margin_pattern(entry.text)
        in_top = entry.y0_ratio <= TOP_MARGIN_MAX_Y_RATIO and entry.y1_ratio <= TOP_MARGIN_MAX_Y1_RATIO
        in_bot = entry.y0_ratio >= BOTTOM_MARGIN_MIN_Y_RATIO or entry.y1_ratio >= 0.91

        is_known = bool(KNOWN_MARGIN_BOILERPLATE_RE.match(_normalize_whitespace(entry.text)))
        is_repeating = (in_top and norm in top_patterns) or (in_bot and norm in bot_patterns)

        if (is_repeating or (is_known and (in_top or in_bot))) and not _is_protected_content(entry.text):
            if norm == "<page_num>" and _has_vertical_sibling(entry, page_entries):
                kept.append(entry.text)
                continue
            removed.append(entry.text)
        else:
            kept.append(entry.text)

    return kept, removed


def _strip_margin_lines_staged_fallback(
    staged_pages_lines: Sequence[Sequence[str]],
) -> tuple[list[list[str]], list[list[str]]]:
    """Fallback header/footer stripper when operating solely from staged JSON (no raw PDF)."""
    n_pages = len(staged_pages_lines)
    threshold = max(MARGIN_MIN_PAGES, int(MARGIN_MIN_RATIO * n_pages + 0.9999))
    edge_counts: Counter[str] = Counter()

    for lines in staged_pages_lines:
        edge_lines = list(lines[:3]) + list(lines[-4:])
        seen: set[str] = set()
        for ln in edge_lines:
            if _is_protected_content(ln):
                continue
            norm = _normalize_margin_pattern(ln)
            if norm and norm not in seen:
                edge_counts[norm] += 1
                seen.add(norm)

    repeating = {p for p, c in edge_counts.items() if c >= threshold}
    cleaned_pages: list[list[str]] = []
    removed_pages: list[list[str]] = []

    for lines in staged_pages_lines:
        kept: list[str] = []
        removed: list[str] = []
        n_lines = len(lines)
        for idx, ln in enumerate(lines):
            is_edge = idx < 3 or idx >= max(0, n_lines - 4)
            norm = _normalize_margin_pattern(ln)
            is_known = bool(KNOWN_MARGIN_BOILERPLATE_RE.match(_normalize_whitespace(ln)))
            if is_edge and (norm in repeating or is_known) and not _is_protected_content(ln):
                removed.append(ln)
            else:
                kept.append(ln)
        cleaned_pages.append(kept)
        removed_pages.append(removed)

    return cleaned_pages, removed_pages


def _assemble_processed_pages(
    source_id: str,
    raw_char_counts: Sequence[int],
    cleaned_lines_per_page: Sequence[Sequence[str]],
    removed_per_page: Sequence[Sequence[str]],
    raw_tables_by_page: dict[int, list[list[list[str]]]],
) -> tuple[list[ProcessedPage], dict[str, Any]]:
    """Build `ProcessedPage` records with headings, tables, quality scores, and flags."""
    pages: list[ProcessedPage] = []
    active_section = "General Disclosure"
    quality_counts: Counter[str] = Counter()
    total_tables = 0
    total_stripped = 0

    for idx, kept_lines in enumerate(cleaned_lines_per_page):
        page_no = idx + 1
        cleaned_text = "\n".join(kept_lines).strip()
        cleaned_chars = len(_normalize_whitespace(cleaned_text))
        removed_list = list(removed_per_page[idx])
        total_stripped += len(removed_list)

        quality_status, quality_score, quality_notes = score_page_quality(
            cleaned_text,
            page_number=page_no,
            char_count=cleaned_chars,
        )
        quality_counts[quality_status] += 1

        detected_headings = _detect_headings(kept_lines) if quality_status not in ("empty", "inaccessible") else []
        if quality_status in ("empty", "inaccessible"):
            section_heading = "General Disclosure"
        else:
            section_heading, active_section = _combine_page_heading(detected_headings, active_section)

        extracted_tables: list[ExtractedTable] = []
        for raw_grid in raw_tables_by_page.get(page_no, []):
            table_obj = _build_extracted_table(
                raw_grid,
                table_index=len(extracted_tables),
                page_lines=kept_lines,
                page_text=cleaned_text,
                section_heading=section_heading,
            )
            if table_obj is not None:
                extracted_tables.append(table_obj)
        total_tables += len(extracted_tables)

        is_fwd, has_mgmt = _classify_page_semantics(
            cleaned_text,
            section_heading,
            detected_headings,
            quality_status,
        )

        pages.append(
            ProcessedPage(
                source_id=source_id,
                page_number=page_no,
                raw_char_count=raw_char_counts[idx],
                cleaned_char_count=cleaned_chars,
                cleaned_text=cleaned_text,
                detected_headings=detected_headings,
                section_heading=section_heading,
                tables=extracted_tables,
                removed_headers_footers=removed_list,
                quality_status=quality_status,
                quality_score=quality_score,
                quality_notes=quality_notes,
                is_forward_looking_page=is_fwd,
                has_management_commentary=has_mgmt,
            )
        )

    summary = {
        "page_count": len(pages),
        "pages_by_quality": dict(sorted(quality_counts.items())),
        "tables_preserved": total_tables,
        "headers_footers_stripped": total_stripped,
        "mean_quality_score": round(
            sum(p.quality_score for p in pages) / max(len(pages), 1), 3
        ),
    }
    return pages, summary


def _determine_document_status(pages: Sequence[ProcessedPage]) -> DocumentStatus:
    """Derive document-level extraction status from page-level quality outcomes."""
    if not pages:
        return "inaccessible"
    noisy = sum(1 for p in pages if p.quality_status == "ocr_noisy")
    good = sum(1 for p in pages if p.quality_status == "good")
    unusable = sum(1 for p in pages if p.quality_status in ("empty", "low_text"))
    if noisy > 0 or good == 0 or (unusable / len(pages)) >= 0.30:
        return "partial_quality_issues"
    return "extracted"


def _make_inaccessible_doc(
    source: SourceSpec,
    *,
    company_id: str,
    company_name: str,
    code: str,
    reason: str,
    local_path: str | None = None,
    file_size_bytes: int | None = None,
) -> ProcessedDocument:
    """Build an explicit `inaccessible` `ProcessedDocument` with zero hallucinated text."""
    return ProcessedDocument(
        source_id=source.source_id,
        industry_id=source.industry_id,
        company_id=company_id,
        company_name=company_name,
        period_id=source.period_id,
        source_type=source.source_type,
        publisher=source.publisher,
        title=source.title,
        document_url=source.document_url,
        publication_date=source.publication_date.isoformat() if source.publication_date else None,
        local_path=local_path,
        sha256_checksum=None,
        file_size_bytes=file_size_bytes,
        page_count=0,
        extraction_status="inaccessible",
        pages=[],
        quality_summary={"page_count": 0, "pages_by_quality": {"inaccessible": 0}},
        diagnostics=[
            {
                "code": code,
                "source_id": source.source_id,
                "expected_status": source.expected_status,
                "reason": reason,
                "notes": source.notes,
            }
        ],
        processed_at=datetime.now(timezone.utc).isoformat(),
    )


def process_source_document(
    source: SourceSpec,
    *,
    raw_dir: Path | str,
    staging_dir: Path | str | None = None,
    company_name_map: dict[str, str] | None = None,
    seen_checksums: dict[str, str] | None = None,
) -> ProcessedDocument:
    """Process one official source PDF (or staged JSON fallback) into a `ProcessedDocument`."""
    raw_root = Path(raw_dir)
    staging_root = Path(staging_dir) if staging_dir is not None else None
    company_id, company_name = _resolve_company_identity(source, company_name_map)
    pub_date = source.publication_date.isoformat() if source.publication_date else None
    now_iso = datetime.now(timezone.utc).isoformat()

    if source.expected_status == "not_published":
        return _make_inaccessible_doc(
            source,
            company_id=company_id,
            company_name=company_name,
            code="source_not_published",
            reason=source.notes or f"Source '{source.source_id}' is marked not_published.",
        )

    raw_path = (raw_root / source.local_relative_path) if source.local_relative_path else None
    staged_path = _find_staged_json_path(source, staging_root)

    # Raw PDF exists on disk: verify magic bytes first.
    if raw_path is not None and raw_path.exists():
        if not is_valid_pdf(raw_path):
            return _make_inaccessible_doc(
                source,
                company_id=company_id,
                company_name=company_name,
                code="invalid_pdf_header",
                reason=f"File '{raw_path}' failed %PDF- magic header check.",
                local_path=str(raw_path),
                file_size_bytes=raw_path.stat().st_size,
            )

        checksum = compute_sha256(raw_path)
        file_size = raw_path.stat().st_size

        if seen_checksums is not None:
            existing_src = seen_checksums.get(checksum)
            if existing_src is not None and existing_src != source.source_id:
                with fitz.open(raw_path) as pdf_doc:
                    n_pages = len(pdf_doc)
                return ProcessedDocument(
                    source_id=source.source_id,
                    industry_id=source.industry_id,
                    company_id=company_id,
                    company_name=company_name,
                    period_id=source.period_id,
                    source_type=source.source_type,
                    publisher=source.publisher,
                    title=source.title,
                    document_url=source.document_url,
                    publication_date=pub_date,
                    local_path=str(raw_path),
                    sha256_checksum=checksum,
                    file_size_bytes=file_size,
                    page_count=n_pages,
                    extraction_status="duplicate",
                    duplicate_of_source_id=existing_src,
                    pages=[],
                    quality_summary={"duplicate_of_source_id": existing_src, "skipped_pages": n_pages},
                    diagnostics=[
                        {
                            "code": "exact_duplicate_checksum",
                            "source_id": source.source_id,
                            "duplicate_of_source_id": existing_src,
                            "sha256_checksum": checksum,
                        }
                    ],
                    processed_at=now_iso,
                )
            seen_checksums.setdefault(checksum, source.source_id)

        staged_tables: dict[int, list[list[list[str]]]] | None = None
        if staged_path is not None:
            try:
                staged_payload = json.loads(staged_path.read_text(encoding="utf-8"))
                if staged_payload.get("sha256_checksum") == checksum:
                    staged_tables = {
                        int(pg["page_number"]): pg.get("tables", [])
                        for pg in staged_payload.get("pages", [])
                    }
            except Exception as exc:
                logger.debug("Ignoring unreadable staged JSON %s: %s", staged_path, exc)

        all_page_lines, raw_tables_by_page = _extract_pdf_page_lines_and_tables(
            raw_path, staged_tables
        )
        top_patterns, bot_patterns = _identify_repeating_margin_patterns(all_page_lines)
        cleaned_lines_per_page: list[list[str]] = []
        removed_per_page: list[list[str]] = []
        raw_char_counts: list[int] = []
        for entries in all_page_lines:
            raw_char_counts.append(sum(len(e.text) for e in entries))
            kept, removed = _strip_margin_lines_from_page(entries, top_patterns, bot_patterns)
            cleaned_lines_per_page.append(kept)
            removed_per_page.append(removed)

        pages, summary = _assemble_processed_pages(
            source.source_id,
            raw_char_counts,
            cleaned_lines_per_page,
            removed_per_page,
            raw_tables_by_page,
        )
        status = _determine_document_status(pages)
        diagnostics: list[dict[str, Any]] = []
        if status == "partial_quality_issues":
            noisy_pages = [p.page_number for p in pages if p.quality_status == "ocr_noisy"]
            diagnostics.append(
                {
                    "code": "partial_quality_issues",
                    "source_id": source.source_id,
                    "ocr_noisy_pages": noisy_pages,
                    "pages_by_quality": summary["pages_by_quality"],
                }
            )

        return ProcessedDocument(
            source_id=source.source_id,
            industry_id=source.industry_id,
            company_id=company_id,
            company_name=company_name,
            period_id=source.period_id,
            source_type=source.source_type,
            publisher=source.publisher,
            title=source.title,
            document_url=source.document_url,
            publication_date=pub_date,
            local_path=str(raw_path),
            sha256_checksum=checksum,
            file_size_bytes=file_size,
            page_count=len(pages),
            extraction_status=status,
            pages=pages,
            quality_summary=summary,
            diagnostics=diagnostics,
            processed_at=now_iso,
        )

    # Fallback: staged JSON supplied without raw PDF (e.g., synthetic/offline unit tests).
    if staged_path is not None:
        staged_payload = json.loads(staged_path.read_text(encoding="utf-8"))
        checksum = staged_payload.get("sha256_checksum") or compute_sha256(staged_path)
        if seen_checksums is not None:
            existing_src = seen_checksums.get(checksum)
            if existing_src is not None and existing_src != source.source_id:
                n_pages = len(staged_payload.get("pages", []))
                return ProcessedDocument(
                    source_id=source.source_id,
                    industry_id=source.industry_id,
                    company_id=company_id,
                    company_name=company_name,
                    period_id=source.period_id,
                    source_type=source.source_type,
                    publisher=source.publisher,
                    title=source.title,
                    document_url=source.document_url,
                    publication_date=pub_date,
                    local_path=staged_payload.get("pdf_path"),
                    sha256_checksum=checksum,
                    file_size_bytes=staged_path.stat().st_size,
                    page_count=n_pages,
                    extraction_status="duplicate",
                    duplicate_of_source_id=existing_src,
                    pages=[],
                    quality_summary={"duplicate_of_source_id": existing_src, "skipped_pages": n_pages},
                    diagnostics=[
                        {
                            "code": "exact_duplicate_checksum",
                            "source_id": source.source_id,
                            "duplicate_of_source_id": existing_src,
                            "sha256_checksum": checksum,
                        }
                    ],
                    processed_at=now_iso,
                )
            seen_checksums.setdefault(checksum, source.source_id)

        raw_pages = sorted(staged_payload.get("pages", []), key=lambda pg: int(pg["page_number"]))
        staged_lines: list[list[str]] = []
        raw_char_counts = []
        raw_tables_by_page = {}
        for pg in raw_pages:
            txt = _clean_pdf_text(str(pg.get("text", "")))
            raw_char_counts.append(int(pg.get("char_count", len(txt))))
            staged_lines.append([ln.strip() for ln in txt.splitlines() if ln.strip()])
            raw_tables_by_page[int(pg["page_number"])] = pg.get("tables", [])

        cleaned_lines, removed_lines = _strip_margin_lines_staged_fallback(staged_lines)
        pages, summary = _assemble_processed_pages(
            source.source_id,
            raw_char_counts,
            cleaned_lines,
            removed_lines,
            raw_tables_by_page,
        )
        status = _determine_document_status(pages)
        diagnostics = [
            {
                "code": "staged_json_fallback",
                "source_id": source.source_id,
                "staged_path": str(staged_path),
            }
        ]
        return ProcessedDocument(
            source_id=source.source_id,
            industry_id=source.industry_id,
            company_id=company_id,
            company_name=company_name,
            period_id=source.period_id,
            source_type=source.source_type,
            publisher=source.publisher,
            title=source.title,
            document_url=source.document_url,
            publication_date=pub_date,
            local_path=staged_payload.get("pdf_path"),
            sha256_checksum=checksum,
            file_size_bytes=staged_path.stat().st_size,
            page_count=len(pages),
            extraction_status=status,
            pages=pages,
            quality_summary=summary,
            diagnostics=diagnostics,
            processed_at=now_iso,
        )

    return _make_inaccessible_doc(
        source,
        company_id=company_id,
        company_name=company_name,
        code="pdf_missing",
        reason=(
            f"Raw PDF missing at '{raw_path}' and no staged JSON found."
            if raw_path is not None
            else "No local_relative_path or staged JSON available."
        ),
        local_path=str(raw_path) if raw_path is not None else None,
    )


def _compute_source_fingerprints(
    sources: Sequence[SourceSpec],
    raw_root: Path,
    staging_root: Path | None,
) -> dict[str, str]:
    """Build deterministic input fingerprints for cache reuse verification."""
    fingerprints: dict[str, str] = {}
    for src in sources:
        if src.expected_status == "not_published":
            fingerprints[src.source_id] = f"not_published:{src.expected_status}"
            continue
        raw_path = (raw_root / src.local_relative_path) if src.local_relative_path else None
        if raw_path is not None and raw_path.exists():
            if is_valid_pdf(raw_path):
                fingerprints[src.source_id] = f"pdf:{compute_sha256(raw_path)}"
            else:
                fingerprints[src.source_id] = f"invalid:{raw_path.stat().st_size}"
            continue
        staged_path = _find_staged_json_path(src, staging_root)
        if staged_path is not None:
            fingerprints[src.source_id] = f"staged:{compute_sha256(staged_path)}"
            continue
        fingerprints[src.source_id] = f"missing:{src.expected_status}"
    return fingerprints


def _annotate_near_duplicates(documents: Sequence[ProcessedDocument]) -> None:
    """Record explicit `near_duplicate_notes` when multiple filings cover `(company_id, period_id)`."""
    by_group: dict[tuple[str, str], list[ProcessedDocument]] = defaultdict(list)
    for doc in documents:
        if doc.extraction_status != "duplicate":
            by_group[(doc.company_id, doc.period_id)].append(doc)

    for (company_id, period_id), group in by_group.items():
        if len(group) < 2:
            continue
        for doc in group:
            siblings = [other for other in group if other.source_id != doc.source_id]
            doc.near_duplicate_notes = [
                (
                    f"Co-filing for ({company_id}, {period_id}) alongside "
                    f"'{sib.source_id}' ({sib.source_type}, status={sib.extraction_status})."
                )
                for sib in siblings
            ]


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def load_processed_documents(
    processed_dir: str | Path,
    *,
    industry_id: str = "telecom",
) -> list[ProcessedDocument]:
    """Load persisted `ProcessedDocument` records from `<processed_dir>/<industry_id>/processed_documents.json`."""
    target = Path(processed_dir) / industry_id / "processed_documents.json"
    if not target.exists():
        raise FileNotFoundError(f"Processed documents artifact not found: {target}")
    raw = json.loads(target.read_text(encoding="utf-8"))
    items = raw["documents"] if isinstance(raw, dict) else raw
    return [ProcessedDocument.model_validate(item) for item in items]


def _build_processing_report(
    industry_id: str,
    documents: Sequence[ProcessedDocument],
) -> DocumentProcessingReport:
    """Aggregate corpus-level extraction, quality, table, and boilerplate statistics."""
    pages_by_quality: Counter[str] = Counter()
    extracted_count = 0
    inaccessible_count = 0
    duplicate_count = 0
    total_pages = 0
    tables_preserved = 0
    headers_footers_stripped = 0
    inaccessible_ids: list[str] = []
    noisy_ids: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    for doc in documents:
        if doc.extraction_status in ("extracted", "partial_quality_issues"):
            extracted_count += 1
        elif doc.extraction_status == "inaccessible":
            inaccessible_count += 1
            inaccessible_ids.append(doc.source_id)
        elif doc.extraction_status == "duplicate":
            duplicate_count += 1

        if doc.extraction_status == "partial_quality_issues" or any(
            p.quality_status == "ocr_noisy" for p in doc.pages
        ):
            noisy_ids.append(doc.source_id)

        total_pages += len(doc.pages)
        for page in doc.pages:
            pages_by_quality[page.quality_status] += 1
            tables_preserved += len(page.tables)
            headers_footers_stripped += len(page.removed_headers_footers)

        for diag in doc.diagnostics:
            diagnostics.append(diag)

    return DocumentProcessingReport(
        industry_id=industry_id,
        total_manifest_sources=len(documents),
        extracted_documents=extracted_count,
        inaccessible_documents=inaccessible_count,
        duplicate_documents=duplicate_count,
        total_pages=total_pages,
        pages_by_quality=dict(sorted(pages_by_quality.items())),
        tables_preserved=tables_preserved,
        headers_footers_stripped=headers_footers_stripped,
        inaccessible_source_ids=inaccessible_ids,
        noisy_source_ids=noisy_ids,
        diagnostics=diagnostics,
    )


def process_corpus(
    *,
    industry_id: str = "telecom",
    sources: Sequence[SourceSpec] | None = None,
    raw_dir: str | Path = Path("data/raw"),
    staging_dir: str | Path | None = Path("data/staging"),
    processed_dir: str | Path | None = Path("data/rag/processed"),
    force: bool = False,
) -> tuple[list[ProcessedDocument], DocumentProcessingReport]:
    """Process all manifest sources for `industry_id`, reusing checksum-verified output when valid."""
    raw_root = Path(raw_dir)
    staging_root = Path(staging_dir) if staging_dir is not None else None
    processed_root = Path(processed_dir) if processed_dir is not None else None

    company_name_map: dict[str, str] = {}
    try:
        adapter = get_adapter(industry_id)
        company_name_map = {c.company_id: c.company_name for c in adapter.get_companies()}
        if sources is not None:
            resolved_sources = list(sources)
        else:
            # Skip non-PDF structured feeds (e.g., XBRL XML, RBI XLSX) during PDF document indexing
            resolved_sources = [
                s
                for s in adapter.get_sources()
                if not s.local_relative_path
                or Path(s.local_relative_path).suffix.lower() in {"", ".pdf"}
            ]
    except ValueError:
        if sources is None:
            raise
        resolved_sources = list(sources)

    fingerprints = _compute_source_fingerprints(resolved_sources, raw_root, staging_root)

    if processed_root is not None and not force:
        docs_path = processed_root / industry_id / "processed_documents.json"
        report_path = processed_root / industry_id / "processing_report.json"
        if docs_path.exists() and report_path.exists():
            try:
                cached_payload = json.loads(docs_path.read_text(encoding="utf-8"))
                if (
                    isinstance(cached_payload, dict)
                    and cached_payload.get("schema_version") == RAG_SCHEMA_VERSION
                    and cached_payload.get("processor_version") == DOCUMENT_PROCESSOR_VERSION
                    and cached_payload.get("source_fingerprints") == fingerprints
                ):
                    cached_docs = [
                        ProcessedDocument.model_validate(item)
                        for item in cached_payload.get("documents", [])
                    ]
                    cached_report = DocumentProcessingReport.model_validate_json(
                        report_path.read_text(encoding="utf-8")
                    )
                    logger.info(
                        "Reused %s cached processed documents for industry '%s'.",
                        len(cached_docs),
                        industry_id,
                    )
                    return cached_docs, cached_report
            except Exception as exc:
                logger.debug("Rebuilding processed corpus due to cache mismatch: %s", exc)

    seen_checksums: dict[str, str] = {}
    documents = [
        process_source_document(
            source,
            raw_dir=raw_root,
            staging_dir=staging_root,
            company_name_map=company_name_map,
            seen_checksums=seen_checksums,
        )
        for source in resolved_sources
    ]
    _annotate_near_duplicates(documents)
    report = _build_processing_report(industry_id, documents)

    if processed_root is not None:
        out_dir = processed_root / industry_id
        docs_payload = {
            "schema_version": RAG_SCHEMA_VERSION,
            "processor_version": DOCUMENT_PROCESSOR_VERSION,
            "industry_id": industry_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_fingerprints": fingerprints,
            "documents": [doc.model_dump(mode="json") for doc in documents],
        }
        _write_json_atomic(out_dir / "processed_documents.json", docs_payload)
        _write_json_atomic(
            out_dir / "processing_report.json",
            report.model_dump(mode="json"),
        )

    return documents, report


__all__ = [
    "DOCUMENT_PROCESSOR_VERSION",
    "load_processed_documents",
    "process_corpus",
    "process_source_document",
    "score_page_quality",
]
