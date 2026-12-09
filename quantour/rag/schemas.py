"""Shared Pydantic v2 schemas for Quantour Phase 6 RAG & Document Intelligence."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RAG_SCHEMA_VERSION = "phase6-rag-v1"

PageQualityStatus = Literal["good", "ocr_noisy", "low_text", "empty", "inaccessible"]
DocumentStatus = Literal["extracted", "partial_quality_issues", "duplicate", "inaccessible", "failed"]
ChunkType = Literal["narrative", "table", "mixed", "disclaimer_forward_looking"]
ScopeConfidence = Literal["explicit", "inferred", "unknown"]
RetrievalMode = Literal["hybrid", "bm25_only", "vector_only", "insufficient", "disabled"]


class ExtractedTable(BaseModel):
    """Structured financial table preserved alongside its caption, units, and periods."""

    model_config = ConfigDict(extra="forbid")

    table_index: int = Field(ge=0)
    caption: str = ""
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    units_hint: str | None = None
    periods_hint: list[str] = Field(default_factory=list)
    markdown_text: str


class ProcessedPage(BaseModel):
    """Cleaned, quality-scored single PDF page preserving 1-indexed provenance."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    page_number: int = Field(ge=1)
    raw_char_count: int = Field(ge=0)
    cleaned_char_count: int = Field(ge=0)
    cleaned_text: str
    detected_headings: list[str] = Field(default_factory=list)
    section_heading: str = "General Disclosure"
    tables: list[ExtractedTable] = Field(default_factory=list)
    removed_headers_footers: list[str] = Field(default_factory=list)
    quality_status: PageQualityStatus
    quality_score: float = Field(ge=0.0, le=1.0)
    quality_notes: list[str] = Field(default_factory=list)
    is_forward_looking_page: bool = False
    has_management_commentary: bool = False


class ProcessedDocument(BaseModel):
    """Full processed disclosure record linked to Quantour's official source manifest."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    industry_id: str = "telecom"
    company_id: str
    company_name: str
    period_id: str
    source_type: str
    publisher: str
    title: str
    document_url: str | None = None
    publication_date: str | None = None
    local_path: str | None = None
    sha256_checksum: str | None = None
    file_size_bytes: int | None = None
    page_count: int = 0
    extraction_status: DocumentStatus
    duplicate_of_source_id: str | None = None
    near_duplicate_notes: list[str] = Field(default_factory=list)
    pages: list[ProcessedPage] = Field(default_factory=list)
    quality_summary: dict[str, Any] = Field(default_factory=dict)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)
    processed_at: str


class DocumentProcessingReport(BaseModel):
    """Corpus-level summary generated after reproducible offline PDF processing."""

    model_config = ConfigDict(extra="forbid")

    industry_id: str
    total_manifest_sources: int
    extracted_documents: int
    inaccessible_documents: int
    duplicate_documents: int
    total_pages: int
    pages_by_quality: dict[str, int] = Field(default_factory=dict)
    tables_preserved: int = 0
    headers_footers_stripped: int = 0
    inaccessible_source_ids: list[str] = Field(default_factory=list)
    noisy_source_ids: list[str] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


class ChunkerConfig(BaseModel):
    """Configurable token-aware, structure-aware chunking parameters."""

    model_config = ConfigDict(extra="forbid")

    target_tokens: int = Field(default=480, ge=80, le=1200)
    max_tokens: int = Field(default=600, ge=100, le=1600)
    min_tokens: int = Field(default=90, ge=20, le=400)
    overlap_tokens: int = Field(default=80, ge=0, le=300)
    tokenizer_mode: Literal["auto", "hf", "heuristic"] = "auto"
    tokenizer_model_id: str = "BAAI/bge-small-en-v1.5"
    chunk_tables_separately: bool = True
    include_ocr_noisy_chunks: bool = True
    include_empty_pages: bool = False


class DocumentChunk(BaseModel):
    """Deterministic, metadata-rich chunk indexed into FAISS & BM25."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    source_id: str
    industry_id: str
    company_id: str
    company_name: str
    document_title: str
    document_url: str | None = None
    publisher: str
    page_numbers: list[int] = Field(default_factory=list)
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    reporting_period: str
    publication_date: str | None = None
    reporting_scope: str = "unknown"
    reporting_scope_confidence: ScopeConfidence = "unknown"
    section_heading: str
    document_type: str
    chunk_type: ChunkType
    extraction_quality_status: PageQualityStatus
    contains_forward_looking: bool = False
    is_management_commentary: bool = False
    token_count: int = Field(ge=1)
    char_count: int = Field(ge=1)
    chunk_index_in_source: int = Field(ge=0)
    content_hash: str
    text: str
    retrieval_text: str


class ChunkDiffSummary(BaseModel):
    """Incremental chunk diff summary keyed by deterministic chunk_id and content_hash."""

    model_config = ConfigDict(extra="forbid")

    total_new_chunks: int
    reused_unchanged: int
    newly_added_or_modified: int
    removed_chunks: int
    added_chunk_ids: list[str] = Field(default_factory=list)
    removed_chunk_ids: list[str] = Field(default_factory=list)


class EmbeddingConfig(BaseModel):
    """Model-agnostic configuration for batch embedding generation & caching."""

    model_config = ConfigDict(extra="forbid")

    backend: Literal["sentence_transformers", "hashing", "disabled"] = "sentence_transformers"
    model_id: str = "BAAI/bge-small-en-v1.5"
    model_version: str = "1.5"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    batch_size: int = Field(default=32, ge=1, le=512)
    normalize_embeddings: bool = True
    expected_dimension: int | None = None


