"""Phase 6 tests for R6/R7 hybrid retrieval, strict metadata filters, R11 BM25 fallback, and R12 evaluation."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

HAS_FAISS = importlib.util.find_spec("faiss") is not None

from quantour.rag.chunker import ChunkerConfig
from quantour.rag.embeddings import DeterministicHashingEmbeddingProvider, DisabledEmbeddingProvider
from quantour.rag.evaluation import run_retrieval_evaluation
from quantour.rag.index_store import build_and_save_index
from quantour.rag.retriever import (
    HybridRetriever,
    derive_retrieval_filters,
    filter_candidate_positions,
    normalize_and_expand_query,
)
from quantour.rag.schemas import DocumentChunk, RetrievalFilters


def _build_fixture_chunks() -> list[DocumentChunk]:
    return [
        DocumentChunk(
            chunk_id="chk_airtel_a2p",
            source_id="airtel_ir_pack_2026_q3",
            industry_id="telecom",
            company_id="airtel",
            company_name="Bharti Airtel",
            document_title="Airtel Q2 FY27 IR Pack",
            publisher="Bharti Airtel",
            page_numbers=[22],
            page_start=22,
            page_end=22,
            reporting_period="2026-Q3",
            reporting_scope="unknown",
            reporting_scope_confidence="unknown",
            section_heading="Digital Innovations & Regulatory Updates",
            document_type="investor_presentation",
            chunk_type="narrative",
            extraction_quality_status="good",
            is_management_commentary=True,
            contains_forward_looking=False,
            token_count=28,
            char_count=150,
            chunk_index_in_source=0,
            content_hash="h_airtel_a2p",
            text="A termination charge of Rs 0.05 per minute on A2P calls was introduced to deter spam misuse.",
            retrieval_text="Bharti Airtel 2026-Q3 A2P call termination charge Rs 0.05 per minute spam deterrent",
        ),
        DocumentChunk(
            chunk_id="chk_jio_fwa",
            source_id="jio_presentation_2026_q3",
            industry_id="telecom",
            company_id="jio",
            company_name="Reliance Jio",
            document_title="Jio Q2 FY27 Presentation",
            publisher="Reliance Jio",
            page_numbers=[8],
            page_start=8,
            page_end=8,
            reporting_period="2026-Q3",
            reporting_scope="digital_services_jpl",
            reporting_scope_confidence="explicit",
            section_heading="Home Broadband & AirFiber",
            document_type="investor_presentation",
            chunk_type="narrative",
            extraction_quality_status="good",
            is_management_commentary=True,
            contains_forward_looking=True,
            token_count=25,
            char_count=140,
            chunk_index_in_source=0,
            content_hash="h_jio_fwa",
            text="Jio AirFiber UBR fixed wireless access plans expect 100 Mn connected homes long term.",
            retrieval_text="Reliance Jio 2026-Q3 AirFiber UBR fixed wireless access target plans forward looking",
        ),
        DocumentChunk(
            chunk_id="chk_vi_ocr_noisy",
            source_id="vi_bse_fin_2026_q2",
            industry_id="telecom",
            company_id="vi",
            company_name="Vodafone Idea",
            document_title="Vi BSE Financial Filing Q1 FY27",
            publisher="Vodafone Idea",
            page_numbers=[3],
            page_start=3,
            page_end=3,
            reporting_period="2026-Q2",
            reporting_scope="consolidated_india",
            reporting_scope_confidence="explicit",
            section_heading="Auditor Review Report",
            document_type="financial_results",
            chunk_type="narrative",
            extraction_quality_status="ocr_noisy",
            is_management_commentary=False,
            contains_forward_looking=False,
            token_count=22,
            char_count=125,
            chunk_index_in_source=0,
            content_hash="h_vi_ocr",
            text="Auditor review note regarding AGR deferred liability and equity infusion commitments.",
            retrieval_text="Vodafone Idea 2026-Q2 AGR liability auditor note",
        ),
        DocumentChunk(
            chunk_id="chk_vi_dup_copy",
            source_id="vi_pr_2026_q1",
            industry_id="telecom",
            company_id="vi",
            company_name="Vodafone Idea",
            document_title="Vi Q4 FY26 Media Release",
            publisher="Vodafone Idea",
            page_numbers=[1],
            page_start=1,
            page_end=1,
            reporting_period="2026-Q1",
            reporting_scope="consolidated_india",
            reporting_scope_confidence="explicit",
            section_heading="Turnaround Highlights",
            document_type="media_release",
            chunk_type="narrative",
            extraction_quality_status="good",
            is_management_commentary=True,
            token_count=20,
            char_count=110,
            chunk_index_in_source=0,
            content_hash="h_vi_pr",
            text="AGR resolution strengthens balance sheet and Aditya Birla Group commits USD 500 mn equity infusion.",
            retrieval_text="Vodafone Idea 2026-Q1 AGR resolution Aditya Birla Group equity infusion 500 mn",
        ),
        DocumentChunk(
            chunk_id="chk_airtel_disclaimer",
            source_id="airtel_ir_pack_2026_q3",
            industry_id="telecom",
            company_id="airtel",
            company_name="Bharti Airtel",
            document_title="Airtel Q2 FY27 IR Pack",
            publisher="Bharti Airtel",
            page_numbers=[2],
            page_start=2,
            page_end=2,
            reporting_period="2026-Q3",
            reporting_scope="unknown",
            reporting_scope_confidence="unknown",
            section_heading="Safe Harbor",
            document_type="investor_presentation",
            chunk_type="disclaimer_forward_looking",
            extraction_quality_status="good",
            contains_forward_looking=True,
            is_management_commentary=False,
            token_count=24,
            char_count=120,
            chunk_index_in_source=1,
            content_hash="h_airtel_disc",
            text="Safe harbor disclaimer: forward-looking risks and uncertainties.",
            retrieval_text="Safe harbor cautionary statement forward-looking disclaimer",
        ),
    ]


def test_selected_regulatory_filing_can_discuss_a_named_company() -> None:
    source = "trai_qpir_2026_q3"
    selected = RetrievalFilters(source_ids=[source])
    resolved, conflict = derive_retrieval_filters("Reliance Jio wireless subscriber market share", explicit_filters=selected)
    assert not conflict
    assert resolved.source_ids == [source]
    assert resolved.company_ids == []

    explicit_company = RetrievalFilters(source_ids=[source], company_ids=["jio"])
    resolved, conflict = derive_retrieval_filters("Reliance Jio wireless subscriber market share",
                                                   explicit_filters=explicit_company)
    assert not conflict and resolved.company_ids == ["jio"]


def test_query_expansion_strict_metadata_filters_reranking_and_bm25_fallback(tmp_path: Path) -> None:
    """Retriever enforces strict pre-filters, refuses unknown-scope matches on explicit scopes, and falls back to BM25."""
    chunks = _build_fixture_chunks()
    provider = DeterministicHashingEmbeddingProvider(model_id="quantour-hash-384-v1", dimension=384)
    vecs = provider.embed_documents([c.retrieval_text for c in chunks]) if HAS_FAISS else None
    idx = build_and_save_index(
        tmp_path / "idx",
        chunks,
        vectors=vecs,
        provider=provider if HAS_FAISS else None,
        chunking_config=ChunkerConfig(tokenizer_mode="heuristic"),
        inaccessible_sources=["trai_qpir_2026_q3"],
        dataset_version="ds_test",
    )

    expanded, cues = normalize_and_expand_query("Jio fixed wireless FWA commentary in Q2 FY27")
    assert "AirFiber" in expanded
    assert "jio" in cues["resolved_companies"]
    assert "2026-Q3" in cues["resolved_periods"]

    # Unknown scope chunk must NEVER match explicit reporting_scopes filter
    allowed, reasons = filter_candidate_positions(
        chunks, RetrievalFilters(company_ids=["airtel"], reporting_scopes=["india_mobile"])
    )
    assert allowed == set()
    assert reasons["scope_mismatch"] == 2

    retriever = HybridRetriever(idx, embedding_provider=provider)
    expected_mode = "hybrid" if HAS_FAISS else "bm25_only"
    res_hybrid = retriever.retrieve("Airtel A2P spam termination in Q2 FY27", top_k=3, mode=expected_mode, use_reranker=True)
    assert res_hybrid.insufficient_evidence is False
    assert res_hybrid.retrieval_mode == expected_mode
    assert res_hybrid.evidence[0].chunk_id == "chk_airtel_a2p"
    assert res_hybrid.evidence[0].rerank_score is not None

    modes = ("bm25_only", "vector_only", "hybrid") if HAS_FAISS else ("bm25_only",)
    for mode in modes:
        for query in ("How do I make sourdough bread?", "What did Airtel disclose about sourdough bread in 2026-Q3?"):
            result = retriever.retrieve(query, mode=mode)
            assert result.insufficient_evidence and not result.evidence
    for quarter in ("2030-Q4", "Q4 2030", "Q3 FY31"):
        result = retriever.retrieve(f"What did Airtel say about capex in {quarter}?")
        assert result.resolved_filters.period_ids == ["2030-Q4"]
        assert result.insufficient_evidence and not result.evidence

    # Disclaimers excluded by default unless explicitly asked for Safe Harbor
    assert all(ev.chunk_type != "disclaimer_forward_looking" for ev in res_hybrid.evidence)
    res_disc = retriever.retrieve("Airtel Safe Harbor disclaimer 2026-Q3", top_k=3)
    assert any(ev.chunk_id == "chk_airtel_disclaimer" for ev in res_disc.evidence)

    # Strict empty intersection abstains rather than widening period filter
    res_empty = retriever.retrieve(
        "Airtel A2P spam",
        filters=RetrievalFilters(company_ids=["airtel"], period_ids=["2024-Q1"]),
    )
    assert res_empty.insufficient_evidence is True
    assert res_empty.retrieval_mode == "insufficient"

    # Unpublished TRAI QPIR 2026-Q3 abstains explicitly
    res_unpub = retriever.retrieve("TRAI QPIR 2026-Q3 license fee report")
    assert res_unpub.insufficient_evidence is True
    assert "trai_qpir_2026_q3" in (res_unpub.insufficiency_reason or "")

    # OCR noisy warning surfaces cleanly
    res_ocr = retriever.retrieve("Vodafone Idea AGR equity", filters=RetrievalFilters(company_ids=["vi"]))
    assert any(c.conflict_type == "extraction_quality_caveat" for c in res_ocr.conflicts)

    # R11: Disabled embedding provider falls back cleanly to BM25-only retrieval
    bm25_retriever = HybridRetriever(idx, embedding_provider=DisabledEmbeddingProvider())
    res_fallback = bm25_retriever.retrieve("Vi AGR equity infusion 500 mn", mode="auto", top_k=2)
    assert res_fallback.retrieval_mode == "bm25_only"
    assert res_fallback.fallback_reason is not None
    assert res_fallback.evidence[0].chunk_id == "chk_vi_dup_copy"


def test_real_corpus_retrieval_evaluation_meets_accuracy_and_abstention_targets() -> None:
    """Run real 26-query evaluation across BM25, Vector, Hybrid, Hybrid+Rerank, and End-to-End Orchestration."""
    index_dir = Path("data/rag/index")
    if not (index_dir / "manifest.json").exists():
        pytest.skip("Pre-built RAG index not present at data/rag/index.")

    report = run_retrieval_evaluation(top_k=5, include_end_to_end=True)
    assert report.total_queries >= 24
    assert report.abstention_queries >= 5

    for mode_name in ("bm25_only", "vector_only", "hybrid", "hybrid_rerank"):
        metrics = report.mode_metrics[mode_name]
        assert metrics["abstention_accuracy"] == 1.0
        assert metrics["source_page_hit_rate"] >= 0.85

    # Hybrid matches or outperforms Vector-only MRR & Recall@5
    assert report.mode_metrics["hybrid"]["recall_at_k"] >= report.mode_metrics["vector_only"]["recall_at_k"]
    assert report.mode_metrics["hybrid"]["mrr"] >= report.mode_metrics["vector_only"]["mrr"]
    assert report.mode_metrics["hybrid_rerank"]["mrr"] >= report.mode_metrics["hybrid"]["mrr"]

    # End-to-end grounded RAG & Hybrid SQL+RAG checks
    assert report.end_to_end_rag_summary["status_accuracy"] >= 0.90
    assert report.end_to_end_rag_summary["cited_answer_evidence_hit_rate"] == 1.0
    assert report.end_to_end_rag_summary["citation_grounding_rate"] == 1.0
    assert report.end_to_end_rag_summary["verification_pass_rate"] == 1.0
