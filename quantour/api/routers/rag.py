"""FastAPI router exposing Phase 6 Document Intelligence & Hybrid RAG retrieval."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query, Request

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.errors import RateLimitExceededError
from quantour.api.routers.analyst import _get_budget_tracker
from quantour.api.schemas import (
    RagCoverageResponse,
    RagSearchRequest,
    RagSearchResponse,
    RagSourceCoverageItem,
    RagStatusResponse,
)
from quantour.api.utils import sanitize_json_value
from quantour.core.database import QuantourDatabase
from quantour.industries.registry import get_adapter
from quantour.intelligence.rag_grounding import sanitize_retrieved_passages
from quantour.intelligence.semantic_catalog import build_semantic_catalog
from quantour.rag.document_processor import load_processed_documents
from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider
from quantour.rag.index_store import IndexCompatibilityError, IndexIntegrityError, LoadedRAGIndex, check_compatibility, compute_dataset_version, load_index
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievalFilters

router = APIRouter(prefix="/rag", tags=["Document Intelligence (RAG)"])


def get_cached_retriever(
    request: Request,
    settings: ApiSettings,
    db: QuantourDatabase,
) -> tuple[HybridRetriever | None, str | None]:
    """Load and cache verified FAISS/BM25 index + embedding provider per runtime app state."""
    if settings.rag_retrieval_mode == "disabled":
        return None, "RAG retrieval is disabled via QUANTOUR_RAG_RETRIEVAL_MODE=disabled."

    manifest_path = settings.rag_index_dir / "manifest.json"
    try:
        manifest_stat = manifest_path.stat()
    except FileNotFoundError:
        return None, (
            f"RAG retrieval index not built at '{settings.rag_index_dir}'; "
            "run `quantour build-rag-index` to generate document artifacts."
        )

    cache_key = (
        str(settings.rag_index_dir.resolve()),
        str(settings.db_path.resolve()),
        compute_dataset_version(settings.db_path, db=db),
        manifest_stat.st_ino,
        manifest_stat.st_mtime_ns,
        settings.rag_retrieval_mode,
        settings.rag_embedding_backend,
        settings.rag_embedding_model,
        settings.rag_embedding_device,
    )
    cached = getattr(request.app.state, "rag_cache", None)
    if cached and cached[0] == cache_key:
        return cached[1], None

    expected_model = (
        "disabled"
        if settings.rag_retrieval_mode == "bm25_only" or settings.rag_embedding_backend == "disabled"
        else settings.rag_embedding_model
    )
    try:
        loaded: LoadedRAGIndex = load_index(
            settings.rag_index_dir,
            db_path=settings.db_path,
            expected_embedding_model_id=expected_model,
            strict_compatibility=False,
            load_vectors=settings.rag_retrieval_mode != "bm25_only",
        )
    except IndexCompatibilityError as exc:
        return None, str(exc)
    except IndexIntegrityError as exc:
        return None, f"RAG index integrity error: {exc}"

    provider = None
    if loaded.vector_ready and settings.rag_retrieval_mode != "bm25_only":
        provider = build_embedding_provider(
            EmbeddingConfig(
                backend=settings.rag_embedding_backend,  # type: ignore[arg-type]
                model_id=loaded.manifest.embedding_model_id,
                model_version=loaded.manifest.embedding_model_version,
                device=settings.rag_embedding_device,  # type: ignore[arg-type]
            )
        )

    retriever = HybridRetriever(
        loaded,
        embedding_provider=provider,
        catalog=build_semantic_catalog(db=db, db_path=settings.db_path),
        rrf_k=settings.rag_rrf_k,
    )
    request.app.state.rag_cache = (cache_key, retriever)
    return retriever, None


@router.get(
    "/status",
    response_model=RagStatusResponse,
    summary="RAG index integrity, version compatibility, and artifact telemetry",
)
def get_rag_status(
    request: Request,
    industry_id: str | None = Query(
        default=None,
        description="Optional industry vertical filter for industry-scoped chunk and source counts.",
    ),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> RagStatusResponse:
    """Inspect RAG index readiness without crashing dashboards if index artifacts are absent."""
    norm_industry = validate_supported_industry(industry_id) if industry_id is not None else None
    expected_model = (
        "disabled"
        if settings.rag_retrieval_mode == "bm25_only" or settings.rag_embedding_backend == "disabled"
        else settings.rag_embedding_model
    )
    compat = check_compatibility(
        settings.rag_index_dir,
        db_path=settings.db_path,
        expected_embedding_model_id=expected_model,
    )
    retriever, load_err = get_cached_retriever(request, settings, db)
    if retriever is None:
        return RagStatusResponse(
            status="unavailable",
            compatible=False,
            index_exists=compat.index_exists,
            dataset_version_match=compat.dataset_version_match,
            checksum_verified=compat.checksum_verified,
            vector_index_ready=False,
            bm25_ready=False,
            configured_retrieval_mode=settings.rag_retrieval_mode,
            active_retrieval_mode="disabled" if settings.rag_retrieval_mode == "disabled" else "unavailable",
            index_version=compat.index_version,
            index_dataset_version=compat.index_dataset_version,
            live_dataset_version=compat.live_dataset_version,
            embedding_model_id=compat.embedding_model_id,
            warnings=compat.warnings,
            errors=compat.errors or ([load_err] if load_err else []),
        )

    m = retriever.index.manifest
    vec_ready = bool(
        retriever.index.vector_ready
        and retriever.embedding_provider is not None
        and retriever.embedding_provider.is_available()
        and settings.rag_retrieval_mode != "bm25_only"
    )
    active_mode = (
        "hybrid"
        if (vec_ready and settings.rag_retrieval_mode in {"auto", "hybrid"})
        else ("vector_only" if (vec_ready and settings.rag_retrieval_mode == "vector_only") else "bm25_only")
    )
    status_label = "ready" if vec_ready else "degraded_bm25_only"
    chunk_count = m.chunk_count
    source_count = m.source_count
    inaccessible_sources = list(m.inaccessible_sources)
    if norm_industry is not None:
        manifest_sources = get_adapter(norm_industry).get_sources()
        manifest_source_ids = {s.source_id for s in manifest_sources}
        industry_chunks = [
            ch
            for ch in retriever.index.chunks
            if getattr(ch, "industry_id", None) == norm_industry or ch.source_id in manifest_source_ids
        ]
        chunk_count = len(industry_chunks)
        source_count = len({ch.source_id for ch in industry_chunks})
        inaccessible_sources = [s for s in m.inaccessible_sources if s in manifest_source_ids]

    return RagStatusResponse(
        status=status_label,
        compatible=compat.compatible,
        index_exists=True,
        dataset_version_match=compat.dataset_version_match,
        checksum_verified=compat.checksum_verified,
        vector_index_ready=vec_ready,
        bm25_ready=retriever.index.bm25_ready,
        configured_retrieval_mode=settings.rag_retrieval_mode,
        active_retrieval_mode=active_mode,
        index_version=m.index_version,
        index_dataset_version=m.dataset_version,
        live_dataset_version=compat.live_dataset_version,
        embedding_backend=m.embedding_backend,
        embedding_model_id=m.embedding_model_id,
        embedding_dimension=m.embedding_dimension,
        chunk_count=chunk_count,
        source_count=source_count,
        inaccessible_sources=inaccessible_sources,
        built_at=m.built_at,
        artifact_sizes_bytes=dict(m.artifact_sizes_bytes),
        warnings=compat.warnings,
        errors=compat.errors,
    )


@router.get(
    "/coverage",
    response_model=RagCoverageResponse,
    summary="Document processing quality and chunk distribution per official disclosure",
)
def get_rag_coverage(
    request: Request,
    industry_id: str = Query(default="telecom"),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> RagCoverageResponse:
    """Return document processing quality status and indexed chunk counts across official filings."""
    norm_industry = validate_supported_industry(industry_id)
    adapter = get_adapter(norm_industry)
    manifest_sources = adapter.get_sources()
    manifest_source_ids = {s.source_id for s in manifest_sources}
    company_map = {c.company_id: c.company_name for c in adapter.get_companies()}
    company_map["industry_regulator"] = (
        "RBI (Reserve Bank of India)" if norm_industry == "banking" else "TRAI (Industry Regulator)"
    )

    retriever, _ = get_cached_retriever(request, settings, db)
    chunks = [
        ch
        for ch in (retriever.index.chunks if retriever is not None else [])
        if getattr(ch, "industry_id", None) == norm_industry or ch.source_id in manifest_source_ids
    ]
    chunks_by_source: dict[str, list] = {}
    chunks_by_type: Counter[str] = Counter()
    chunks_by_quality: Counter[str] = Counter()
    for ch in chunks:
        chunks_by_source.setdefault(ch.source_id, []).append(ch)
        chunks_by_type[ch.chunk_type] += 1
        chunks_by_quality[ch.extraction_quality_status] += 1

    processed_docs = {}
    try:
        for doc in load_processed_documents(settings.rag_processed_dir, industry_id=norm_industry):
            processed_docs[doc.source_id] = doc
    except FileNotFoundError:
        pass

    items: list[RagSourceCoverageItem] = []
    indexed_sources = 0
    inaccessible_sources = 0
    for src in manifest_sources:
        cid = src.company_id or "industry_regulator"
        src_chunks = chunks_by_source.get(src.source_id, [])
        pdoc = processed_docs.get(src.source_id)
        if src_chunks:
            indexed_sources += 1
        if pdoc is not None:
            ext_status = pdoc.extraction_status
            page_cnt = pdoc.page_count
            pages_by_qual = dict(pdoc.quality_summary.get("pages_by_quality", {}))
        elif src_chunks:
            ext_status = "extracted"
            page_cnt = max(c.page_end for c in src_chunks)
            pages_by_qual = {}
        elif src.expected_status == "not_published":
            ext_status = "inaccessible"
            page_cnt = 0
            pages_by_qual = {}
        else:
            ext_status = "not_indexed"
            page_cnt = 0
            pages_by_qual = {}

        if ext_status == "inaccessible":
            inaccessible_sources += 1

        items.append(
            RagSourceCoverageItem(
                source_id=src.source_id,
                company_id=cid,
                company_name=company_map.get(cid, cid),
                period_id=src.period_id,
                source_type=src.source_type,
                title=src.title,
                document_url=src.document_url,
                publication_date=src.publication_date.isoformat() if src.publication_date else None,
                extraction_status=ext_status,
                page_count=page_cnt,
                chunk_count=len(src_chunks),
                table_chunks=sum(1 for c in src_chunks if c.chunk_type == "table"),
                narrative_chunks=sum(1 for c in src_chunks if c.chunk_type in {"narrative", "mixed"}),
                disclaimer_chunks=sum(
                    1 for c in src_chunks if c.chunk_type == "disclaimer_forward_looking"
                ),
                pages_by_quality=pages_by_qual,
            )
        )

    return RagCoverageResponse(
        industry_id=norm_industry,
        index_version=retriever.index.manifest.index_version if retriever else None,
        total_manifest_sources=len(manifest_sources),
        indexed_sources=indexed_sources,
        inaccessible_sources=inaccessible_sources,
        total_chunks=len(chunks),
        chunks_by_type=dict(sorted(chunks_by_type.items())),
        chunks_by_quality=dict(sorted(chunks_by_quality.items())),
        documents=items,
    )


@router.post(
    "/search",
    response_model=RagSearchResponse,
    summary="Metadata-filtered hybrid BM25 + FAISS document passage search",
)
def search_documents(
    payload: RagSearchRequest,
    request: Request,
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> RagSearchResponse:
    """Execute read-only hybrid retrieval with metadata filters, RRF trace, and injection defense."""
    norm_industry = validate_supported_industry(payload.industry_id)
    tracker = _get_budget_tracker(request, settings)
    allowed, _rem = tracker.check_request_rate()
    if not allowed:
        raise RateLimitExceededError(
            f"RAG/Analyst rate limit exceeded ({settings.analyst_rate_limit_rpm} requests/minute).",
            details={"rate_limit_rpm": settings.analyst_rate_limit_rpm},
        )

    retriever, err = get_cached_retriever(request, settings, db)
    if retriever is None:
        return RagSearchResponse(
            industry_id=norm_industry,
            query=payload.query,
            normalized_query=payload.query.strip(),
            insufficient_evidence=True,
            insufficiency_reason=err or "RAG retrieval index is unavailable.",
            retrieval_mode="disabled" if settings.rag_retrieval_mode == "disabled" else "insufficient",
            diagnostics=[
                {"code": "RAG_INDEX_UNAVAILABLE", "severity": "WARNING", "message": err or "Unavailable"}
            ],
        )

    filters = RetrievalFilters(
        industry_id=norm_industry,
        company_ids=payload.company_ids,
        period_ids=payload.period_ids,
        reporting_scopes=payload.reporting_scopes,
        document_types=payload.document_types,
        source_ids=payload.source_ids,
        exclude_disclaimers=payload.exclude_disclaimers,
        exclude_ocr_noisy=payload.exclude_ocr_noisy,
        only_management_commentary=payload.only_management_commentary,
    )
    res = retriever.retrieve(
        payload.query,
        filters=filters,
        mode=payload.mode,
        top_k=payload.top_k,
        bm25_candidates=settings.rag_bm25_candidates,
        vector_candidates=settings.rag_vector_candidates,
        use_reranker=payload.use_reranker,
    )
    sanitized_ev, inj_diags = sanitize_retrieved_passages(res.evidence)
    all_diags = list(res.diagnostics) + [d.to_dict() for d in inj_diags]
    insufficient = res.insufficient_evidence or (not sanitized_ev)
    insuf_reason = res.insufficiency_reason or (
        "All matching passages were quarantined for embedded instruction-injection safety."
        if res.evidence and not sanitized_ev
        else None
    )

    body = {
        "industry_id": norm_industry,
        "query": res.query,
        "normalized_query": res.normalized_query,
        "resolved_filters": res.resolved_filters.model_dump(),
        "filter_conflict_reason": res.filter_conflict_reason,
        "insufficient_evidence": insufficient,
        "insufficiency_reason": insuf_reason,
        "retrieval_mode": res.retrieval_mode,
        "fallback_reason": res.fallback_reason,
        "index_version": res.index_version,
        "dataset_version": res.dataset_version,
        "embedding_model_id": res.embedding_model_id,
        "total_candidates_after_filter": res.total_candidates_after_filter,
        "duplicates_removed": res.duplicates_removed,
        "evidence": [e.model_dump() for e in sanitized_ev],
        "conflicts": [c.model_dump() for c in res.conflicts],
        "diagnostics": all_diags,
        "latency_ms": res.latency_ms,
        "stage_timings_ms": res.stage_timings_ms,
    }
    return RagSearchResponse.model_validate(sanitize_json_value(body))
