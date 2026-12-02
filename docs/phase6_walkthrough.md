# Quantour Phase 6 — Engineering Walkthrough & Verification Summary

**Objective:** Extend Quantour with reproducible Document Intelligence and Hybrid SQL + RAG capabilities across all 28 official Indian Telecom manifest disclosures (`2025-Q2` to `2026-Q3`), preserving strict scope boundaries, financial provenance, prompt-injection defense, and zero-mandatory-cloud operation.

---

## 1. Architecture Overview

Phase 6 preserves strict separation between Quantour's deterministic DuckDB quantitative core (`quantour/core`, `quantour/analytics`, Phases 1–3) and the qualitative document retrieval layer (`quantour/rag`, `quantour/intelligence/rag_grounding.py`):

1. **Offline Processing & Chunking (`quantour/rag/document_processor.py`, `chunker.py`):**
   - Processes read-only PDFs from `data/raw/` (with checksum-verified `data/staging/` table reuse and skip heuristics for dense >60-page TRAI annexures after p.40) into `data/rag/processed/telecom/`.
   - Preserves 1-indexed page ranges, section headings, `ExtractedTable` Markdown tables, margin-stripping counts (`5,674`), duplicate checks (`0` collisions), inaccessible gaps (`trai_qpir_2026_q3`), and per-page quality scores (`good`, `low_text`, `ocr_noisy`, `empty`).
   - Produces deterministic `DocumentChunk` records (`3,080` chunks) with token-bounded narratives (`<= 600` tokens, `overlap_tokens=80`), intact financial tables, and explicit `reporting_scope="unknown"` tagging where segment boundaries are unspecified.

2. **Embeddings & Integrity-Verified Dual Index (`quantour/rag/embeddings.py`, `index_store.py`):**
   - Configurable embedding provider (`sentence_transformers` on `cpu`/`cuda`/`auto`, deterministic `hashing`, or `disabled` for `bm25_only` low-memory hosts).
   - Incremental `.npz` vector cache (`data/rag/cache/`) keyed by chunk `content_hash` + model contract.
   - Persists pickle-free artifacts in `data/rag/index/` (`chunks.jsonl`, `chunk_mapping.json`, `faiss.index` using `IndexIDMap2(IndexFlatIP)`, `manifest.json` with SHA-256 digests and live DuckDB `dataset_version`).

3. **Metadata-Filtered Hybrid Retriever (`quantour/rag/retriever.py`):**
   - Normalizes and expands domain telecom queries (`FWA -> AirFiber UBR`, fiscal quarters -> calendar quarters).
   - Enforces strict pre-filtering BEFORE scoring, rejects unsupported entities (`BSNL`, `Starlink`, `HDFC`) and unpublished `trai_qpir_2026_q3`, never allows `unknown` scope chunks into explicit `reporting_scopes` queries, and never silently broadens empty filters.
   - Fuses BM25 + FAISS ranks via RRF ($k=60$), removes near-duplicates (`Jaccard >= 0.78`), applies optional `default_salience_reranker`, falls back to `bm25_only` if embeddings are unavailable, and emits structured `RetrievalConflict` warnings (`ocr_noisy`, `forward_looking_vs_actual`, `multi_period_shift`, `cross_source_divergence`).

4. **Hybrid Orchestration, Grounding & Security (`quantour/intelligence/rag_grounding.py`, `analyst.py`):**
   - Extends `AnalystOrchestrator` with `qualitative_document` and `hybrid_sql_rag` routes while keeping all Phase 5 deterministic & constrained SQL paths intact.
   - Defends against document-embedded prompt injections (`sanitize_retrieved_passages`, `<UNTRUSTED_DISCLOSURE>` XML fencing), verifies every numeral and `[DOC-k]` reference (`verify_rag_grounded_prose`), separates verified SQL numbers from retrieved management quotes inside `AnswerSections`, and falls back deterministically without requiring live LLM keys.

5. **Versioned API, CLI & Next.js UI (`quantour/api/routers/rag.py`, `analyst.py`, `cli.py`, `web/`):**
   - Adds `/api/v1/rag/status`, `/api/v1/rag/coverage`, `/api/v1/rag/search`, and extends `/api/v1/analyst/status` + `/api/v1/analyst/ask` (`rag_mode`, `rag_top_k`, `rag_source_types`, `retrieved_evidence`, `answer_sections`, `citations`).
   - Adds CLI subcommands `quantour build-rag-index`, `quantour rag-status`, and `quantour rag-eval`.
   - Extends `/analyst` in Next.js with a two-tab workspace (`Research Analyst (SQL + Hybrid RAG)` and `Document Passage Search & Coverage`), `RagEvidencePanel` (`[DOC-k]` cards, conflict/OCR/forward-looking pills, RRF rank trace), and `RagSearchTab` (entity/period/document-type/mode filters + 28-source quality inventory table).

---

## 2. Reproducibility & Verification Commands

```bash
# 1. Rebuild processed corpus + embeddings + FAISS/BM25 index offline
.venv/bin/quantour build-rag-index --industry telecom

# 2. Verify index checksum integrity and live DuckDB dataset_version parity
.venv/bin/quantour rag-status

# 3. Run 26-query BM25 / Vector / Hybrid / Rerank + E2E evaluation benchmark
.venv/bin/quantour rag-eval --top-k 5

# 4. Run full backend regression suite (Phases 1-6)
.venv/bin/pytest -v

# 5. Re-execute Phase 6 educational notebooks cleanly
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/06_document_processing_chunking_and_embeddings.ipynb
.venv/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb
```

See [RAG Evaluation Report](rag_evaluation_report.md), [Document & Chunk Coverage Report](document_chunk_coverage_report.md), [RAG Learning Guide](rag_learning_guide.md), and [API Reference](api_reference.md) for measured metrics, endpoints, and full dataset tables.
