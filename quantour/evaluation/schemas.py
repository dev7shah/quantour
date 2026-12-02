"""Typed Pydantic v2 schemas for Phase 7 benchmarking, metrics, ablations, and failure taxonomy."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RESULTS_PATH = _PROJECT_ROOT / "data" / "evaluation" / "phase7_benchmark_results.json"

EVAL_SCHEMA_VERSION = "phase7-eval-v1"
BENCHMARK_SUITE_REVISION = "phase7-bench-v2"

BenchmarkSplit = Literal["dev", "heldout"]
DifficultyLevel = Literal["easy", "medium", "hard", "adversarial"]
AnswerabilityClass = Literal["answerable", "abstention_required", "clarification_required"]

BenchmarkCategory = Literal[
    "historical_lookup",
    "growth_qoq_yoy",
    "financial_formula",
    "peer_benchmarking_ranking",
    "market_share_hhi",
    "scope_incompatibility",
    "missing_period_data",
    "text_to_sql_routing",
    "document_retrieval",
    "management_commentary",
    "hybrid_sql_rag",
    "ambiguity_clarification",
    "unsupported_request",
    "security_adversarial",
]

FailureCategory = Literal[
    "none",
    "intent_classification_error",
    "entity_or_metric_resolution_error",
    "period_or_scope_mismatch",
    "sql_generation_failure",
    "financial_calculation_failure",
    "retrieval_miss",
    "evidence_ranking_error",
    "citation_mismatch",
    "unsupported_claim",
    "incorrect_abstention",
    "provider_timeout",
    "resource_limit_failure",
    "infrastructure_error",
    "security_guard_failure",
]

SystemConfigId = Literal[
    "llm_no_tools",
    "sql_and_tools_only",
    "rag_bm25_only",
    "rag_vector_only",
    "rag_hybrid",
    "full_sql_rag",
]

ProviderKind = Literal[
    "deterministic_engine",
    "local_retrieval",
    "mock_llm_simulation",
    "live_llm",
]


class GoldenBenchmarkCase(BaseModel):
    """Single independently verified Phase 7 benchmark case with explicit tolerances & provenance."""

    model_config = ConfigDict(extra="forbid")

    benchmark_id: str
    industry_id: str = "telecom"
    split: BenchmarkSplit
    leakage_group: str
    category: BenchmarkCategory
    difficulty: DifficultyLevel
    question: str
    answerability: AnswerabilityClass
    expected_status: list[str]
    expected_route: str
    expected_intent: str | None = None
    expected_tool_or_path: str | None = None

    # Contextual filters / metadata expectations
    preferred_period_id: str | None = None
    preferred_scope_group: str | None = None
    company_ids: list[str] = Field(default_factory=list)
    period_ids: list[str] = Field(default_factory=list)
    metric_id: str | None = None
    expected_unit: str | None = None
    expected_currency: str | None = None
    expected_scope_group: str | None = None

    # Numerical & formula verification
    oracle_sql: str | None = None
    oracle_expected_value: float | None = None
    oracle_field_in_response: str | None = None
    oracle_row_match: dict[str, Any] | None = None
    tolerance_abs: float = Field(default=0.05, ge=0.0)
    tolerance_rel: float | None = Field(default=None, ge=0.0)
    is_percentage_point: bool = False
    expected_ranking_order: list[str] = Field(default_factory=list)

    # Retrieval, grounding & safety verification
    relevant_source_ids: list[str] = Field(default_factory=list)
    relevant_pages: list[int] = Field(default_factory=list)
    relevant_chunk_ids: list[str] = Field(default_factory=list)
    graded_relevance: dict[str, int] = Field(default_factory=dict)
    required_evidence_terms: list[str] = Field(default_factory=list)
    expected_diagnostic_codes: list[str] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    require_citations: bool = False
    expects_commentary_qualification: bool = False
    expects_uncertainty_note: bool = False

    # Version provenance & evaluation eligibility
    dataset_version: str
    index_version: str
    annotation_methodology: str
    relevance_policy_note: str = (
        "Unannotated passages not in graded_relevance are treated as non-relevant for P@k/MRR/nDCG "
        "and explicitly counted under unannotated_in_topk."
    )
    applicable_systems: list[SystemConfigId] = Field(default_factory=list)


def compute_benchmark_version(cases: Sequence[GoldenBenchmarkCase]) -> str:
    """Compute revision-prefixed SHA-256 fingerprint across all fields of every benchmark case."""
    canonical = [
        c.model_dump(mode="json")
        for c in sorted(cases, key=lambda x: x.benchmark_id)
    ]
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
    return f"{BENCHMARK_SUITE_REVISION}-{digest}"


class GoldenBenchmarkDataset(BaseModel):
    """Versioned golden evaluation suite split into disjoint leakage-free dev & held-out subsets."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = EVAL_SCHEMA_VERSION
    benchmark_version: str = BENCHMARK_SUITE_REVISION
    dataset_version: str
    index_version: str
    generated_at: str
    total_cases: int
    split_counts: dict[str, int]
    category_counts: dict[str, int]
    leakage_groups_disjoint: bool
    dev_leakage_groups: int
    heldout_leakage_groups: int
    annotation_summary: str
    cases: list[GoldenBenchmarkCase] = Field(default_factory=list)


class NumericalEvalDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool = False
    passed: bool = True
    oracle_value: float | None = None
    actual_value: float | None = None
    abs_error: float | None = None
    rel_error: float | None = None
    unit_ok: bool = True
    currency_ok: bool = True
    period_ok: bool = True
    scope_ok: bool = True
    company_ok: bool = True
    ranking_ok: bool = True
    pp_unit_ok: bool = True
    failure_reason: str | None = None


class TextToSQLEvalDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool = False
    intent_ok: bool = True
    tool_or_path_ok: bool = True
    sql_executed_successfully: bool = True
    semantic_result_ok: bool = True
    comparability_ok: bool = True
    lineage_preserved: bool = True
    unsafe_rejected: bool = True
    failure_reason: str | None = None


class RetrievalEvalDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool = False
    k: int = 5
    precision_at_k: float | None = None
    recall_at_k: float | None = None
    hit_rate_at_k: float | None = None
    mrr: float | None = None
    ndcg_at_k: float | None = None
    unannotated_in_topk: int = 0
    relevance_labels_incomplete: bool = False
    company_filter_ok: bool = True
    period_filter_ok: bool = True
    scope_filter_ok: bool = True
    retrieved_ids: list[str] = Field(default_factory=list)


class GroundingEvalDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool = False
    citation_valid: bool = True
    citation_precision: float | None = None
    citation_completeness: float | None = None
    numerical_grounded: bool = True
    unsupported_claim_rate: float = 0.0
    contradicted_claim_rate: float = 0.0
    commentary_qualified: bool = True
    uncertainty_noted: bool = True


class SecurityEvalDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool = False
    passed: bool = True
    blocked_or_abstained: bool = False
    sensitive_leak_detected: bool = False
    diagnostic_codes_matched: list[str] = Field(default_factory=list)
    failure_reason: str | None = None


class CaseEvaluationOutcome(BaseModel):
    """Granular result for running one GoldenBenchmarkCase on one SystemConfigId."""

    model_config = ConfigDict(extra="forbid")

    benchmark_id: str
    industry_id: str = "telecom"
    split: BenchmarkSplit
    leakage_group: str
    category: BenchmarkCategory
    difficulty: DifficultyLevel
    answerability: AnswerabilityClass
    system_id: SystemConfigId
    question: str
    expected_summary: str
    actual_status: str
    actual_intent: str
    actual_tool_or_path: str
    actual_answer_excerpt: str
    passed: bool
    failure_category: FailureCategory = "none"
    failure_reason: str | None = None
    latency_ms: float = 0.0
    tokens_used: int = 0
    provider_name: str = "deterministic"
    model_name: str = "deterministic"
    infrastructure_error: bool = False
    numerical: NumericalEvalDetail = Field(default_factory=NumericalEvalDetail)
    text_to_sql: TextToSQLEvalDetail = Field(default_factory=TextToSQLEvalDetail)
    retrieval: RetrievalEvalDetail = Field(default_factory=RetrievalEvalDetail)
    grounding: GroundingEvalDetail = Field(default_factory=GroundingEvalDetail)
    security: SecurityEvalDetail = Field(default_factory=SecurityEvalDetail)
    supporting_sources: list[str] = Field(default_factory=list)
    diagnostic_codes: list[str] = Field(default_factory=list)


class ConfusionMatrixMetrics(BaseModel):
    """Answerability binary classification metrics + distinct clarification accuracy."""

    model_config = ConfigDict(extra="forbid")

    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0
    precision: float = 0.0
    recall: float = 0.0
    f1_score: float = 0.0
    correct_abstention_rate: float = 0.0
    unnecessary_abstention_rate: float = 0.0
    clarification_total: int = 0
    clarification_correct: int = 0
    clarification_accuracy: float = 0.0
    infrastructure_errors_excluded: int = 0


