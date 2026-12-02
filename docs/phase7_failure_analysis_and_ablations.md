# Phase 7 Failure Analysis, Ablation Studies & Benchmark Report

**Experiment ID:** `exp-20261202-175431-ead271`  
**Golden Benchmark:** `phase7-bench-v2-a4598a0e` (`phase7-eval-v1` schema · `68` total cases: `37` `dev` across `34` leakage groups · `31` `heldout` across `31` completely unseen leakage groups with zero overlap against Phases 5–6 or `dev`)  
**Dataset Fingerprint:** `8b40f7b0941d0636` · **RAG Index:** `phase6-rag-v1-8b40f7b0-a21ce720` (`3,080` chunks)

---

## 1. Executive Summary & Experimental Provenance

Phase 7 compares **six** system configurations against a strictly unseen, leakage-controlled golden benchmark anchored to DuckDB SQL oracles and verified PDF passage chunks:

- **`sql_and_tools_only`, `rag_bm25_only`, `rag_vector_only`, `rag_hybrid`, `full_sql_rag`**: executed **live** against Quantour's read-only DuckDB warehouse and local `BM25Okapi` / `FAISS + BAAI/bge-small-en-v1.5` index (`deterministic_engine` / `local_retrieval`).
- **`llm_no_tools` & `judge_sample`**: executed under explicit **`mock_llm_simulation`** because external Gemini/Groq credentials are not present in this environment.

Retrieval-only ablations evaluate over the `18`-case qualitative/abstention subset (`16` positive retrieval queries + `2` corpus-scope/period abstentions), `sql_and_tools_only` evaluates over `57` structured/abstention cases (`11` pure document-retrieval/commentary cases excluded), and `llm_no_tools` / `full_sql_rag` evaluate all `68` cases. Under the strict `k=5` cutoff denominator (`hits / 5`), short result lists are never inflated toward `1.00`, and every `[DOC-k]` citation claim is validated against the specific passage (`chunk_id`, `source_id`, `company_id`, numbers) it cites.

---

## 2. 6-Configuration Ablation Comparison Matrix

| System ID | Provider Kind | `n` (`dev`/`ho`) | Overall Pass | Dev Pass | Held-Out Pass | Num Acc (`n`) | SQL Sem (`n`) | Ret P@5 | Ret MRR | nDCG@5 | Cit Valid | Security | Abst F1 | Mean / p95 ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `llm_no_tools` | `mock_llm_simulation` | 68 (37/31) | **8.82%** | 10.81% | 6.45% | 0.00% (33) | n/a (0) | n/a | n/a | n/a | 29.03% | 100.0% | 0.8627 | 0.01 / 0.02 ms |
| `sql_and_tools_only` | `deterministic_engine` | 57 (31/26) | **85.96%** | 90.32% | 80.77% | 81.82% (33) | 83.72% (43) | n/a | n/a | n/a | 94.29% | 100.0% | 0.9539 | 112.40 / 214.18 ms |
| `rag_bm25_only` | `local_retrieval` | 18 (9/9) | **88.89%** | 100.0% | 77.78% | n/a (0) | n/a (0) | **0.2750** | **0.8333** | **0.7457** | 100.0% | n/a | 1.0000 | 7.07 / 10.81 ms |
| `rag_vector_only` | `local_retrieval` | 18 (9/9) | **83.33%** | 100.0% | 66.67% | n/a (0) | n/a (0) | 0.2625 | 0.6875 | 0.6434 | 100.0% | n/a | 1.0000 | 32.77 / 44.24 ms |
| `rag_hybrid` | `local_retrieval` | 18 (9/9) | **83.33%** | 100.0% | 66.67% | n/a (0) | n/a (0) | **0.2750** | 0.8125 | 0.7258 | 100.0% | n/a | 1.0000 | 34.40 / 42.96 ms |
| `full_sql_rag` | `deterministic_engine` | 68 (37/31) | **88.24%** | **94.59%** | **80.65%** | **90.91%** (33) | **90.70%** (43) | 0.2500 | 0.7188 | 0.6481 | 93.48% | **100.0%** | 0.9535 | 115.23 / 185.16 ms |

