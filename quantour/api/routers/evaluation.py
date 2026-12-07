"""Read-only FastAPI router serving persisted Phase 7 Evaluation Lab artifacts (R12, R13)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query

from quantour.api.config import ApiSettings, get_settings
from quantour.api.dependencies import validate_supported_industry
from quantour.api.public_bundle import is_synthetic_public_bundle
from quantour.api.schemas import (
    EvaluationBenchmarkMetaResponse,
    EvaluationCasesResponse,
    EvaluationLatencyBucketModel,
    EvaluationLatestResponse,
    EvaluationSystemRunModel,
)
from quantour.api.utils import sanitize_json_value
from quantour.evaluation.benchmark_builder import load_golden_benchmark
from quantour.evaluation.schemas import load_phase7_results

router = APIRouter(prefix="/evaluation", tags=["Evaluation Lab"])


def _resolve_eval_paths(settings: ApiSettings, industry_id: str) -> tuple[str, Path, Path]:
    norm = validate_supported_industry(industry_id)
    if norm == "banking":
        return (
            norm,
            settings.evaluation_benchmark_path.parent / "banking_benchmark_v1.json",
            settings.evaluation_results_path.parent / "banking_benchmark_results.json",
        )
    return norm, settings.evaluation_benchmark_path, settings.evaluation_results_path


def _bucket_latencies(latencies_ms: list[float]) -> list[EvaluationLatencyBucketModel]:
    b1 = sum(1 for x in latencies_ms if x < 20.0)
    b2 = sum(1 for x in latencies_ms if 20.0 <= x < 50.0)
    b3 = sum(1 for x in latencies_ms if 50.0 <= x < 150.0)
    b4 = sum(1 for x in latencies_ms if x >= 150.0)
    return [
        EvaluationLatencyBucketModel(label="<20 ms", count=b1),
        EvaluationLatencyBucketModel(label="20–50 ms", count=b2),
        EvaluationLatencyBucketModel(label="50–150 ms", count=b3),
        EvaluationLatencyBucketModel(label=">=150 ms", count=b4),
    ]


def _evaluation_restricted_in_public(settings: ApiSettings) -> bool:
    return settings.deployment_mode == "public" and (
        settings.deployment_policy != "owner_full_data"
        or is_synthetic_public_bundle(settings)
    )


@router.get(
    "/latest",
    response_model=EvaluationLatestResponse,
    summary="Read-only latest Phase 7 evaluation & ablation scorecard bundle",
)
def get_evaluation_latest(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    settings: ApiSettings = Depends(get_settings),
) -> EvaluationLatestResponse:
    """Return latest persisted Phase 7 evaluation artifact or explicit `not_evaluated` state."""
    if _evaluation_restricted_in_public(settings):
        validate_supported_industry(industry_id)
        return EvaluationLatestResponse(
            evaluated=False,
            status="not_evaluated",
            message="Evaluation scores are disabled in strict licensing or synthetic demonstration mode.",
        )
    norm_industry, _, results_path = _resolve_eval_paths(settings, industry_id)
    bundle = load_phase7_results(results_path)
    if bundle is None:
        return EvaluationLatestResponse(
            evaluated=False,
            status="not_evaluated",
            message=(
                f"No persisted {norm_industry} evaluation results found in the deployment bundle."
                if settings.deployment_mode == "public"
                else (
                    f"No persisted {norm_industry} evaluation results found. "
                    f"Run `.venv/bin/quantour evaluate --industry {norm_industry} --split all` locally to generate sanitized artifacts."
                )
            ),
        )

    run_models: list[EvaluationSystemRunModel] = []
    for r in bundle.runs:
        raw = r.model_dump(exclude={"outcomes"})
        raw["latency_buckets"] = [
            b.model_dump() for b in _bucket_latencies([o.latency_ms for o in r.outcomes])
        ]
        run_models.append(EvaluationSystemRunModel.model_validate(sanitize_json_value(raw)))

    return EvaluationLatestResponse(
        evaluated=True,
        status="ready",
        experiment_id=bundle.experiment_id,
        schema_version=bundle.schema_version,
        benchmark_version=bundle.benchmark_version,
        dataset_version=bundle.dataset_version,
        index_version=bundle.index_version,
        generated_at=bundle.generated_at,
        split_filter=bundle.split_filter,
        total_benchmark_cases=bundle.total_benchmark_cases,
        split_counts=bundle.split_counts,
        leakage_groups_disjoint=bundle.leakage_groups_disjoint,
        runs=run_models,
        failures=[sanitize_json_value(f.model_dump()) for f in bundle.failures],
        judge_sample=[sanitize_json_value(j.model_dump()) for j in bundle.judge_sample],
        live_provider_status=sanitize_json_value(bundle.live_provider_status),
        environment_notes=list(bundle.environment_notes),
    )


@router.get(
    "/cases",
    response_model=EvaluationCasesResponse,
    summary="Filterable per-case evaluation outcomes & ground-truth inspection",
)
def get_evaluation_cases(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    system_id: str | None = Query(default=None),
    split: str | None = Query(default=None),
    category: str | None = Query(default=None),
    answerability: str | None = Query(default=None),
    passed: bool | None = Query(default=None),
    failure_category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    settings: ApiSettings = Depends(get_settings),
) -> EvaluationCasesResponse:
    """Filter evaluated outcomes by system, split, category, pass/fail, and failure taxonomy."""
    if _evaluation_restricted_in_public(settings):
        validate_supported_industry(industry_id)
        return EvaluationCasesResponse(evaluated=False, total=0, limit=limit, offset=offset, items=[])
    _, _, results_path = _resolve_eval_paths(settings, industry_id)
    bundle = load_phase7_results(results_path)
    if bundle is None:
        return EvaluationCasesResponse(evaluated=False, total=0, limit=limit, offset=offset, items=[])

    rows = []
    for run in bundle.runs:
        if system_id and run.system_id != system_id.strip():
            continue
        for out in run.outcomes:
            if split and out.split != split.strip():
                continue
            if category and out.category != category.strip():
                continue
            if answerability and out.answerability != answerability.strip():
                continue
            if passed is not None and out.passed != passed:
                continue
            if failure_category and out.failure_category != failure_category.strip():
                continue
            if search:
                q_low = search.strip().lower()
                if q_low not in out.question.lower() and q_low not in out.benchmark_id.lower():
                    continue
            rows.append(sanitize_json_value(out.model_dump()))

    total = len(rows)
    sliced = rows[offset : offset + limit]
    return EvaluationCasesResponse(
        evaluated=True,
        experiment_id=bundle.experiment_id,
        total=total,
        limit=limit,
        offset=offset,
        items=sliced,
    )


@router.get(
    "/benchmark-meta",
    response_model=EvaluationBenchmarkMetaResponse,
    summary="Golden benchmark dataset metadata, split breakdown, and leakage status",
)
def get_evaluation_benchmark_meta(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    settings: ApiSettings = Depends(get_settings),
) -> EvaluationBenchmarkMetaResponse:
    """Return golden dataset composition & dev/heldout leakage check status."""
    if _evaluation_restricted_in_public(settings):
        validate_supported_industry(industry_id)
        return EvaluationBenchmarkMetaResponse(available=False)
    _, path, _ = _resolve_eval_paths(settings, industry_id)
    if not path.exists():
        return EvaluationBenchmarkMetaResponse(available=False)
    ds = load_golden_benchmark(path)
    return EvaluationBenchmarkMetaResponse(
        available=True,
        benchmark_version=ds.benchmark_version,
        dataset_version=ds.dataset_version,
        index_version=ds.index_version,
        generated_at=ds.generated_at,
        total_cases=ds.total_cases,
        split_counts=ds.split_counts,
        category_counts=ds.category_counts,
        leakage_groups_disjoint=ds.leakage_groups_disjoint,
        dev_leakage_groups=ds.dev_leakage_groups,
        heldout_leakage_groups=ds.heldout_leakage_groups,
        annotation_summary=ds.annotation_summary,
    )
