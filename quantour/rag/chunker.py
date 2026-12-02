"""Structure-aware, token-bounded chunking pipeline for Quantour Phase 6 RAG.

Implements Requirement R3:
- Cache-aware HuggingFace tokenizer (`BAAI/bge-small-en-v1.5`, `local_files_only=True`)
  with zero network blocking and calibrated BPE-approx heuristic fallback.
- Table-preserving chunking: `ExtractedTable` records stay intact as `table`
  chunks, splitting only along data-row boundaries while repeating caption,
  units, periods, and header rows on every sub-chunk.
- Paragraph/sentence-aware sliding windows (`target_tokens=480`, `max_tokens=600`,
  `overlap_tokens=80`, `min_tokens=90`) with deterministic `content_hash`,
  `chunk_id`, `retrieval_text`, and rigorous `reporting_scope` classification.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import logging
import re
from typing import Any, Sequence

from quantour.rag.schemas import (
    ChunkDiffSummary,
    ChunkType,
    ChunkerConfig,
    DocumentChunk,
    ExtractedTable,
    ProcessedDocument,
    ProcessedPage,
    ScopeConfidence,
)

logger = logging.getLogger(__name__)

# Heuristic sub-token matcher: splits words/numbers/symbols and breaks extra-long
# alphanumeric strings into ~4-5 char BPE-like pieces for accurate token counts.
_HEURISTIC_RAW_RE = re.compile(r"[A-Za-z]+|\d+(?:[.,]\d+)*|[^\w\s]", re.UNICODE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9•(“\"\[])")

_DISCLAIMER_RE = re.compile(
    r"(?:safe\s+harbor|forward[- ]looking\s+statements?|no\s+warranty,\s+representation|"
    r"cautionary\s+(?:statement|note)|does\s+not\s+constitute\s+an\s+offer\s+of\s+securities|"
    r"actual\s+results\s+(?:may|could)\s+(?:vary|differ)\s+materially)",
    re.IGNORECASE,
)
_OUTLOOK_RE = re.compile(
    r"\b(?:guidance|outlook|going\s+forward|is\s+expected\s+to|expects?\s+to|"
    r"on\s+track\s+to|target(?:ed|ing)?|plan\s+to\s+(?:launch|roll\s*out|deploy)|"
    r"will\s+continue\s+to|forward[- ]looking)\b",
    re.IGNORECASE,
)
_NON_COMMENTARY_SECTION_RE = re.compile(
    r"(?:table\s+of\s+contents|glossary|key\s+accounting\s+policies|"
    r"independent\s+auditor|safe\s+harbor|disclaimer|forward[- ]looking\s+statement|"
    r"corporate\s+structure|stock\s+market\s+highlights)",
    re.IGNORECASE,
)
_COMMENTARY_SIGNAL_RE = re.compile(
    r"\b(?:yoy|y-o-y|qoq|q-o-q|arpu|ebitda|capex|subscriber|5g|broadband|"
    r"tariff|margin|revenue\s+growth|free\s+cash\s+flow|management|highlights|"
    r"commentary|strategy|network\s+expansion|monetization)\b",
    re.IGNORECASE,
)

_RIL_CONGLOMERATE_NON_TELECOM_RE = re.compile(
    r"\b(?:oil\s+to\s+chemicals|o2c|oil\s+and\s+gas|oil\s*&\s*gas|kg\s*d6|"
    r"reliance\s+retail|retail\s+ventures|rrvl|jiomart|ajio|smart\s+bazaar|resq|"
    r"petrochemicals?|refining\s+margin|new\s+energy|giga-?factories|"
    r"jiostar|viacom18|notes\s+to\s+segment\s+information|unallocated)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TokenizerBackend:
    """Resolved tokenizer facade supporting HuggingFace fast offsets or heuristic fallback."""

    mode: str
    model_id: str
    hf_tokenizer: Any | None = None

    def tokenize_with_offsets(self, text: str) -> list[tuple[str, int, int]]:
        """Return `(token_text, start_char, end_char)` spans covering `text`."""
        if not text:
            return []

        if self.hf_tokenizer is not None:
            tokens_out: list[tuple[str, int, int]] = []
            # Split huge text on whitespace chunks <= 1500 chars to avoid HF max_length warnings
            cursor = 0
            text_len = len(text)
            while cursor < text_len:
                end = min(text_len, cursor + 1500)
                if end < text_len:
                    ws = text.rfind(" ", cursor, end)
                    if ws > cursor:
                        end = ws + 1
                piece = text[cursor:end]
                encoded = self.hf_tokenizer(
                    piece,
                    return_offsets_mapping=True,
                    add_special_tokens=False,
                    truncation=False,
                    verbose=False,
                )
                offsets = encoded.get("offset_mapping", [])
                for s_off, e_off in offsets:
                    if e_off > s_off:
                        abs_s = cursor + int(s_off)
                        abs_e = cursor + int(e_off)
                        tokens_out.append((text[abs_s:abs_e], abs_s, abs_e))
                cursor = end
            if tokens_out:
                return tokens_out

        return _heuristic_tokenize_with_offsets(text)

    def count_tokens(self, text: str) -> int:
        if not text or not text.strip():
            return 0
        return len(self.tokenize_with_offsets(text))


def _heuristic_tokenize_with_offsets(text: str) -> list[tuple[str, int, int]]:
    """Calibrated BPE-approximating tokenizer producing exact character spans."""
    tokens: list[tuple[str, int, int]] = []
    for match in _HEURISTIC_RAW_RE.finditer(text):
        start, end = match.span()
        tok = match.group(0)
        length = end - start
        if length <= 7:
            tokens.append((tok, start, end))
        else:
            # Break long words/numbers into ~4-5 char BPE-like segments with exact spans
            step = 5 if tok.isalpha() else 4
            for sub_start in range(start, end, step):
                sub_end = min(end, sub_start + step)
                tokens.append((text[sub_start:sub_end], sub_start, sub_end))
    return tokens


@lru_cache(maxsize=8)
def _load_local_hf_tokenizer(model_id: str) -> Any | None:
    """Attempt offline-only HuggingFace tokenizer loading; never triggers network calls."""
    try:
        from transformers import AutoTokenizer  # type: ignore

        return AutoTokenizer.from_pretrained(model_id, local_files_only=True)
    except Exception as exc:
        logger.debug(
            "Local HF tokenizer '%s' unavailable offline (%s); using heuristic tokenizer.",
            model_id,
            exc,
        )
        return None


def get_tokenizer(
    *,
    mode: str = "auto",
    model_id: str = "BAAI/bge-small-en-v1.5",
) -> TokenizerBackend:
    """Resolve `TokenizerBackend` without network blocking."""
    normalized = mode.strip().lower()
    if normalized == "heuristic":
        return TokenizerBackend(mode="heuristic", model_id=model_id, hf_tokenizer=None)
    if normalized in ("auto", "hf"):
        hf_tok = _load_local_hf_tokenizer(model_id)
        if hf_tok is not None:
            return TokenizerBackend(mode="hf", model_id=model_id, hf_tokenizer=hf_tok)
        return TokenizerBackend(mode="heuristic", model_id=model_id, hf_tokenizer=None)
    raise ValueError(f"Unsupported tokenizer mode '{mode}'. Expected 'auto', 'hf', or 'heuristic'.")


def tokenize_with_offsets(
    text: str,
    *,
    mode: str = "auto",
    model_id: str = "BAAI/bge-small-en-v1.5",
) -> list[tuple[str, int, int]]:
    """Tokenize `text` into `(token_str, start_char, end_char)` spans."""
    return get_tokenizer(mode=mode, model_id=model_id).tokenize_with_offsets(text)


def count_tokens(
    text: str,
    *,
    mode: str = "auto",
    model_id: str = "BAAI/bge-small-en-v1.5",
) -> int:
    """Count tokens using cached local HF tokenizer or calibrated heuristic fallback."""
    return get_tokenizer(mode=mode, model_id=model_id).count_tokens(text)


def infer_chunk_reporting_scope(
    text: str,
    section_heading: str,
    doc: ProcessedDocument,
) -> tuple[str, ScopeConfidence]:
    """Classify reporting scope strictly, returning `unknown` when ambiguous or non-matching."""
    heading_low = section_heading.lower()
    text_low = text.lower()
    combined = f"{heading_low}\n{text_low}"

    # Pure boilerplate/governance/index chunks carry no operational reporting scope
    if _NON_COMMENTARY_SECTION_RE.search(heading_low) or _DISCLAIMER_RE.search(text_low[:400]):
        return "unknown", "unknown"

    company_id = (doc.company_id or "").lower()
    source_type = (doc.source_type or "").lower()
    industry_id = (doc.industry_id or "").lower()

    if industry_id == "banking":
        if company_id in ("industry_regulator", "rbi") or source_type in (
            "regulator_report",
            "regulator_press_release",
        ):
            return "rbi_macro_system", "explicit"
        if company_id in ("hdfc", "icici", "axis"):
            if "consolidated" in heading_low and "standalone" not in heading_low:
                return f"{company_id}_consolidated", "explicit"
            if "standalone" in heading_low:
                return f"{company_id}_standalone", "explicit"
            if "consolidated" in text_low[:400] and "standalone" not in text_low[:400]:
                return f"{company_id}_consolidated", "inferred"
            return f"{company_id}_standalone", ("explicit" if "standalone" in text_low[:400] else "inferred")
        return "unknown", "unknown"

    # TRAI regulatory disclosures
    if company_id in ("industry_regulator", "trai") or source_type in (
        "regulator_report",
        "regulator_press_release",
    ):
        if any(kw in combined for kw in ("cable tv", "pay tv", "fm radio", "dth operator", "broadcasting")):
            return "unknown", "unknown"
        if any(kw in combined for kw in ("gross revenue", "adjusted gross revenue", "agr", "license fee")):
            return "trai_access_gross_revenue", "explicit"
        if "arpu" in combined and any(kw in combined for kw in ("wireless", "revenue and usage", "chapter 2")):
            return "trai_wireless_arpu", "explicit"
        if any(
            kw in combined
            for kw in (
                "wireless",
                "subscriber",
                "market share",
                "fwa",
                "m2m",
                "vlr",
                "broadband",
                "snapshot",
                "tele-density",
            )
        ):
            is_explicit = any(
                kw in combined for kw in ("wireless", "mobile", "fwa", "broadband", "subscriber")
            )
            return "trai_wireless_total", ("explicit" if is_explicit else "inferred")
        return "unknown", "unknown"

    # Reliance Jio / RIL multi-segment filings
    if company_id == "jio":
        if _RIL_CONGLOMERATE_NON_TELECOM_RE.search(combined):
            return "unknown", "unknown"
        if "rjil" in combined or "reliance jio infocomm" in combined:
            return "rjil_standalone", "explicit"
        if any(
            kw in combined
            for kw in (
                "jio platforms",
                "consolidated jio platforms",
                "\"jpl\"",
                "(jpl)",
                " jpl ",
                "digital services",
            )
        ):
            return "digital_services_jpl", "explicit"
        is_jpl_only_doc = (
            "jio_presentation" in doc.source_id.lower()
            or doc.publisher.strip().lower() == "jio platforms limited"
        )
        if is_jpl_only_doc and any(
            kw in combined
            for kw in ("arpu", "subscriber", "customer base", "5g", "airfiber", "ubr", "ebitda", "revenue")
        ):
            return "digital_services_jpl", "inferred"
        return "unknown", "unknown"

    # Bharti Airtel multi-geography / multi-segment IR packs
    if company_id == "airtel":
        if any(kw in heading_low for kw in ("africa", "5.3 africa")) or (
            "airtel africa" in text_low and "india" not in heading_low
        ):
            return "airtel_africa", "explicit"
        if "homes services" in heading_low or ("homes" in heading_low and "mobile" not in heading_low):
            return "homes_services", "explicit"
        if "digital tv" in heading_low or "dth" in heading_low:
            return "digital_tv", "explicit"
        if "airtel business" in heading_low or "enterprise" in heading_low:
            return "airtel_business", "explicit"
        if any(kw in heading_low for kw in ("mobile services", "india mobile", "mobile - india")):
            return "india_mobile", "explicit"
        if "consolidated" in heading_low or "performance at a glance" in heading_low:
            if "india sa" in text_low[:250] and "africa" not in text_low[:400]:
                return "consolidated_india", "explicit"
            return "consolidated_group", "explicit"
        if "india sa" in combined or re.search(r"\b(?:5\.2\s+)?india\b", heading_low):
            if any(kw in text_low for kw in ("smartphone", "mobile services", "4g/5g", "arpu")):
                return "india_mobile", "inferred"
            return "consolidated_india", "explicit"
        if any(kw in text_low for kw in ("india mobile", "mobile services", "smartphone customer base")):
            return "india_mobile", "inferred"
        return "unknown", "unknown"

    # Vodafone Idea (India-only operations; distinguish pre-Ind AS 116 cash vs Ind AS consolidated)
    if company_id == "vi":
        if any(
            kw in combined
            for kw in ("outcome of board meeting", "dear sirs", "independent auditor", "corporate structure")
        ):
            return "unknown", "unknown"
        if "pre-ind as 116" in combined or "excluding ind as 116" in combined:
            if "cash ebitda" in combined and "revenue from operations" not in text_low:
                return "cash_ebitda_pre_indas116", "explicit"
        if any(
            kw in combined
            for kw in (
                "consolidated",
                "financial highlights",
                "key highlights",
                "mobility kpis",
                "operating parameters",
                "management discussion",
                "profit and loss",
                "balance sheet",
                "arpu",
                "subscriber",
                "revenue from operations",
                "ebitda",
            )
        ):
            is_explicit = any(
                kw in combined for kw in ("consolidated", "mobility", "financial highlights", "profit and loss")
            )
            return "consolidated_india", ("explicit" if is_explicit else "inferred")
        return "unknown", "unknown"

    return "unknown", "unknown"


def _build_table_preamble(table: ExtractedTable) -> list[str]:
    """Create contextual header lines (caption, units, periods) repeated on every table chunk."""
    lines: list[str] = []
    if table.caption:
        lines.append(f"Table: {table.caption}")
    meta_parts: list[str] = []
    if table.units_hint:
        meta_parts.append(f"Units: {table.units_hint}")
    if table.periods_hint:
        meta_parts.append(f"Periods: {', '.join(table.periods_hint)}")
    if meta_parts:
        lines.append(" | ".join(meta_parts))
    return lines


def _format_pipe_row(cells: Sequence[str]) -> str:
    escaped = [" ".join(str(c).split()).replace("|", "\\|") for c in cells]
    return "| " + " | ".join(escaped) + " |"


def _chunk_extracted_table(
    table: ExtractedTable,
    *,
    max_tokens: int,
    tokenizer: TokenizerBackend,
) -> list[str]:
    """Split an `ExtractedTable` ONLY along data-row boundaries, preserving headers/units."""
    preamble = _build_table_preamble(table)
    hdr_row = _format_pipe_row(table.headers)
    sep_row = "| " + " | ".join("---" for _ in table.headers) + " |"
    fixed_prefix = "\n".join([*preamble, hdr_row, sep_row])

    data_lines = [_format_pipe_row(row) for row in table.rows]
    if not data_lines:
        return [fixed_prefix]

    full_table_text = "\n".join([fixed_prefix, *data_lines])
    if tokenizer.count_tokens(full_table_text) <= max_tokens:
        return [full_table_text]

    prefix_tokens = tokenizer.count_tokens(fixed_prefix)
    chunks: list[str] = []
    current_rows: list[str] = []
    running_tokens = prefix_tokens

    for row_line in data_lines:
        row_tokens = tokenizer.count_tokens("\n" + row_line)
        if current_rows and (running_tokens + row_tokens > max_tokens):
            chunks.append("\n".join([fixed_prefix, *current_rows]))
            current_rows = [row_line]
            running_tokens = prefix_tokens + row_tokens
        else:
            current_rows.append(row_line)
            running_tokens += row_tokens

    if current_rows:
        chunks.append("\n".join([fixed_prefix, *current_rows]))

    return chunks


def _filter_narrative_against_tables(
    cleaned_text: str,
    tables: Sequence[ExtractedTable],
) -> str:
    """Remove raw table-row text echoes when `ExtractedTable` chunks already capture them."""
    if not tables or not cleaned_text.strip():
        return cleaned_text

    row_signatures: set[str] = set()
    cell_tokens_by_table: set[str] = set()
    for tab in tables:
        for seq in [tab.headers, *tab.rows]:
            non_empty = [" ".join(c.split()).lower() for c in seq if c and c.strip()]
            if len(non_empty) >= 2:
                row_signatures.add(" ".join(non_empty))
            for cell in non_empty:
                if len(cell) >= 2:
                    cell_tokens_by_table.add(cell)

    kept_lines: list[str] = []
    for raw_line in cleaned_text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            kept_lines.append("")
            continue
        low = line.lower()

        # Always keep prose bullets, explicit footnotes, and substantive sentences
        if low.startswith(("•", "-", "*", "note:", "notes", "source:")):
            kept_lines.append(line)
            continue

        is_table_echo = False
        if low in row_signatures or low in cell_tokens_by_table:
            is_table_echo = True
        elif len(line.split()) <= 16:
            # Check if every multi-char fragment in line comes directly from table cells/numbers
            words = line.split()
            matched_cells = sum(
                1
                for tok in words
                if tok.lower() in cell_tokens_by_table
                or re.fullmatch(r"[\(\)\-+₹$.,%\d/]+", tok)
            )
            if len(words) >= 2 and matched_cells >= len(words) * 0.85 and not line.endswith("."):
                is_table_echo = True

        if not is_table_echo:
            kept_lines.append(line)

    result = "\n".join(kept_lines).strip()
    # Collapse excessive blank lines
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result


def _split_into_atomic_units(
    text: str,
    *,
    max_tokens: int,
    tokenizer: TokenizerBackend,
) -> list[str]:
    """Split text into paragraph/sentence units, bounded below `max_tokens`."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) == 1 and "\n" in paragraphs[0]:
        # Treat distinct bullets / heading lines cleanly, while joining soft-wrapped prose lines
        rebuilt: list[str] = []
        buf: list[str] = []
        for ln in paragraphs[0].splitlines():
            s = ln.strip()
            if not s:
                if buf:
                    rebuilt.append(" ".join(buf))
                    buf = []
                continue
            is_break = s.startswith(("•", "-", "*")) or (buf and buf[-1].endswith((".", ":", ";")))
            if is_break and buf:
                rebuilt.append(" ".join(buf))
                buf = [s]
            else:
                buf.append(s)
        if buf:
            rebuilt.append(" ".join(buf))
        paragraphs = rebuilt

    units: list[str] = []
    for para in paragraphs:
        para_clean = " ".join(para.split())
        if not para_clean:
            continue
        if tokenizer.count_tokens(para_clean) <= max_tokens:
            # Still split into sentences if paragraph exceeds ~target size so overlap works smoothly
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para_clean) if s.strip()]
            if len(sentences) > 1:
                for sent in sentences:
                    if tokenizer.count_tokens(sent) <= max_tokens:
                        units.append(sent)
                    else:
                        units.extend(_slice_long_unit_by_tokens(sent, max_tokens, tokenizer))
            else:
                units.append(para_clean)
        else:
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para_clean) if s.strip()]
            for sent in sentences:
                if tokenizer.count_tokens(sent) <= max_tokens:
                    units.append(sent)
                else:
                    units.extend(_slice_long_unit_by_tokens(sent, max_tokens, tokenizer))
    return units


