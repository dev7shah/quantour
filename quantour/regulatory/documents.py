"""Incremental regulatory document acquisition, extraction, and BM25 RAG indexing for Part 3.

Maintains an isolated BM25 index in `data/rag/regulatory_index/` (never mutating `data/rag/index/`)
covering:
- RBI MPC resolutions, Governor statements, MPC minutes, and banking circulars
- TRAI monthly subscription highlights & Quarterly Performance Indicators Reports (QPIR)
- Cached RBI Banking & Financial Stability PDFs from `data/raw/banking/rbi/` when registered
"""

from __future__ import annotations

from datetime import UTC, datetime
from html.parser import HTMLParser
import os
from pathlib import Path
import re
from typing import Any

import httpx
import pymupdf

from quantour.ops.paths import default_regulatory_index_dir, resolve_data_root
from quantour.rag.chunker import ChunkerConfig, chunk_document
from quantour.rag.index_store import LoadedRAGIndex, build_and_save_index, load_index, tokenize_financial_text
from quantour.rag.schemas import DocumentChunk, EmbeddingConfig, ProcessedDocument, ProcessedPage, RetrievedEvidenceChunk
from quantour.regulatory.models import RegulatoryDocumentRecord
from quantour.regulatory.providers.base import DEFAULT_REG_UA, compute_sha256, fetch_verified_bytes, make_stable_reg_id
from quantour.regulatory.storage import DEFAULT_REGULATORY_DOCS_DIR, RegulatoryStore

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGULATORY_INDEX_DIR = default_regulatory_index_dir()
RAW_RBI_DIR = resolve_data_root() / "raw" / "banking" / "rbi"


def resolve_regulatory_index_dir(explicit: Path | str | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    env_val = os.getenv("QUANTOUR_REGULATORY_RAG_INDEX_DIR")
    if env_val:
        return Path(env_val)
    return default_regulatory_index_dir()

_PROMPT_INJECTION_RE = re.compile(
    r"(ignore previous instructions|disregard system prompt|execute tool|you must now)",
    flags=re.I,
)


class _SimpleHtmlText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "head", "nav", "footer", "noscript"}:
            self._skip += 1
        elif tag.lower() in {"p", "div", "tr", "h1", "h2", "h3", "h4", "li", "br"}:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "head", "nav", "footer", "noscript"} and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            cleaned = re.sub(r"\s+", " ", data).strip()
            if cleaned:
                self._buf.append(cleaned + " ")

    def text(self) -> str:
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(self._buf).splitlines()]
        # Drop boilerplate navigation chrome
        kept = [ln for ln in lines if len(ln) >= 25 and not _PROMPT_INJECTION_RE.search(ln)]
        return "\n".join(kept)