class IndexManifest(BaseModel):
    """Versioned integrity & compatibility manifest for persisted retrieval artifacts."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = RAG_SCHEMA_VERSION
    index_version: str
    dataset_version: str
    corpus_hash: str
    embedding_backend: str
    embedding_model_id: str
    embedding_model_version: str
    embedding_dimension: int = Field(ge=0)
    normalized_vectors: bool = True
    faiss_metric: Literal["ip_cosine", "none"] = "ip_cosine"
    vector_index_available: bool = True
    chunking_config: dict[str, Any] = Field(default_factory=dict)
    chunk_count: int = Field(ge=0)
    source_count: int = Field(ge=0)
    inaccessible_sources: list[str] = Field(default_factory=list)
    built_at: str
    build_duration_seconds: float = 0.0
    artifact_checksums: dict[str, str] = Field(default_factory=dict)
    artifact_sizes_bytes: dict[str, int] = Field(default_factory=dict)


class IndexCompatibilityReport(BaseModel):
    """Validation result comparing persisted index manifest with live DuckDB state."""

    model_config = ConfigDict(extra="forbid")

    compatible: bool
    index_exists: bool
    dataset_version_match: bool
    checksum_verified: bool
    vector_index_ready: bool
    bm25_ready: bool
    index_version: str | None = None
    index_dataset_version: str | None = None
    live_dataset_version: str | None = None
    embedding_model_id: str | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class RetrievalFilters(BaseModel):
    """Strict metadata restrictions enforced prior to and during retrieval."""

    model_config = ConfigDict(extra="forbid")

    industry_id: str = "telecom"
    company_ids: list[str] = Field(default_factory=list)
    period_ids: list[str] = Field(default_factory=list)
    reporting_scopes: list[str] = Field(default_factory=list)
    document_types: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    exclude_disclaimers: bool = True
    exclude_ocr_noisy: bool = False
    only_management_commentary: bool = False


class RetrievedEvidenceChunk(BaseModel):
    """Single retrieved passage carrying full provenance and fusion diagnostics."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str
    chunk_id: str
    source_id: str
    title: str
    document_url: str | None = None
    publisher: str
    company_id: str
    company_name: str
    reporting_period: str
    publication_date: str | None = None
    reporting_scope: str
    reporting_scope_confidence: ScopeConfidence
    section_heading: str
    document_type: str
    chunk_type: ChunkType
    page_numbers: list[int] = Field(default_factory=list)
    page_range_label: str
    extraction_quality_status: PageQualityStatus
    contains_forward_looking: bool = False
    is_management_commentary: bool = False
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float
    rerank_score: float | None = None
    matched_filters: dict[str, Any] = Field(default_factory=dict)
    excerpt: str
    text: str
    evidence_warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_bm25_match(
        cls,
        chunk: DocumentChunk,
        *,
        citation_id: str,
        score: float,
        rank: int,
        excerpt: str,
        page_numbers: list[int],
        evidence_warnings: list[str] | None = None,
    ) -> "RetrievedEvidenceChunk":
        pages = sorted(set(page_numbers))
        if len(pages) == 1:
            page_label = f"p.{pages[0]}"
        elif pages:
            page_label = "pp." + ", ".join(map(str, pages))
        else:
            page_label = "document"
        return cls(
            citation_id=citation_id,
            chunk_id=chunk.chunk_id,
            source_id=chunk.source_id,
            title=chunk.document_title,
            document_url=chunk.document_url,
            publisher=chunk.publisher,
            company_id=chunk.company_id,
            company_name=chunk.company_name,
            reporting_period=chunk.reporting_period,
            publication_date=chunk.publication_date,
            reporting_scope=chunk.reporting_scope,
            reporting_scope_confidence=chunk.reporting_scope_confidence,
            section_heading=chunk.section_heading,
            document_type=chunk.document_type,
            chunk_type=chunk.chunk_type,
            page_numbers=pages,
            page_range_label=page_label,
            extraction_quality_status=chunk.extraction_quality_status,
            contains_forward_looking=chunk.contains_forward_looking,
            is_management_commentary=chunk.is_management_commentary,
            bm25_score=score,
            bm25_rank=rank,
            rrf_score=0.0,  # This search ranks by BM25 alone.
            excerpt=excerpt,
            text=chunk.text,
            evidence_warnings=evidence_warnings or [],
        )


class RetrievalConflict(BaseModel):
    """Structured conflict or temporal-tension flag across retrieved passages."""

    model_config = ConfigDict(extra="forbid")

    conflict_type: Literal[
        "forward_looking_vs_actual",
        "multi_period_shift",
        "cross_source_divergence",
        "extraction_quality_caveat",
        "scope_caution",
    ]
    severity: Literal["INFO", "WARNING"] = "WARNING"
    citation_ids: list[str] = Field(default_factory=list)
    message: str


class RetrievalResult(BaseModel):
    """End-to-end hybrid retrieval payload with traceability, conflicts, and timing."""

    model_config = ConfigDict(extra="forbid")

    query: str
    normalized_query: str
    resolved_filters: RetrievalFilters
    filter_conflict_reason: str | None = None
    insufficient_evidence: bool = False
    insufficiency_reason: str | None = None
    retrieval_mode: RetrievalMode
    fallback_reason: str | None = None
    index_version: str | None = None
    dataset_version: str | None = None
    embedding_model_id: str | None = None
    total_candidates_after_filter: int = 0
    duplicates_removed: int = 0
    evidence: list[RetrievedEvidenceChunk] = Field(default_factory=list)
    conflicts: list[RetrievalConflict] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
