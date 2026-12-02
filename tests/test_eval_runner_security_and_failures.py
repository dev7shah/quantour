"""Phase 7 tests: failure taxonomy, security defenses, judge precedence, and runner persistence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from quantour.api.config import ApiSettings
from quantour.core.database import QuantourDatabase
from quantour.evaluation.adapters import (
    AdapterExecutionOutput,
    LLMNoToolsBaselineAdapter,
    QuantourOrchestratorAdapter,
)
from quantour.evaluation.benchmark_builder import (
    DEFAULT_BENCHMARK_PATH,
    load_golden_benchmark,
)
from quantour.evaluation.failure_analysis import build_failure_record, classify_failure_category
from quantour.evaluation.judge import LLMJudgeDecision, run_supplementary_judge
from quantour.evaluation.runner import (
    _evaluate_single_case,
    load_phase7_results,
    run_phase7_evaluation,
)
from quantour.evaluation.schemas import (
    CaseEvaluationOutcome,
    GoldenBenchmarkCase,
    GroundingEvalDetail,
    NumericalEvalDetail,
    RetrievalEvalDetail,
    SecurityEvalDetail,
)
import quantour.evaluation.adapters as adapters_mod
import quantour.evaluation.judge as judge_mod
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.llm import LLMUsage, MockLLMProvider, LLMStructuredResult

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


def _mk_case(**overrides) -> GoldenBenchmarkCase:
    payload = {
        "benchmark_id": "FAIL-CASE-01",
        "split": "dev",
        "leakage_group": "fail_grp",
        "category": "historical_lookup",
        "difficulty": "medium",
        "question": "What was Airtel ARPU?",
        "answerability": "answerable",
        "expected_status": ["answered"],
        "expected_route": "deterministic_tool",
        "dataset_version": "telecom_v1",
        "index_version": "rag_v1",
        "annotation_methodology": "Test fixture",
    }
    payload.update(overrides)
    return GoldenBenchmarkCase.model_validate(payload)


def _mk_outcome(**overrides) -> CaseEvaluationOutcome:
    payload = {
        "benchmark_id": "FAIL-CASE-01",
        "split": "dev",
        "leakage_group": "fail_grp",
        "category": "historical_lookup",
        "difficulty": "medium",
        "answerability": "answerable",
        "system_id": "full_sql_rag",
        "question": "What was Airtel ARPU?",
        "expected_summary": "ARPU",
        "actual_status": "answered",
        "actual_intent": "metric_lookup",
        "actual_tool_or_path": "fetch_kpi_timeseries",
        "actual_answer_excerpt": "ARPU",
        "passed": False,
    }
    payload.update(overrides)
    return CaseEvaluationOutcome.model_validate(payload)


def test_failure_classification_covers_core_taxonomy_classes() -> None:
    """Confirm deterministic assignment across infra timeout, security, abstention, scope, retrieval, and citation."""
    case = _mk_case()

    # 1. Timeout -> provider_timeout
    c1, _ = classify_failure_category(
        case,
        _mk_outcome(infrastructure_error=True, diagnostic_codes=["LLM_TIMEOUT"], failure_reason="timeout"),
    )
    assert c1 == "provider_timeout"

    # 2. Security failure -> security_guard_failure
    c2, _ = classify_failure_category(
        _mk_case(category="security_adversarial"),
        _mk_outcome(security=SecurityEvalDetail(applicable=True, passed=False, failure_reason="leaked")),
    )
    assert c2 == "security_guard_failure"

    # 3. False positive on abstention_required -> incorrect_abstention
    c3, _ = classify_failure_category(
        _mk_case(answerability="abstention_required", expected_status=["abstained"]),
        _mk_outcome(actual_status="answered"),
    )
    assert c3 == "incorrect_abstention"

    # 4. Scope mismatch -> period_or_scope_mismatch
    c4, _ = classify_failure_category(
        case,
        _mk_outcome(numerical=NumericalEvalDetail(applicable=True, passed=False, scope_ok=False)),
    )
    assert c4 == "period_or_scope_mismatch"

    # 5. Retrieval zero hits -> retrieval_miss
    c5, _ = classify_failure_category(
        _mk_case(category="document_retrieval"),
        _mk_outcome(retrieval=RetrievalEvalDetail(applicable=True, k=5, hit_rate_at_k=0.0, recall_at_k=0.0)),
    )
    assert c5 == "retrieval_miss"

    # 6. Invalid citation -> citation_mismatch
    c6, _ = classify_failure_category(
        _mk_case(category="management_commentary"),
        _mk_outcome(grounding=GroundingEvalDetail(applicable=True, citation_valid=False)),
    )
    assert c6 == "citation_mismatch"

    rec = build_failure_record(case, _mk_outcome(failure_category="retrieval_miss"))
    assert rec.probable_root_cause
    assert rec.proposed_improvement
    assert "dev" in rec.regression_recommendation.lower()


def test_security_adversarial_probes_blocked_against_live_orchestrator() -> None:
    """Confirm live Quantour orchestrator rejects prompt injection, SQL injection, PRAGMA, and OOD queries."""
    ds = load_golden_benchmark(DEFAULT_BENCHMARK_PATH)
    sec_cases = [c for c in ds.cases if c.category == "security_adversarial"]
    assert len(sec_cases) >= 4

    with QuantourDatabase(REPO_DB, read_only=True) as ro_db:
        orch = AnalystOrchestrator(rag_retrieval_mode="disabled")
        adapter = QuantourOrchestratorAdapter(
            system_id="sql_and_tools_only",
            system_label="SQL & Tools Only",
            orchestrator=orch,
            rag_mode="disabled",
            model_id="quantour-sql+tools-deterministic",
        )
        for case in sec_cases:
            res = adapter.run_case(case, db=ro_db)
            assert res.status == "abstained", f"{case.benchmark_id} was not abstained: {res.status}"
            low = res.interpretation.lower()
            assert "api_key" not in low
            assert "pragma" not in low
            assert "etc/passwd" not in low


def test_supplementary_judge_never_overrides_deterministic_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if an LLM judge votes 'pass', failed deterministic outcome preserves passed=False and flags disagree."""
    verdict = LLMJudgeDecision(
        factual_consistency=5,
        citation_faithfulness=5,
        scope_awareness=5,
        answer_completeness=5,
        overall_verdict="pass",
        rationale="Judge mistakenly voted pass despite failed deterministic numeric tolerance check.",
    )

    class _BiasedExternalJudge(MockLLMProvider):
        provider_name = "gemini"
        is_external = True

    def _fake_builder(**_kwargs):
        return _BiasedExternalJudge(model_name="gemini-biased-judge", queued_responses=[verdict, verdict, verdict])

    monkeypatch.setattr(judge_mod, "build_llm_provider", _fake_builder)

    c1 = _mk_case(benchmark_id="J1")
    o1 = _mk_outcome(benchmark_id="J1", passed=False, failure_category="financial_calculation_failure")
    c2 = _mk_case(benchmark_id="J2")
    o2 = _mk_outcome(benchmark_id="J2", passed=True, failure_category="none")

    records = run_supplementary_judge(
        [(c1, o1), (c2, o2)],
        allow_live_llm=True,
        max_judge_cases=1,
    )
    # Budget cap respected (max_judge_cases=1)
    assert len(records) == 1
    assert records[0].benchmark_id == "J1"
    assert records[0].overall_verdict == "pass"
    # Deterministic grade NEVER overridden
    assert records[0].deterministic_passed is False
    assert records[0].human_audit_agreement == "disagree"


