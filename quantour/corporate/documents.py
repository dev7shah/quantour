"""Incremental corporate document acquisition, multi-format extraction, dedup/supersession, and RAG indexing."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from html.parser import HTMLParser
import io
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

from quantour.core.models import SourceSpec
from quantour.corporate.models import CorporateDocumentRecord
from quantour.corporate.providers.base import (
    DEFAULT_USER_AGENT,
    CorporateProviderError,
    compute_sha256,
    validate_xml_no_dtd,
)
from quantour.corporate.service import CorporateService
from quantour.rag.chunker import ChunkerConfig, chunk_document
from quantour.rag.document_processor import process_source_document
from quantour.rag.index_store import (
    LoadedRAGIndex,
    build_and_save_index,
    load_index,
    tokenize_financial_text,
)
from quantour.rag.retriever import HybridRetriever
from quantour.ops.paths import (
    default_corporate_docs_dir,
    default_corporate_index_dir,
    default_rag_index_dir,
)
from quantour.rag.schemas import (
    DocumentChunk,
    EmbeddingConfig,
    ProcessedDocument,
    ProcessedPage,
    RetrievedEvidenceChunk,
    RetrievalFilters,
)

DEFAULT_BASE_RAG_INDEX_DIR = default_rag_index_dir()
DEFAULT_CORPORATE_DOCS_DIR = default_corporate_docs_dir()
DEFAULT_CORPORATE_INDEX_DIR = default_corporate_index_dir()
_RETAIL_NON_FINANCIAL_EXT_RE = re.compile(r"\.(?:jpg|jpeg|png|gif|exe|bin|mp4|zip|mp3)$", re.IGNORECASE)

PRIORITY_CORPORATE_DOC_TYPES: tuple[str, ...] = (
    "financial_results",
    "earnings_release",
    "investor_presentation",
    "annual_report",
    "material_disclosure",
    "earnings_call",
)


def _resolve_existing_doc_path(raw_path: str | None) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.is_file():
        return p
    if not p.is_absolute():
        from quantour.ops.paths import resolve_data_root, resolve_repo_root

        repo_root = resolve_repo_root()
        if repo_root is not None and (repo_root / p).is_file():
            return repo_root / p
        data_root = resolve_data_root()
        if (data_root.parent / p).is_file():
            return data_root.parent / p
    return None


class _TextHtmlExtractor(HTMLParser):
    """Extract clean readable text blocks from iXBRL / HTML filings without external dependencies."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "head", "noscript"}:
            self._skip_depth += 1
        elif tag.lower() in {"p", "div", "tr", "h1", "h2", "h3", "h4", "li", "br"}:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "head", "noscript"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag.lower() in {"td", "th"}:
            self._chunks.append(" | ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            clean = re.sub(r"[ \t\r]+", " ", data)
            if clean.strip():
                self._chunks.append(clean.strip() + " ")

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [re.sub(r"\s+", " ", line).strip(" |") for line in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def extract_non_pdf_text(file_path: Path, *, file_format: str) -> tuple[str, str]:
    """Extract readable plain/markdown text from XML/XBRL, HTML/iXBRL, CSV, TXT, or XLSX without fabricating page numbers."""
    fmt = file_format.lower()
    raw_bytes = file_path.read_bytes()

    if fmt in {"xbrl", "xml"}:
        validate_xml_no_dtd(raw_bytes)
        root = ET.fromstring(raw_bytes)
        lines: list[str] = []
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if el.text and el.text.strip():
                val = el.text.strip()
                ctx = el.attrib.get("contextRef") or ""
                if ctx:
                    lines.append(f"{tag} [{ctx}]: {val}")
                elif len(val) > 1 and tag not in {"measure", "identifier", "startDate", "endDate", "instant"}:
                    lines.append(f"{tag}: {val}")
            if len(lines) >= 2000:
                break
        return "\n".join(lines) or raw_bytes.decode("utf-8", errors="ignore")[:20000], "Structured XBRL/XML Disclosure"

    if fmt == "html":
        parser = _TextHtmlExtractor()
        parser.feed(raw_bytes.decode("utf-8", errors="ignore"))
        parser.close()
        return parser.get_text(), "HTML / iXBRL Corporate Disclosure"

    if fmt == "csv":
        text = raw_bytes.decode("utf-8-sig", errors="ignore")
        rows = list(csv.reader(io.StringIO(text)))[:500]
        return "\n".join(" | ".join(c.strip() for c in r if c.strip()) for r in rows if any(r)), "CSV Financial Schedule"

    if fmt == "xlsx":
        from quantour.industries.banking.extractor import _read_xlsx_sheet_rows

        rows = _read_xlsx_sheet_rows(file_path)[:500]
        return "\n".join(" | ".join(c for c in r if c) for r in rows if any(r)), "Excel Workbook Schedule"

    return raw_bytes.decode("utf-8", errors="ignore"), "Plain Text Corporate Disclosure"


def _doc_to_processed(
    doc: CorporateDocumentRecord,
    *,
    local_file: Path,
    entity_name: str,
    industry_id: str,
    seen_checksums: dict[str, str],
) -> tuple[ProcessedDocument, int | None, bool]:
    """Convert one CorporateDocumentRecord into ProcessedDocument reusing existing PDF & chunking logic."""
    now_iso = datetime.now(UTC).isoformat()
    pub_str = doc.publication_date.isoformat() if doc.publication_date else None
    period = doc.reporting_period or "undated"

    if doc.file_format == "pdf":
        spec = SourceSpec(
            source_id=doc.document_id,
            industry_id=industry_id,
            company_id=doc.entity_id,
            period_id=period,
            source_type=doc.document_type,
            publisher=doc.provider.upper(),
            title=doc.title,
            document_url=doc.source_url,
            landing_page_url=doc.source_url or "https://www.nseindia.com/",
            publication_date=doc.publication_date,
            local_relative_path=local_file.name,
            expected_status="available",
        )
        proc = process_source_document(
            spec,
            raw_dir=local_file.parent,
            company_name_map={doc.entity_id: entity_name},
            seen_checksums=seen_checksums,
        )
        return proc, proc.page_count, True

    # Non-PDF formats (`xbrl`, `xml`, `html`, `csv`, `xlsx`, `txt`) — preserve explicit `has_page_numbers=False`
    sha = doc.sha256 or compute_sha256(local_file.read_bytes())
    if sha in seen_checksums and seen_checksums[sha] != doc.document_id:
        dup_id = seen_checksums[sha]
        return (
            ProcessedDocument(
                source_id=doc.document_id,
                industry_id=industry_id,
                company_id=doc.entity_id,
                company_name=entity_name,
                period_id=period,
                source_type=doc.document_type,
                publisher=doc.provider.upper(),
                title=doc.title,
                document_url=doc.source_url,
                publication_date=pub_str,
                local_path=str(local_file),
                sha256_checksum=sha,
                file_size_bytes=local_file.stat().st_size,
                page_count=0,
                extraction_status="duplicate",
                duplicate_of_source_id=dup_id,
                pages=[],
                processed_at=now_iso,
            ),
            None,
            False,
        )
    seen_checksums[sha] = doc.document_id

    extracted_text, section_heading = extract_non_pdf_text(local_file, file_format=doc.file_format)
    clean_text = extracted_text.strip()
    if not clean_text:
        return (
            ProcessedDocument(
                source_id=doc.document_id,
                industry_id=industry_id,
                company_id=doc.entity_id,
                company_name=entity_name,
                period_id=period,
                source_type=doc.document_type,
                publisher=doc.provider.upper(),
                title=doc.title,
                document_url=doc.source_url,
                publication_date=pub_str,
                local_path=str(local_file),
                sha256_checksum=sha,
                file_size_bytes=local_file.stat().st_size,
                page_count=0,
                extraction_status="inaccessible",
                pages=[],
                processed_at=now_iso,
            ),
            None,
            False,
        )

    page = ProcessedPage(
        source_id=doc.document_id,
        page_number=1,  # Schema anchor only; `has_page_numbers=False` is stored on CorporateDocumentRecord
        raw_char_count=len(clean_text),
        cleaned_char_count=len(clean_text),
        cleaned_text=clean_text,
        detected_headings=[section_heading],
        section_heading=section_heading,
        quality_status="good",
        quality_score=1.0,
        quality_notes=[f"Non-PDF ({doc.file_format}) structured text extraction; no physical PDF page numbers."],
        has_management_commentary="outlook" in clean_text.lower() or "management" in clean_text.lower(),
    )
    proc = ProcessedDocument(
        source_id=doc.document_id,
        industry_id=industry_id,
        company_id=doc.entity_id,
        company_name=entity_name,
        period_id=period,
        source_type=doc.document_type,
        publisher=doc.provider.upper(),
        title=doc.title,
        document_url=doc.source_url,
        publication_date=pub_str,
        local_path=str(local_file),
        sha256_checksum=sha,
        file_size_bytes=local_file.stat().st_size,
        page_count=1,
        extraction_status="extracted",
        pages=[page],
        quality_summary={"has_page_numbers": False, "file_format": doc.file_format},
        processed_at=now_iso,
    )
    return proc, None, False


class CorporateDocumentProcessor:
    """Download, verify, deduplicate, extract, and incrementally index corporate documents."""

    def __init__(
        self,
        service: CorporateService,
        *,
        docs_dir: Path | None = None,
        index_dir: Path | None = None,
    ) -> None:
        self.service = service
        self.docs_dir = docs_dir or DEFAULT_CORPORATE_DOCS_DIR
        self.index_dir = index_dir or DEFAULT_CORPORATE_INDEX_DIR

    def _download_one(self, doc: CorporateDocumentRecord) -> CorporateDocumentRecord:
        existing_p = _resolve_existing_doc_path(doc.local_path)
        if existing_p is not None:
            sha = doc.sha256 or compute_sha256(existing_p.read_bytes())
            return doc.model_copy(
                update={
                    "local_path": str(existing_p.resolve()),
                    "sha256": sha,
                    "file_size_bytes": existing_p.stat().st_size,
                    "lifecycle_status": "checksum_verified",
                    "error_message": None,
                    "acquired_at_utc": doc.acquired_at_utc or datetime.now(UTC),
                }
            )
        if not doc.source_url:
            return doc.model_copy(update={"lifecycle_status": "failed", "error_message": "Missing source_url and local_path."})
        if _RETAIL_NON_FINANCIAL_EXT_RE.search(doc.source_url):
            return doc.model_copy(update={"lifecycle_status": "quarantined", "error_message": "Skipped binary media or archive extension."})

        provider = self.service.providers.get(doc.provider)
        headers = {"User-Agent": DEFAULT_USER_AGENT}
        if doc.provider == "nse_corporate":
            headers["Referer"] = "https://www.nseindia.com/"
        allowed_hosts = self.service.registry.provider(doc.provider).allowed_hosts if provider else []

        try:
            if provider is not None:
                raw_bytes, _ = provider.download_bytes(doc.source_url, headers=headers, allowed_hosts=allowed_hosts)
            else:
                raise CorporateProviderError(f"Provider {doc.provider} unavailable for download.")
            if doc.file_format in {"xbrl", "xml"}:
                validate_xml_no_dtd(raw_bytes)
            if doc.file_format == "pdf" and b"%PDF-" not in raw_bytes[:1024]:
                return doc.model_copy(update={"lifecycle_status": "quarantined", "error_message": "Payload failed %PDF- signature check."})
            sha = compute_sha256(raw_bytes)
            target_dir = self.docs_dir / doc.entity_id
            target_dir.mkdir(parents=True, exist_ok=True)
            ext = doc.file_format if doc.file_format != "xbrl" else "xml"
            out_path = target_dir / f"{doc.document_id}.{ext}"
            out_path.write_bytes(raw_bytes)
            return doc.model_copy(
                update={
                    "local_path": str(out_path.resolve()),
                    "sha256": sha,
                    "file_size_bytes": len(raw_bytes),
                    "lifecycle_status": "checksum_verified",
                    "error_message": None,
                    "acquired_at_utc": datetime.now(UTC),
                }
            )
        except Exception as exc:
            return doc.model_copy(update={"lifecycle_status": "failed", "error_message": str(exc)[:300]})

    def process_documents(
        self,
        *,
        entity_key: str | None = None,
        document_types: list[str] | None = None,
        limit: int = 20,
        download_missing: bool = True,
        rebuild_rag: bool = True,
        retry_failed: bool = False,
        prioritize_financial: bool = True,
        process_earnings: bool = True,
        mark_non_priority_skipped: bool = False,
    ) -> dict[str, Any]:
        """Download, checksum-verify, dedup, extract, chunk, and atomically update corporate RAG index."""
        self.service.ensure_initialized()
        eid = self.service.registry.require(entity_key).entity_id if entity_key else None
        all_docs = self.service.store.query_documents(
            entity_id=eid,
            document_types=document_types,
            priority_order=prioritize_financial,
            limit=5000,
        )

        skip_statuses = {"indexed", "superseded", "duplicate", "quarantined", "skipped"}
        if not retry_failed:
            skip_statuses.add("failed")

        candidates: list[CorporateDocumentRecord] = []
        chunked_backlog: list[CorporateDocumentRecord] = []
        skipped_by_reason: dict[str, int] = {}
        updated_docs: list[CorporateDocumentRecord] = []
        now_utc = datetime.now(UTC)

        for d in all_docs:
            if d.lifecycle_status in skip_statuses:
                reason_k = f"status:{d.lifecycle_status}"
                skipped_by_reason[reason_k] = skipped_by_reason.get(reason_k, 0) + 1
                continue
            src_u = (d.source_url or "").strip()
            resolved_p = _resolve_existing_doc_path(d.local_path)
            if resolved_p is None and (not src_u or src_u.lower().endswith("/null") or src_u.lower() == "null"):
                skipped_by_reason["invalid_or_missing_url"] = skipped_by_reason.get("invalid_or_missing_url", 0) + 1
                updated_docs.append(
                    d.model_copy(
                        update={
                            "lifecycle_status": "skipped",
                            "error_message": "Skipped invalid or empty provider attachment URL.",
                            "processed_at_utc": now_utc,
                        }
                    )
                )
                continue
            if d.document_type == "financial_results" and "INTEGRATED_FILING_GOVERNANCE" in src_u.upper():
                skipped_by_reason["governance_non_financial_schedule"] = skipped_by_reason.get("governance_non_financial_schedule", 0) + 1
                updated_docs.append(
                    d.model_copy(
                        update={
                            "lifecycle_status": "skipped",
                            "error_message": "Skipped SEBI Integrated Filing Governance disclosure (non-financial compliance schedule).",
                            "processed_at_utc": now_utc,
                        }
                    )
                )
                continue
            if mark_non_priority_skipped and d.document_type not in PRIORITY_CORPORATE_DOC_TYPES:
                skipped_by_reason[f"non_priority_category:{d.document_type}"] = skipped_by_reason.get(f"non_priority_category:{d.document_type}", 0) + 1
                updated_docs.append(
                    d.model_copy(
                        update={
                            "lifecycle_status": "skipped",
                            "error_message": f"Deferred non-priority corporate category '{d.document_type}' to preserve high-signal financial RAG index.",
                            "processed_at_utc": now_utc,
                        }
                    )
                )
                continue
            if d.lifecycle_status == "chunked" and rebuild_rag and resolved_p is not None:
                chunked_backlog.append(d)
                continue
            if not download_missing and resolved_p is None:
                skipped_by_reason["awaiting_network_download"] = skipped_by_reason.get("awaiting_network_download", 0) + 1
                continue
            candidates.append(d)

        candidates = (chunked_backlog + candidates)[: max(limit, len(chunked_backlog))]
        cand_by_id = {d.document_id: d for d in candidates}

        def _rev_chain_depth(d: CorporateDocumentRecord) -> int:
            depth = 0
            cur = d.supersedes_document_id
            seen: set[str] = {d.document_id}
            while cur and cur in cand_by_id and cur not in seen and depth < len(candidates):
                seen.add(cur)
                depth += 1
                cur = cand_by_id[cur].supersedes_document_id
            return depth

        def _candidate_sort_key(d: CorporateDocumentRecord) -> tuple[int, int, str, str]:
            is_new = 0 if d.lifecycle_status == "chunked" else 1
            has_rev_tok = any(tok in d.title.lower() for tok in ("revis", "corrigend", "addendum", "restated"))
            depth = _rev_chain_depth(d)
            if depth == 0 and (d.supersedes_document_id or has_rev_tok):
                depth = 1
            return (is_new, depth, str(d.publication_date or d.acquired_at_utc or ""), d.document_id)

        candidates.sort(key=_candidate_sort_key)

        # Seed seen checksums from all already-indexed documents across entities/providers so identical attachments dedup cleanly.
        seen_checksums: dict[str, str] = {}
        existing_indexed = self.service.store.query_documents(lifecycle_status="indexed", limit=5000)
        for idx_doc in existing_indexed:
            if idx_doc.sha256:
                seen_checksums[idx_doc.sha256] = idx_doc.document_id

        def _effective_revision_scope(d: Any) -> str:
            raw_scope = str(getattr(d, "reporting_scope", "") or "").strip().lower()
            if raw_scope and raw_scope not in {"unknown", "unspecified", "none", "all"}:
                if "consolidat" in raw_scope:
                    return "consolidated"
                if "standalone" in raw_scope:
                    return "standalone"
                return raw_scope
            title_l = str(getattr(d, "title", "") or "").strip().lower()
            has_cons = "consolidat" in title_l
            has_std = "standalone" in title_l
            if has_cons and not has_std:
                return "consolidated"
            if has_std and not has_cons:
                return "standalone"
            return "unspecified"

        def _scopes_compatible_for_supersession(prior_scope: str, new_scope: str) -> bool:
            if prior_scope == new_scope:
                return True
            if prior_scope != "unspecified" and new_scope != "unspecified":
                return False
            return True

        # Track existing active documents by (entity_id, reporting_period, document_type, scope) for revision supersession
        prior_by_slot: dict[tuple[str, str, str, str], str] = {}
        for d in all_docs:
            if d.reporting_period and d.lifecycle_status == "indexed":
                prior_by_slot[(d.entity_id, d.reporting_period, d.document_type, _effective_revision_scope(d))] = d.document_id

        updated_by_id: dict[str, CorporateDocumentRecord] = {d.document_id: d for d in updated_docs}
        new_chunks: list[DocumentChunk] = []
        newly_indexed_ids: list[str] = []
        pre_supersession_priors: dict[str, CorporateDocumentRecord] = {}
        chunker_cfg = ChunkerConfig(tokenizer_mode="heuristic")

        downloaded_cnt = 0
        extracted_cnt = 0
        duplicate_cnt = 0
        superseded_cnt = 0
        failed_cnt = 0
        failure_reasons: dict[str, int] = {}

        for raw_doc in candidates:
            ent = self.service.registry.require(raw_doc.entity_id)
            doc = self._download_one(raw_doc) if (download_missing or _resolve_existing_doc_path(raw_doc.local_path) is not None) else raw_doc
            if doc.lifecycle_status == "checksum_verified":
                downloaded_cnt += 1
            elif doc.lifecycle_status in {"failed", "quarantined"}:
                failed_cnt += 1
                msg = (doc.error_message or doc.lifecycle_status)[:120]
                failure_reasons[msg] = failure_reasons.get(msg, 0) + 1
                updated_by_id[doc.document_id] = doc
                continue

            local_p = _resolve_existing_doc_path(doc.local_path)
            if local_p is None:
                failed_cnt += 1
                failure_reasons["Local file missing."] = failure_reasons.get("Local file missing.", 0) + 1
                updated_by_id[doc.document_id] = doc.model_copy(update={"lifecycle_status": "failed", "error_message": "Local file missing."})
                continue

            # Revision supersession detection: defer marking prior_doc as superseded until
            # the new filing extracts and produces chunks cleanly (failed/duplicate/scope-mismatched revisions never demote valid evidence).
            doc_scope = _effective_revision_scope(doc)
            supersedes_id = doc.supersedes_document_id
            supersession_slot: tuple[str, str, str, str] | None = None
            if supersedes_id:
                explicit_prior = updated_by_id.get(supersedes_id) or next(
                    (x for x in all_docs if x.document_id == supersedes_id), None
                )
                if explicit_prior is not None and not _scopes_compatible_for_supersession(
                    _effective_revision_scope(explicit_prior), doc_scope
                ):
                    supersedes_id = None
            if not supersedes_id and not doc.supersedes_document_id and doc.reporting_period:
                is_rev = any(tok in doc.title.lower() for tok in ("revis", "corrigend", "addendum", "restated"))
                slot = (doc.entity_id, doc.reporting_period, doc.document_type, doc_scope)
                if is_rev and slot in prior_by_slot and prior_by_slot[slot] != doc.document_id:
                    supersedes_id = prior_by_slot[slot]
                    supersession_slot = slot

            try:
                proc, page_count, has_pages = _doc_to_processed(
                    doc,
                    local_file=local_p,
                    entity_name=ent.display_name,
                    industry_id=ent.industry,
                    seen_checksums=seen_checksums,
                )
            except Exception as exc:
                failed_cnt += 1
                err_msg = f"Extract error: {exc}"[:280]
                failure_reasons[err_msg[:120]] = failure_reasons.get(err_msg[:120], 0) + 1
                updated_by_id[doc.document_id] = doc.model_copy(update={"lifecycle_status": "failed", "error_message": err_msg})
                continue

            if proc.extraction_status == "duplicate":
                duplicate_cnt += 1
                updated_by_id[doc.document_id] = doc.model_copy(
                    update={
                        "lifecycle_status": "duplicate",
                        "sha256": proc.sha256_checksum or doc.sha256,
                        "file_size_bytes": proc.file_size_bytes or doc.file_size_bytes,
                        "page_count": page_count,
                        "has_page_numbers": has_pages,
                        "supersedes_document_id": None,
                        "error_message": f"Duplicate SHA-256 of {proc.duplicate_of_source_id}",
                        "processed_at_utc": datetime.now(UTC),
                    }
                )
                continue

            if proc.extraction_status == "inaccessible" or not proc.pages:
                failed_cnt += 1
                failure_reasons["Empty or inaccessible document content."] = failure_reasons.get("Empty or inaccessible document content.", 0) + 1
                updated_by_id[doc.document_id] = doc.model_copy(
                    update={
                        "lifecycle_status": "failed",
                        "error_message": "Empty or inaccessible document content.",
                        "processed_at_utc": datetime.now(UTC),
                    }
                )
                continue

            chunks = chunk_document(proc, config=chunker_cfg)
            if not chunks:
                failed_cnt += 1
                failure_reasons["Zero chunks generated after text extraction."] = failure_reasons.get("Zero chunks generated after text extraction.", 0) + 1
                updated_by_id[doc.document_id] = doc.model_copy(
                    update={
                        "lifecycle_status": "failed",
                        "error_message": "Zero chunks generated after text extraction.",
                        "processed_at_utc": datetime.now(UTC),
                    }
                )
                continue

            if supersedes_id:
                prior_doc = updated_by_id.get(supersedes_id) or next(
                    (x for x in all_docs if x.document_id == supersedes_id), None
                )
                if (
                    prior_doc is not None
                    and prior_doc.lifecycle_status != "superseded"
                    and _scopes_compatible_for_supersession(_effective_revision_scope(prior_doc), doc_scope)
                ):
                    pre_supersession_priors.setdefault(prior_doc.document_id, prior_doc)
                    updated_by_id[prior_doc.document_id] = prior_doc.model_copy(
                        update={"lifecycle_status": "superseded"}
                    )
                    superseded_cnt += 1
                    if supersession_slot is not None:
                        prior_by_slot[supersession_slot] = doc.document_id
                else:
                    supersedes_id = None
            elif doc.reporting_period:
                prior_by_slot[(doc.entity_id, doc.reporting_period, doc.document_type, doc_scope)] = doc.document_id

            extracted_cnt += 1
            new_chunks.extend(chunks)
            will_index = bool(rebuild_rag and chunks)
            if will_index:
                newly_indexed_ids.append(doc.document_id)
            updated_by_id[doc.document_id] = doc.model_copy(
                update={
                    "local_path": str(local_p.resolve()),
                    "sha256": proc.sha256_checksum or doc.sha256,
                    "file_size_bytes": proc.file_size_bytes or doc.file_size_bytes,
                    "page_count": page_count,
                    "has_page_numbers": has_pages,
                    "lifecycle_status": "indexed" if will_index else "chunked",
                    "chunk_count": len(chunks),
                    "supersedes_document_id": supersedes_id,
                    "error_message": None,
                    "processed_at_utc": datetime.now(UTC),
                }
            )

        updated_docs = list(updated_by_id.values())
        inactive_source_ids = {
            d.document_id
            for d in updated_docs
            if d.lifecycle_status in {"superseded", "duplicate", "failed", "quarantined", "skipped"}
        }
        active_new_chunks = [c for c in new_chunks if c.source_id not in inactive_source_ids]

        newly_indexed_set = set(newly_indexed_ids)
        has_existing_artifacts = any(
            (self.index_dir / fname).is_file()
            for fname in ("manifest.json", "chunks.jsonl", "chunk_mapping.json", "faiss.index")
        )
        prior_indexed_in_db = any(
            d.lifecycle_status == "indexed" and d.document_id not in newly_indexed_set
            for d in all_docs
        )

        rag_summary: dict[str, Any] = {"index_updated": False, "total_corporate_chunks": 0, "new_chunks_added": 0}
        if rebuild_rag and (active_new_chunks or inactive_source_ids):
            existing_chunks: list[DocumentChunk] = []
            had_index = has_existing_artifacts or prior_indexed_in_db
            index_read_error: Exception | None = None
            if had_index:
                try:
                    loaded = load_index(self.index_dir, load_vectors=False)
                    # Filter out chunks belonging to superseded/inactive documents or newly re-chunked active docs
                    remove_sources = inactive_source_ids | {c.source_id for c in active_new_chunks}
                    existing_chunks = [c for c in loaded.chunks if c.source_id not in remove_sources]
                except Exception as exc:
                    index_read_error = exc

            if index_read_error is not None:
                # Fail closed: never overwrite an unreadable or incomplete existing index with only the new batch
                rag_summary = {
                    "index_updated": False,
                    "index_dir": str(self.index_dir),
                    "error": f"Refused to overwrite unreadable corporate RAG index ({type(index_read_error).__name__}: {str(index_read_error)[:160]}).",
                }
                for doc_id in newly_indexed_ids:
                    if doc_id in updated_by_id:
                        updated_by_id[doc_id] = updated_by_id[doc_id].model_copy(
                            update={
                                "lifecycle_status": "chunked",
                                "error_message": f"Deferred RAG indexing: existing index unreadable ({type(index_read_error).__name__}).",
                            }
                        )
                for prior_id, prior_rec in pre_supersession_priors.items():
                    if prior_id not in newly_indexed_set:
                        updated_by_id[prior_id] = prior_rec
                superseded_cnt = 0
                updated_docs = list(updated_by_id.values())
            elif active_new_chunks or (
                had_index and any(d.lifecycle_status in {"superseded", "duplicate"} for d in updated_docs)
            ):
                merged_by_id: dict[str, DocumentChunk] = {c.chunk_id: c for c in existing_chunks}
                for c in active_new_chunks:
                    merged_by_id[c.chunk_id] = c
                merged_chunks = list(merged_by_id.values())

                build_and_save_index(
                    self.index_dir,
                    merged_chunks,
                    embedding_config=EmbeddingConfig(backend="disabled", model_id="disabled", model_version="0"),
                    chunking_config=chunker_cfg,
                    dataset_version="corporate-part2-v1",
                    index_version="corporate-bm25-v1",
                )
                rag_summary = {
                    "index_updated": True,
                    "index_dir": str(self.index_dir),
                    "total_corporate_chunks": len(merged_chunks),
                    "new_chunks_added": len(active_new_chunks),
                }

        if updated_docs:
            self.service.store.upsert_documents(updated_docs)

        earnings_summary: dict[str, Any] = {"evaluated": 0, "updated": 0}
        if process_earnings:
            try:
                from quantour.corporate.earnings import process_earnings_releases

                earnings_summary = process_earnings_releases(
                    self.service,
                    entity_key=eid,
                    download_xbrl=download_missing,
                    limit=50,
                    only_pending=False if updated_docs else True,
                )
            except Exception as exc:
                earnings_summary = {"error": str(exc)[:200]}

        return {
            "candidates_evaluated": len(candidates),
            "downloaded_or_verified": downloaded_cnt,
            "extracted_documents": extracted_cnt,
            "duplicates_skipped": duplicate_cnt,
            "superseded_documents": superseded_cnt,
            "failed_documents": failed_cnt,
            "skipped_by_reason": skipped_by_reason,
            "failure_reasons": failure_reasons,
            "rag": rag_summary,
            "earnings_releases": earnings_summary,
        }

    def process_documents_resumable(
        self,
        *,
        entity_key: str | None = None,
        document_types: list[str] | None = None,
        batch_size: int = 25,
        max_batches: int = 8,
        download_missing: bool = True,
        retry_failed: bool = False,
        prioritize_financial: bool = True,
        mark_non_priority_skipped: bool = False,
    ) -> dict[str, Any]:
        """Run resumable multi-batch document ingestion & single final BM25 index rebuild."""
        agg = {
            "batches_executed": 0,
            "candidates_evaluated": 0,
            "downloaded_or_verified": 0,
            "extracted_documents": 0,
            "duplicates_skipped": 0,
            "superseded_documents": 0,
            "failed_documents": 0,
            "skipped_by_reason": {},
            "failure_reasons": {},
        }
        for batch_idx in range(max_batches):
            res = self.process_documents(
                entity_key=entity_key,
                document_types=document_types,
                limit=batch_size,
                download_missing=download_missing,
                rebuild_rag=True,
                retry_failed=retry_failed,
                prioritize_financial=prioritize_financial,
                process_earnings=False,
                mark_non_priority_skipped=mark_non_priority_skipped and batch_idx == 0,
            )
            agg["batches_executed"] += 1
            for k in ("candidates_evaluated", "downloaded_or_verified", "extracted_documents", "duplicates_skipped", "superseded_documents", "failed_documents"):
                agg[k] += int(res.get(k, 0))
            for k, v in (res.get("failure_reasons") or {}).items():
                agg["failure_reasons"][k] = agg["failure_reasons"].get(k, 0) + int(v)
            agg["skipped_by_reason"] = res.get("skipped_by_reason") or {}
            agg["rag"] = res.get("rag")
            if int(res.get("candidates_evaluated", 0)) < batch_size or (int(res.get("extracted_documents", 0)) == 0 and int(res.get("duplicates_skipped", 0)) == 0 and int(res.get("failed_documents", 0)) == 0):
                break
        return agg


_RAG_INDEX_CACHE: dict[str, tuple[tuple[int, int], LoadedRAGIndex]] = {}


def _load_cached_corporate_index(index_dir: Path, manifest_path: Path) -> LoadedRAGIndex:
    """Cache LoadedRAGIndex in-process by manifest (size, mtime_ns) to avoid rebuilding 25k+ chunk BM25 per query."""
    st = manifest_path.stat()
    fp = (int(st.st_size), int(st.st_mtime_ns))
    key = str(index_dir.resolve())
    hit = _RAG_INDEX_CACHE.get(key)
    if hit is not None and hit[0] == fp:
        return hit[1]
    loaded = load_index(index_dir, load_vectors=False)
    _RAG_INDEX_CACHE[key] = (fp, loaded)
    return loaded


def _search_corporate_bm25_index(
    index: LoadedRAGIndex,
    query: str,
    *,
    entity_id: str | None = None,
    reporting_period: str | None = None,
    top_k: int = 5,
) -> list[RetrievedEvidenceChunk]:
    q_tokens = tokenize_financial_text(query)
    if not q_tokens or not index.chunks:
        return []
    scores = index.bm25.get_scores(q_tokens)
    ranked_idx = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)

    hits: list[RetrievedEvidenceChunk] = []
    for idx in ranked_idx:
        sc = float(scores[idx])
        if sc <= 0.0:
            break
        chunk = index.chunks[idx]
        if entity_id and chunk.company_id != entity_id:
            continue
        if reporting_period and chunk.reporting_period != reporting_period:
            continue
        excerpt = re.sub(r"\s+", " ", chunk.text).strip()
        if len(excerpt) > 420:
            excerpt = excerpt[:417].rstrip() + "..."
        has_pages = not chunk.section_heading.startswith(("Structured XBRL", "HTML / iXBRL", "CSV Financial", "Excel Workbook"))
        hits.append(
            RetrievedEvidenceChunk.from_bm25_match(
                chunk,
                citation_id=f"CORP-{len(hits) + 1}",
                rank=len(hits) + 1,
                score=round(sc, 4),
                excerpt=excerpt,
                page_numbers=chunk.page_numbers if has_pages else [],
            )
        )
        if len(hits) >= top_k:
            break
    return hits


def search_corporate_and_base_rag(
    query: str,
    *,
    entity_key: str | None = None,
    reporting_period: str | None = None,
    top_k: int = 6,
    corporate_index_dir: Path | None = None,
    base_index_dir: Path | None = None,
    include_evidence: bool = False,
) -> dict[str, Any]:
    """Search both the incremental Part 2 corporate RAG index and existing audited base RAG index."""
    from quantour.corporate.registry import get_corporate_registry

    reg = get_corporate_registry()
    ent = reg.get(entity_key) if entity_key else None
    corp_dir = corporate_index_dir or DEFAULT_CORPORATE_INDEX_DIR
    base_dir = base_index_dir or DEFAULT_BASE_RAG_INDEX_DIR

    matches: list[tuple[RetrievedEvidenceChunk, str, str]] = []
    corp_manifest = corp_dir / "manifest.json"
    if corp_manifest.is_file():
        try:
            corp_idx = _load_cached_corporate_index(corp_dir, corp_manifest)
            batch = _search_corporate_bm25_index(
                corp_idx,
                query,
                entity_id=ent.entity_id if ent else None,
                reporting_period=reporting_period,
                top_k=top_k,
            )
            matches.extend((hit, "corporate_index", hit.company_id) for hit in batch)
        except Exception:
            pass

    base_manifest = base_dir / "manifest.json"
    if base_manifest.is_file() and (ent is None or ent.fundamental_company_id is not None):
        try:
            base_idx = _load_cached_corporate_index(base_dir, base_manifest)
            retriever = HybridRetriever(base_idx)
            target_ind = ent.industry if ent else ("banking" if any(w in query.lower() for w in ("hdfc", "icici", "axis", "bank", "nim", "gnpa")) else "telecom")
            filters = RetrievalFilters(
                industry_id=target_ind,
                company_ids=[ent.fundamental_company_id] if (ent and ent.fundamental_company_id) else [],
                period_ids=[reporting_period] if reporting_period else [],
            )
            ret = retriever.retrieve(query, filters=filters, mode="bm25_only", top_k=max(2, top_k // 2))
            matches.extend((hit, "base_rag_index", ent.entity_id if ent else hit.company_id) for hit in ret.evidence)
        except Exception:
            pass

    selected = matches[:top_k]
    citations = [
        {
            "citation_id": hit.citation_id,
            "chunk_id": hit.chunk_id,
            "source_id": hit.source_id,
            "source_index": index_name,
            "entity_id": entity_id,
            "company_name": hit.company_name,
            "title": hit.title,
            "document_type": hit.document_type,
            "reporting_period": hit.reporting_period,
            "reporting_scope": hit.reporting_scope,
            "section_heading": hit.section_heading,
            "page_numbers": hit.page_numbers,
            "has_page_numbers": bool(hit.page_numbers),
            "score": hit.bm25_score or 0.0,
            "document_url": hit.document_url,
            "excerpt": hit.excerpt,
        }
        for hit, index_name, entity_id in selected
    ]
    result: dict[str, Any] = {
        "query": query,
        "entity_id": ent.entity_id if ent else None,
        "citation_count": len(citations),
        "citations": citations,
    }
    if include_evidence:
        result["retrieved_evidence"] = [hit for hit, _, _ in selected]
    return result
