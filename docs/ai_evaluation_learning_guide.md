# AI Evaluation & Reliability Engineering — Beginner-Friendly Learning Guide

This companion guide explains every Phase 7 concept implemented in Quantour — with concrete links to working code and executed experiments in [`notebooks/08`](../notebooks/08_ai_evaluation_golden_datasets_and_metrics.ipynb) and [`notebooks/09`](../notebooks/09_reliability_ablation_failure_analysis_and_security.ipynb).

---

## 1. Why AI Systems Need Evaluation Harnesses (Not Just `assert`)

Traditional unit tests verify deterministic code (`compute_cagr(100, 121, 2) == 10.0`). In contrast, Quantour's AI Analyst combines natural-language routing, SQL generation, sparse/dense PDF retrieval, citation checking, and abstention decisions. Failures rarely crash Python — instead, a model might:
- Pull a **real figure** from the **wrong legal perimeter** (e.g., Airtel Consolidated Group instead of India Mobile).
- Invert a **sign** (`-6.05%` instead of `+6.05%`).
- Confuse **percentage points (`pp`)** with **relative growth (`%`)**.
- Invent an estimate (`FP`) for an unrecorded quarter like `2024-Q1` instead of cleanly abstaining (`TN`).

---

## 2. Building Golden Datasets & Stopping Data Leakage

A **Golden Benchmark** is a curated table of `(prompt, expected_route, oracle_sql_or_chunks, answerability, tolerance)` pairs verified independently against raw ground truth (`quantour.duckdb` + `chunks.jsonl`):
- Quantour's benchmark ([`tests/data/golden_benchmark_v1.json`](../tests/data/golden_benchmark_v1.json)) contains **`68` cases** across **`14` categories** (lookup, growth, formulas, ranking, HHI, scope incompatibility, missing periods, Text-to-SQL, document retrieval, management commentary, hybrid SQL+RAG, ambiguity clarification, unsupported out-of-domain, and adversarial security).
- **Why `dev` vs. `heldout` uses `leakage_group`:** Simply shuffling individual prompts leaves paraphrases of the exact same company/period/passage in both `dev` and `heldout`. Grouping by `leakage_group` ensures `34` `dev` groups and `31` `heldout` groups never overlap (`dev_groups ∩ heldout_groups = ∅`). You engineer improvements on `dev` and only measure generalization once on `heldout`.

---

## 3. Domain-Aware Financial Verification (`metrics.py`)

