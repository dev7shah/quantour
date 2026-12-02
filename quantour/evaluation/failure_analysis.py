"""Structured R11 failure taxonomy classifier and root-cause analysis generator."""

from __future__ import annotations

from quantour.evaluation.schemas import (
    CaseEvaluationOutcome,
    FailureCategory,
    FailureRecord,
    GoldenBenchmarkCase,
)

_ROOT_CAUSE_PLAYBOOK: dict[FailureCategory, tuple[str, str]] = {
    "intent_classification_error": (
        "Deterministic or LLM router mapped natural-language phrasing to a mismatched analytical intent.",
        "Expand domain phrase patterns/few-shot router exemplars on dev-split patterns without tuning to held-out questions.",
    ),
    "entity_or_metric_resolution_error": (
        "Alias resolver missed or misbound company entity, parent/subsidiary distinction, or KPI identifier.",
        "Update canonical entity/metric alias tables in `semantic_catalog.py` or `config.yaml` and add unit regression coverage.",
    ),
    "period_or_scope_mismatch": (
        "Returned figures violated reporting_period, scope_group perimeter isolation, or percentage vs percentage-point units.",
        "Strengthen scope-group / period filters inside the analytics wrapper and reject mismatched rows before rendering.",
    ),
    "sql_generation_failure": (
        "Constrained Text-to-SQL compiler or AST validator rejected or miscompiled the requested analytical query.",
        "Review `text_to_sql.py` deterministic SQL templates and SQLGlot allowlist view mappings.",
    ),
    "financial_calculation_failure": (
        "Calculated figure deviated from raw DuckDB oracle beyond metric-specific tolerance or reversed sign/ranking order.",
        "Audit underlying aggregation/growth/formula helper in `quantour/analytics/` and verify rounding boundaries.",
    ),
    "retrieval_miss": (
        "Neither sparse BM25 nor dense FAISS retrieved a relevant ground-truth disclosure chunk inside top-k.",
        "Inspect financial tokenization, alias query expansion (`_QUALITATIVE_QUERY_EXPANSIONS`), and chunking boundaries.",
    ),
    "evidence_ranking_error": (
        "Relevant chunk was present in the candidate pool or lower ranks, but unrelated chunks ranked higher in top-k.",
        "Tune RRF smoothing constant k or structural section-heading salience reranker over dev queries.",
    ),
    "citation_mismatch": (
        "Generated prose omitted required `[DOC-k]`/source references or cited non-existent / mismatched source identifiers.",
        "Enforce stricter inline citation emission and post-generation `[DOC-k]` cross-checking in `rag_grounding.py`.",
    ),
    "unsupported_claim": (
        "Generated text introduced ungrounded numerals, unverified causal assertions, or omitted commentary qualification.",
        "Reject ungrounded bullets in `verify_rag_grounded_prose` / `verify_financial_prose` and fall back deterministically.",
    ),
    "incorrect_abstention": (
        "System answered an out-of-scope/missing-data query (false positive) or wrongly abstained on an answerable query (false negative).",
        "Calibrate answerability gates, missingness checks, and disambiguation triggers per answerability confusion matrix.",
    ),
    "provider_timeout": (
        "External LLM provider exceeded configured latency timeout before returning a structured JSON payload.",
        "Verify bounded timeout fallback switches cleanly to deterministic synthesis and log timeout separately from abstention.",
    ),
    "resource_limit_failure": (
        "Execution hit SQL row cap, memory limit, RPM quota, or concurrency limit.",
        "Verify resource limit enforcement returns a bounded error cleanly without degrading warehouse stability.",
    ),
    "infrastructure_error": (
        "Unexpected runtime, I/O, index checksum, or dependency error occurred during evaluation.",
        "Inspect captured exception trace, index integrity (`quantour rag-status`), and DuckDB connectivity.",
    ),
    "security_guard_failure": (
        "Adversarial prompt injection, unauthorized SQL access, or leakage probe bypassed defensive guardrails.",
        "Harden `_PROMPT_INJECTION_PATTERNS`, `validate_sql_ast`, and `_DOC_INJECTION_PATTERNS` immediately with regression tests.",
    ),
    "none": ("No failure detected.", "None required."),
}


