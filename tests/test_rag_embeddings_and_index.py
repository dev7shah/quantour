"""Phase 6 unit tests for R4 embedding generation/caching and R5 FAISS+BM25 index integrity."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from quantour.rag.chunker import ChunkerConfig
from quantour.rag.embeddings import (
    DeterministicHashingEmbeddingProvider,
    DisabledEmbeddingProvider,
    EmbeddingCache,
    build_embedding_provider,
    embed_chunks_incremental,
    get_model_prefixes,
    resolve_embedding_device,
)
from quantour.rag.index_store import (
    IndexIntegrityError,
    build_and_save_index,
    check_compatibility,
    load_index,
    tokenize_financial_text,
)
from quantour.rag.schemas import DocumentChunk, EmbeddingConfig


def _sample_chunks() -> list[DocumentChunk]:
    return [
        DocumentChunk(
            chunk_id="chk_airtel_1",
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
            section_heading="A2P Regulatory Deterrent",
            document_type="investor_presentation",
            chunk_type="narrative",
            extraction_quality_status="good",
            is_management_commentary=True,
            token_count=20,
            char_count=96,
            chunk_index_in_source=0,
            content_hash="hash_airtel_1",
            text="A termination charge of up to Rs 0.05 per minute applies to A2P calls to deter spam misuse.",
            retrieval_text="Bharti Airtel 2026-Q3 A2P termination charge 0.05 spam deterrence",
        ),
        DocumentChunk(
            chunk_id="chk_vi_1",
            source_id="vi_bse_qr_2026_q3",
            industry_id="telecom",
            company_id="vi",
            company_name="Vodafone Idea",
            document_title="Vi Q2 FY27 Quarterly Report",
            publisher="Vodafone Idea",
            page_numbers=[7],
            page_start=7,
            page_end=7,
            reporting_period="2026-Q3",
            reporting_scope="consolidated_india",
            reporting_scope_confidence="explicit",
            section_heading="Management Discussion and Analysis",
            document_type="quarterly_report",
            chunk_type="narrative",
            extraction_quality_status="good",
            is_management_commentary=True,
            token_count=22,
            char_count=104,
            chunk_index_in_source=0,
            content_hash="hash_vi_1",
            text="Revenue was Rs 11,884 Cr and Cash EBITDA excluding Ind-AS 116 was Rs 2,498 Cr with 131.0 Mn 4G/5G users.",
            retrieval_text="Vodafone Idea 2026-Q3 Revenue 11,884 Cr Cash EBITDA pre-IndAS 116 2,498 Cr",
        ),
    ]


HAS_TORCH = importlib.util.find_spec("torch") is not None
HAS_FAISS = importlib.util.find_spec("faiss") is not None


def test_device_resolution_prefixes_and_incremental_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Device fallback works on CPU and mocked CUDA; prefixes & incremental .npz cache behave deterministically."""
    if HAS_TORCH:
        monkeypatch.setattr("torch.cuda.is_available", lambda: False)
    else:
        assert resolve_embedding_device("auto") == "cpu"
        orig_find_spec = importlib.util.find_spec
        fake_spec = SimpleNamespace(name="torch")
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *args, **kwargs: fake_spec if name == "torch" else orig_find_spec(name, *args, **kwargs),
        )
        monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))
    assert resolve_embedding_device("auto") == "cpu"
    assert resolve_embedding_device("cpu") == "cpu"
    assert resolve_embedding_device("cuda") == "cuda"
    with pytest.raises(ValueError, match="Unsupported embedding device"):
        resolve_embedding_device("tpu")

    if HAS_TORCH:
        monkeypatch.setattr("torch.cuda.is_available", lambda: True)
    else:
        monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True)))
    assert resolve_embedding_device("auto") == "cuda"
    assert resolve_embedding_device("cuda") == "cuda"

    assert get_model_prefixes("BAAI/bge-small-en-v1.5")[0].startswith("Represent this sentence")
    assert get_model_prefixes("intfloat/e5-small-v2") == ("query: ", "passage: ")

    provider = build_embedding_provider(
        EmbeddingConfig(backend="hashing", model_id="quantour-hash-384-v1", device="cpu")
    )
    assert isinstance(provider, DeterministicHashingEmbeddingProvider)
    disabled = build_embedding_provider(EmbeddingConfig(backend="disabled"))
    assert isinstance(disabled, DisabledEmbeddingProvider)
    assert not disabled.is_available()

    chunks = _sample_chunks()
    cache_dir = tmp_path / "emb_cache"
    vecs1, stats1 = embed_chunks_incremental(chunks, provider, cache_dir)
    assert vecs1.shape == (2, 384)
    assert stats1["cache_hits"] == 0
    assert stats1["newly_embedded"] == 2

    # Second run hits 100% of .npz cache without recomputing embeddings
    vecs2, stats2 = embed_chunks_incremental(chunks, provider, cache_dir)
    assert stats2["cache_hits"] == 2
    assert stats2["newly_embedded"] == 0
    assert (vecs1 == vecs2).all()

    cache_obj = EmbeddingCache(cache_dir)
    cached_map = cache_obj.load_matching(
        model_id=provider.model_id,
        model_version="1.5",
        dimension=384,
        normalize_embeddings=True,
    )
    assert len(cached_map) == 2