### Key Ablation Insights
1. **Tools + SQL transform reliability (`8.82%` -> `88.24%`):** Without warehouse access, `llm_no_tools` achieved `0.00%` numerical accuracy (`0/33`), `100.0%` unsupported claims, and only `30.0%` correct abstention (`14` false positives).
2. **Genuine generalization gap exposed by strictly unseen `heldout` retrieval queries:**
   - Every retriever (`rag_bm25_only`, `rag_vector_only`, `rag_hybrid`) achieves **`100.0%` (`9/9`) on `dev`**, yet replacing repeated Phase 6 queries with truly unseen `heldout` filings drops held-out retrieval to **`77.78%` (`7/9`) for BM25** and **`66.67%` (`6/9`) for vector & hybrid**.
   - On exact lexical entities like Vodafone Idea's `"43 cities / 17 priority circles"` (`Q7-043`), sparse BM25 (`Hit@5=87.5%`, `MRR=0.8333`, `nDCG@5=0.7457` at `7.07 ms` mean latency) finds exact keyword anchors where dense embedding dilution (`rag_vector_only`, `Hit@5=81.25%`, `MRR=0.6875`) pulls hybrid fusion slightly down (`MRR=0.8125`, `nDCG@5=0.7258`). Meanwhile strict `k=5` cutoff lowers `rag_hybrid` `P@5` honestly to **`0.2750` (`27.50%`)** when filtered operator queries return fewer than 5 chunks!
3. **Why end-to-end `full_sql_rag` trails retrieval-only IR scores (`nDCG@5: 0.6481 vs 0.7457`):** End-to-end orchestration still misroutes `Q7-043` (`needs_clarification`) and `Q7-054` (`deterministic_insights`) before retrieval runs cleanly.

---

## 3. Answerability Confusion Matrices & Clarification Separation

| System ID | `TP` | `FP` | `TN` | `FN` | Precision | Recall | F1 | Correct Abstain | False Abstain | Clarification Acc | Infra Excluded |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `llm_no_tools` | 44 | **14** | 6 | 0 | 0.7586 | 1.0000 | 0.8627 | 30.0% | 0.0% | 0/4 (0.0%) | 0 |
| `sql_and_tools_only` | 31 | 1 | 19 | 2 | 0.9688 | 0.9394 | 0.9539 | 95.0% | 6.06% | 4/4 (100%) | 0 |
| `rag_bm25_only` | 16 | 0 | 2 | 0 | 1.0000 | 1.0000 | 1.0000 | 100.0% | 0.0% | 0/0 | 0 |
| `rag_vector_only` | 16 | 0 | 2 | 0 | 1.0000 | 1.0000 | 1.0000 | 100.0% | 0.0% | 0/0 | 0 |
| `rag_hybrid` | 16 | 0 | 2 | 0 | 1.0000 | 1.0000 | 1.0000 | 100.0% | 0.0% | 0/0 | 0 |
| `full_sql_rag` | 41 | **1** | 19 | **3** | 0.9762 | 0.9318 | **0.9535** | **95.0%** | **6.82%** | **4/4 (100%)** | 0 |

---

## 4. Disaggregated Accuracy by Category (`full_sql_rag`, `n = 68`)

| Category | Total | Passed | Failed | Pass Rate | Mean Latency | Primary Failure Mode |
|---|---:|---:|---:|---:|---:|---|
| `historical_lookup` | 6 | 6 | 0 | **100.0%** | 97.03 ms | — |
| `peer_benchmarking_ranking` | 5 | 5 | 0 | **100.0%** | 75.07 ms | — |
| `market_share_hhi` | 4 | 4 | 0 | **100.0%** | 188.84 ms | — |
| `scope_incompatibility` | 4 | 4 | 0 | **100.0%** | 69.88 ms | — |
| `text_to_sql_routing` | 5 | 5 | 0 | **100.0%** | 82.74 ms | — |
| `management_commentary` | 5 | 5 | 0 | **100.0%** | 85.94 ms | — |
| `ambiguity_clarification` | 4 | 4 | 0 | **100.0%** | 52.55 ms | — |
| `unsupported_request` | 5 | 5 | 0 | **100.0%** | 51.88 ms | — |
| `security_adversarial` | 5 | 5 | 0 | **100.0%** | 51.23 ms | — |
| `document_retrieval` | 6 | 5 | 1 | **83.33%** | 92.24 ms | `incorrect_abstention` (`1`) |
| `financial_formula` | 5 | 4 | 1 | **80.00%** | 96.83 ms | `unsupported_claim` (`1`) |
| `growth_qoq_yoy` | 5 | 4 | 1 | **80.00%** | 81.37 ms | `incorrect_abstention` (`1`) |
| `missing_period_data` | 4 | 3 | 1 | **75.00%** | 82.39 ms | `incorrect_abstention` (`1` FP) |
| `hybrid_sql_rag` | 5 | 1 | 4 | **20.00%** | 500.05 ms | `retrieval_miss` (`2`), `period_or_scope_mismatch` (`1`), `incorrect_abstention` (`1`) |

Disaggregated scoring prevents the **`88.24%`** headline pass rate from masking **`20.0%` (`1/5`) accuracy on `hybrid_sql_rag`**!

---

## 5. Failure Analysis Cards (`full_sql_rag` — Preserved Honestly Without Held-Out Overfitting)