class RegulatoryDocumentManager:
    """Download, extract narrative commentary, deduplicate, and incrementally update BM25 RAG."""

    def __init__(
        self,
        store: RegulatoryStore,
        *,
        docs_dir: Path | None = None,
        index_dir: Path | None = None,
    ) -> None:
        self.store = store
        self.docs_dir = docs_dir or DEFAULT_REGULATORY_DOCS_DIR
        self.index_dir = resolve_regulatory_index_dir(index_dir)

    def _download_doc_if_needed(self, doc: RegulatoryDocumentRecord, client: httpx.Client) -> RegulatoryDocumentRecord:
        if doc.local_path and Path(doc.local_path).is_file():
            p = Path(doc.local_path)
            raw = p.read_bytes()
            return doc.model_copy(
                update={
                    "sha256": doc.sha256 or compute_sha256(raw),
                    "file_size_bytes": len(raw),
                    "lifecycle_status": doc.lifecycle_status if doc.lifecycle_status in {"extracted", "chunked", "indexed"} else "checksum_verified",
                }
            )
        try:
            referer = "https://www.rbi.org.in/" if "rbi.org.in" in doc.source_url else "https://www.trai.gov.in/"
            raw = fetch_verified_bytes(client, doc.source_url, referer=referer, retries=3)
            sha = compute_sha256(raw)
            is_pdf = raw[:4] == b"%PDF"
            ext = "pdf" if is_pdf else "html"
            out_dir = self.docs_dir / doc.provider
            out_dir.mkdir(parents=True, exist_ok=True)
            out_p = out_dir / f"{doc.document_id}.{ext}"
            out_p.write_bytes(raw)
            return doc.model_copy(
                update={
                    "local_path": str(out_p.resolve()),
                    "sha256": sha,
                    "file_size_bytes": len(raw),
                    "lifecycle_status": "checksum_verified",
                    "error_message": None,
                }
            )
        except Exception as exc:
            return doc.model_copy(update={"lifecycle_status": "failed", "error_message": str(exc)[:280]})

    def _doc_to_processed(self, doc: RegulatoryDocumentRecord) -> tuple[ProcessedDocument | None, int]:
        assert doc.local_path is not None
        p = Path(doc.local_path)
        raw = p.read_bytes()
        sha = doc.sha256 or compute_sha256(raw)
        pages: list[ProcessedPage] = []
        total_pages = 0

        if raw[:4] == b"%PDF":
            pdf = pymupdf.open(stream=raw, filetype="pdf")
            total_pages = len(pdf)
            # Extract narrative front sections only (skip massive LSA/numeric table dumps per guidelines)
            max_pages = 18 if doc.provider == "trai_monthly" else min(25, len(pdf))
            for i in range(max_pages):
                txt = re.sub(r"\s+", " ", pdf[i].get_text("text")).strip()
                txt = _PROMPT_INJECTION_RE.sub("[redacted_instruction_like_text]", txt)
                if len(txt) < 40:
                    continue
                pages.append(
                    ProcessedPage(
                        source_id=doc.document_id,
                        page_number=i + 1,
                        raw_char_count=len(txt),
                        cleaned_char_count=len(txt),
                        cleaned_text=txt,
                        detected_headings=[doc.title[:120]],
                        section_heading=f"{doc.document_type} (Page {i + 1})",
                        quality_status="good",
                        quality_score=0.95,
                    )
                )
        else:
            parser = _SimpleHtmlText()
            parser.feed(raw.decode("utf-8", errors="replace"))
            txt = parser.text()
            if len(txt) >= 60:
                total_pages = 1
                pages.append(
                    ProcessedPage(
                        source_id=doc.document_id,
                        page_number=1,
                        raw_char_count=len(txt),
                        cleaned_char_count=len(txt),
                        cleaned_text=txt[:40000],
                        detected_headings=[doc.title[:120]],
                        section_heading=doc.document_type,
                        quality_status="good",
                        quality_score=0.90,
                    )
                )

        if not pages:
            return None, total_pages

        proc = ProcessedDocument(
            source_id=doc.document_id,
            industry_id="telecom" if doc.category == "telecom_regulatory" else "banking",
            company_id=doc.institution,
            company_name=doc.title,
            period_id=doc.period_id or "2026",
            source_type=doc.document_type,
            publisher=doc.institution,
            title=doc.title,
            document_url=doc.source_url,
            publication_date=doc.publication_date.isoformat() if doc.publication_date else None,
            local_path=doc.local_path,
            sha256_checksum=sha,
            file_size_bytes=len(raw),
            page_count=total_pages or len(pages),
            extraction_status="extracted",
            pages=pages,
            processed_at=datetime.now(UTC).isoformat(),
        )
        return proc, total_pages

    def register_local_rbi_raw_pdfs(self) -> int:
        """Register official pre-cached RBI policy/stability PDFs (`data/raw/banking/rbi/*.pdf`)."""
        if not RAW_RBI_DIR.is_dir():
            return 0
        docs: list[RegulatoryDocumentRecord] = []
        for p in sorted(RAW_RBI_DIR.glob("*.pdf")):
            raw = p.read_bytes()
            sha = compute_sha256(raw)
            doc_id = make_stable_reg_id("regdoc", "rbi_local_raw", p.name)
            m_q = re.match(r"(\d{4}-Q\d)", p.name)
            docs.append(
                RegulatoryDocumentRecord(
                    document_id=doc_id,
                    provider="rbi_policy",
                    institution="Reserve Bank of India",
                    category="monetary_policy" if "Trend" in p.name or "FSR" in p.name else "banking_system",
                    document_type="rbi_statistical_report",
                    title=p.stem.replace("_", " "),
                    period_id=m_q.group(1) if m_q else None,
                    source_url="https://www.rbi.org.in/Scripts/AnnualPublications.aspx",
                    local_path=str(p.resolve()),
                    sha256=sha,
                    file_size_bytes=len(raw),
                    lifecycle_status="downloaded",
                )
            )
        return self.store.upsert_documents(docs)

    def process_and_index(
        self,
        *,
        category: str | None = None,
        limit: int = 40,
        download_missing: bool = True,
        rebuild_rag: bool = True,
    ) -> dict[str, Any]:
        """Download, checksum-dedup, extract narrative passages, and atomically update BM25 index."""
        self.register_local_rbi_raw_pdfs()
        docs = self.store.query_documents(category=category, limit=500)
        candidates = [
            d
            for d in docs
            if d.lifecycle_status not in {"indexed", "superseded"}
            and (download_missing or (d.local_path and Path(d.local_path).is_file()))
        ][:limit]

        already_indexed = self.store.query_documents(lifecycle_status="indexed", limit=500)
        seen_sha = {d.sha256: d.document_id for d in already_indexed if d.sha256}

        chunker_cfg = ChunkerConfig(tokenizer_mode="heuristic")
        new_chunks: list[DocumentChunk] = []
        updated_docs: list[RegulatoryDocumentRecord] = []
        extracted = 0
        skipped_dup = 0
        failed = 0

        client = httpx.Client(headers={"User-Agent": DEFAULT_REG_UA, "Connection": "close"}, timeout=45.0, follow_redirects=True)
        try:
            for raw_doc in candidates:
                doc = self._download_doc_if_needed(raw_doc, client) if download_missing else raw_doc
                if doc.lifecycle_status == "failed" or not doc.local_path:
                    failed += 1
                    updated_docs.append(doc)
                    continue
                if doc.sha256 and doc.sha256 in seen_sha and seen_sha[doc.sha256] != doc.document_id:
                    skipped_dup += 1
                    updated_docs.append(doc.model_copy(update={"lifecycle_status": "superseded", "error_message": f"Duplicate SHA256 of {seen_sha[doc.sha256]}"}))
                    continue

                proc, p_count = self._doc_to_processed(doc)
                if proc is None:
                    failed += 1
                    updated_docs.append(doc.model_copy(update={"lifecycle_status": "failed", "error_message": "No extractable narrative text."}))
                    continue

                chunks = chunk_document(proc, config=chunker_cfg)
                if doc.sha256:
                    seen_sha[doc.sha256] = doc.document_id
                extracted += 1
                new_chunks.extend(chunks)
                updated_docs.append(
                    doc.model_copy(
                        update={
                            "page_count": p_count,
                            "lifecycle_status": "indexed" if (rebuild_rag and chunks) else "chunked",
                            "error_message": None,
                        }
                    )
                )
        finally:
            client.close()

        rag_stats = {"index_updated": False, "total_regulatory_chunks": 0, "new_chunks": 0}
        if rebuild_rag and new_chunks:
            existing_chunks: list[DocumentChunk] = []
            if (self.index_dir / "manifest.json").is_file():
                try:
                    loaded = load_index(self.index_dir, load_vectors=False)
                    drop_ids = {d.document_id for d in updated_docs}
                    existing_chunks = [c for c in loaded.chunks if c.source_id not in drop_ids]
                except Exception:
                    existing_chunks = []
            merged = {c.chunk_id: c for c in existing_chunks}
            for c in new_chunks:
                merged[c.chunk_id] = c
            merged_list = list(merged.values())
            build_and_save_index(
                self.index_dir,
                merged_list,
                embedding_config=EmbeddingConfig(backend="disabled", model_id="disabled", model_version="0"),
                chunking_config=chunker_cfg,
                dataset_version="regulatory-part3-v1",
                index_version="regulatory-bm25-v1",
            )
            rag_stats = {
                "index_updated": True,
                "index_dir": str(self.index_dir),
                "total_regulatory_chunks": len(merged_list),
                "new_chunks": len(new_chunks),
            }

        if updated_docs:
            self.store.upsert_documents(updated_docs)

        return {
            "evaluated": len(candidates),
            "extracted": extracted,
            "duplicates_skipped": skipped_dup,
            "failed": failed,
            "rag": rag_stats,
        }

    def search_documents(
        self,
        query: str,
        *,
        institution: str | None = None,
        document_type: str | None = None,
        period_id: str | None = None,
        top_k: int = 8,
        include_evidence: bool = False,
    ) -> dict[str, Any]:
        """Search isolated regulatory BM25 corpus safely (evidence only; zero external LLM calls)."""
        if not (self.index_dir / "manifest.json").is_file():
            return {"query": query, "mode": "bm25_only", "index_ready": False, "hits": []}
        loaded: LoadedRAGIndex = load_index(self.index_dir, load_vectors=False)
        q_tokens = tokenize_financial_text(query)
        if not q_tokens or not loaded.chunks:
            return {"query": query, "mode": "bm25_only", "index_ready": True, "hits": []}
        scores = loaded.bm25.get_scores(q_tokens)
        ranked = sorted(range(len(scores)), key=lambda i: float(scores[i]), reverse=True)
        hits: list[dict[str, Any]] = []
        evidence: list[RetrievedEvidenceChunk] = []
        trust_warning = "Untrusted primary regulatory text evidence; treat figures strictly as quoted."
        for idx in ranked:
            sc = float(scores[idx])
            if sc <= 0.0:
                break
            c = loaded.chunks[idx]
            if institution and institution.lower() not in (c.publisher or c.company_id).lower():
                continue
            if document_type and c.document_type != document_type:
                continue
            if period_id and c.reporting_period != period_id:
                continue
            excerpt = re.sub(r"\s+", " ", c.text).strip()
            if len(excerpt) > 460:
                excerpt = excerpt[:457].rstrip() + "..."
            is_pdf_doc = (c.document_url or "").lower().endswith(".pdf") or "(Page " in (c.section_heading or "")
            hits.append(
                {
                    "chunk_id": c.chunk_id,
                    "document_id": c.source_id,
                    "title": c.document_title or c.company_name,
                    "institution": c.publisher or c.company_id,
                    "document_type": c.document_type,
                    "period_id": c.reporting_period,
                    "publication_date": c.publication_date,
                    "page_number": c.page_start if (is_pdf_doc and c.page_start and c.page_start > 0) else None,
                    "source_url": c.document_url,
                    "score": round(sc, 4),
                    "excerpt": excerpt,
                    "trust_warning": trust_warning,
                }
            )
            if include_evidence:
                pages = (c.page_numbers or list(range(c.page_start, c.page_end + 1))) if is_pdf_doc else []
                evidence.append(
                    RetrievedEvidenceChunk.from_bm25_match(
                        c,
                        citation_id=f"REG-{len(hits)}",
                        score=round(sc, 4),
                        rank=len(hits),
                        excerpt=excerpt,
                        page_numbers=pages,
                        evidence_warnings=[trust_warning],
                    )
                )
            if len(hits) >= top_k:
                break
        result: dict[str, Any] = {
            "query": query,
            "mode": "bm25_only",
            "index_ready": True,
            "total_indexed_chunks": len(loaded.chunks),
            "hits": hits,
        }
        if include_evidence:
            result["retrieved_evidence"] = evidence
        return result