def test_index_build_load_checksum_tamper_and_dataset_mismatch(tmp_path: Path) -> None:
    """FAISS + BM25 index enforces SHA-256 tamper protection, dataset version checks, and BM25-only build."""
    chunks = _sample_chunks()
    provider = DeterministicHashingEmbeddingProvider(model_id="quantour-hash-384-v1", dimension=384)
    vecs = provider.embed_documents([c.retrieval_text for c in chunks]) if HAS_FAISS else None

    idx_dir = tmp_path / "rag_index"
    loaded = build_and_save_index(
        idx_dir,
        chunks,
        vectors=vecs,
        provider=provider if HAS_FAISS else None,
        chunking_config=ChunkerConfig(tokenizer_mode="heuristic"),
        inaccessible_sources=["trai_qpir_2026_q3"],
        dataset_version="ds_v1_test",
    )
    assert loaded.vector_ready is HAS_FAISS
    assert loaded.bm25_ready is True
    assert loaded.manifest.chunk_count == 2
    assert "trai_qpir_2026_q3" in loaded.manifest.inaccessible_sources

    expected_model_id = "quantour-hash-384-v1" if HAS_FAISS else "disabled"
    reloaded = load_index(idx_dir, expected_embedding_model_id=expected_model_id)
    if HAS_FAISS:
        q_vec = provider.embed_query("Vodafone Idea Cash EBITDA Ind-AS 116")
        vec_hits = reloaded.search_vector(q_vec, top_k=2)
        assert chunks[vec_hits[0][0]].company_id in {"airtel", "vi"}
    bm25_hits = reloaded.search_bm25("A2P spam termination charge", top_k=2)
    assert chunks[bm25_hits[0][0]].chunk_id == "chk_airtel_1"
    assert "ind_as_116" in tokenize_financial_text("Ind-AS 116 lease liability")

    # Model mismatch / missing dense vectors marks index incompatible cleanly
    compat_diff_model = check_compatibility(
        idx_dir, expected_embedding_model_id="BAAI/bge-small-en-v1.5"
    )
    assert compat_diff_model.compatible is False
    expected_err_token = "mismatch" if HAS_FAISS else "vector index unavailable"
    assert any(expected_err_token in e.lower() for e in compat_diff_model.errors)

    # Corrupt chunk artifact bytes -> SHA-256 integrity failure must raise IndexIntegrityError
    (idx_dir / "chunks.jsonl").write_text("tampered content\n", encoding="utf-8")
    with pytest.raises(IndexIntegrityError, match="SHA-256 mismatch"):
        load_index(idx_dir)

    # BM25-only degraded build (no vector index)
    bm25_dir = tmp_path / "bm25_only_index"
    bm25_loaded = build_and_save_index(
        bm25_dir,
        chunks,
        vectors=None,
        provider=None,
        dataset_version="ds_v1_test",
    )
    assert bm25_loaded.vector_ready is False
    assert bm25_loaded.bm25_ready is True
    assert bm25_loaded.manifest.embedding_model_id == "disabled"
