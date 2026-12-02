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
from quantour.evaluation.schemas import (
    BENCHMARK_SUITE_REVISION,
    EVAL_SCHEMA_VERSION,
    CaseEvaluationOutcome,
    GoldenBenchmarkCase,
    compute_benchmark_version,
)
from quantour.intelligence.rag_grounding import _extract_salient_sentences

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
    assert good.citation_completeness == 1.0
    assert good.numerical_grounded is True
    assert good.unsupported_claim_rate == 0.0


def test_grounding_rejects_unsupported_qualitative_claims_and_uncited_sentences() -> None:
    """Non-numeric hallucinations (cited or uncited) MUST fail support & reduce citation completeness."""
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

    # 1. Same-company, non-numeric hallucination citing [DOC-1] MUST fail
    cited_hallucination = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Airtel cancelled its mobile service [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert cited_hallucination.citation_valid is False
    assert cited_hallucination.citation_precision == 0.0
    assert cited_hallucination.citation_completeness == 0.0
    assert cited_hallucination.unsupported_claim_rate == 1.0

    # 2. Valid claim followed by uncited unsupported sentence MUST lower completeness to 0.5 & fail validation
    uncited_second = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel cited Rs. 0.05 A2P termination charge [DOC-1]. Airtel cancelled its mobile service.",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert uncited_second.citation_valid is False
    assert uncited_second.citation_precision == 1.0
    assert uncited_second.citation_completeness == pytest.approx(0.5, abs=1e-4)
    assert uncited_second.unsupported_claim_rate == pytest.approx(0.5, abs=1e-4)

    # 3. Negation reversal MUST fail even with shared vocabulary
    negation_flip = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel did not cite an A2P termination charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert negation_flip.citation_valid is False
    assert negation_flip.unsupported_claim_rate == 1.0

    # 4. Real TRAI nested parentheses framing ("Telecom Regulatory Authority of India (TRAI)") passes cleanly
    trai_passage = {
        "chunk_id": "chk_trai_snap",
        "citation_id": "DOC-1",
        "source_id": "trai_qpir_2026_q1",
        "company_id": "industry_regulator",
        "company_name": "Telecom Regulatory Authority of India (TRAI)",
        "section_heading": "Snapshot",
        "text": "Tele-density 3.38% Rural Tele-density 0.57% Urban Tele-density 8.37%.",
    }
    trai_clean = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation=(
            "Disclosed Qualitative Evidence: [DOC-1] Management commentary "
            "(Telecom Regulatory Authority of India (TRAI), 2026-Q1, published 2026-06-22, p.5) — "
            "Snapshot: Tele-density 3.38% Rural Tele-density 0.57% Urban Tele-density 8.37%."
        ),
        sources=[{"source_id": "trai_qpir_2026_q1"}],
        retrieved_evidence=[trai_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_trai_snap", "source_id": "trai_qpir_2026_q1"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert trai_clean.citation_valid is True
    assert trai_clean.citation_completeness == 1.0

    # 5. Swapped metrics/directions within single- or multi-company passages MUST fail wording support
    swap_passage = {
        "chunk_id": "chk_airtel_swap",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "section_heading": "Operating Metrics",
        "text": "Bharti Airtel ARPU rose 5% and churn fell 2% in Q3.",
    }
    for swapped_prose in (
        "Bharti Airtel churn rose 5% and ARPU fell 2% [DOC-1].",
        "Bharti Airtel ARPU fell [DOC-1].",
        "Bharti Airtel ARPU rose 2% and churn fell 5% [DOC-1].",
    ):
        swapped = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=swapped_prose,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[swap_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_swap", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert swapped.citation_valid is False, f"Expected swapped claim to fail: {swapped_prose}"
        assert swapped.unsupported_claim_rate == 1.0

    # Multi-company passage subject swap MUST also fail
    multi_co_passage = {
        "chunk_id": "chk_trai_multi",
        "citation_id": "DOC-1",
        "source_id": "trai_qpir_2026_q1",
        "company_id": "industry_regulator",
        "company_name": "TRAI",
        "section_heading": "Comparison",
        "text": "Bharti Airtel ARPU rose while Vodafone Idea ARPU fell.",
    }
    multi_swapped = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Vodafone Idea ARPU rose while Bharti Airtel ARPU fell [DOC-1].",
        sources=[{"source_id": "trai_qpir_2026_q1"}],
        retrieved_evidence=[multi_co_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_trai_multi", "source_id": "trai_qpir_2026_q1"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert multi_swapped.citation_valid is False
    assert multi_swapped.unsupported_claim_rate == 1.0

    # Reordered faithful clauses pass cleanly
    multi_reordered_ok = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Vodafone Idea ARPU fell while Bharti Airtel ARPU rose [DOC-1].",
        sources=[{"source_id": "trai_qpir_2026_q1"}],
        retrieved_evidence=[multi_co_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_trai_multi", "source_id": "trai_qpir_2026_q1"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert multi_reordered_ok.citation_valid is True
    assert multi_reordered_ok.unsupported_claim_rate == 0.0

    # 6. Unsupported claims inside structured disclosures (answer_sections & structured citations) MUST fail
    struct_cited_bad = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel cited Rs. 0.05 A2P termination charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_a2p", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections={
            "verified_numerical_facts": [],
            "qualitative_disclosures": ["Airtel cancelled its mobile service [DOC-1]."],
            "hypotheses_and_limitations": [],
        },
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert struct_cited_bad.citation_valid is False
    assert struct_cited_bad.citation_precision == pytest.approx(0.5, abs=1e-4)
    assert struct_cited_bad.citation_completeness == pytest.approx(0.5, abs=1e-4)
    assert struct_cited_bad.unsupported_claim_rate == pytest.approx(0.5, abs=1e-4)

    struct_uncited_bad = evaluate_grounding_and_citations(
        _sample_case(require_citations=False),
        actual_status="answered",
        interpretation="Bharti Airtel ARPU was 259.0 INR.",
        rows=[{"company_id": "airtel", "canonical_value": 259.0}],
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[],
        citations=[],
        answer_sections={
            "verified_numerical_facts": ["Bharti Airtel ARPU was 259.0 INR."],
            "qualitative_disclosures": ["Airtel cancelled its mobile service."],
            "hypotheses_and_limitations": [],
        },
        oracle_value=259.0,
        llm_verification_passed=True,
    )
    assert struct_uncited_bad.citation_valid is False
    assert struct_uncited_bad.citation_completeness == 0.0
    assert struct_uncited_bad.unsupported_claim_rate == 1.0

    # Explicit unsupported claim on structured `citations` entry alongside valid prose MUST reduce precision & completeness
    struct_cit_claim_bad = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel cited Rs. 0.05 A2P termination charge [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[airtel_passage],
        citations=[
            {
                "citation_id": "DOC-1",
                "chunk_id": "chk_airtel_a2p",
                "source_id": "airtel_ir_pack_2026_q3",
                "claim": "Airtel cancelled its mobile service.",
            }
        ],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert struct_cit_claim_bad.citation_valid is False
    assert struct_cit_claim_bad.citation_precision == pytest.approx(0.5, abs=1e-4)
    assert struct_cit_claim_bad.citation_completeness == pytest.approx(0.5, abs=1e-4)
    assert struct_cit_claim_bad.unsupported_claim_rate == pytest.approx(0.5, abs=1e-4)

    # 7. Removing 'not' / negations (both full-word & truncated contiguous span) MUST fail
    neg_passage = {
        "chunk_id": "chk_airtel_neg",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "reporting_period": "2026-Q3",
        "section_heading": "Network",
        "text": "Bharti Airtel did not launch FWA in rural circles in 2026-Q3.",
    }
    for dropped_neg in (
        "Bharti Airtel did launch FWA in rural circles in 2026-Q3 [DOC-1].",
        "launch FWA in rural circles in 2026-Q3 [DOC-1].",
    ):
        drop_neg_res = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=dropped_neg,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[neg_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_neg", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert drop_neg_res.citation_valid is False, f"Expected dropped-negation claim to fail: {dropped_neg}"
        assert drop_neg_res.unsupported_claim_rate == 1.0

    # 8. Changing reporting quarter (or mismatching passage metadata quarter) MUST fail, while Indian FY equivalent passes
    period_passage = {
        "chunk_id": "chk_vi_q1fy27",
        "citation_id": "DOC-1",
        "source_id": "vi_bse_2026_q2",
        "company_id": "vi",
        "company_name": "Vodafone Idea",
        "reporting_period": "2026-Q2",
        "section_heading": "Financial highlights",
        "text": "Vodafone Idea Customer ARPU stood at Rs 195 in Q1 FY27.",
    }
    for wrong_q in (
        "Vodafone Idea Customer ARPU stood at Rs 195 in 2026-Q1 [DOC-1].",
        "Vodafone Idea Customer ARPU stood at Rs 195 in 2026-Q3 [DOC-1].",
        "According to VI disclosures (2026-Q1, p.13) [DOC-1]: Vodafone Idea Customer ARPU stood at Rs 195 in Q1 FY27.",
    ):
        bad_q = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=wrong_q,
            sources=[{"source_id": "vi_bse_2026_q2"}],
            retrieved_evidence=[period_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_vi_q1fy27", "source_id": "vi_bse_2026_q2"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert bad_q.citation_valid is False, f"Expected wrong-quarter claim to fail: {wrong_q}"
        assert bad_q.unsupported_claim_rate == 1.0

    equiv_q = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Vodafone Idea Customer ARPU stood at Rs 195 in 2026-Q2 [DOC-1].",
        sources=[{"source_id": "vi_bse_2026_q2"}],
        retrieved_evidence=[period_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_vi_q1fy27", "source_id": "vi_bse_2026_q2"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert equiv_q.citation_valid is True
    assert equiv_q.unsupported_claim_rate == 0.0

    # 9. Attributing a worldwide/global subscriber number to India MUST fail
    geo_split_passage = {
        "chunk_id": "chk_airtel_geo",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "reporting_period": "2026-Q3",
        "section_heading": "India & Global Customers",
        "text": "Bharti Airtel had 550 million subscribers worldwide and 350 million subscribers in India.",
    }
    bad_geo_1 = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel had 550 million subscribers in India [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[geo_split_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_geo", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad_geo_1.citation_valid is False
    assert bad_geo_1.unsupported_claim_rate == 1.0

    good_geo = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel had 350 million subscribers in India [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[geo_split_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_geo", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert good_geo.citation_valid is True

    geo_global_only_with_india_heading = {
        "chunk_id": "chk_airtel_geo_head",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "section_heading": "India Operations",
        "text": "Bharti Airtel had 550 million subscribers worldwide.",
    }
    bad_geo_2 = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel had 550 million subscribers in India [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[geo_global_only_with_india_heading],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_geo_head", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad_geo_2.citation_valid is False
    assert bad_geo_2.unsupported_claim_rate == 1.0

    geo_multi_region_clause = {
        "chunk_id": "chk_airtel_geo_mix",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "section_heading": "Global Footprint",
        "text": "Across India and Africa, Airtel's global customer base reached 550 million.",
    }
    bad_geo_3 = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Airtel's India customer base reached 550 million [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[geo_multi_region_clause],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_geo_mix", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad_geo_3.citation_valid is False
    assert bad_geo_3.unsupported_claim_rate == 1.0

    # Cross-citation mixing: cannot combine subscriber count from DOC-1 (2026-Q3) with quarter from DOC-2 (2026-Q1)
    doc_q3 = {
        "chunk_id": "chk_airtel_q3_subs",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "reporting_period": "2026-Q3",
        "text": "Bharti Airtel had 350 million subscribers in India.",
    }
    doc_q1 = {
        "chunk_id": "chk_vi_q1_arpu",
        "citation_id": "DOC-2",
        "source_id": "vi_ir_pack_2026_q1",
        "company_id": "vi",
        "company_name": "Vodafone Idea",
        "reporting_period": "2026-Q1",
        "text": "Vodafone Idea reported ARPU of Rs 190.",
    }
    doc_airtel_q1 = {
        "chunk_id": "chk_airtel_q1_5g",
        "citation_id": "DOC-2",
        "source_id": "airtel_ir_pack_2026_q1",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "reporting_period": "2026-Q1",
        "text": "Bharti Airtel expanded 5G coverage in 2026-Q1.",
    }
    for mixed_interp, pair_ev in (
        (
            "Bharti Airtel had 350 million subscribers in India in 2026-Q1 [DOC-1][DOC-2].",
            [doc_q3, doc_q1],
        ),
        (
            "Bharti Airtel (2026-Q1): Bharti Airtel had 350 million subscribers in India [DOC-1][DOC-2].",
            [doc_q3, doc_q1],
        ),
        (
            "Bharti Airtel had 350 million subscribers in India, and expanded 5G in 2026-Q1 [DOC-1][DOC-2].",
            [doc_q3, doc_airtel_q1],
        ),
        (
            "Vodafone Idea had 350 million subscribers in India [DOC-1][DOC-2].",
            [doc_q3, doc_q1],
        ),
    ):
        bad_mixed = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=mixed_interp,
            sources=[{"source_id": pair_ev[0]["source_id"]}, {"source_id": pair_ev[1]["source_id"]}],
            retrieved_evidence=pair_ev,
            citations=[
                {"citation_id": "DOC-1", "chunk_id": pair_ev[0]["chunk_id"], "source_id": pair_ev[0]["source_id"]},
                {"citation_id": "DOC-2", "chunk_id": pair_ev[1]["chunk_id"], "source_id": pair_ev[1]["source_id"]},
            ],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert bad_mixed.citation_valid is False, f"Cross-citation leak passed: {mixed_interp}"
        assert bad_mixed.unsupported_claim_rate == 1.0

    for valid_multi in (
        "Bharti Airtel had 350 million subscribers in India and Vodafone Idea reported ARPU of Rs 190 [DOC-1][DOC-2].",
        "Bharti Airtel had 350 million subscribers in India in 2026-Q3 and Vodafone Idea reported ARPU of Rs 190 in 2026-Q1 [DOC-1][DOC-2].",
    ):
        good_multi = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=valid_multi,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}, {"source_id": "vi_ir_pack_2026_q1"}],
            retrieved_evidence=[doc_q3, doc_q1],
            citations=[
                {"citation_id": "DOC-1", "chunk_id": "chk_airtel_q3_subs", "source_id": "airtel_ir_pack_2026_q3"},
                {"citation_id": "DOC-2", "chunk_id": "chk_vi_q1_arpu", "source_id": "vi_ir_pack_2026_q1"},
            ],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert good_multi.citation_valid is True, f"Valid multi-passage synthesis rejected: {valid_multi}"

    # Number-to-metric rebinding & unit mismatch ("50% coverage across 20 cities" -> "coverage across 50 cities")
    pct_city_passage = {
        "chunk_id": "chk_pct_cities",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "text": "Bharti Airtel achieved 50% coverage across 20 cities.",
    }
    for bad_rebind_interp in (
        "Bharti Airtel achieved coverage across 50 cities [DOC-1].",
        "Bharti Airtel achieved 50 coverage across 20 cities [DOC-1].",
    ):
        bad_rebind = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=bad_rebind_interp,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[pct_city_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_pct_cities", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert bad_rebind.citation_valid is False, f"Unit/metric rebinding passed: {bad_rebind_interp}"
        assert bad_rebind.unsupported_claim_rate == 1.0

    good_pct_cities = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel achieved coverage across 20 cities [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[pct_city_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_pct_cities", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert good_pct_cities.citation_valid is True

    tower_city_passage = {
        "chunk_id": "chk_tower_cities",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "text": "Bharti Airtel deployed 50 towers across 20 cities.",
    }
    bad_tower_rebind = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel deployed towers across 50 cities [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[tower_city_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_tower_cities", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert bad_tower_rebind.citation_valid is False
    for valid_tower_interp in (
        "Bharti Airtel deployed 50 towers [DOC-1].",
        "Bharti Airtel deployed 50 towers across 20 cities [DOC-1].",
    ):
        good_tower = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=valid_tower_interp,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[tower_city_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_tower_cities", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert good_tower.citation_valid is True, f"Valid local anchor rejected: {valid_tower_interp}"

    # Valid same-sentence India subtotal following worldwide total (must pass for 350, reject for 550)
    for subtotal_text in (
        "Bharti Airtel had 550 million subscribers worldwide and 350 million subscribers in India.",
        "Bharti Airtel had 550 million subscribers worldwide, including 350 million in India.",
    ):
        subtotal_passage = {
            "chunk_id": "chk_airtel_subtotal",
            "citation_id": "DOC-1",
            "source_id": "airtel_ir_pack_2026_q3",
            "company_id": "airtel",
            "company_name": "Bharti Airtel",
            "text": subtotal_text,
        }
        good_subtotal = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation="Bharti Airtel had 350 million subscribers in India [DOC-1].",
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[subtotal_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_subtotal", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert good_subtotal.citation_valid is True, f"India subtotal wrongly rejected for: {subtotal_text}"
        assert good_subtotal.unsupported_claim_rate == 0.0

        bad_worldwide_subtotal = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation="Bharti Airtel had 550 million subscribers in India [DOC-1].",
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[subtotal_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_subtotal", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert bad_worldwide_subtotal.citation_valid is False, f"Worldwide total passed as India for: {subtotal_text}"
        assert bad_worldwide_subtotal.unsupported_claim_rate == 1.0

    # Same-sentence India subtotal using 'reached' and varied phrasing ('including', 'of which', 'with', subject-first)
    for reached_text in (
        "Bharti Airtel reached 50 million subscribers worldwide and 20 million subscribers in India.",
        "Bharti Airtel reached 50 million subscribers worldwide, including 20 million in India.",
        "Total subscribers for Bharti Airtel reached 50 million worldwide, of which 20 million were in India.",
        "Bharti Airtel reached 50 million worldwide subscribers, with 20 million in India.",
    ):
        reached_passage = {
            "chunk_id": "chk_airtel_reached_sub",
            "citation_id": "DOC-1",
            "source_id": "airtel_ir_pack_2026_q3",
            "company_id": "airtel",
            "company_name": "Bharti Airtel",
            "text": reached_text,
        }
        good_reached_sub = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation="Airtel reached 20 million subscribers in India [DOC-1].",
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[reached_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_reached_sub", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert good_reached_sub.citation_valid is True, f"Reached India subtotal rejected for: {reached_text}"
        bad_reached_world = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation="Airtel reached 50 million subscribers in India [DOC-1].",
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[reached_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_airtel_reached_sub", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert bad_reached_world.citation_valid is False, f"Reached worldwide passed as India for: {reached_text}"

    # Unit, scale, and rate-denominator fidelity
    scale_passage = {
        "chunk_id": "chk_scale_mn",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "text": "Bharti Airtel reached 20 million subscribers in India.",
    }
    for bad_scale in (
        "Bharti Airtel reached 20 subscribers in India [DOC-1].",
        "Bharti Airtel reached 20 crore subscribers in India [DOC-1].",
        "Bharti Airtel reached 20 billion subscribers in India [DOC-1].",
    ):
        res_bad_scale = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=bad_scale,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[scale_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_scale_mn", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert res_bad_scale.citation_valid is False, f"Scale mismatch passed: {bad_scale}"
    for ok_scale in (
        "Bharti Airtel reached 20 mn subscribers in India [DOC-1].",
        "Bharti Airtel reached 20,000,000 subscribers in India [DOC-1].",
    ):
        res_ok_scale = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=ok_scale,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[scale_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_scale_mn", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert res_ok_scale.citation_valid is True, f"Equivalent scale rejected: {ok_scale}"

    per_sub_passage = {
        "chunk_id": "chk_per_sub",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "text": "Bharti Airtel reported Rs 200 revenue per subscriber.",
    }
    for bad_denom in (
        "Bharti Airtel reported Rs 200 revenue [DOC-1].",
        "Bharti Airtel reported Rs 200 revenue per month [DOC-1].",
    ):
        res_bad_denom = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=bad_denom,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[per_sub_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_per_sub", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert res_bad_denom.citation_valid is False, f"Denominator drop/change passed: {bad_denom}"
    res_ok_denom = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel reported Rs 200 revenue per subscriber [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[per_sub_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_per_sub", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert res_ok_denom.citation_valid is True

    bps_passage = {
        "chunk_id": "chk_bps_pp",
        "citation_id": "DOC-1",
        "source_id": "airtel_ir_pack_2026_q3",
        "company_id": "airtel",
        "company_name": "Bharti Airtel",
        "text": "Bharti Airtel EBITDA margin expanded by 100 basis points.",
    }
    for bad_bps in (
        "Bharti Airtel EBITDA margin expanded by 100 percentage points [DOC-1].",
        "Bharti Airtel EBITDA margin expanded by 100 pp [DOC-1].",
        "Bharti Airtel EBITDA margin expanded by 100% [DOC-1].",
        "Bharti Airtel EBITDA margin expanded by 100 [DOC-1].",
    ):
        res_bad_bps = evaluate_grounding_and_citations(
            case,
            actual_status="answered",
            interpretation=bad_bps,
            sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
            retrieved_evidence=[bps_passage],
            citations=[{"citation_id": "DOC-1", "chunk_id": "chk_bps_pp", "source_id": "airtel_ir_pack_2026_q3"}],
            answer_sections=None,
            oracle_value=None,
            llm_verification_passed=True,
        )
        assert res_bad_bps.citation_valid is False, f"bps conflated with pp/%: {bad_bps}"
    res_ok_bps = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel EBITDA margin expanded by 100 bps [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[bps_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_bps_pp", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert res_ok_bps.citation_valid is True

    # SQL result numbers must NOT override a number stated differently in the cited filing
    sql_override_attempt = evaluate_grounding_and_citations(
        case,
        actual_status="answered",
        interpretation="Bharti Airtel reached 50 million subscribers in India [DOC-1].",
        sources=[{"source_id": "airtel_ir_pack_2026_q3"}],
        retrieved_evidence=[scale_passage],
        citations=[{"citation_id": "DOC-1", "chunk_id": "chk_scale_mn", "source_id": "airtel_ir_pack_2026_q3"}],
        answer_sections=None,
        rows=[{"company_id": "airtel", "subscribers_mn": 50}],
        summary_metrics={"subscribers_mn": 50.0},
        oracle_value=50.0,
        llm_verification_passed=True,
    )
    assert sql_override_attempt.citation_valid is False
    assert sql_override_attempt.unsupported_claim_rate == 1.0


@pytest.mark.parametrize("prefix_tail", ["sector ", "the "])
def test_excerpt_cut_keeps_number_abbreviation_with_its_label(prefix_tail: str) -> None:
    text = (
        "Network operators reported rollout progress across several markets and monitored service improvements "
    ) * 4 + prefix_tail + "No. of countries was 15."
    excerpt = _extract_salient_sentences("How many countries?", text)
    assert excerpt.endswith("…")
    assert excerpt.removesuffix("…") == text.split("No. of", 1)[0].rstrip()

    result = evaluate_grounding_and_citations(
        _sample_case(require_citations=True),
        actual_status="answered",
        interpretation=f"{excerpt} [DOC-1]",
        sources=[],
        retrieved_evidence=[{"citation_id": "DOC-1", "chunk_id": "c1", "text": text}],
        citations=[{"citation_id": "DOC-1", "chunk_id": "c1"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert result.citation_valid


@pytest.mark.parametrize(("source_delta", "claim_delta", "supported"), [
    ("100 basis points", "1 percentage point", True),
    ("1 percentage point", "100 bps", True),
    ("12.5 bps", "0.125 pp", True),
    ("100 bps", "100 percentage points", False),
    ("100 bps", "1%", False),
    ("99 bps", "1 pp", False),
])
def test_cited_margin_changes_require_equivalent_point_values(
    source_delta: str, claim_delta: str, supported: bool,
) -> None:
    result = evaluate_grounding_and_citations(
        _sample_case(require_citations=True),
        actual_status="answered",
        interpretation=f"Airtel EBITDA margin expanded by {claim_delta} [DOC-1].",
        sources=[],
        retrieved_evidence=[{
            "citation_id": "DOC-1",
            "chunk_id": "c1",
            "company_id": "airtel",
            "text": f"Airtel EBITDA margin expanded by {source_delta}.",
        }],
        citations=[{"citation_id": "DOC-1", "chunk_id": "c1"}],
        answer_sections=None,
        oracle_value=None,
        llm_verification_passed=True,
    )
    assert result.citation_valid is supported


def test_golden_benchmark_integrity_disjoint_splits_and_duckdb_oracles(tmp_path: Path) -> None:
    """Verify persisted golden benchmark has >=50 cases, independent benchmark versioning, disjoint splits, and oracles."""
    ds = load_golden_benchmark(DEFAULT_BENCHMARK_PATH)
    assert ds.total_cases >= 50
    assert ds.schema_version == EVAL_SCHEMA_VERSION
    assert ds.benchmark_version != EVAL_SCHEMA_VERSION
    assert ds.benchmark_version.startswith(f"{BENCHMARK_SUITE_REVISION}-")
    assert ds.benchmark_version == compute_benchmark_version(ds.cases)

    # Mutating question, scoring tolerance, expected currency, response field, or eligible systems MUST change fingerprint
    for field_updates in (
        {"question": f"{ds.cases[0].question} (edited)"},
        {"tolerance_abs": ds.cases[0].tolerance_abs + 1.0},
        {"tolerance_rel": 0.25},
        {"expected_currency": "USD"},
        {"oracle_field_in_response": "alternate_field"},
        {"oracle_row_match": {"company_id": "jio"}},
        {"applicable_systems": ["sql_and_tools_only"]},
    ):
        modified_cases = [ds.cases[0].model_copy(update=field_updates), *ds.cases[1:]]
        assert compute_benchmark_version(modified_cases) != ds.benchmark_version, f"Fingerprint ignored {field_updates}"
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