def _slice_long_unit_by_tokens(
    text: str,
    max_tokens: int,
    tokenizer: TokenizerBackend,
    overlap_tokens: int = 40,
) -> list[str]:
    """Fallback token-offset slicing when a single sentence exceeds `max_tokens`."""
    spans = tokenizer.tokenize_with_offsets(text)
    if len(spans) <= max_tokens:
        return [text]
    slices: list[str] = []
    step = max(1, max_tokens - min(overlap_tokens, max_tokens // 3))
    idx = 0
    while idx < len(spans):
        end_idx = min(len(spans), idx + max_tokens)
        char_start = spans[idx][1]
        char_end = spans[end_idx - 1][2]
        frag = text[char_start:char_end].strip()
        if frag:
            slices.append(frag)
        if end_idx >= len(spans):
            break
        idx += step
    return slices


def _window_units(
    units: Sequence[str],
    *,
    config: ChunkerConfig,
    tokenizer: TokenizerBackend,
) -> list[str]:
    """Pack atomic units into overlapping windows bounded by `target_tokens` and `max_tokens`."""
    if not units:
        return []

    unit_tokens = [max(1, tokenizer.count_tokens(u)) for u in units]
    windows: list[str] = []
    start = 0
    n = len(units)

    while start < n:
        cur_indices: list[int] = []
        cur_tok = 0
        idx = start

        while idx < n:
            u_tok = unit_tokens[idx]
            projected = cur_tok + u_tok + (1 if cur_indices else 0)
            if cur_indices and projected > config.max_tokens:
                break
            if cur_indices and cur_tok >= config.target_tokens and projected > config.target_tokens:
                break
            cur_indices.append(idx)
            cur_tok = projected
            idx += 1
            if cur_tok >= config.target_tokens:
                break

        if not cur_indices:
            cur_indices = [start]
            idx = start + 1

        windows.append(" ".join(units[i] for i in cur_indices).strip())
        if idx >= n:
            break

        # Step backward from `idx` to build ~overlap_tokens overlap while advancing >= 1 unit
        if config.overlap_tokens > 0:
            ov_tokens = 0
            new_start = idx
            while new_start - 1 > start:
                cand_tok = unit_tokens[new_start - 1]
                if ov_tokens + cand_tok > config.overlap_tokens and ov_tokens > 0:
                    break
                ov_tokens += cand_tok
                new_start -= 1
                if ov_tokens >= config.overlap_tokens:
                    break
            start = max(start + 1, new_start)
        else:
            start = idx

    # Merge trailing tiny fragment into the preceding window if safe
    if len(windows) >= 2 and tokenizer.count_tokens(windows[-1]) < config.min_tokens:
        merged = f"{windows[-2]} {windows[-1]}".strip()
        if tokenizer.count_tokens(merged) <= config.max_tokens:
            windows[-2] = merged
            windows.pop()

    return [w for w in windows if w]


def _classify_narrative_chunk_semantics(
    text: str,
    page: ProcessedPage,
) -> tuple[ChunkType, bool, bool]:
    """Determine `(chunk_type, contains_forward_looking, is_management_commentary)`."""
    is_disclaimer = page.is_forward_looking_page or bool(_DISCLAIMER_RE.search(text))
    if is_disclaimer:
        return "disclaimer_forward_looking", True, False

    has_tabular_lines = (
        sum(
            1
            for ln in text.splitlines()
            if len(re.findall(r"\b\d[\d,]*\.?\d*%?\b", ln)) >= 3
        )
        >= 4
    )
    chunk_type: ChunkType = "mixed" if (has_tabular_lines and not page.tables) else "narrative"
    contains_fwd = bool(_OUTLOOK_RE.search(text))

    is_mgmt = False
    if not _NON_COMMENTARY_SECTION_RE.search(page.section_heading):
        if page.has_management_commentary:
            is_mgmt = True
        elif len(_COMMENTARY_SIGNAL_RE.findall(text)) >= 2:
            is_mgmt = True

    return chunk_type, contains_fwd, is_mgmt


@dataclass
class _DraftChunk:
    """Mutable pre-hash chunk representation allowing safe cross-page fragment merging."""

    page_numbers: list[int]
    section_heading: str
    chunk_type: ChunkType
    quality_status: str
    contains_forward_looking: bool
    is_management_commentary: bool
    text: str
    token_count: int


def _compute_content_hash(
    doc: ProcessedDocument,
    page_start: int,
    page_end: int,
    section_heading: str,
    reporting_scope: str,
    chunk_type: ChunkType,
    text: str,
) -> str:
    canonical = "|".join(
        [
            doc.source_id,
            doc.industry_id,
            doc.company_id,
            doc.period_id,
            str(page_start),
            str(page_end),
            section_heading,
            reporting_scope,
            chunk_type,
            text,
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _format_retrieval_text(
    *,
    company_name: str,
    period_id: str,
    source_type: str,
    scope: str,
    section: str,
    page_start: int,
    page_end: int,
    text: str,
) -> str:
    page_range = str(page_start) if page_start == page_end else f"{page_start}-{page_end}"
    header = (
        f"[{company_name} | Period: {period_id} | Doc: {source_type} | "
        f"Scope: {scope} | Section: {section} | p.{page_range}]"
    )
    return f"{header}\n{text}"


def chunk_document(
    doc: ProcessedDocument,
    *,
    config: ChunkerConfig | None = None,
    company_name: str | None = None,
) -> list[DocumentChunk]:
    """Chunk a `ProcessedDocument` into deterministic, metadata-rich `DocumentChunk` records."""
    if doc.extraction_status in ("inaccessible", "duplicate", "failed") or not doc.pages:
        return []

    cfg = config or ChunkerConfig()
    tokenizer = get_tokenizer(mode=cfg.tokenizer_mode, model_id=cfg.tokenizer_model_id)
    resolved_company = company_name or doc.company_name
    drafts: list[_DraftChunk] = []

    for page in doc.pages:
        if page.quality_status == "inaccessible":
            continue
        if page.quality_status == "empty" and not cfg.include_empty_pages:
            continue
        if page.quality_status == "ocr_noisy" and not cfg.include_ocr_noisy_chunks:
            continue

        # 1. Emit structure-preserving table chunks first
        if cfg.chunk_tables_separately and page.tables:
            for table in page.tables:
                for table_text in _chunk_extracted_table(
                    table, max_tokens=cfg.max_tokens, tokenizer=tokenizer
                ):
                    tok_cnt = max(1, tokenizer.count_tokens(table_text))
                    drafts.append(
                        _DraftChunk(
                            page_numbers=[page.page_number],
                            section_heading=page.section_heading,
                            chunk_type="table",
                            quality_status=page.quality_status,
                            contains_forward_looking=page.is_forward_looking_page,
                            is_management_commentary=False,
                            text=table_text,
                            token_count=tok_cnt,
                        )
                    )

        # 2. Prepare remaining narrative text on the page
        has_emitted_tables = bool(cfg.chunk_tables_separately and page.tables)
        narrative_source = (
            _filter_narrative_against_tables(page.cleaned_text, page.tables)
            if has_emitted_tables
            else page.cleaned_text.strip()
        )
        narrative_flat = " ".join(narrative_source.split())
        if not narrative_source or len(narrative_flat) < 15:
            continue
        if (
            has_emitted_tables
            and tokenizer.count_tokens(narrative_flat) < 40
            and not re.search(r"(?:note:|notes:|^\s*•|\b\w+(?:\s+\w+){8,}\.)", narrative_flat, re.IGNORECASE)
        ):
            continue

        units = _split_into_atomic_units(
            narrative_source, max_tokens=cfg.max_tokens, tokenizer=tokenizer
        )
        windows = _window_units(units, config=cfg, tokenizer=tokenizer)

        for win_text in windows:
            tok_cnt = max(1, tokenizer.count_tokens(win_text))
            ctype, is_fwd, is_mgmt = _classify_narrative_chunk_semantics(win_text, page)

            # Safe cross-page trailing merge for tiny fragments in the same section & quality tier
            if (
                drafts
                and tok_cnt < cfg.min_tokens
                and ctype != "table"
                and drafts[-1].chunk_type == ctype
                and drafts[-1].section_heading == page.section_heading
                and drafts[-1].quality_status == page.quality_status
                and drafts[-1].page_numbers[-1] in (page.page_number, page.page_number - 1)
            ):
                candidate = f"{drafts[-1].text}\n{win_text}".strip()
                cand_tok = tokenizer.count_tokens(candidate)
                if cand_tok <= cfg.max_tokens:
                    drafts[-1].text = candidate
                    drafts[-1].token_count = cand_tok
                    drafts[-1].contains_forward_looking = drafts[-1].contains_forward_looking or is_fwd
                    drafts[-1].is_management_commentary = drafts[-1].is_management_commentary or is_mgmt
                    if page.page_number not in drafts[-1].page_numbers:
                        drafts[-1].page_numbers.append(page.page_number)
                    continue

            drafts.append(
                _DraftChunk(
                    page_numbers=[page.page_number],
                    section_heading=page.section_heading,
                    chunk_type=ctype,
                    quality_status=page.quality_status,
                    contains_forward_looking=is_fwd,
                    is_management_commentary=is_mgmt,
                    text=win_text,
                    token_count=tok_cnt,
                )
            )

    chunks: list[DocumentChunk] = []
    for idx, draft in enumerate(drafts):
        page_nums = sorted(set(draft.page_numbers))
        page_start = page_nums[0]
        page_end = page_nums[-1]
        scope, scope_conf = infer_chunk_reporting_scope(
            draft.text, draft.section_heading, doc
        )
        content_hash = _compute_content_hash(
            doc,
            page_start,
            page_end,
            draft.section_heading,
            scope,
            draft.chunk_type,
            draft.text,
        )
        chunk_id = f"chk_{doc.source_id}_{page_start}_{idx}_{content_hash[:8]}"
        retrieval_text = _format_retrieval_text(
            company_name=resolved_company,
            period_id=doc.period_id,
            source_type=doc.source_type,
            scope=scope,
            section=draft.section_heading,
            page_start=page_start,
            page_end=page_end,
            text=draft.text,
        )
        chunks.append(
            DocumentChunk(
                chunk_id=chunk_id,
                source_id=doc.source_id,
                industry_id=doc.industry_id,
                company_id=doc.company_id,
                company_name=resolved_company,
                document_title=doc.title,
                document_url=doc.document_url,
                publisher=doc.publisher,
                page_numbers=page_nums,
                page_start=page_start,
                page_end=page_end,
                reporting_period=doc.period_id,
                publication_date=doc.publication_date,
                reporting_scope=scope,
                reporting_scope_confidence=scope_conf,
                section_heading=draft.section_heading,
                document_type=doc.source_type,
                chunk_type=draft.chunk_type,
                extraction_quality_status=draft.quality_status,  # type: ignore[arg-type]
                contains_forward_looking=draft.contains_forward_looking,
                is_management_commentary=draft.is_management_commentary,
                token_count=draft.token_count,
                char_count=len(draft.text),
                chunk_index_in_source=idx,
                content_hash=content_hash,
                text=draft.text,
                retrieval_text=retrieval_text,
            )
        )

    return chunks


def chunk_documents(
    documents: Sequence[ProcessedDocument],
    *,
    config: ChunkerConfig | None = None,
) -> list[DocumentChunk]:
    """Chunk an ordered sequence of `ProcessedDocument` records."""
    cfg = config or ChunkerConfig()
    all_chunks: list[DocumentChunk] = []
    for doc in documents:
        all_chunks.extend(chunk_document(doc, config=cfg))
    return all_chunks


def compute_chunk_diff(
    previous: Sequence[DocumentChunk],
    current: Sequence[DocumentChunk],
) -> ChunkDiffSummary:
    """Compute incremental chunk diff keyed by deterministic `chunk_id` and `content_hash`."""
    prev_map = {chunk.chunk_id: chunk.content_hash for chunk in previous}
    curr_map = {chunk.chunk_id: chunk.content_hash for chunk in current}

    reused = sum(
        1
        for chunk in current
        if prev_map.get(chunk.chunk_id) == chunk.content_hash
    )
    added_ids = [
        chunk.chunk_id
        for chunk in current
        if prev_map.get(chunk.chunk_id) != chunk.content_hash
    ]
    removed_ids = [
        chunk.chunk_id
        for chunk in previous
        if curr_map.get(chunk.chunk_id) != chunk.content_hash
    ]

    return ChunkDiffSummary(
        total_new_chunks=len(current),
        reused_unchanged=reused,
        newly_added_or_modified=len(added_ids),
        removed_chunks=len(removed_ids),
        added_chunk_ids=added_ids,
        removed_chunk_ids=removed_ids,
    )


__all__ = [
    "TokenizerBackend",
    "chunk_document",
    "chunk_documents",
    "compute_chunk_diff",
    "count_tokens",
    "get_tokenizer",
    "infer_chunk_reporting_scope",
    "tokenize_with_offsets",
]
