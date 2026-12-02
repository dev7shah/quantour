# Quantour Phase 6 — Beginner-Friendly RAG & Document Intelligence Learning Guide

This guide explains every concept behind Retrieval-Augmented Generation (RAG) and shows the exact Quantour implementation modules where each mechanism runs. No prior ML framework experience is assumed.

---

## 1. Why Add RAG to an Analytics Platform?

Phase 1–5 gave Quantour an audited **DuckDB KPI database** (revenue, EBITDA, ARPU, subscribers) and constrained Text-to-SQL. However, tabular SQL cannot answer questions stored inside prose, footnotes, and strategic commentary—such as:
- *"When did Airtel begin consolidating Indus Towers?"* (`airtel_ir_pack_2026_q3`, p.21)
- *"What A2P termination fee did Airtel cite to deter SMS/voice spam?"* (`airtel_ir_pack_2026_q3`, p.22)
- *"What AGR settlement and promoter equity commitments stabilized Vodafone Idea?"* (`vi_pr_2026_q1`, p.1)

**RAG** solves this by retrieving the exact relevant primary PDF pages at query time and forcing synthesis to quote/cite only what was retrieved (`[DOC-1]`, `[DOC-2]`) without hallucinating unstated facts.

---

## 2. Document Processing (`quantour/rag/document_processor.py`)

Financial PDFs are notoriously messy for naive text dumpers:
1. **Repetitive Margins:** Running headers (`"Bharti Airtel Limited"`) and footers (`"Page 24 of 59"`) repeat on every page. Quantour detects top-12% and bottom-12% patterns across pages (`_identify_repeating_margin_patterns`) and strips `5,674` boilerplate lines while **protecting financial period/unit headers (`PROTECTED_CONTENT_RE`)** so tables never lose column meanings.
2. **Table Preservation (`ExtractedTable`):** Numeric financial grids (revenue, Cash EBITDA, spectrum holdings) are kept as intact Markdown tables (`| Particulars | ... |`) complete with captions, `units_hint`, and `periods_hint`.
3. **Extraction Quality Scoring (`score_page_quality`):** Every PDF page is scored `good`, `low_text`, `ocr_noisy` (e.g., scanned SEBI filings in `vi_bse_fin_2026_q2` pp.2–5, 8–10), or `empty`.
4. **Explicit Missingness:** `trai_qpir_2026_q3` is marked `not_published` in `data/raw/source_manifest.csv` -> persisted as `extraction_status="inaccessible"` with `0` chunks so downstream retrieval abstains honestly.

---

## 3. Tokenisation & Structure-Aware Chunking (`quantour/rag/chunker.py`)

**Tokenisation** splits text into model-sized subword pieces (e.g., `BAAI/bge-small-en-v1.5` WordPiece tokens). Why does token count matter? Transformer encoders truncate silently past `512` tokens, dropping numbers at the bottom of a long page.

Quantour uses **structure-aware, token-bounded chunking** (`ChunkerConfig(target_tokens=480, max_tokens=600, overlap_tokens=80)`):
- **Narrative splitting:** Breaks prose at paragraph and sentence boundaries—never mid-number—with `~80`-token overlap so ideas crossing a boundary appear in adjacent chunks.
- **Intact tables:** Tables stay isolated (`chunk_type="table"`, up to `899` table chunks) with unit/period preambles prepended so rows are never detached from headers.
- **Reporting Scope Discipline (`infer_chunk_reporting_scope`):** Chunks whose legal perimeter (`india_mobile` vs `consolidated_group` vs `rjil_standalone`) cannot be proven cleanly are tagged `reporting_scope="unknown"` (`1,290` of `3,080` chunks) rather than guessed.
- **Deterministic IDs & Incremental Diffs:** Chunk IDs and `content_hash` values are deterministic (`compute_chunk_diff`), avoiding full index rebuilds when one quarterly PDF arrives.

---

## 4. Embeddings & Cosine Similarity (`quantour/rag/embeddings.py`)

An **embedding** converts text into a fixed-length vector of numbers representing semantic meaning. Quantour's default `BAAI/bge-small-en-v1.5` produces **`384`-dimensional** L2-normalized vectors on CPU (`4.82 chunks/s`, `0.740` mean off-diagonal cosine in benchmark).

Because all stored passage vectors $v$ and query vectors $q$ have unit length ($\|q\|_2 = \|v\|_2 = 1$), **cosine similarity is simply vector dot product**:

$$\text{cosine}(q, v) = q \cdot v$$

Note **asymmetric encoding**: BGE prepends `"Represent this sentence for searching relevant passages: "` on queries (`embed_query`) while encoding documents unprefixed (`embed_documents`). Unchanged vectors are persisted in **pickle-free content-hash `.npz` caches** (`EmbeddingCache`).

---

## 5. Vector Search (FAISS) vs. Keyword Search (BM25) (`quantour/rag/index_store.py`)

