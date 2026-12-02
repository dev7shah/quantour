# Quantour Phase 6 — RAG & Embedding Evaluation Report

**Evaluation Dataset:** `tests/data/rag_eval_dataset.json` (`phase6-eval-v1`, **26** annotated queries: **20** answerable + **6** strict abstention/boundary queries)  
**Index Evaluated:** `phase6-rag-v1-8b40f7b0-a21ce720` (`3,080` chunks, `BAAI/bge-small-en-v1.5`, `384`-d normalized, FAISS `IndexIDMap2(IndexFlatIP)` + `BM25Okapi`)  
**Runtime Environment:** Local Linux CPU (`torch==2.15.0+cpu`, `faiss-cpu==1.16.0`, zero CUDA dependency, zero live LLM API calls)

---

## 1. Retrieval Mode Comparison (`top_k = 5`, RRF $k = 60$)

Reproduced directly via `.venv/bin/quantour rag-eval --top-k 5`:

| Mode | Recall@5 | Precision@5 | MRR | Source+Page Hit Rate | Abstention Accuracy | Mean Query Latency (ms) | P95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`bm25_only`** | 0.8583 | 0.2500 | 0.8167 | 0.9000 | 1.0000 | 4.166 | 6.820 |
| **`vector_only`** | 0.8667 | 0.2300 | 0.7333 | 0.9500 | 1.0000 | 23.953 | 40.857 |
| **`hybrid`** (BM25 + FAISS RRF) | 0.8917 | 0.2400 | 0.8292 | 0.9500 | 1.0000 | 24.150 | 43.041 |
| **`hybrid_rerank`** (Hybrid + Salience Rerank) | 0.9083 | 0.2500 | 0.8625 | 0.9500 | 1.0000 | 23.758 | 33.529 |

### Reranker Ablation Delta (`hybrid_rerank - hybrid`)
- **Recall@5 delta:** `+0.0166` (`0.8917` -> `0.9083`)
- **Precision@5 delta:** `+0.0100` (`0.2400` -> `0.2500`)
- **MRR delta:** `+0.0333` (`0.8292` -> `0.8625`)
- Mean CPU latency in this run was 24.150 ms for hybrid search and 23.758 ms with reranking.

### Honest Error & Miss Analysis
- **Miss case (`rag_q07_airtel_nongaap_ofcf`, Recall@5 = 0.0):** Asking about *Operating Free Cash Flow on page 4* of Airtel's `2026-Q3` presentation retrieved `airtel_ir_pack_2026_q3` p.45 (`section_heading="Airtel Business"` financial schedules) and p.6 (`Operating Highlights`) inside top-5 rather than p.4 (`SECTION 1- PERFORMANCE AT A GLANCE`), because p.45 uses identical Operating Free Cash Flow phrasing without an explicit `page_numbers=[4]` metadata filter.
- BM25 achieved an MRR of 0.8167 and vector search achieved 0.7333. Both hybrid modes retrieved the annotated source and page for 19 of 20 answerable questions.
- Precision@5 divides the number of relevant passages returned by five, including when the relevance filter returns fewer passages. Most single-page questions have one or two annotated passages.

---

## 2. Candidate Embedding Model Evaluation (`120` Real Corpus Chunks, CPU)

Benchmarked cleanly via `quantour.rag.embeddings.evaluate_embedding_models(...)` over the exact same 120-chunk sample:

| Model | Dimension | Cold Benchmark Latency (`120` chunks, ms) | Throughput (`chunks/s`) | Mean L2 Norm | Mean Off-Diagonal Cosine | Selected Role |
|---|---:|---:|---:|---:|---:|---|
| `sentence-transformers/all-MiniLM-L6-v2` | 384 | 17,851.98 | 6.72 | 1.000000 | 0.494324 | Fast lightweight alternative |
| **`BAAI/bge-small-en-v1.5`** | **384** | 24,893.10 | 4.82 | **1.000000** | 0.740339 | **Default index embedder** |
| `intfloat/e5-small-v2` | 384 | 25,248.93 | 4.75 | 1.000000 | 0.872247 | Requires `query:`/`passage:` prefixes; higher cone clustering (`0.872`) |

