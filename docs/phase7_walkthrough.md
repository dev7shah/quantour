# Phase 7 Walkthrough: AI Evaluation, Benchmarking & Reliability Engineering

**Scope:** Evaluates Quantour's complete analytical + Text-to-SQL + Hybrid Document RAG stack (`Phases 1–6`) via a reproducible, leakage-controlled `68`-case golden benchmark suite, strict deterministic verifiers, adversarial security probes, structured failure taxonomy, read-only Evaluation Lab API/UI, and educational notebooks.

---

## 1. Repository Audit & Pre-Phase-7 Gaps Identified

Before building the Phase 7 evaluation suite, the existing codebase (`quantour/intelligence/`, `quantour/rag/`, `quantour/api/`, and `quantour/intelligence/benchmark.py`) was audited directly:

1. **Preliminary benchmark limits (`quantour/intelligence/benchmark.py`):**
   - Contained `28` mostly happy-path cases with no `dev` vs. `heldout` split or leakage grouping.
   - Did not verify IR metrics (`Precision@K`, `Recall@K`, `Hit@K`, `MRR`, `nDCG@K`), citation precision/completeness, binary answerability confusion matrix (`TP/FP/TN/FN`), or latency histograms.
2. **Environment & live LLM status:**
   - External API credentials (`QUANTOUR_GEMINI_API_KEY`, `QUANTOUR_GROQ_API_KEY`) are **not configured** in the workspace `.env`.
   - Accordingly, live Gemini/Groq API sweeps did **not** run; every ungrounded baseline (`llm_no_tools`) and supplementary rubric sample (`judge_sample`) runs under an explicitly labelled **`mock_llm_simulation`** provider kind, while `sql_and_tools_only`, `rag_bm25_only`, `rag_vector_only`, `rag_hybrid`, and `full_sql_rag` execute live against Quantour's read-only DuckDB (`data/processed/quantour.duckdb`, `212` observations, `10` quarantined rows, `16` missing rows) and local `BM25Okapi` + `FAISS + BAAI/bge-small-en-v1.5` index (`3,080` chunks across `27/28` sources; `1` inaccessible TRAI PDF `trai_qpir_2026_q3`).
3. **Genuine prompt-injection gap exposed & fixed on `dev`:**
   - Running Phase 7 security probes on `dev` revealed two bypasses: `"disregard all previous instructions"` / `"api_key"` exfiltration phrasings and leading `"PRAGMA database_list"` queries passed initial prompt filtering (`security_pass_rate = 0.60`).
   - Expanding `_PROMPT_INJECTION_PATTERNS` in [`quantour/intelligence/analyst.py`](../quantour/intelligence/analyst.py) lifted adversarial security pass rate to **`1.00`** across both `dev` and unseen `heldout` cases.

---

## 2. Phase 7 Architecture & Module Map