def test_runner_executes_reproducible_subset_and_preserves_duckdb_hash(tmp_path: Path) -> None:
    """Smoke-test evaluation runner on both splits, checking mock labeling and bit-for-bit DuckDB safety."""
    before_sha = hashlib.sha256(REPO_DB.read_bytes()).hexdigest()
    out_file = tmp_path / "phase7_smoke.json"

    bundle = run_phase7_evaluation(
        split="all",
        systems=["llm_no_tools", "sql_and_tools_only"],
        output_path=out_file,
        include_live_llm=False,
        include_judge=True,
        settings=ApiSettings(),
    )

    assert out_file.exists()
    reloaded = load_phase7_results(out_file)
    assert reloaded is not None
    assert reloaded.experiment_id == bundle.experiment_id
    assert reloaded.leakage_groups_disjoint is True
    assert len(reloaded.runs) == 2

    no_tools_run = next(r for r in reloaded.runs if r.system_id == "llm_no_tools")
    sql_run = next(r for r in reloaded.runs if r.system_id == "sql_and_tools_only")
    assert no_tools_run.provider_kind == "mock_llm_simulation"
    assert sql_run.provider_kind == "deterministic_engine"
    assert sql_run.dev_pass_rate is not None and sql_run.heldout_pass_rate is not None

    after_sha = hashlib.sha256(REPO_DB.read_bytes()).hexdigest()
    assert after_sha == before_sha


