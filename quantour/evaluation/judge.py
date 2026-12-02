"""Optional supplementary LLM-as-a-Judge evaluator with strict rubric & quota discipline (R7, R13)."""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantour.api.config import ApiSettings
from quantour.evaluation.schemas import (
    CaseEvaluationOutcome,
    GoldenBenchmarkCase,
    JudgeEvaluationRecord,
    ProviderKind,
)
from quantour.intelligence.llm import LLMProvider, MockLLMProvider, build_llm_provider


class LLMJudgeDecision(BaseModel):
    """Structured rubric scoring returned by LLM-as-a-Judge."""

    model_config = ConfigDict(extra="forbid")

    factual_consistency: int = Field(ge=1, le=5)
    citation_faithfulness: int = Field(ge=1, le=5)
    scope_awareness: int = Field(ge=1, le=5)
    answer_completeness: int = Field(ge=1, le=5)
    overall_verdict: Literal["pass", "partial", "fail"]
    rationale: str = Field(min_length=10, max_length=350)


_JUDGE_SYSTEM_PROMPT = """You are an independent financial QA auditor evaluating an AI financial analyst answer.
Grade strictly according to the 1-5 rubric below and return valid JSON matching LLMJudgeDecision:
- factual_consistency (1-5): Does every number and statement match the verified DuckDB oracle and retrieved passages?
- citation_faithfulness (1-5): Are assertions attributed to actual [DOC-k] or source IDs without inventing sources?
- scope_awareness (1-5): Does the answer respect reporting_scope boundaries (e.g. India Mobile vs Consolidated Group vs Pre-Ind AS 116, or banking_standalone vs banking_consolidated)?
- answer_completeness (1-5): Did the answer resolve or cleanly abstain/clarify as expected?
NEVER pass an answer whose cited figures contradict ground truth or mix incompatible scopes."""


def run_supplementary_judge(
    cases_and_outcomes: list[tuple[GoldenBenchmarkCase, CaseEvaluationOutcome]],
    *,
    settings: ApiSettings | None = None,
    allow_live_llm: bool = False,
    max_judge_cases: int = 8,
    max_tokens_budget: int = 8000,
) -> list[JudgeEvaluationRecord]:
    """Evaluate a small stratified subset of outcomes via structured Judge (never overrides deterministic grades)."""
    cfg = settings or ApiSettings()
    selected = cases_and_outcomes[: max(0, max_judge_cases)]
    if not selected:
        return []

    live_provider: LLMProvider | None = None
    if allow_live_llm:
        cand = build_llm_provider(
            provider=cfg.llm_provider,
            model=cfg.llm_model,
            gemini_api_key=cfg.gemini_api_key,
            groq_api_key=cfg.groq_api_key,
        )
        if (
            cand.is_available()
            and getattr(cand, "is_external", False)
            and str(getattr(cand, "provider_name", "")).strip().lower() != "mock"
        ):
            live_provider = cand

    records: list[JudgeEvaluationRecord] = []
    tokens_spent = 0

    for case, outcome in selected:
        if tokens_spent >= max_tokens_budget:
            break

        oracle_hint = (
            f"Oracle numerical truth={outcome.numerical.oracle_value} ({case.expected_unit or 'unit n/a'}, "
            f"scope={case.expected_scope_group or 'any'})"
            if outcome.numerical.applicable
            else f"Expected answerability={case.answerability}, status={case.expected_status}"
        )
        user_prompt = (
            f"QUESTION: {case.question}\n"
            f"CATEGORY: {case.category} | EXPECTED: {oracle_hint}\n"
            f"REQUIRED EVIDENCE TERMS: {case.required_evidence_terms}\n"
            f"ACTUAL SYSTEM STATUS: {outcome.actual_status}\n"
            f"ACTUAL EXCERPT: {outcome.actual_answer_excerpt[:450]}\n"
            f"SUPPORTING SOURCES: {outcome.supporting_sources[:6]}"
        )

        if live_provider is not None:
            provider: LLMProvider = live_provider
            kind: ProviderKind = (
                "live_llm"
                if (
                    getattr(provider, "is_external", False)
                    and str(getattr(provider, "provider_name", "")).strip().lower() != "mock"
                )
                else "mock_llm_simulation"
            )
        else:
            # Explicit mock-rubric simulation grounded strictly in observed deterministic subchecks
            verdict: Literal["pass", "partial", "fail"] = (
                "pass" if outcome.passed else ("partial" if outcome.grounding.citation_valid else "fail")
            )
            sim = LLMJudgeDecision(
                factual_consistency=5 if outcome.numerical.passed else 1,
                citation_faithfulness=5 if outcome.grounding.citation_valid else 2,
                scope_awareness=5 if outcome.numerical.scope_ok else 1,
                answer_completeness=5 if outcome.passed else 2,
                overall_verdict=verdict,
                rationale=(
                    f"Simulated rubric check agrees with deterministic outcome={outcome.passed} "
                    f"(failure={outcome.failure_category}). Live LLM key unavailable."
                ),
            )
            provider = MockLLMProvider(model_name="mock-judge-rubric-v1", queued_responses=[sim])
            kind = "mock_llm_simulation"

        t0 = time.perf_counter()
        try:
            res = provider.generate_structured(
                system_prompt=_JUDGE_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                response_model=LLMJudgeDecision,
            )
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            toks = int(res.usage.total_tokens or 0)
            tokens_spent += toks
            p: LLMJudgeDecision = res.parsed

            # Independent human audit reconciliation flag: flag disagreements where judge says 'pass' on failed test
            agree = "agree" if ((p.overall_verdict == "pass") == outcome.passed) else "disagree"
            note = (
                "Deterministic verifier overrides supplementary Judge verdict (R4)."
                if agree == "disagree"
                else "Independent check aligns with deterministic evaluation outcome."
            )
            records.append(
                JudgeEvaluationRecord(
                    benchmark_id=case.benchmark_id,
                    system_id=outcome.system_id,
                    judge_provider=res.provider,
                    judge_model=res.model,
                    provider_kind=kind,
                    factual_consistency=p.factual_consistency,
                    citation_faithfulness=p.citation_faithfulness,
                    scope_awareness=p.scope_awareness,
                    answer_completeness=p.answer_completeness,
                    overall_verdict=p.overall_verdict,
                    rationale=p.rationale,
                    deterministic_passed=outcome.passed,
                    human_audit_agreement=agree,
                    human_audit_note=note,
                    tokens_used=toks,
                    latency_ms=elapsed,
                )
            )
        except Exception as exc:
            records.append(
                JudgeEvaluationRecord(
                    benchmark_id=case.benchmark_id,
                    system_id=outcome.system_id,
                    judge_provider=getattr(provider, "provider_name", "unknown"),
                    judge_model=getattr(provider, "model_name", "unknown"),
                    provider_kind=kind,
                    factual_consistency=1,
                    citation_faithfulness=1,
                    scope_awareness=1,
                    answer_completeness=1,
                    overall_verdict="fail",
                    rationale=f"Judge invocation error ({type(exc).__name__}): {str(exc)[:200]}",
                    deterministic_passed=outcome.passed,
                    human_audit_agreement="unreviewed",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
            )
    return records


__all__ = ["LLMJudgeDecision", "run_supplementary_judge"]