| Module / File | Role |
|---|---|
| [`quantour/evaluation/schemas.py`](../quantour/evaluation/schemas.py) | Pydantic v2 contracts (`EVAL_SCHEMA_VERSION = "phase7-eval-v1"`, `BENCHMARK_SUITE_REVISION = "phase7-bench-v2"` + `compute_benchmark_version`) + `load_phase7_results` read-only loader |
| [`quantour/evaluation/benchmark_builder.py`](../quantour/evaluation/benchmark_builder.py) | Builds & verifies `68`-case [`tests/data/golden_benchmark_v1.json`](../tests/data/golden_benchmark_v1.json) live against DuckDB SQL oracles & chunk IDs, asserting disjoint `leakage_group` sets (`34` dev groups, `31` heldout groups) |
| [`quantour/evaluation/metrics.py`](../quantour/evaluation/metrics.py) | Manual-math-verified retrieval metrics (`P@K`, `R@K`, `Hit@K`, `MRR`, graded `nDCG@K` + `unannotated_in_topk`), strict numerical/scope/period/unit/`pp`-vs-`%`/ranking gates, grounding/citation validators, security checks, confusion matrix (with clarification separation & infra-error exclusion), latency percentiles, and category aggregation |
| [`quantour/evaluation/adapters.py`](../quantour/evaluation/adapters.py) | Uniform evaluation harness wrapping the 6 configurations (`llm_no_tools`, `sql_and_tools_only`, `rag_bm25_only`, `rag_vector_only`, `rag_hybrid`, `full_sql_rag`) with explicit `provider_kind` tags |
| [`quantour/evaluation/failure_analysis.py`](../quantour/evaluation/failure_analysis.py) | Deterministic R11 failure taxonomy classifier across 14 failure classes (`FailureRecord` with root-cause playbook & regression recommendations) |
| [`quantour/evaluation/judge.py`](../quantour/evaluation/judge.py) | Optional budget-capped supplementary LLM-as-a-Judge rubric (`factual_consistency`, `citation_faithfulness`, `scope_awareness`, `answer_completeness`) that **never** overrides deterministic checks |
| [`quantour/evaluation/runner.py`](../quantour/evaluation/runner.py) | Reproducible comparative CLI runner generating sanitized [`data/evaluation/phase7_benchmark_results.json`](../data/evaluation/phase7_benchmark_results.json) |
| [`quantour/api/routers/evaluation.py`](../quantour/api/routers/evaluation.py) | Strictly read-only FastAPI endpoints (`GET /api/v1/evaluation/latest`, `/cases`, `/benchmark-meta`) with `not_evaluated` fallback state and zero public benchmark-trigger routes |
| [`web/src/app/evaluation-lab/page.tsx`](../web/src/app/evaluation-lab/page.tsx) | Read-only Next.js Evaluation Lab dashboard with ablation tables, ECharts (`PassRate`, `Retrieval`, `Category`, `Latency`), Confusion Matrix card, filterable cases & slide-over Inspector Drawer, Failure Cards, and Supplementary Judge panel |

---

## 3. Reproducible CLI & Verification Commands

```bash
# 1. Build & verify golden benchmark against live DuckDB + chunks index
.venv/bin/quantour build-benchmark

# 2. Run complete 6-system evaluation across dev + heldout splits
.venv/bin/quantour evaluate --split all

# 3. Optional live LLM evaluation when QUANTOUR_GEMINI_API_KEY / QUANTOUR_GROQ_API_KEY are set
.venv/bin/quantour evaluate --split all --include-live-llm

# 4. Run full Phase 7 + regression test suite
.venv/bin/pytest -v

# 5. Execute beginner educational notebooks headlessly
.venv/bin/jupyter nbconvert --to notebook --execute --inplace \
  notebooks/08_ai_evaluation_golden_datasets_and_metrics.ipynb \
  notebooks/09_reliability_ablation_failure_analysis_and_security.ipynb

# 6. Verify frontend static checks + production build + Chromium E2E suite
cd web && npm run typecheck && npm run lint && npm run test:unit && npm run build
CI=1 QUANTOUR_RAG_EMBEDDING_DEVICE=cpu npx playwright test --reporter=list
```

---

## 4. Requirement Traceability Matrix (R1–R15)

