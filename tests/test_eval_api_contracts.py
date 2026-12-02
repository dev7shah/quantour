"""Phase 7 FastAPI Evaluation Lab contract, read-only guarantee, and not_evaluated fallback tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from quantour.api.config import ApiSettings, get_settings
from quantour.api.main import app, create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_SNAPSHOT_PATH = REPO_ROOT / "quantour" / "api" / "openapi.json"


def test_evaluation_endpoints_return_ready_artifacts_and_filters() -> None:
    client = TestClient(app)

    latest = client.get("/api/v1/evaluation/latest")
    assert latest.status_code == 200
    body = latest.json()
    assert body["evaluated"] is True
    assert body["status"] == "ready"
    assert body["leakage_groups_disjoint"] is True
    assert len(body["runs"]) == 6
    assert body["total_benchmark_cases"] >= 50
    system_ids = [r["system_id"] for r in body["runs"]]
    assert system_ids == [
        "llm_no_tools",
        "sql_and_tools_only",
        "rag_bm25_only",
        "rag_vector_only",
        "rag_hybrid",
        "full_sql_rag",
    ]
    assert len(body["failures"]) > 0
    assert len(body["judge_sample"]) > 0

    meta = client.get("/api/v1/evaluation/benchmark-meta")
    assert meta.status_code == 200
    meta_json = meta.json()
    assert meta_json["available"] is True
    assert meta_json["total_cases"] == body["total_benchmark_cases"]
    assert meta_json["leakage_groups_disjoint"] is True

    # Filter cases to failed heldout rows on full_sql_rag
    cases = client.get(
        "/api/v1/evaluation/cases",
        params={"system_id": "full_sql_rag", "split": "heldout", "passed": "false", "limit": 50},
    )
    assert cases.status_code == 200
    cases_json = cases.json()
    assert cases_json["evaluated"] is True
    assert cases_json["total"] >= 1
    for item in cases_json["items"]:
        assert item["system_id"] == "full_sql_rag"
        assert item["split"] == "heldout"
        assert item["passed"] is False


def test_evaluation_not_evaluated_fallback_when_artifact_missing(tmp_path: Path) -> None:
    """When results/benchmark files do not exist, read-only endpoints return explicit not_evaluated states."""
    test_app = create_app()
    missing_res = tmp_path / "missing_results.json"
    missing_bench = tmp_path / "missing_bench.json"

    def _override_settings() -> ApiSettings:
        return ApiSettings(
            evaluation_results_path=missing_res,
            evaluation_benchmark_path=missing_bench,
        )

    test_app.dependency_overrides[get_settings] = _override_settings
    client = TestClient(test_app)

    latest = client.get("/api/v1/evaluation/latest")
    assert latest.status_code == 200
    assert latest.json()["evaluated"] is False
    assert latest.json()["status"] == "not_evaluated"

    cases = client.get("/api/v1/evaluation/cases")
    assert cases.status_code == 200
    assert cases.json()["evaluated"] is False
    assert cases.json()["items"] == []

    meta = client.get("/api/v1/evaluation/benchmark-meta")
    assert meta.status_code == 200
    assert meta.json()["available"] is False


def test_evaluation_router_is_strictly_read_only_and_openapi_synced() -> None:
    """Public API must NEVER expose a POST endpoint triggering benchmark runs (R13)."""
    schema = app.openapi()
    eval_paths = {
        path: sorted(method.upper() for method in ops.keys())
        for path, ops in schema["paths"].items()
        if path.startswith("/api/v1/evaluation")
    }
    assert eval_paths == {
        "/api/v1/evaluation/benchmark-meta": ["GET"],
        "/api/v1/evaluation/cases": ["GET"],
        "/api/v1/evaluation/latest": ["GET"],
    }

    client = TestClient(app)
    for bad_path in ("/api/v1/evaluation/run", "/api/v1/evaluation/latest"):
        resp = client.post(bad_path)
        assert resp.status_code in {404, 405}

    disk_openapi = json.loads(OPENAPI_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert schema == disk_openapi
