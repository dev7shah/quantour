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
from quantour.rag.schemas import (
    DocumentChunk,
    EmbeddingConfig,
    ProcessedDocument,
    ProcessedPage,
    RetrievalFilters,
)

DEFAULT_BASE_RAG_INDEX_DIR = Path("data/rag/index")
DEFAULT_CORPORATE_DOCS_DIR = Path("data/provider_cache/corporate/docs")
DEFAULT_CORPORATE_INDEX_DIR = Path("data/rag/corporate_index")
_RETAIL_NON_FINANCIAL_EXT_RE = re.compile(r"\.(?:jpg|jpeg|png|gif|exe|bin|mp4)$", re.IGNORECASE)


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
        if doc.local_path and Path(doc.local_path).is_file():
            p = Path(doc.local_path)
            sha = doc.sha256 or compute_sha256(p.read_bytes())
            return doc.model_copy(
                update={
                    "sha256": sha,
                    "file_size_bytes": p.stat().st_size,
                    "lifecycle_status": "checksum_verified",
                    "acquired_at_utc": doc.acquired_at_utc or datetime.now(UTC),
                }
            )
        if not doc.source_url:
            return doc.model_copy(update={"lifecycle_status": "failed", "error_message": "Missing source_url and local_path."})
        if _RETAIL_NON_FINANCIAL_EXT_RE.search(doc.source_url):
            return doc.model_copy(update={"lifecycle_status": "quarantined", "error_message": "Skipped binary media extension."})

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
            if doc.file_format == "pdf" and not raw_bytes.startswith(b"%PDF-"):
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
    ) -> dict[str, Any]:
        """Download, checksum-verify, dedup, extract, chunk, and atomically update corporate RAG index."""
        self.service.ensure_initialized()
        eid = self.service.registry.require(entity_key).entity_id if entity_key else None
        all_docs = self.service.store.query_documents(entity_id=eid, limit=500)

        # Prioritize pending / verified / locally registered (or previously chunked if rebuilding RAG)
        candidates: list[CorporateDocumentRecord] = []
        chunked_backlog: list[CorporateDocumentRecord] = []
        for d in all_docs:
            if document_types and d.document_type not in document_types:
                continue
            if d.lifecycle_status in {"indexed", "superseded"}:
                continue
            if d.lifecycle_status == "chunked" and rebuild_rag and d.local_path and Path(d.local_path).is_file():
                chunked_backlog.append(d)
                continue
            if not download_missing and not (d.local_path and Path(d.local_path).is_file()):
                continue
            candidates.append(d)

        candidates = (chunked_backlog + candidates)[: max(limit, len(chunked_backlog))]

        # Seed seen checksums from already indexed documents in store so SHA-256 duplicates aren't re-chunked
        seen_checksums: dict[str, str] = {}
        existing_indexed = self.service.store.query_documents(entity_id=eid, lifecycle_status="indexed", limit=500)
        for idx_doc in existing_indexed:
            if idx_doc.sha256:
                seen_checksums[idx_doc.sha256] = idx_doc.document_id

        # Track existing active documents by (entity_id, reporting_period, document_type) for revision supersession
        prior_by_slot: dict[tuple[str, str, str], str] = {}
        for d in all_docs:
            if d.reporting_period and d.lifecycle_status == "indexed":
                prior_by_slot[(d.entity_id, d.reporting_period, d.document_type)] = d.document_id

        updated_docs: list[CorporateDocumentRecord] = []
        new_chunks: list[DocumentChunk] = []
        chunker_cfg = ChunkerConfig(tokenizer_mode="heuristic")

        downloaded_cnt = 0
        extracted_cnt = 0
        duplicate_cnt = 0
        superseded_cnt = 0
        failed_cnt = 0

        for raw_doc in candidates:
            ent = self.service.registry.require(raw_doc.entity_id)
            doc = self._download_one(raw_doc) if download_missing else raw_doc
            if doc.lifecycle_status == "checksum_verified":
                downloaded_cnt += 1
            elif doc.lifecycle_status in {"failed", "quarantined"}:
                failed_cnt += 1
                updated_docs.append(doc)
                continue

            assert doc.local_path is not None
            local_p = Path(doc.local_path)
            if not local_p.is_file():
                failed_cnt += 1
                updated_docs.append(doc.model_copy(update={"lifecycle_status": "failed", "error_message": "Local file missing."}))
                continue

            # Revision supersession detection when title explicitly flags corrigendum/revised filing
            supersedes_id = doc.supersedes_document_id
            if not supersedes_id and doc.reporting_period:
                is_rev = any(tok in doc.title.lower() for tok in ("revis", "corrigend", "addendum", "restated"))
                slot = (doc.entity_id, doc.reporting_period, doc.document_type)
                if is_rev and slot in prior_by_slot and prior_by_slot[slot] != doc.document_id:
                    supersedes_id = prior_by_slot[slot]
                    prior_doc = next((x for x in all_docs if x.document_id == supersedes_id), None)
                    if prior_doc is not None:
                        updated_docs.append(prior_doc.model_copy(update={"lifecycle_status": "superseded"}))
                        superseded_cnt += 1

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
                updated_docs.append(doc.model_copy(update={"lifecycle_status": "failed", "error_message": f"Extract error: {exc}"[:280]}))
                continue

            if proc.extraction_status == "duplicate":
                duplicate_cnt += 1
                updated_docs.append(
                    doc.model_copy(
                        update={
                            "lifecycle_status": "superseded" if supersedes_id else "registered",
                            "sha256": proc.sha256_checksum or doc.sha256,
                            "file_size_bytes": proc.file_size_bytes or doc.file_size_bytes,
                            "page_count": page_count,
                            "has_page_numbers": has_pages,
                            "error_message": f"Duplicate SHA-256 of {proc.duplicate_of_source_id}",
                            "processed_at_utc": datetime.now(UTC),
                        }
                    )
                )
                continue

            if proc.extraction_status == "inaccessible" or not proc.pages:
                failed_cnt += 1
                updated_docs.append(
                    doc.model_copy(
                        update={
                            "lifecycle_status": "failed",
                            "error_message": "Empty or inaccessible document content.",
                            "processed_at_utc": datetime.now(UTC),
                        }
                    )
                )
                continue

            chunks = chunk_document(proc, config=chunker_cfg)
            extracted_cnt += 1
            new_chunks.extend(chunks)
            updated_docs.append(
                doc.model_copy(
                    update={
                        "sha256": proc.sha256_checksum or doc.sha256,
                        "file_size_bytes": proc.file_size_bytes or doc.file_size_bytes,
                        "page_count": page_count,
                        "has_page_numbers": has_pages,
                        "lifecycle_status": "indexed" if (rebuild_rag and chunks) else "chunked",
                        "chunk_count": len(chunks),
                        "supersedes_document_id": supersedes_id,
                        "error_message": None,
                        "processed_at_utc": datetime.now(UTC),
                    }
                )
            )

        rag_summary: dict[str, Any] = {"index_updated": False, "total_corporate_chunks": 0, "new_chunks_added": 0}
        if rebuild_rag and new_chunks:
            existing_chunks: list[DocumentChunk] = []
            if (self.index_dir / "manifest.json").is_file():
                try:
                    loaded = load_index(self.index_dir, load_vectors=False)
                    # Filter out chunks belonging to superseded documents or newly re-chunked docs
                    remove_sources = {
                        d.document_id
                        for d in updated_docs
                        if d.lifecycle_status == "superseded" or d.document_id in {c.source_id for c in new_chunks}
                    }
                    existing_chunks = [c for c in loaded.chunks if c.source_id not in remove_sources]
                except Exception:
                    existing_chunks = []

            merged_by_id: dict[str, DocumentChunk] = {c.chunk_id: c for c in existing_chunks}
            for c in new_chunks:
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
                "new_chunks_added": len(new_chunks),
            }

        if updated_docs:
            self.service.store.upsert_documents(updated_docs)

        earnings_summary: dict[str, Any] = {"evaluated": 0, "updated": 0}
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
            "rag": rag_summary,
            "earnings_releases": earnings_summary,
        }