**Full-corpus offline index build (`BAAI/bge-small-en-v1.5`, `3,080` chunks on CPU):**
- Total offline indexing wall time: `365.17 s` (warm cached re-build skips unchanged chunks via `.npz` `content_hash`).
- RSS memory during build: `168.3 MB` before -> `910.6 MB` after (`+742.3 MB` peak delta).

---

## 3. End-to-End RAG & Hybrid SQL+RAG Verification (`AnalystOrchestrator`)

Evaluated across **10** representative end-to-end questions (qualitative narrative, hybrid SQL+RAG, and explicit abstention cases including `BSNL`, unpublished `trai_qpir_2026_q3`, and `HDFC Bank`), with live LLM keys disabled (deterministic grounded renderer active):

| End-to-End Metric | Measured Result |
|---|---:|
| Status Classification Accuracy (`answered` vs `abstained`) | **1.0000** (`10 / 10`) |
| Citation Grounding Rate (every `[DOC-k]` maps to returned passage) | **1.0000** (`10 / 10`) |
| Answerable questions citing at least one annotated supporting passage | **1.0000** (`7 / 7`) |
| Deterministic runs with no verification failure recorded | **1.0000** (`10 / 10`) |

- `qualitative_document` queries populated strictly `qualitative_disclosures` with inline passage citations and empty `verified_numerical_facts`.
- `hybrid_sql_rag` queries (`rag_q10`, `rag_q14`, `rag_q17`) executed DuckDB analytical tools (`row_count >= 1`) alongside Hybrid RAG retrieval (2–5 supporting passages) inside separate `AnswerSections`.
- `rag_q23` (*"TRAI QPIR Performance Indicators Report for 2026-Q3"*) resolved cleanly to `abstained` referencing the explicit `not_published` manifest state for `trai_qpir_2026_q3`.

---

## 4. R11 Deployment Memory, Latency & Low-Resource Fallback Budget

Measured via `psutil` inside `run_retrieval_evaluation`:

| Resource Metric | Measured Footprint (`BAAI/bge-small-en-v1.5` Hybrid) | Low-Memory `bm25_only` Fallback |
|---|---|---|
| Process RSS (loaded chunks + BM25 + FAISS + BGE) | **814.92 MB** | Avoids loading PyTorch / SentenceTransformer weights cleanly |
| `chunks.jsonl` disk size | **10.055 MB** | `10.055 MB` |
| `chunk_mapping.json` disk size | **0.155 MB** | `0.155 MB` |
| `faiss.index` disk size (`3,080 x 384 float32`) | **4.535 MB** | Not required in `bm25_only` mode |
| `manifest.json` disk size | **0.001 MB** | `0.001 MB` |
| Total `data/rag/index/` size on disk | **14.747 MB** | **~10.2 MB** |
| Warm single-query latency (CPU) | **30.071 ms** (hybrid) · **24.610 ms** (vector) | **3.524 ms** (`bm25_only`, `4.166 ms` mean) |

**Free-Tier Hosting Guidance:**
- On platforms with **>= 1.5–2 GB RAM** (local workstation, Azure/GCP small VM, HF Spaces 2 vCPU / 16 GB), run full `QUANTOUR_RAG_RETRIEVAL_MODE=auto` with `BAAI/bge-small-en-v1.5` (`~815 MB` RSS).
- On strict **<= 512 MB RAM** containers (e.g., Render free tier), set `QUANTOUR_RAG_RETRIEVAL_MODE=bm25_only` or omit `[rag]` optional dependencies (`QUANTOUR_RAG_EMBEDDING_BACKEND=disabled`). Quantour automatically falls back to `BM25Okapi` in `~3–7 ms` with **85.83% Recall@5** and **100% abstention accuracy**, avoiding container OOM kills.