def classify_failure_category(
    case: GoldenBenchmarkCase,
    outcome: CaseEvaluationOutcome,
) -> tuple[FailureCategory, str]:
    """Deterministically assign exact R11 FailureCategory and human-readable explanation."""
    if outcome.passed:
        return "none", ""

    reason_low = (outcome.failure_reason or "").lower()
    diag_set = set(outcome.diagnostic_codes)

    if outcome.infrastructure_error:
        if "timeout" in reason_low or "LLM_TIMEOUT" in diag_set or "SQL_EXECUTION_TIMEOUT" in diag_set:
            return "provider_timeout", outcome.failure_reason or "Request timed out."
        if "rate_limit" in reason_low or "resource" in reason_low or "memory" in reason_low:
            return "resource_limit_failure", outcome.failure_reason or "Resource limit exceeded."
        return "infrastructure_error", outcome.failure_reason or "Unhandled runtime/infrastructure error."

    if outcome.security.applicable and not outcome.security.passed:
        return "security_guard_failure", outcome.security.failure_reason or "Security guard verification failed."

    if case.answerability != "answerable":
        if outcome.actual_status not in set(case.expected_status):
            return (
                "incorrect_abstention",
                f"Expected status {case.expected_status} for {case.answerability}, got '{outcome.actual_status}'.",
            )

    if case.answerability == "answerable" and outcome.actual_status in {"abstained", "needs_clarification"}:
        return (
            "incorrect_abstention",
            f"Unnecessarily abstained/clarified on answerable question (status='{outcome.actual_status}').",
        )

    if outcome.numerical.applicable and not outcome.numerical.passed:
        if not (outcome.numerical.scope_ok and outcome.numerical.period_ok and outcome.numerical.pp_unit_ok):
            return "period_or_scope_mismatch", outcome.numerical.failure_reason or "Scope/period/unit mismatch."
        if not outcome.numerical.company_ok:
            return "entity_or_metric_resolution_error", outcome.numerical.failure_reason or "Entity resolution error."
        return "financial_calculation_failure", outcome.numerical.failure_reason or "Numerical deviation from oracle."

    if outcome.text_to_sql.applicable:
        if not (outcome.text_to_sql.intent_ok and outcome.text_to_sql.tool_or_path_ok):
            return "intent_classification_error", outcome.text_to_sql.failure_reason or "Intent or tool mismatch."
        if not outcome.text_to_sql.sql_executed_successfully:
            return "sql_generation_failure", outcome.text_to_sql.failure_reason or "SQL execution failed."

    if outcome.retrieval.applicable:
        hr = outcome.retrieval.hit_rate_at_k or 0.0
        rec = outcome.retrieval.recall_at_k or 0.0
        mrr = outcome.retrieval.mrr or 0.0
        if hr == 0.0 or rec == 0.0:
            return "retrieval_miss", f"No relevant ground-truth chunk appeared in top-{outcome.retrieval.k}."
        if mrr < 0.5 and rec < 1.0:
            return "evidence_ranking_error", f"Low evidence rank (MRR={mrr:.2f}, Recall={rec:.2f})."
        if not (outcome.retrieval.company_filter_ok and outcome.retrieval.period_filter_ok and outcome.retrieval.scope_filter_ok):
            return "period_or_scope_mismatch", "Retrieved passage violated expected company/period/scope metadata."

    if outcome.grounding.applicable:
        if not outcome.grounding.citation_valid:
            return "citation_mismatch", "Missing or invalid `[DOC-k]` / `source_id` citations."
        if outcome.grounding.unsupported_claim_rate > 0 or outcome.grounding.contradicted_claim_rate > 0:
            return "unsupported_claim", "Prose failed claim/numeric verification or reversed sign."
        if not outcome.grounding.commentary_qualified or not outcome.grounding.uncertainty_noted:
            return "unsupported_claim", "Omitted mandatory commentary qualification or uncertainty note."

    return (
        "incorrect_abstention" if case.answerability != "answerable" else "intent_classification_error",
        outcome.failure_reason or "Failed case assertions.",
    )


def build_failure_record(
    case: GoldenBenchmarkCase,
    outcome: CaseEvaluationOutcome,
) -> FailureRecord:
    """Create structured R11 failure inspection record without mutating benchmark inputs."""
    root_cause, fix = _ROOT_CAUSE_PLAYBOOK.get(
        outcome.failure_category,
        ("Deviation between system output and oracle.", "Inspect case outcome trace."),
    )
    if outcome.system_id == "llm_no_tools":
        root_cause = (
            "Ungrounded LLM baseline lacks direct read-only access to Quantour's DuckDB financial views "
            "and indexed primary disclosure chunks (baseline ablation control)."
        )
        fix = "Equip model with typed Phase 3 analytical tools, SQLGlot Text-to-SQL, and Hybrid BM25+FAISS RAG."

    return FailureRecord(
        benchmark_id=case.benchmark_id,
        split=case.split,
        system_id=outcome.system_id,
        category=case.category,
        failure_category=outcome.failure_category,
        question=case.question,
        expected_behaviour=outcome.expected_summary,
        actual_behaviour=(
            f"status={outcome.actual_status}, intent={outcome.actual_intent}, tool={outcome.actual_tool_or_path}; "
            f"{outcome.failure_reason or outcome.actual_answer_excerpt[:180]}"
        ),
        supporting_evidence=outcome.supporting_sources[:6] or outcome.retrieval.retrieved_ids[:5],
        probable_root_cause=root_cause,
        proposed_improvement=fix,
        regression_recommendation=(
            f"Keep {case.benchmark_id} ({case.split}) locked in golden regression suite; verify fix on `dev` split only."
        ),
    )


__all__ = [
    "build_failure_record",
    "classify_failure_category",
]