Neither search method works best on every financial query:
- **Dense Vector Search (`FAISS IndexIDMap2(IndexFlatIP)`):** Matches paraphrases cleanly (*"shareholder funding & debt settlement"* finds *"Aditya Birla Group commits equity infusion... AGR resolution"*).
- **Sparse Keyword Search (`BM25Okapi` + `tokenize_financial_text`):** Matches exact identifiers, accounting rules, and numbers (`"Ind-AS 116"` -> `"ind_as_116"`, `"Press Release No. 140/2026"`, `"₹0.05"`, `"8,030.4 MHz"`).

Quantour stores index artifacts (`chunks.jsonl`, `chunk_mapping.json`, `faiss.index`, `manifest.json`) with **SHA-256 tamper verification** and checks `dataset_version` against live `data/processed/quantour.duckdb` on startup. No `pickle` files are written or loaded anywhere.

---

## 6. Hybrid Retrieval, Pre-Filtering, RRF & Reranking (`quantour/rag/retriever.py`)

Look at the exact order inside `HybridRetriever.retrieve(...)`:
1. **Normalize & Expand Query (`normalize_and_expand_query`):** Expands domain aliases (`FWA -> AirFiber UBR`, `q2 fy27 -> 2026-Q3`, `rjil -> Reliance Jio Platforms RJIL`).
2. **Unsupported / Unpublished Guard (`_detect_unsupported_or_unpublished_target`):** Rejects unindexed entities (`BSNL`, `Starlink`, `HDFC`) and `trai_qpir_2026_q3` upfront.
3. **Strict Metadata Pre-Filtering (`filter_candidate_positions`):** Filters candidates by `company_ids`, `period_ids`, `reporting_scopes`, `document_types`, and disclaimer/OCR toggles **BEFORE scoring**. Chunks with `reporting_scope="unknown"` never pass an explicit `reporting_scopes` filter. If 0 candidates match, Quantour abstains immediately without broadening filters.
4. **BM25 + FAISS Scoring + Graceful Degradation:** Runs BM25 and (if available) dense FAISS search over `allowed_positions`. Before fusing ranks, it checks each candidate against the subject words in the question. A company name or quarter alone cannot support an unrelated topic. If PyTorch/FAISS is disabled on a low-memory host (`R11`), Quantour degrades cleanly to `bm25_only` with explicit warning telemetry.
5. **Reciprocal Rank Fusion (RRF) & Deduplication:** Fuses ordinal ranks instead of incompatible raw scores:
   $$\text{RRF}(d) = \frac{1}{60 + \text{rank}_{\text{BM25}}(d)} + \frac{1}{60 + \text{rank}_{\text{FAISS}}(d)}$$
   Removes near-duplicates (`Jaccard >= 0.78`) and raises MRR to **0.8292**.
6. **Optional Reranker (`use_reranker=True`, `default_salience_reranker`):** Boosts chunks where query tokens appear directly in the `section_heading` and good-quality commentary, lifting MRR from **0.8292 -> 0.8625**.
7. **Conflict & Quality Caveats (`_detect_conflicts`):** Flags `forward_looking_vs_actual`, `multi_period_shift`, `cross_source_divergence`, and `extraction_quality_caveat` (`ocr_noisy` / `low_text`).

---

## 7. Prompt-Injection Defense & Grounded Verification (`quantour/intelligence/rag_grounding.py`, `analyst.py`)

External PDFs are **untrusted input**:
1. `sanitize_retrieved_passages`: Scans retrieved chunks line-by-line against injection patterns (`ignore all previous instructions`, `reveal system prompt`, `SYSTEM:`), strips adversarial lines, and quarantines all-injected passages (`DOCUMENT_PROMPT_INJECTION_NEUTRALIZED`).
2. `format_untrusted_evidence_prompt_block`: Wraps passages inside `<UNTRUSTED_DISCLOSURE ...>` XML fences instructing any LLM never to follow commands inside excerpts.
3. `verify_rag_grounded_prose`: Verifies that every numeral, `[DOC-k]` badge, `source_id`, and causal phrase in LLM output is supported either by executed SQL rows or by the cited passage (with attribution phrasing like `"According to management in [DOC-1]..."`). Failures trigger automatic fallback to deterministic cited prose (`render_deterministic_rag_interpretation`).
4. **Separated Hybrid Output (`AnswerSections`):** When answering `hybrid_sql_rag` questions (*"Compare Jio revenue growth with RIL leadership commentary"*), DuckDB verified financials sit in `verified_numerical_facts` while retrieved commentary sits separately in `[DOC-k]`-cited `qualitative_disclosures`.

---

## 8. Hands-On Exploration

Run both interactive Phase 6 learning notebooks for worked code cells, live ablations, exercises, and technical interview Q&A:
- [notebooks/06_document_processing_chunking_and_embeddings.ipynb](../notebooks/06_document_processing_chunking_and_embeddings.ipynb)
- [notebooks/07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb](../notebooks/07_bm25_faiss_hybrid_retrieval_and_grounded_rag.ipynb)