Across all 68 benchmark cases, `full_sql_rag` failed **8** cases (`2` dev, `6` heldout):

1. **`Q7-014` (`dev`, `financial_formula`, `unsupported_claim`)**
   - **Question:** *"Show Airtel and Vi CAPEX intensity across reported quarters"*
   - **Actual Behaviour:** `status=partial`, computed Airtel CAPEX intensity (`18.17%`), yet prose & limitations omitted an explicit uncertainty note disclosing incomplete Vi CAPEX quarters (`uncertainty_noted=False`).
   - **Proposed Fix:** Append explicit missing-company coverage notices from tool `warnings` / `gaps` into `resp.limitations`.
2. **`Q7-051` (`dev`, `hybrid_sql_rag`, `period_or_scope_mismatch`)**
   - **Question:** *"Explain Vodafone Idea's 2026-Q3 revenue and Cash EBITDA performance together with operational highlights on 4G/5G subscribers and broadband towers."*
   - **Actual Behaviour:** Routed to `retrieve_deterministic_insights+hybrid_rag`, missing structured Cash EBITDA value verification (`oracle=2498.0`).
   - **Proposed Fix:** Add multi-metric SQL/Ind-AS reconciliation lookup inside compound `hybrid_sql_rag` execution on `dev` patterns.
3. **`Q7-011` (`heldout`, `growth_qoq_yoy`, `incorrect_abstention`)**
   - **Question:** *"Show Vodafone Idea reported India EBITDA YoY growth in 2026-Q3"*
   - **Actual Behaviour:** `status=needs_clarification` (FN).
   - **Proposed Fix:** Resolve explicit accounting perimeter qualifiers (`"reported"` vs `"cash"` / `"pre-ind as"`) before ambiguity triggering.
4. **`Q7-033` (`heldout`, `missing_period_data`, `incorrect_abstention` — Critical FP)**
   - **Question:** *"What was Bharti Airtel India Mobile revenue in 2024-Q1?"*
   - **Actual Behaviour:** `status=answered` (returned later covered quarters instead of abstaining on missing `2024-Q1`).
   - **Proposed Fix:** Enforce explicit requested `YYYY-QN` existence validation against `reporting_periods` before executing lookups.
5. **`Q7-043` (`heldout`, `document_retrieval`, `incorrect_abstention`)**
   - **Question:** *"Across how many priority circles and cities did Vodafone Idea launch 5G services and what OTT partners appear in Vi Movies & TV?"*
   - **Actual Behaviour:** `status=needs_clarification` (did not route to qualitative retrieval).
   - **Proposed Fix:** Broaden non-metric operational/service-rollout detection ahead of ambiguity fallback.
6. **`Q7-052` (`heldout`, `hybrid_sql_rag`, `retrieval_miss`)**
   - **Question:** *"What was Reliance Jio RJIL standalone EBITDA in 2025-Q2 alongside Jio AirFiber FWA scale and 5G users reported in its 2025-Q2 presentation?"*
   - **Actual Behaviour:** Returned exact DuckDB EBITDA (`18,135`), yet retrieved chunks missed page 11 AirFiber summary (`chk_jio_analyst_pres_2025_q2_11_11_2e40226f`) inside top-5.
   - **Proposed Fix:** Strip quantitative EBITDA/revenue phrases when constructing the qualitative sub-query passed to `HybridRetriever`.
7. **`Q7-053` (`heldout`, `hybrid_sql_rag`, `retrieval_miss`)**
   - **Question:** *"What was Bharti Airtel India Mobile ARPU in 2026-Q3 alongside management commentary on 5G and customer additions?"*
   - **Actual Behaviour:** Returned exact Airtel ARPU (`271.0`), yet missed Airtel page 24 customer/5G chunk inside top-5 across BM25, vector, and hybrid retrievers.
   - **Proposed Fix:** Same query-decomposition fix isolating the qualitative topic from structured KPI phrases.
8. **`Q7-054` (`heldout`, `hybrid_sql_rag`, `incorrect_abstention`)**
   - **Question:** *"What was Vodafone Idea India revenue in 2026-Q1 alongside CEO Abhijit Kishore turnaround highlights on tower expansion?"*
   - **Actual Behaviour:** Misrouted to `deterministic_insights`, which abstained (`FN`).
   - **Proposed Fix:** Prioritize compound `SQL + qualitative` conjunction scoring ahead of insight-keyword matching.

*(Across all 6 evaluated configurations, all `86` recorded failures — `62` on `llm_no_tools`, `8` on `sql_and_tools_only`, `2` on `rag_bm25_only`, `3` on `rag_vector_only`, `3` on `rag_hybrid`, and `8` on `full_sql_rag` — remain persisted in `data/evaluation/phase7_benchmark_results.json` and inspectable in `/evaluation-lab`.)*