def _search_corporate_bm25_index(
    index: LoadedRAGIndex,
    query: str,
    *,
    entity_id: str | None = None,
    reporting_period: str | None = None,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    q_tokens = tokenize_financial_text(query)
    if not q_tokens or not index.chunks:
        return []
    scores = index.bm25.get_scores(q_tokens)
    ranked_idx = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)

    hits: list[dict[str, Any]] = []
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
            {
                "citation_id": f"CORP-{len(hits) + 1}",
                "chunk_id": chunk.chunk_id,
                "source_id": chunk.source_id,
                "source_index": "corporate_index",
                "entity_id": chunk.company_id,
                "company_name": chunk.company_name,
                "title": chunk.document_title,
                "document_type": chunk.document_type,
                "reporting_period": chunk.reporting_period,
                "reporting_scope": chunk.reporting_scope,
                "section_heading": chunk.section_heading,
                "page_numbers": chunk.page_numbers if has_pages else [],
                "has_page_numbers": has_pages,
                "score": round(sc, 4),
                "document_url": chunk.document_url,
                "excerpt": excerpt,
            }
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
) -> dict[str, Any]:
    """Search both the incremental Part 2 corporate RAG index and existing audited base RAG index."""
    from quantour.corporate.registry import get_corporate_registry

    reg = get_corporate_registry()
    ent = reg.get(entity_key) if entity_key else None
    corp_dir = corporate_index_dir or DEFAULT_CORPORATE_INDEX_DIR
    base_dir = base_index_dir or DEFAULT_BASE_RAG_INDEX_DIR

    citations: list[dict[str, Any]] = []
    if (corp_dir / "manifest.json").is_file():
        try:
            corp_idx = load_index(corp_dir, load_vectors=False)
            citations.extend(
                _search_corporate_bm25_index(
                    corp_idx,
                    query,
                    entity_id=ent.entity_id if ent else None,
                    reporting_period=reporting_period,
                    top_k=top_k,
                )
            )
        except Exception:
            pass

    if (base_dir / "manifest.json").is_file() and (ent is None or ent.fundamental_company_id is not None):
        try:
            base_idx = load_index(base_dir, load_vectors=False)
            retriever = HybridRetriever(base_idx)
            target_ind = ent.industry if ent else ("banking" if any(w in query.lower() for w in ("hdfc", "icici", "axis", "bank", "nim", "gnpa")) else "telecom")
            filters = RetrievalFilters(
                industry_id=target_ind,
                company_ids=[ent.fundamental_company_id] if (ent and ent.fundamental_company_id) else [],
                period_ids=[reporting_period] if reporting_period else [],
            )
            ret = retriever.retrieve(query, filters=filters, mode="bm25_only", top_k=max(2, top_k // 2))
            for ch in ret.evidence:
                citations.append(
                    {
                        "citation_id": ch.citation_id,
                        "chunk_id": ch.chunk_id,
                        "source_id": ch.source_id,
                        "source_index": "base_rag_index",
                        "entity_id": ent.entity_id if ent else ch.company_id,
                        "company_name": ch.company_name,
                        "title": ch.title,
                        "document_type": ch.document_type,
                        "reporting_period": ch.reporting_period,
                        "reporting_scope": ch.reporting_scope,
                        "section_heading": ch.section_heading,
                        "page_numbers": ch.page_numbers,
                        "has_page_numbers": True,
                        "score": ch.bm25_score or 0.0,
                        "document_url": ch.document_url,
                        "excerpt": ch.excerpt,
                    }
                )
        except Exception:
            pass

    return {
        "query": query,
        "entity_id": ent.entity_id if ent else None,
        "citation_count": len(citations[:top_k]),
        "citations": citations[:top_k],
    }