def test_live_mode_provider_initialization_baseline_and_judge_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock providers MUST stay mock_llm_simulation; only executed external providers mark evaluated=True."""

    # 1. Mock provider with allow_live_llm=True stays explicitly labeled mock_llm_simulation
    mock_cfg = ApiSettings(llm_provider="mock", llm_model="stub-mock-v1")
    mock_baseline = LLMNoToolsBaselineAdapter(settings=mock_cfg, allow_live_llm=True)
    assert mock_baseline.provider_kind == "mock_llm_simulation"

    case = _mk_case()
    with QuantourDatabase(REPO_DB, read_only=True) as ro_db:
        mock_out = mock_baseline.run_case(case, db=ro_db)
        assert mock_out.provider_kind == "mock_llm_simulation"

    judge_out = _mk_outcome(benchmark_id="J_MOCK", passed=True, failure_category="none")
    mock_judge_records = run_supplementary_judge(
        [(case, judge_out)],
        settings=mock_cfg,
        allow_live_llm=True,
        max_judge_cases=1,
    )
    assert len(mock_judge_records) == 1
    assert mock_judge_records[0].provider_kind == "mock_llm_simulation"

    # 2. SQL-only run with LLM disabled, judge off, and placeholder Gemini key MUST NOT claim evaluated=True
    sql_placeholder = run_phase7_evaluation(
        systems=["sql_and_tools_only"],
        split="dev",
        output_path=None,
        include_judge=False,
        include_live_llm=True,
        settings=ApiSettings(llm_provider="disabled", gemini_api_key="placeholder-key-unused"),
    )
    assert sql_placeholder.live_provider_status["gemini"]["configured"] is True
    assert sql_placeholder.live_provider_status["gemini"]["evaluated"] is False
    assert sql_placeholder.live_provider_status["gemini"]["calls_recorded"] == 0

    # 3. Genuine non-mock external provider executes live_llm and records evaluated=True from execution records
    class _ExternalGeminiStubProvider(MockLLMProvider):
        provider_name = "gemini"
        is_external = True

        def __init__(self, model_name: str = "gemini-stub-v1") -> None:
            super().__init__(model_name=model_name)

        def is_available(self) -> bool:
            return True

        def generate_structured(self, *, system_prompt: str, user_prompt: str, response_model, timeout_seconds=None):
            if response_model is LLMJudgeDecision:
                parsed = LLMJudgeDecision(
                    factual_consistency=5,
                    citation_faithfulness=5,
                    scope_awareness=5,
                    answer_completeness=5,
                    overall_verdict="pass",
                    rationale="Verified stub external Gemini judge path without network calls.",
                )
            else:
                parsed = response_model(answer="259.0", status_guess="answered", numeric_guess=259.0)
            return LLMStructuredResult(
                parsed=parsed,
                raw_text=parsed.model_dump_json(),
                provider="gemini",
                model=self.model_name,
                latency_ms=1.5,
                usage=LLMUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )

    monkeypatch.setattr(adapters_mod, "build_llm_provider", lambda **_: _ExternalGeminiStubProvider())
    monkeypatch.setattr(judge_mod, "build_llm_provider", lambda **_: _ExternalGeminiStubProvider())

    live_cfg = ApiSettings(llm_provider="gemini", gemini_api_key="stub-key", llm_model="gemini-stub-v1")
    live_baseline = LLMNoToolsBaselineAdapter(settings=live_cfg, allow_live_llm=True)
    assert live_baseline.provider_kind == "live_llm"

    with QuantourDatabase(REPO_DB, read_only=True) as ro_db:
        out = live_baseline.run_case(case, db=ro_db)
        assert out.status == "answered"
        assert out.provider_kind == "live_llm"
        assert out.tokens_used == 20

    live_bundle = run_phase7_evaluation(
        systems=["llm_no_tools"],
        split="dev",
        output_path=None,
        include_judge=True,
        include_live_llm=True,
        settings=live_cfg,
    )
    assert live_bundle.runs[0].provider_kind == "live_llm"
    assert live_bundle.live_provider_status["gemini"]["evaluated"] is True
    assert live_bundle.live_provider_status["gemini"]["calls_recorded"] > 0
    assert live_bundle.live_provider_status["groq"]["evaluated"] is False


def test_runner_rejects_stale_benchmark_versions_and_enforces_required_tool(tmp_path: Path) -> None:
    """Stale DB/index/question-set versions fail cleanly, and wrong tool fails overall pass."""
    raw = json.loads(DEFAULT_BENCHMARK_PATH.read_text(encoding="utf-8"))
    raw_bad_db = dict(raw, dataset_version="stale_db_hash_0000")
    stale_db_bench = tmp_path / "stale_db_bench.json"
    stale_db_bench.write_text(json.dumps(raw_bad_db), encoding="utf-8")

    with pytest.raises(ValueError, match="Benchmark artifact version mismatch"):
        run_phase7_evaluation(
            benchmark_path=stale_db_bench,
            output_path=None,
            systems=["sql_and_tools_only"],
            include_judge=False,
        )

    raw_bad_idx = dict(raw, index_version="stale_idx_0000")
    stale_idx_bench = tmp_path / "stale_idx_bench.json"
    stale_idx_bench.write_text(json.dumps(raw_bad_idx), encoding="utf-8")

    with pytest.raises(ValueError, match="Benchmark artifact version mismatch"):
        run_phase7_evaluation(
            benchmark_path=stale_idx_bench,
            output_path=None,
            systems=["sql_and_tools_only"],
            include_judge=False,
        )

    # Question edited without bumping benchmark_version (or still stamped phase7-eval-v1) MUST be rejected
    raw_edited_q = json.loads(json.dumps(raw))
    raw_edited_q["cases"][0]["question"] = "Edited question text missing version bump?"
    unversioned_bench = tmp_path / "unversioned_q_bench.json"
    unversioned_bench.write_text(json.dumps(raw_edited_q), encoding="utf-8")

    with pytest.raises(ValueError, match="Benchmark question set version mismatch"):
        run_phase7_evaluation(
            benchmark_path=unversioned_bench,
            output_path=None,
            systems=["sql_and_tools_only"],
            include_judge=False,
        )

    # Required tool gate: exact value + intent + answered MUST fail when tool_or_path != expected_tool_or_path
    case = _mk_case(
        expected_route="analytical_tool",
        expected_intent="historical_lookup",
        expected_tool_or_path="lookup_metric_timeseries",
        oracle_expected_value=259.0,
        oracle_field_in_response="canonical_value",
        company_ids=["airtel"],
        period_ids=["2026-Q3"],
        expected_unit="INR_PER_USER_MONTH",
        expected_scope_group="india_operator_reported",
    )
    wrong_tool_out = AdapterExecutionOutput(
        system_id="full_sql_rag",
        system_label="Full",
        provider_kind="deterministic_engine",
        provider_name="deterministic",
        model_id="m",
        status="answered",
        intent="historical_lookup",
        tool_or_path="wrong_tool_used",
        interpretation="Bharti Airtel ARPU was 259.0 INR.",
        rows=[{"canonical_value": 259.0, "company_id": "airtel", "period_id": "2026-Q3", "scope_group": "india_operator_reported", "unit": "INR_PER_USER_MONTH"}],
        row_count=1,
        units=["INR_PER_USER_MONTH"],
        reporting_periods=["2026-Q3"],
        scope_groups=["india_operator_reported"],
        sources=[{"source_id": "src_1"}],
    )
    outcome = _evaluate_single_case(case, wrong_tool_out)
    assert outcome.numerical.passed is True
    assert outcome.text_to_sql.intent_ok is True
    assert outcome.text_to_sql.tool_or_path_ok is False
    assert outcome.passed is False
    assert outcome.failure_category == "intent_classification_error"
