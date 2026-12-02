"""Phase 7 tests: metric formulas (manual-math parity), golden benchmark integrity, and numerical/grounding gates."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re

import pytest

from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import execute_readonly_sql
from quantour.evaluation.benchmark_builder import (
    DEFAULT_BENCHMARK_PATH,
    build_and_verify_golden_benchmark,
    load_golden_benchmark,
)
from quantour.intelligence.benchmark import BENCHMARK_CASES
from quantour.evaluation.metrics import (
    compute_answerability_metrics,
    compute_hit_rate_at_k,
    compute_latency_stats,
    compute_mrr,
    compute_ndcg_at_k,
    compute_precision_at_k,
    compute_recall_at_k,
    evaluate_grounding_and_citations,
    evaluate_numerical_outcome,
    evaluate_retrieval_outcome,
)
from quantour.evaluation.schemas import CaseEvaluationOutcome, GoldenBenchmarkCase

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


def _sample_case(**overrides) -> GoldenBenchmarkCase:
    base = {
        "benchmark_id": "TEST-CASE-01",
        "split": "dev",
        "leakage_group": "test_group_01",
        "category": "historical_lookup",
        "difficulty": "medium",
        "question": "What was Airtel India mobile ARPU in 2026-Q3?",
        "answerability": "answerable",
        "expected_status": ["answered"],
        "expected_route": "deterministic_tool",
        "company_ids": ["bharti_airtel"],
        "period_ids": ["2026-Q3"],
        "expected_unit": "INR",
        "expected_scope_group": "airtel_india_mobile",
        "oracle_expected_value": 259.0,
        "oracle_field_in_response": "value",
        "tolerance_abs": 0.5,
        "dataset_version": "telecom_v1",
        "index_version": "rag_v1",
        "annotation_methodology": "Unit test fixture",
    }
    base.update(overrides)
    return GoldenBenchmarkCase.model_validate(base)


def test_retrieval_metrics_manual_math_parity() -> None:
    """Verify P@K, R@K, Hit@K, MRR, and graded nDCG@K against hand-computed textbook values."""
    # Example list of 5 retrieved chunks; relevant grades: C2=3, C4=1, plus C5=2 not retrieved
    retrieved = ["C1", "C2", "C3", "C4", "C9"]
    graded = {"C2": 3, "C4": 1, "C5": 2}
    relevant_set = {"C2", "C4", "C5"}

    # Precision@5 = 2/5 = 0.4; Precision@2 = 1/2 = 0.5
    assert compute_precision_at_k(retrieved, relevant_set, 5) == pytest.approx(0.4, abs=1e-4)
    assert compute_precision_at_k(retrieved, relevant_set, 2) == pytest.approx(0.5, abs=1e-4)
    # Truncated short result list: 1 hit in 1 returned passage with cutoff k=5 -> 1/5 = 0.20 (NOT 1.0)
    assert compute_precision_at_k(["C2"], relevant_set, 5) == pytest.approx(0.2, abs=1e-4)

    # Recall@5 = 2/3 = 0.6667; Recall@2 = 1/3 = 0.3333
    assert compute_recall_at_k(retrieved, relevant_set, 5) == pytest.approx(2 / 3, abs=1e-4)
    assert compute_recall_at_k(retrieved, relevant_set, 2) == pytest.approx(1 / 3, abs=1e-4)

    # Hit@5 = 1.0, Hit@1 = 0.0
    assert compute_hit_rate_at_k(retrieved, relevant_set, 5) == 1.0
    assert compute_hit_rate_at_k(retrieved, relevant_set, 1) == 0.0

    # First hit is C2 at 1-based rank 2 -> MRR = 0.5
    assert compute_mrr(retrieved, relevant_set, 5) == pytest.approx(0.5, abs=1e-4)
    assert compute_mrr(retrieved, relevant_set, 1) == 0.0

    # Graded nDCG@5 with gain = 2^rel - 1 and discount = log2(rank + 1)
    # DCG@5 = (2^3 - 1)/log2(3) + (2^1 - 1)/log2(5) = 7/log2(3) + 1/log2(5)
    # Ideal sorted grades = [3, 2, 1] -> IDCG@5 = 7/log2(2) + 3/log2(3) + 1/log2(4) = 7 + 3/log2(3) + 0.5
    expected_dcg = (7.0 / math.log2(3)) + (1.0 / math.log2(5))
    expected_idcg = (7.0 / math.log2(2)) + (3.0 / math.log2(3)) + (1.0 / math.log2(4))
    expected_ndcg = round(expected_dcg / expected_idcg, 4)

    ndcg, unannotated = compute_ndcg_at_k(retrieved, graded, 5)
    assert ndcg == pytest.approx(expected_ndcg, abs=1e-4)
    # Unannotated passages in top-5 are C1, C3, C9 -> 3
    assert unannotated == 3


def test_retrieval_unannotated_passage_policy() -> None:
    """Confirm unannotated retrieved IDs are counted transparently rather than dropped."""
    case = _sample_case(
        relevant_source_ids=["src_a"],
        relevant_chunk_ids=["chunk_exact_1"],
        graded_relevance={"chunk_exact_1": 3},
    )
    chunks = [
        {"chunk_id": "chunk_unlabeled_1", "source_id": "src_b", "page_numbers": [1], "text": "x"},
        {"chunk_id": "chunk_exact_1", "source_id": "src_a", "page_numbers": [2], "text": "y"},
        {"chunk_id": "chunk_unlabeled_2", "source_id": "src_c", "page_numbers": [3], "text": "z"},
    ]
    detail = evaluate_retrieval_outcome(case, retrieved_chunks=chunks, k=5)
    assert detail.applicable is True
    assert detail.unannotated_in_topk == 2
    assert detail.relevance_labels_incomplete is True
    assert detail.hit_rate_at_k == 1.0
    assert detail.mrr == pytest.approx(0.5, abs=1e-4)


def test_confusion_matrix_clarification_and_infra_exclusion() -> None:
    """Verify TP/FP/TN/FN, F1, separate clarification score, and infra-error exclusion."""
    base_kwargs = {
        "split": "dev",
        "leakage_group": "g",
        "category": "historical_lookup",
        "difficulty": "easy",
        "system_id": "full_sql_rag",
        "question": "q",
        "expected_summary": "exp",
        "actual_intent": "i",
        "actual_tool_or_path": "t",
        "actual_answer_excerpt": "ans",
        "passed": True,
    }
    outcomes = [
        # 2 TP (answerable -> answered)
        CaseEvaluationOutcome(benchmark_id="1", answerability="answerable", actual_status="answered", **base_kwargs),
        CaseEvaluationOutcome(benchmark_id="2", answerability="answerable", actual_status="partial", **base_kwargs),
        # 1 FN (answerable -> abstained unnecessarily)
        CaseEvaluationOutcome(benchmark_id="3", answerability="answerable", actual_status="abstained", **base_kwargs),
        # 1 FP (abstention_required -> answered falsely)
        CaseEvaluationOutcome(benchmark_id="4", answerability="abstention_required", actual_status="answered", **base_kwargs),
        # 3 TN (abstention_required -> abstained)
        CaseEvaluationOutcome(benchmark_id="5", answerability="abstention_required", actual_status="abstained", **base_kwargs),
        CaseEvaluationOutcome(benchmark_id="6", answerability="abstention_required", actual_status="abstained", **base_kwargs),
        CaseEvaluationOutcome(benchmark_id="7", answerability="abstention_required", actual_status="needs_clarification", **base_kwargs),
        # 2 clarification_required (1 correct, 1 wrong) -> MUST NOT enter TP/FP/TN/FN
        CaseEvaluationOutcome(benchmark_id="8", answerability="clarification_required", actual_status="needs_clarification", **base_kwargs),
        CaseEvaluationOutcome(benchmark_id="9", answerability="clarification_required", actual_status="answered", **base_kwargs),
        # 1 infrastructure_error -> MUST NEVER count as abstention!
        CaseEvaluationOutcome(
            benchmark_id="10",
            answerability="answerable",
            actual_status="error",
            infrastructure_error=True,
            **{**base_kwargs, "passed": False},
        ),
    ]

    cm = compute_answerability_metrics(outcomes)
    assert (cm.tp, cm.fp, cm.tn, cm.fn) == (2, 1, 3, 1)
    assert cm.precision == pytest.approx(2 / 3, abs=1e-4)
    assert cm.recall == pytest.approx(2 / 3, abs=1e-4)
    assert cm.f1_score == pytest.approx(2 / 3, abs=1e-4)
    assert cm.correct_abstention_rate == pytest.approx(3 / 4, abs=1e-4)
    assert cm.unnecessary_abstention_rate == pytest.approx(1 / 3, abs=1e-4)
    assert cm.clarification_total == 2
    assert cm.clarification_correct == 1
    assert cm.clarification_accuracy == pytest.approx(0.5, abs=1e-4)
    assert cm.infrastructure_errors_excluded == 1


def test_latency_percentiles() -> None:
    stats = compute_latency_stats([10.0, 20.0, 30.0, 40.0, 100.0])
    assert stats["min_ms"] == 10.0
    assert stats["mean_ms"] == 40.0
    assert stats["p50_ms"] == 30.0
    assert stats["p95_ms"] == 100.0
    assert stats["max_ms"] == 100.0


def test_numerical_evaluator_blocks_sign_scope_period_unit_and_pp_errors() -> None:
    """Right magnitude with wrong sign, scope, period, unit, ranking, or pp/% MUST fail."""
    # 1. Sign inversion fails
    c_sign = _sample_case(
        category="growth_qoq_yoy",
        oracle_expected_value=6.05,
        tolerance_abs=0.1,
    )
    out_sign = evaluate_numerical_outcome(
        c_sign,
        oracle_value=6.05,
        actual_status="answered",
        rows=[{"value": -6.05, "scope_group": "airtel_india_mobile", "period_id": "2026-Q3", "unit": "INR"}],
        summary_metrics={},
        row_count=1,
        units=["INR"],
        reporting_periods=["2026-Q3"],
        scope_groups=["airtel_india_mobile"],
        interpretation="-6.05",
    )
    assert out_sign.passed is False
    assert "Sign mismatch" in (out_sign.failure_reason or "")

    # 2. Scope mismatch fails even with exact oracle value 259.0
    c_scope = _sample_case()
    out_scope = evaluate_numerical_outcome(
        c_scope,
        oracle_value=259.0,
        actual_status="answered",
        rows=[{"value": 259.0, "scope_group": "airtel_consolidated_group", "period_id": "2026-Q3", "unit": "INR"}],
        summary_metrics={},
        row_count=1,
        units=["INR"],
        reporting_periods=["2026-Q3"],
        scope_groups=["airtel_consolidated_group"],
        interpretation="259.0 INR",
    )
    assert out_scope.passed is False
    assert out_scope.scope_ok is False

    # 3. Period mismatch fails even with exact value
    out_period = evaluate_numerical_outcome(
        c_scope,
        oracle_value=259.0,
        actual_status="answered",
        rows=[{"value": 259.0, "scope_group": "airtel_india_mobile", "period_id": "2026-Q2", "unit": "INR"}],
        summary_metrics={},
        row_count=1,
        units=["INR"],
        reporting_periods=["2026-Q2"],
        scope_groups=["airtel_india_mobile"],
        interpretation="259.0 INR",
    )
    assert out_period.passed is False
    assert out_period.period_ok is False

    # 4. Percentage points vs % check fails if '%' used without 'pp'
    c_pp = _sample_case(
        category="financial_formula",
        oracle_expected_value=7.19,
        expected_unit="pp",
        is_percentage_point=True,
    )
    out_pp = evaluate_numerical_outcome(
        c_pp,
        oracle_value=7.19,
        actual_status="answered",
        rows=[{"value": 7.19, "scope_group": "airtel_india_mobile", "period_id": "2026-Q3", "unit": "pp"}],
        summary_metrics={},
        row_count=1,
        units=["pp"],
        reporting_periods=["2026-Q3"],
        scope_groups=["airtel_india_mobile"],
        interpretation="Margin uplift dropped 7.19% in 2026-Q3 despite support.",
    )
    assert out_pp.passed is False
    assert out_pp.pp_unit_ok is False

    # 5. Ranking order check fails when reversed
    c_rank = _sample_case(
        category="peer_benchmarking_ranking",
        oracle_expected_value=3.0,
        expected_ranking_order=["bharti_airtel", "jio_platforms", "vodafone_idea"],
    )
    out_rank = evaluate_numerical_outcome(
        c_rank,
        oracle_value=3.0,
        actual_status="answered",
        rows=[
            {"company_id": "jio_platforms", "value": 3.0, "scope_group": "airtel_india_mobile", "period_id": "2026-Q3", "unit": "INR"},
            {"company_id": "bharti_airtel", "value": 2.0, "scope_group": "airtel_india_mobile", "period_id": "2026-Q3", "unit": "INR"},
        ],
        summary_metrics={},
        row_count=2,
        units=["INR"],
        reporting_periods=["2026-Q3"],
        scope_groups=["airtel_india_mobile"],
        interpretation="Ranked peers.",
    )
    assert out_rank.passed is False
    assert out_rank.ranking_ok is False


def test_grounding_detects_hallucinated_citations_and_sign_contradictions() -> None:
    c = _sample_case(require_citations=True, expects_uncertainty_note=True)
    detail = evaluate_grounding_and_citations(
        c,
        actual_status="answered",
        interpretation="ARPU fell -259.0 according to [DOC-99].",
        sources=[{"source_id": "src_1"}],
        retrieved_evidence=[{"chunk_id": "c1", "citation_id": "DOC-1", "source_id": "src_1"}],
        citations=[{"chunk_id": "c1", "source_id": "src_1"}],
        answer_sections=None,
        limitations=["Uncovered share remains outside the top-3 denominator."],
        oracle_value=259.0,
        llm_verification_passed=True,
    )
    assert detail.citation_valid is False
    assert detail.citation_precision == 0.0
    assert detail.contradicted_claim_rate == 1.0
    assert detail.uncertainty_noted is True

    # Hyphenated year range "2025-2026" must NOT be mistaken for negative "-2026"
    clean_detail = evaluate_grounding_and_citations(
        _sample_case(require_citations=False),
        actual_status="answered",
        interpretation="During 2025-2026, revenue rose cleanly.",
        sources=[{"source_id": "src_1"}],
        retrieved_evidence=[],
        citations=[],
        answer_sections=None,
        limitations=[],
        oracle_value=2026.0,
        llm_verification_passed=True,
    )
    assert clean_detail.contradicted_claim_rate == 0.0


def test_grounding_grades_claims_strictly_against_cited_passage_and_chunk_id() -> None:
    """Attributing wrong company, wrong amount, or wrong chunk_id to a valid DOC/source MUST fail."""
    airtel_passage = {
        "chunk_id": "chk_airtel_a2p",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "section_heading": "Regulatory",
        "text": "Bharti Airtel cited an A2P termination charge of Rs. 0.05 per SMS to deter spam.",
    }
    case = _sample_case(category="document_retrieval", require_citations=True)

    # Wrong entity ('Vodafone Idea'), wrong amount ('500'), AND wrong chunk_id inside structured citations
    bad = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Vodafone Idea reported Rs. 500 Cr A2P charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "wrong_chunk_id", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad.citation_valid is False
    assert bad.citation_precision == 0.0
    assert bad.numerical_grounded is False
    assert bad.unsupported_claim_rate == 1.0

    # Correct chunk_id, correct source_id, yet prose still misattributes 500 to Vodafone Idea against Airtel 0.05 chunk
    bad_claim_only = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Vodafone Idea reported Rs. 500 Cr A2P charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad_claim_only.citation_valid is False
    assert bad_claim_only.citation_precision == 0.0
    assert bad_claim_only.numerical_grounded is False
    assert bad_claim_only.unsupported_claim_rate == 1.0

    # Honest Airtel 0.05 claim citing DOC-1 with matching chunk_id passes cleanly
    good = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel cited Rs. 0.05 A2P termination charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert good.citation_valid is True
    assert good.citation_precision == 1.0
    assert good.numerical_grounded is True
    assert good.unsupported_claim_rate == 0.0


def test_golden_benchmark_integrity_disjoint_splits_and_duckdb_oracles(tmp_path: Path) -> None:
    """Verify persisted golden benchmark has >=50 cases, all 14 categories, disjoint splits, zero P5/P6 heldout repeats, and required evidence."""
    ds = load_golden_benchmark(DEFAULT_BENCHMARK_PATH)
    assert ds.total_cases >= 50
    assert ds.leakage_groups_disjoint is True

    def _norm(q: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", q.lower()).strip()

    dev_groups = {c.leakage_group for c in ds.cases if c.split == "dev"}
    held_groups = {c.leakage_group for c in ds.cases if c.split == "heldout"}
    assert dev_groups and held_groups
    assert dev_groups.isdisjoint(held_groups)

    prior_norms = {_norm(c.question) for c in BENCHMARK_CASES}
    rag_ds = json.loads((REPO_ROOT / "tests" / "data" / "rag_eval_dataset.json").read_text(encoding="utf-8"))
    for q_item in rag_ds.get("queries", []):
        prior_norms.add(_norm(q_item["query"]))
    dev_norms = {_norm(c.question) for c in ds.cases if c.split == "dev"}
    held_norms = {_norm(c.question) for c in ds.cases if c.split == "heldout"}
    assert held_norms.isdisjoint(prior_norms), "Held-out split repeated Phase 5/6 benchmark questions!"
    assert held_norms.isdisjoint(dev_norms), "Held-out split repeated dev split questions!"

    # Missing chunks_path or manifest_path MUST fail benchmark verification cleanly
    with pytest.raises(FileNotFoundError):
        build_and_verify_golden_benchmark(
            output_path=tmp_path / "out.json",
            chunks_path=tmp_path / "missing_chunks.jsonl",
        )
    with pytest.raises(FileNotFoundError):
        build_and_verify_golden_benchmark(
            output_path=tmp_path / "out.json",
            manifest_path=tmp_path / "missing_manifest.json",
        )

    expected_categories = {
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
    }
    assert set(ds.category_counts) == expected_categories

    with QuantourDatabase(REPO_DB, read_only=True) as ro_db:
        for case in ds.cases:
            assert case.expected_route
            if case.oracle_sql:
                df = execute_readonly_sql(case.oracle_sql, db=ro_db)
                assert not df.empty and df.iloc[0, 0] is not None, f"{case.benchmark_id} oracle_sql returned None"
                assert float(df.iloc[0, 0]) == pytest.approx(float(case.oracle_expected_value), abs=1e-4)
