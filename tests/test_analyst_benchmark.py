"""Pytest verification of the 28-question independent Phase 5 real-data benchmark."""

from __future__ import annotations

from pathlib import Path

from quantour.intelligence.benchmark import BENCHMARK_CASES, run_benchmark

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


def test_analyst_benchmark_real_data_cases() -> None:
    assert len(BENCHMARK_CASES) == 28
    report = run_benchmark(db_path=REPO_DB)

    failures = [o for o in report.outcomes if not o.execution_ok]
    assert not failures, f"Benchmark failures: {failures}"
    assert report.execution_accuracy == 1.0
    assert report.numerical_correctness == 1.0
    assert report.tool_selection_accuracy == 1.0
    assert report.citation_correctness == 1.0
    assert report.abstention_clarification_accuracy == 1.0