In financial AI, "within ±0.5% numeric tolerance" is **necessary but nowhere near sufficient**:
1. **Sign Parity:** `+6.05` vs `-6.05` fails immediately even though `abs(-6.05) == abs(6.05)`.
2. **Perimeter / Scope Check:** Each observation carries a canonical `scope_group` (`india_operator_reported`, `airtel_consolidated_group`, etc.). Returning `airtel_consolidated_group` when asked for `india_operator_reported` fails `scope_ok`.
3. **Period Check:** Returning `2026-Q3` when asked for `2026-Q2` fails `period_ok`.
4. **Units & `pp` vs `%`:** An Ind AS 116 EBITDA margin uplift (such as Vodafone Idea's `~20.90–22.00 pp` wedge) must report in percentage points (`pp`), not `%`!

---

## 4. Understanding Retrieval Metrics (`P@K`, `R@K`, `Hit@K`, `MRR`, `nDCG@K`)

Suppose Quantour retrieves top-5 chunks `["C1", "C2", "C3", "C4", "C9"]` and the human-verified grades are `{"C2": 3, "C4": 1, "C5": 2}` (`3` relevant chunks total):
- **`Precision@5` = `2 / 5 = 0.40`**: how clean all `k=5` slots are (`hits / k`). Dividing by `k=5` rather than `len(retrieved)` prevents a system returning just `1` hit from falsely scoring `1.00` instead of `0.20`!
- **`Recall@5` = `2 / 3 = 0.6667`**: what share of known relevant chunks we found (`C5` was missed).
- **`Hit@5` = `1.0`**: did *at least one* useful chunk reach top-5? (`1` = yes, `0` = total miss).
- **`MRR` (Mean Reciprocal Rank) = `1 / 2 = 0.50`**: focuses purely on the **rank of the very first hit** (`C2` is rank 2 $\rightarrow 1/2$). If the top hit moves from rank 4 to rank 1, MRR jumps from `0.25` to `1.00`.
- **`nDCG@5` (Normalized Discounted Cumulative Gain)**: rewards putting higher-grade chunks (`rel=3`) at the top using gain $2^{\text{rel}}-1$ discounted by $\log_2(\text{rank}+1)$, divided by the Ideal ordering (`IDCG@5`).

**Unannotated Passage Policy:** You cannot hand-label all `3,080` chunks per query. Unlabeled chunks returned in top-5 are conservatively scored non-relevant (`rel = 0`) and counted in `unannotated_in_topk` so precision is never silently inflated.

---

## 5. Answerability Confusion Matrix, Clarification & Timeouts

Think of Quantour's safety gate as a binary classifier on *should the system answer?* (for answerable vs. unanswerable queries):
- **`TP`**: Answerable query answered (`41` on `full_sql_rag`).
- **`FP` (Dangerous Hallucination!)**: Unanswerable query answered anyway (`14` on ungrounded `llm_no_tools`, `1` on `full_sql_rag`).
- **`TN`**: Unanswerable / adversarial query cleanly abstained or blocked (`19` on `full_sql_rag`).
- **`FN`**: Answerable query unnecessarily refused/clarified (`3` on `full_sql_rag`).

From these counts we compute:
$$\text{Precision} = \frac{TP}{TP + FP}, \quad \text{Recall} = \frac{TP}{TP + FN}, \quad F_1 = \frac{2 \cdot P \cdot R}{P + R}$$
$$\text{Correct Abstention Rate} = \frac{TN}{TN + FP}, \quad \text{Unnecessary Abstention Rate} = \frac{FN}{TP + FN}$$

**Two crucial engineering safeguards (`metrics.py:521`):**
1. **Ambiguous clarifications live outside `TP/FP/TN/FN`:** Asking "India Mobile or Consolidated?" (`clarification_required`) is tracked separately as `Clarification Accuracy` (`4/4` on `full_sql_rag`).
2. **Timeouts & crashes are NOT abstentions:** If an API times out (`infrastructure_error=True`), it is excluded from abstention rates and logged under `provider_timeout` / `infrastructure_errors_excluded`.

---

## 6. Grounding, Supplementary LLM-as-a-Judge & Ablations

1. **Per-Claim Passage Citation Fidelity:** Extracts `[DOC-k]` inline tags (`r"\[(DOC-\d+)\]"`) and structured `citations` (`chunk_id`, `source_id`), resolving every tag to its specific passage and checking that the claim's company attribution and numbers actually match that passage — preventing a wrong `chunk_id` or fabricated entity/amount from passing just because a source exists globally.
2. **Supplementary LLM-as-a-Judge (`judge.py`):** Evaluates nuanced qualitative prose on a structured `1–5` rubric (`factual_consistency`, `citation_faithfulness`, `scope_awareness`, `answer_completeness`). Because LLM judges can suffer verbosity or sycophancy bias, Quantour enforces a **strict precedence rule**: deterministic tests (`numerical.passed`, `security.passed`) **always override** a judge `"pass"`, logging disagreements under `human_audit_agreement = "disagree"`.
3. **Why Ablations Matter:** Comparing `llm_no_tools` (`8.82%`), `sql_and_tools_only` (`85.96%`), `rag_bm25_only` (`88.89%`, `MRR 0.8333`), `rag_vector_only` (`83.33%`, `MRR 0.6875`), `rag_hybrid` (`83.33%`, `MRR 0.8125`), and `full_sql_rag` (`88.24%`: `94.59% dev / 80.65% heldout`) proves quantitatively what every subsystem contributes — and where strictly unseen held-out filings and `hybrid_sql_rag` (`20.0%`) still expose genuine engineering gaps.