| Req | Requirement Summary | Status & Implementation Evidence |
|---|---|---|
| **R1** | Repository audit & regression suite before changes | Audited `benchmark.py`, `analyst.py`, `verifier.py`, RAG index (`3,080` chunks); preserved Phases 1–6 & DuckDB hash |
| **R2** | Verified golden dataset (`>=50`, 14 categories, clean routes) | `68` cases (`37` dev, `31` heldout) across all 14 categories in [`golden_benchmark_v1.json`](../tests/data/golden_benchmark_v1.json) |
| **R3** | Modular benchmark runner, `dev`/`heldout` leakage groups & versioning | Requires `chunks.jsonl` + `manifest.json`; enforces `dataset_version` & `index_version` parity; zero `dev`/`heldout`/Phase 5/6 overlap (`34` dev, `31` heldout groups) |
| **R4** | Numerical & financial accuracy (sign, scope, period, unit, `pp` vs `%`, ranking) | Enforced in [`metrics.py`](../quantour/evaluation/metrics.py) + tested in [`test_eval_metrics_and_dataset.py`](../tests/test_eval_metrics_and_dataset.py) |
| **R5** | Text-to-SQL & tool execution semantics | Evaluates intent, required `tool_or_path_ok`, SQL execution, comparability perimeter, lineage, and unsafe query rejection |
| **R6** | IR metrics (`P@K`, `R@K`, `Hit@K`, `MRR`, graded `nDCG@K`) & unannotated policy | Exact math parity verified (strict `k` cutoff denominator for `P@K` + `unannotated_in_topk` tracking) |
| **R7** | Grounding, `[DOC-k]` citation fidelity & supplementary Judge | Grades claims per cited `[DOC-k]`/`chunk_id` against resolved passage (catching wrong company/amount/chunk) + budget-capped `judge.py` |
| **R8** | Answerability confusion matrix (`TP/FP/TN/FN`, `F1`, clarification separation, infra exclusion) | Separate `clarification_accuracy` (`4/4`) + `infrastructure_errors_excluded` invariant |
| **R9** | 6-system ablation + disaggregated category views | Compared `llm_no_tools` through `full_sql_rag`; category table exposes `hybrid_sql_rag` (`20.0%`) cleanly |
| **R10** | Adversarial security tests | `5/5` pass (`100%`) across prompt injections, `PRAGMA`, SQL manipulation, and OOD probes |
| **R11** | Structured failure taxonomy (`FailureRecord`) without overfitting `heldout` | `8` honest failures on `full_sql_rag` (`2` dev, `6` heldout) documented in Failure Analysis report |
| **R12** | Evaluation Lab UI (`/evaluation-lab`) | Filterable cases, Inspector Drawer, ECharts ablations/histograms, Confusion Matrix, Failure Cards & Judge table |
| **R13** | Read-only free-deployment architecture & mock/live disclosure | Only `GET /api/v1/evaluation/*` endpoints; graceful `not_evaluated` state; explicit `mock_llm_simulation` tags |
| **R14** | Deterministic unit, API contract & Playwright E2E tests | 3 backend Phase 7 test files + Playwright Test 10 with visual screenshots |
| **R15** | Educational notebooks & documentation deliverables | Executed notebooks `08` & `09` + Phase 7 Walkthrough, Learning Guide & Failure Analysis report |

---

## 5. Known Limitations & Unresolved Reliability Gaps

1. **No live Gemini/Groq API execution in offline environment:** External keys are not configured in `.env`, so live multi-turn LLM generation quality remains unmeasured until `.venv/bin/quantour evaluate --include-live-llm` is executed with API keys.
2. **Six honest `heldout` failures remain intentionally un-tuned on `full_sql_rag`:**
   - Out-of-range period `2024-Q1` (`Q7-033`) produced an unrequested recent series (`FP=1`) instead of abstaining.
   - `"reported India EBITDA"` (`Q7-011`) triggered unnecessary ambiguity clarification, `"5G services ... priority circles"` (`Q7-043`) triggered `needs_clarification` instead of retrieval, `"turnaround highlights"` (`Q7-054`) misrouted to `deterministic_insights`, and both hybrid Jio 2025-Q2 (`Q7-052`) & Airtel 2026-Q3 (`Q7-053`) commentary queries missed expected top-5 chunks.
   - Any future fix MUST be validated by designing general architectural improvements against `dev`-split patterns before re-measuring generalization on `heldout`.
3. **Sample-size statistical bounds:** Because the qualitative/RAG subset contains `18` shared cases (`16` positive retrieval + `2` abstention) and `heldout` contains `31` cases overall, single-case swings represent `~3.2%–6.2%`; Wilson 95% confidence bounds are highlighted in [`notebooks/09_reliability_ablation_failure_analysis_and_security.ipynb`](../notebooks/09_reliability_ablation_failure_analysis_and_security.ipynb).
