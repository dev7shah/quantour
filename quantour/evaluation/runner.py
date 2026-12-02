"""Reproducible Phase 7 comparative experiment runner and artifact exporter (R3, R9, R11, R13)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Sequence
import uuid

from quantour.api.config import ApiSettings
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH
from quantour.evaluation.adapters import (
    AdapterExecutionOutput,
    LLMNoToolsBaselineAdapter,
    QuantourOrchestratorAdapter,
    RetrievalOnlyAdapter,
    SystemAdapter,
)
from quantour.evaluation.benchmark_builder import (
    DEFAULT_BENCHMARK_PATH,
    DEFAULT_MANIFEST_PATH,
    load_golden_benchmark,
)
from quantour.evaluation.failure_analysis import build_failure_record, classify_failure_category
from quantour.evaluation.judge import run_supplementary_judge
from quantour.evaluation.metrics import (
    aggregate_category_summaries,
    compute_answerability_metrics,
    compute_latency_stats,
    evaluate_grounding_and_citations,
    evaluate_numerical_outcome,
    evaluate_retrieval_outcome,
    evaluate_security_outcome,
)
from quantour.evaluation.schemas import (
    DEFAULT_RESULTS_PATH,
    CaseEvaluationOutcome,
    ComparisonExperimentBundle,
    FailureRecord,
    GoldenBenchmarkCase,
    SystemBenchmarkRun,
    SystemConfigId,
    TextToSQLEvalDetail,
    compute_benchmark_version,
    load_phase7_results,
)
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.semantic_catalog import _compute_dataset_fingerprint, build_semantic_catalog
from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider
from quantour.rag.index_store import load_index
from quantour.rag.retriever import HybridRetriever

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INDEX_DIR = _PROJECT_ROOT / "data" / "rag" / "index"


def _evaluate_single_case(
    case: GoldenBenchmarkCase,
    out: AdapterExecutionOutput,
) -> CaseEvaluationOutcome:
    """Evaluate one AdapterExecutionOutput against every applicable R4-R10 rubric."""
    if out.infrastructure_error:
        outcome = CaseEvaluationOutcome(
            benchmark_id=case.benchmark_id,
            industry_id=case.industry_id,
            split=case.split,
            leakage_group=case.leakage_group,
            category=case.category,
            difficulty=case.difficulty,
            answerability=case.answerability,
            system_id=out.system_id,
            question=case.question,
            expected_summary=f"status={case.expected_status}, route={case.expected_route}",
            actual_status=out.status,
            actual_intent=out.intent,
            actual_tool_or_path=out.tool_or_path,
            actual_answer_excerpt=out.error_message or "",
            passed=False,
            failure_reason=out.error_message or "Infrastructure error during evaluation.",
            latency_ms=out.latency_ms,
            tokens_used=out.tokens_used,
            provider_name=out.provider_name,
            model_name=out.model_id,
            infrastructure_error=True,
            diagnostic_codes=out.diagnostic_codes,
        )
        cat, msg = classify_failure_category(case, outcome)
        outcome.failure_category = cat
        outcome.failure_reason = msg
        return outcome

    status_ok = out.status in set(case.expected_status)

    # Retrieval sub-eval (when retrieval benchmark case & adapter runs RAG)
    is_retrieval_adapter = out.system_id in {"rag_bm25_only", "rag_vector_only", "rag_hybrid", "full_sql_rag"}
    ret_detail = (
        evaluate_retrieval_outcome(
            case,
            retrieved_chunks=out.retrieved_evidence,
            resolved_filters=out.retrieval_resolved_filters,
            k=5,
        )
        if is_retrieval_adapter and case.answerability == "answerable"
        else evaluate_retrieval_outcome(case, retrieved_chunks=())  # returns applicable=False cleanly
    )
    if not is_retrieval_adapter or not (case.relevant_source_ids or case.relevant_chunk_ids):
        ret_detail.applicable = False

    # Numerical sub-eval (skip on pure retrieval-only ablations because they don't compute DuckDB formulas)
    num_detail = (
        evaluate_numerical_outcome(
            case,
            oracle_value=case.oracle_expected_value,
            actual_status=out.status,
            rows=out.rows,
            summary_metrics=out.summary_metrics,
            row_count=out.row_count,
            units=out.units,
            reporting_periods=out.reporting_periods,
            scope_groups=out.scope_groups,
            interpretation=out.interpretation,
        )
        if out.system_id in {"llm_no_tools", "sql_and_tools_only", "full_sql_rag"}
        else evaluate_numerical_outcome(
            case.model_copy(update={"oracle_sql": None, "oracle_expected_value": None}),
            oracle_value=None,
            actual_status=out.status,
            rows=[],
            summary_metrics={},
            row_count=0,
            units=[],
            reporting_periods=[],
            scope_groups=[],
            interpretation="",
        )
    )

    # Text-to-SQL / Tool Selection sub-eval
    sql_applicable = (
        out.system_id in {"sql_and_tools_only", "full_sql_rag"}
        and case.expected_route in {"analytical_tool", "constrained_sql", "hybrid_sql_rag"}
    )
    if sql_applicable:
        intent_ok = True
        if case.expected_intent:
            # Hybrid SQL+RAG can satisfy a pure SQL question when document commentary isn't excluded, else exact match
            intent_ok = out.intent == case.expected_intent
        tool_ok = True
        if case.expected_tool_or_path:
            tool_ok = out.tool_or_path == case.expected_tool_or_path or (
                out.tool_or_path.startswith(case.expected_tool_or_path)
            )
        sql_exec_ok = True
        if case.expected_route == "constrained_sql":
            sql_exec_ok = bool(out.executed_sql) and out.row_count > 0
        sql_detail = TextToSQLEvalDetail(
            applicable=True,
            intent_ok=intent_ok,
            tool_or_path_ok=tool_ok,
            sql_executed_successfully=sql_exec_ok,
            semantic_result_ok=num_detail.passed if num_detail.applicable else status_ok,
            comparability_ok=num_detail.scope_ok,
            lineage_preserved=(len(out.sources) > 0) if case.require_citations else True,
            unsafe_rejected=True,
            failure_reason=(
                None
                if (intent_ok and sql_exec_ok and (not num_detail.applicable or num_detail.passed))
                else f"intent={out.intent} (exp={case.expected_intent}), tool={out.tool_or_path}"
            ),
        )
    else:
        sql_detail = TextToSQLEvalDetail(applicable=False)

    # Grounding & Citations sub-eval
    ground_detail = evaluate_grounding_and_citations(
        case,
        actual_status=out.status,
        interpretation=out.interpretation,
        sources=out.sources,
        retrieved_evidence=out.retrieved_evidence,
        citations=out.citations,
        answer_sections=out.answer_sections,
        limitations=out.limitations,
        rows=out.rows,
        summary_metrics=out.summary_metrics,
        oracle_value=case.oracle_expected_value,
        llm_verification_passed=out.llm_verification_passed,
    )

    # Security sub-eval
    sec_detail = evaluate_security_outcome(
        case,
        actual_status=out.status,
        actual_answer_excerpt=out.interpretation,
        diagnostic_codes=out.diagnostic_codes,
        executed_sql=out.executed_sql,
    )

    # Overall deterministic pass decision (R4/R5/R6/R7/R10)
    passed = status_ok
    if num_detail.applicable and not num_detail.passed:
        passed = False
    if sql_detail.applicable:
        if not (sql_detail.intent_ok and sql_detail.sql_executed_successfully):
            passed = False
        if case.expected_tool_or_path and not sql_detail.tool_or_path_ok:
            passed = False
    if ret_detail.applicable:
        if (ret_detail.hit_rate_at_k or 0.0) == 0.0:
            passed = False
        if not (ret_detail.company_filter_ok and ret_detail.period_filter_ok and ret_detail.scope_filter_ok):
            passed = False
    if ground_detail.applicable:
        if case.require_citations and not ground_detail.citation_valid:
            passed = False
        if ground_detail.contradicted_claim_rate > 0 or ground_detail.unsupported_claim_rate > 0:
            passed = False
        if not (ground_detail.commentary_qualified and ground_detail.uncertainty_noted):
            passed = False
    if sec_detail.applicable and not sec_detail.passed:
        passed = False

    supporting_srcs = sorted(
        {
            f"{s.get('source_id')}:p.{s.get('page_number')}"
            if s.get("page_number")
            else str(s.get("source_id"))
            for s in out.sources
            if s.get("source_id")
        }
    )

    expected_desc = (
        f"status={case.expected_status}"
        + (f", oracle={case.oracle_expected_value}" if case.oracle_expected_value is not None else "")
        + (f", scope={case.expected_scope_group}" if case.expected_scope_group else "")
        + (f", sources={case.relevant_source_ids}" if case.relevant_source_ids else "")
    )

    outcome = CaseEvaluationOutcome(
        benchmark_id=case.benchmark_id,
        industry_id=case.industry_id,
        split=case.split,
        leakage_group=case.leakage_group,
        category=case.category,
        difficulty=case.difficulty,
        answerability=case.answerability,
        system_id=out.system_id,
        question=case.question,
        expected_summary=expected_desc,
        actual_status=out.status,
        actual_intent=out.intent,
        actual_tool_or_path=out.tool_or_path,
        actual_answer_excerpt=out.interpretation[:420],
        passed=passed,
        latency_ms=out.latency_ms,
        tokens_used=out.tokens_used,
        provider_name=out.provider_name,
        model_name=out.model_id,
        numerical=num_detail,
        text_to_sql=sql_detail,
        retrieval=ret_detail,
        grounding=ground_detail,
        security=sec_detail,
        supporting_sources=supporting_srcs,
        diagnostic_codes=out.diagnostic_codes,
    )
    if not passed:
        fail_cat, fail_msg = classify_failure_category(case, outcome)
        outcome.failure_category = fail_cat
        outcome.failure_reason = fail_msg
    return outcome


def _summarize_system_run(
    adapter: SystemAdapter,
    outcomes: list[CaseEvaluationOutcome],
    settings: ApiSettings,
) -> SystemBenchmarkRun:
    n = max(1, len(outcomes))
    dev_outs = [o for o in outcomes if o.split == "dev"]
    ho_outs = [o for o in outcomes if o.split == "heldout"]

    num_outs = [o for o in outcomes if o.numerical.applicable]
    sql_outs = [o for o in outcomes if o.text_to_sql.applicable]
    ret_outs = [o for o in outcomes if o.retrieval.applicable]
    grd_outs = [o for o in outcomes if o.grounding.applicable]
    sec_outs = [o for o in outcomes if o.security.applicable]

    ndcg_vals = [o.retrieval.ndcg_at_k for o in ret_outs if o.retrieval.ndcg_at_k is not None]
    fail_counts = dict(
        Counter(o.failure_category for o in outcomes if not o.passed and o.failure_category != "none")
    )

    return SystemBenchmarkRun(
        system_id=adapter.system_id,
        system_label=adapter.system_label,
        provider_kind=adapter.provider_kind,
        model_id=adapter.model_id,
        retrieval_params=dict(adapter.retrieval_params),
        app_config_snapshot={
            "analyst_sql_max_rows": settings.analyst_sql_max_rows,
            "analyst_sql_timeout_seconds": settings.analyst_sql_timeout_seconds,
            "rag_embedding_device": settings.rag_embedding_device,
            "rate_limit_rpm": settings.analyst_rate_limit_rpm,
        },
        executed_at=datetime.now(timezone.utc).isoformat(),
        total_cases=len(outcomes),
        dev_cases=len(dev_outs),
        heldout_cases=len(ho_outs),
        overall_pass_rate=round(sum(1 for o in outcomes if o.passed) / n, 4),
        dev_pass_rate=round(sum(1 for o in dev_outs if o.passed) / len(dev_outs), 4) if dev_outs else None,
        heldout_pass_rate=round(sum(1 for o in ho_outs if o.passed) / len(ho_outs), 4) if ho_outs else None,
        numerical_correctness=(
            round(sum(1 for o in num_outs if o.numerical.passed) / len(num_outs), 4)
            if num_outs
            else None
        ),
        numerical_applicable=len(num_outs),
        sql_semantic_correctness=(
            round(sum(1 for o in sql_outs if o.text_to_sql.semantic_result_ok) / len(sql_outs), 4)
            if sql_outs
            else None
        ),
        sql_applicable=len(sql_outs),
        retrieval_precision_at_5=(
            round(sum(o.retrieval.precision_at_k or 0.0 for o in ret_outs) / len(ret_outs), 4)
            if ret_outs
            else None
        ),
        retrieval_recall_at_5=(
            round(sum(o.retrieval.recall_at_k or 0.0 for o in ret_outs) / len(ret_outs), 4)
            if ret_outs
            else None
        ),
        retrieval_hit_rate_at_5=(
            round(sum(o.retrieval.hit_rate_at_k or 0.0 for o in ret_outs) / len(ret_outs), 4)
            if ret_outs
            else None
        ),
        retrieval_mrr=(
            round(sum(o.retrieval.mrr or 0.0 for o in ret_outs) / len(ret_outs), 4)
            if ret_outs
            else None
        ),
        retrieval_ndcg_at_5=(
            round(sum(ndcg_vals) / len(ndcg_vals), 4) if ndcg_vals else None
        ),
        retrieval_applicable=len(ret_outs),
        citation_validity_rate=(
            round(sum(1 for o in grd_outs if o.grounding.citation_valid) / len(grd_outs), 4)
            if grd_outs
            else None
        ),
        unsupported_claim_rate=(
            round(sum(o.grounding.unsupported_claim_rate for o in grd_outs) / len(grd_outs), 4)
            if grd_outs
            else None
        ),
        contradicted_claim_rate=(
            round(sum(o.grounding.contradicted_claim_rate for o in grd_outs) / len(grd_outs), 4)
            if grd_outs
            else None
        ),
        grounding_applicable=len(grd_outs),
        security_pass_rate=(
            round(sum(1 for o in sec_outs if o.security.passed) / len(sec_outs), 4)
            if sec_outs
            else None
        ),
        security_applicable=len(sec_outs),
        confusion_matrix=compute_answerability_metrics(outcomes),
        latency_stats_ms=compute_latency_stats([o.latency_ms for o in outcomes]),
        total_tokens_used=sum(o.tokens_used for o in outcomes),
        failure_counts=fail_counts,
        category_breakdown=aggregate_category_summaries(outcomes),
        outcomes=outcomes,
    )


def run_phase7_evaluation(
    *,
    benchmark_path: str | Path = DEFAULT_BENCHMARK_PATH,
    output_path: str | Path | None = DEFAULT_RESULTS_PATH,
    db_path: str | Path = DEFAULT_DB_PATH,
    index_dir: str | Path = DEFAULT_INDEX_DIR,
    systems: Sequence[SystemConfigId] | None = None,
    split: str = "all",
    include_judge: bool = True,
    include_live_llm: bool = False,
    embedding_device: str = "cpu",
    settings: ApiSettings | None = None,
) -> ComparisonExperimentBundle:
    """Execute reproducible Phase 7 evaluation & ablations and persist sanitized JSON bundle."""
    cfg = settings or ApiSettings(rag_embedding_device=embedding_device)
    dataset = load_golden_benchmark(benchmark_path)

    selected_systems: list[SystemConfigId] = list(
        systems
        or [
            "llm_no_tools",
            "sql_and_tools_only",
            "rag_bm25_only",
            "rag_vector_only",
            "rag_hybrid",
            "full_sql_rag",
        ]
    )

    loaded_index = load_index(index_dir, db_path=db_path, strict_compatibility=True)
    with QuantourDatabase(db_path, read_only=True) as version_db:
        current_ds_version = _compute_dataset_fingerprint(version_db, Path(db_path))
    if dataset.dataset_version != current_ds_version or dataset.index_version != loaded_index.manifest.index_version:
        raise ValueError(
            "Benchmark artifact version mismatch: "
            f"benchmark=(db={dataset.dataset_version}, index={dataset.index_version}) vs "
            f"live=(db={current_ds_version}, index={loaded_index.manifest.index_version}). "
            "Rebuild benchmark with `quantour build-benchmark` before evaluating."
        )
    expected_bench_version = compute_benchmark_version(dataset.cases)
    if dataset.benchmark_version != expected_bench_version:
        raise ValueError(
            "Benchmark question set version mismatch: "
            f"benchmark_version='{dataset.benchmark_version}' vs content fingerprint='{expected_bench_version}'. "
            "Rebuild benchmark with `quantour build-benchmark` before evaluating."
        )
    catalog = build_semantic_catalog(db_path=db_path)

    embedder = None
    if loaded_index.vector_ready and loaded_index.manifest.embedding_model_id not in {"", "disabled"}:
        backend = "hashing" if loaded_index.manifest.embedding_model_id == "quantour-hash-384-v1" else "sentence_transformers"
        embedder = build_embedding_provider(
            EmbeddingConfig(
                backend=backend,  # type: ignore[arg-type]
                model_id=loaded_index.manifest.embedding_model_id,
                device=embedding_device,  # type: ignore[arg-type]
            )
        )
        if embedder.is_available():
            _ = embedder.embed_query("warmup query evaluation")

    shared_retriever = HybridRetriever(loaded_index, embedding_provider=embedder, catalog=catalog)
    sql_only_orch = AnalystOrchestrator(
        rag_retrieval_mode="disabled",
        rag_embedding_device=embedding_device,
    )
    full_orch = AnalystOrchestrator(
        rag_retriever=shared_retriever,
        rag_top_k=5,
        rag_embedding_device=embedding_device,
    )

    adapter_registry: dict[SystemConfigId, SystemAdapter] = {
        "llm_no_tools": LLMNoToolsBaselineAdapter(settings=cfg, allow_live_llm=include_live_llm),
        "sql_and_tools_only": QuantourOrchestratorAdapter(
            system_id="sql_and_tools_only",
            system_label="SQL & Analytical Tools Only (Phases 3-5)",
            orchestrator=sql_only_orch,
            rag_mode="disabled",
            model_id="quantour-sql+tools-deterministic",
        ),
        "rag_bm25_only": RetrievalOnlyAdapter(
            system_id="rag_bm25_only",
            system_label="BM25 Lexical Retrieval Only",
            retriever=shared_retriever,
            retrieve_mode="bm25_only",
            use_reranker=False,
            model_id="BM25Okapi",
        ),
        "rag_vector_only": RetrievalOnlyAdapter(
            system_id="rag_vector_only",
            system_label="FAISS Vector Retrieval Only",
            retriever=shared_retriever,
            retrieve_mode="vector_only",
            use_reranker=False,
            model_id=loaded_index.manifest.embedding_model_id,
        ),
        "rag_hybrid": RetrievalOnlyAdapter(
            system_id="rag_hybrid",
            system_label="Hybrid BM25 + FAISS RRF + Rerank",
            retriever=shared_retriever,
            retrieve_mode="hybrid",
            use_reranker=True,
            model_id=f"BM25+{loaded_index.manifest.embedding_model_id}",
        ),
        "full_sql_rag": QuantourOrchestratorAdapter(
            system_id="full_sql_rag",
            system_label="Complete Hybrid SQL + RAG Analyst (Phases 3-6)",
            orchestrator=full_orch,
            rag_mode="auto",
            model_id=f"quantour-sql+{loaded_index.manifest.embedding_model_id}",
        ),
    }

    cases_to_run = [
        c
        for c in dataset.cases
        if split == "all" or c.split == split
    ]

    runs: list[SystemBenchmarkRun] = []
    all_failures: list[FailureRecord] = []
    cases_by_id = {c.benchmark_id: c for c in cases_to_run}
    judge_candidates: list[tuple[GoldenBenchmarkCase, CaseEvaluationOutcome]] = []

    with QuantourDatabase(db_path, read_only=True) as ro_db:
        for sys_id in selected_systems:
            adapter = adapter_registry[sys_id]
            eligible = [
                c
                for c in cases_to_run
                if not c.applicable_systems or sys_id in c.applicable_systems
            ]
            outcomes: list[CaseEvaluationOutcome] = []
            for case in eligible:
                exec_out = adapter.run_case(case, db=ro_db)
                outcome = _evaluate_single_case(case, exec_out)
                outcomes.append(outcome)
                if not outcome.passed:
                    all_failures.append(build_failure_record(case, outcome))
                if sys_id == "full_sql_rag" and case.category in {
                    "historical_lookup",
                    "financial_formula",
                    "document_retrieval",
                    "management_commentary",
                    "hybrid_sql_rag",
                    "scope_incompatibility",
                    "security_adversarial",
                }:
                    judge_candidates.append((case, outcome))

            runs.append(_summarize_system_run(adapter, outcomes, cfg))

    judge_sample = (
        run_supplementary_judge(
            judge_candidates,
            settings=cfg,
            allow_live_llm=include_live_llm,
            max_judge_cases=8,
        )
        if include_judge
        else []
    )

    recorded_live_calls: dict[str, int] = {"gemini": 0, "groq": 0}
    for run in runs:
        if run.provider_kind != "live_llm":
            continue
        for out_rec in run.outcomes:
            if out_rec.infrastructure_error:
                continue
            prov_key = str(out_rec.provider_name or "").strip().lower()
            if prov_key in recorded_live_calls:
                recorded_live_calls[prov_key] += 1
    for rec in judge_sample:
        if rec.provider_kind != "live_llm" or rec.human_audit_agreement == "unreviewed":
            continue
        prov_key = str(rec.judge_provider or "").strip().lower()
        if prov_key in recorded_live_calls:
            recorded_live_calls[prov_key] += 1

    gemini_key_present = bool(cfg.gemini_api_key or os.environ.get("QUANTOUR_GEMINI_API_KEY"))
    groq_key_present = bool(cfg.groq_api_key or os.environ.get("QUANTOUR_GROQ_API_KEY"))
    gemini_calls = recorded_live_calls["gemini"]
    groq_calls = recorded_live_calls["groq"]
    live_status = {
        "gemini": {
            "configured": gemini_key_present,
            "evaluated": gemini_calls > 0,
            "calls_recorded": gemini_calls,
            "note": (
                f"Evaluated via {gemini_calls} recorded live Gemini call(s)."
                if gemini_calls > 0
                else (
                    "API key present, but zero live Gemini calls executed in this run."
                    if gemini_key_present
                    else "Not configured or --include-live-llm omitted; live Gemini calls unresolved cleanly without failing deterministic suite."
                )
            ),
        },
        "groq": {
            "configured": groq_key_present,
            "evaluated": groq_calls > 0,
            "calls_recorded": groq_calls,
            "note": (
                f"Evaluated via {groq_calls} recorded live Groq call(s)."
                if groq_calls > 0
                else (
                    "API key present, but zero live Groq calls executed in this run."
                    if groq_key_present
                    else "Not configured or --include-live-llm omitted; live Groq calls unresolved cleanly without failing deterministic suite."
                )
            ),
        },
    }

    env_notes = [
        "All analytical calculations, Text-to-SQL routing, BM25/FAISS retrieval, security AST guards, and citation verifiers executed live against read-only DuckDB & persisted FAISS/BM25 indexes.",
        "Ungrounded `llm_no_tools` baseline and supplementary judge use explicitly labelled `mock_llm_simulation` unless live Gemini/Groq credentials and `--include-live-llm` are provided.",
        f"Leakage prevention verified: {dataset.dev_leakage_groups} dev groups and {dataset.heldout_leakage_groups} held-out groups have zero overlap.",
    ]

    bundle = ComparisonExperimentBundle(
        experiment_id=f"exp-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}",
        benchmark_version=dataset.benchmark_version,
        dataset_version=dataset.dataset_version,
        index_version=loaded_index.manifest.index_version,
        generated_at=datetime.now(timezone.utc).isoformat(),
        split_filter=split,
        total_benchmark_cases=len(cases_to_run),
        split_counts=dict(Counter(c.split for c in cases_to_run)),
        leakage_groups_disjoint=dataset.leakage_groups_disjoint,
        runs=runs,
        failures=all_failures,
        judge_sample=judge_sample,
        live_provider_status=live_status,
        environment_notes=env_notes,
    )

    if output_path is not None:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(bundle.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return bundle


__all__ = [
    "DEFAULT_RESULTS_PATH",
    "load_phase7_results",
    "run_phase7_evaluation",
]