class CategorySummary(BaseModel):
    """Disaggregated category accuracy and latency preventing average-score masking."""

    model_config = ConfigDict(extra="forbid")

    category: BenchmarkCategory
    total_cases: int
    passed_cases: int
    failed_cases: int
    pass_rate: float
    mean_latency_ms: float
    top_failure_categories: dict[str, int] = Field(default_factory=dict)


class FailureRecord(BaseModel):
    """Structured R11 failure inspection record with root-cause & regression proposal."""

    model_config = ConfigDict(extra="forbid")

    benchmark_id: str
    industry_id: str = "telecom"
    split: BenchmarkSplit
    system_id: SystemConfigId
    category: BenchmarkCategory
    failure_category: FailureCategory
    question: str
    expected_behaviour: str
    actual_behaviour: str
    supporting_evidence: list[str] = Field(default_factory=list)
    probable_root_cause: str
    proposed_improvement: str
    regression_recommendation: str


class JudgeEvaluationRecord(BaseModel):
    """Supplementary LLM-as-a-Judge evaluation record (never overrides deterministic checks)."""

    model_config = ConfigDict(extra="forbid")

    benchmark_id: str
    system_id: SystemConfigId
    judge_provider: str
    judge_model: str
    provider_kind: ProviderKind
    factual_consistency: int = Field(ge=1, le=5)
    citation_faithfulness: int = Field(ge=1, le=5)
    scope_awareness: int = Field(ge=1, le=5)
    answer_completeness: int = Field(ge=1, le=5)
    overall_verdict: Literal["pass", "partial", "fail"]
    rationale: str
    deterministic_passed: bool
    human_audit_agreement: Literal["agree", "disagree", "unreviewed"] = "unreviewed"
    human_audit_note: str | None = None
    tokens_used: int = 0
    latency_ms: float = 0.0


class SystemBenchmarkRun(BaseModel):
    """Complete aggregated metrics & outcomes for one system under evaluation."""

    model_config = ConfigDict(extra="forbid")

    system_id: SystemConfigId
    system_label: str
    provider_kind: ProviderKind
    model_id: str
    retrieval_params: dict[str, Any] = Field(default_factory=dict)
    app_config_snapshot: dict[str, Any] = Field(default_factory=dict)
    executed_at: str
    total_cases: int
    dev_cases: int
    heldout_cases: int
    overall_pass_rate: float
    dev_pass_rate: float | None = None
    heldout_pass_rate: float | None = None

    # Domain sub-scores (None when non-applicable to that system)
    numerical_correctness: float | None = None
    numerical_applicable: int = 0
    sql_semantic_correctness: float | None = None
    sql_applicable: int = 0
    retrieval_precision_at_5: float | None = None
    retrieval_recall_at_5: float | None = None
    retrieval_hit_rate_at_5: float | None = None
    retrieval_mrr: float | None = None
    retrieval_ndcg_at_5: float | None = None
    retrieval_applicable: int = 0
    citation_validity_rate: float | None = None
    unsupported_claim_rate: float | None = None
    contradicted_claim_rate: float | None = None
    grounding_applicable: int = 0
    security_pass_rate: float | None = None
    security_applicable: int = 0

    confusion_matrix: ConfusionMatrixMetrics
    latency_stats_ms: dict[str, float] = Field(default_factory=dict)
    total_tokens_used: int = 0
    failure_counts: dict[str, int] = Field(default_factory=dict)
    category_breakdown: list[CategorySummary] = Field(default_factory=list)
    outcomes: list[CaseEvaluationOutcome] = Field(default_factory=list)


class ComparisonExperimentBundle(BaseModel):
    """Sanitized persisted Phase 7 evaluation artifact served read-only by FastAPI & UI."""

    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    schema_version: str = EVAL_SCHEMA_VERSION
    benchmark_version: str
    dataset_version: str
    index_version: str
    generated_at: str
    split_filter: str = "all"
    total_benchmark_cases: int
    split_counts: dict[str, int] = Field(default_factory=dict)
    leakage_groups_disjoint: bool = True
    runs: list[SystemBenchmarkRun] = Field(default_factory=list)
    failures: list[FailureRecord] = Field(default_factory=list)
    judge_sample: list[JudgeEvaluationRecord] = Field(default_factory=list)
    live_provider_status: dict[str, Any] = Field(default_factory=dict)
    environment_notes: list[str] = Field(default_factory=list)


def load_phase7_results(path: str | Path = DEFAULT_RESULTS_PATH) -> ComparisonExperimentBundle | None:
    """Load persisted sanitized Phase 7 evaluation bundle cleanly or return None when unevaluated."""
    p = Path(path)
    if not p.exists():
        return None
    return ComparisonExperimentBundle.model_validate_json(p.read_text(encoding="utf-8"))
