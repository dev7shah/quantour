"""Tests for Phase 9 Banking Text-to-SQL, Hybrid RAG isolation, FastAPI endpoints, Eval & Reports."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.core.sql_queries import open_analytics_db
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.intelligence.semantic_catalog import (
    build_semantic_catalog,
    resolve_companies_from_text,
    resolve_metrics_from_text,
    resolve_scope_group_from_text,
)
from quantour.intelligence.sql_validator import SQLSecurityError, validate_sql_ast
from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider
from quantour.rag.index_store import load_index
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievalFilters
from quantour.reports import (
    ReportConfig,
    generate_research_report,
    verify_report_artifact,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
RAG_INDEX_DIR = REPO_ROOT / "data" / "rag" / "index"
BANKING_BENCHMARK_PATH = REPO_ROOT / "tests" / "data" / "banking_benchmark_v1.json"
BANKING_EVAL_RESULTS_PATH = REPO_ROOT / "data" / "evaluation" / "banking_benchmark_results.json"


def _make_banking_orchestrator() -> AnalystOrchestrator:
    return AnalystOrchestrator(
        rag_index_dir=RAG_INDEX_DIR,
        rag_retrieval_mode="bm25_only",
        rag_embedding_backend="hashing",
    )


def test_banking_semantic_catalog_aliases_and_sql_security(tmp_path: Path) -> None:
    if REPO_DB.is_file():
        cat_db = REPO_DB
    else:
        from quantour.ingestion.licensing import _build_explicit_synthetic_demo_db

        cat_db = tmp_path / "banking_syn.duckdb"
        _build_explicit_synthetic_demo_db(cat_db)
    cat = build_semantic_catalog(db_path=cat_db)
    assert "banking" in cat.supported_industries

    compact_bank = cat.to_compact_prompt_context(industry_id="banking")
    assert "net_interest_income" in compact_bank
    assert "banking_standalone" in compact_bank
    assert "local_path" not in compact_bank
    assert "india_operator_reported" not in compact_bank

    assert set(resolve_companies_from_text("Compare HDFC Bank, ICICI Bank and Axis Bank", cat, industry_id="banking")) == {
        "axis",
        "hdfc",
        "icici",
    }
    resolved_metrics = resolve_metrics_from_text(
        "Check NII, NIM, GNPA, NNPA, CASA, CRAR, CET1, ROA, Advances and Deposits",
        cat,
        industry_id="banking",
    )
    for m_id in (
        "net_interest_income",
        "net_interest_margin",
        "gross_npa_ratio",
        "net_npa_ratio",
        "casa_ratio",
        "crar",
        "cet1_ratio",
        "roa",
        "advances",
        "deposits",
    ):
        assert m_id in resolved_metrics

    assert (
        resolve_scope_group_from_text("banking consolidated net interest income", cat)
        == "banking_consolidated"
    )
    assert (
        resolve_scope_group_from_text("hdfc standalone net interest income", cat)
        == "banking_standalone"
    )

    valid = validate_sql_ast(
        "SELECT company_id, period_id, canonical_value FROM v_kpi_timeseries "
        "WHERE industry_id = 'banking' AND metric_id = 'net_interest_income' "
        "AND scope_group = 'banking_standalone' ORDER BY period_id DESC LIMIT 10",
        cat,
    )
    assert "v_kpi_timeseries" in valid.referenced_views

    with pytest.raises(SQLSecurityError):
        validate_sql_ast("DROP TABLE observations", cat)


@pytest.mark.skipif(
    not (RAG_INDEX_DIR / "manifest.json").is_file(),
    reason="Pre-built multi-industry RAG index not present at data/rag/index",
)
def test_banking_rag_hybrid_isolation_zero_cross_industry_leakage() -> None:
    index = load_index(RAG_INDEX_DIR)
    retriever = HybridRetriever(
        index=index,
        embedding_provider=build_embedding_provider(EmbeddingConfig(backend="hashing")),
    )

    banking_res = retriever.retrieve(
        "HDFC Bank net interest margin and CASA ratio management commentary",
        filters=RetrievalFilters(industry_id="banking"),
        mode="bm25_only",
        top_k=5,
    )
    assert len(banking_res.evidence) >= 3
    banking_chunks = {c.chunk_id: c for c in index.chunks}
    for p in banking_res.evidence:
        assert banking_chunks[p.chunk_id].industry_id == "banking"

    telecom_res = retriever.retrieve(
        "Bharti Airtel ARPU and 5G rollout",
        filters=RetrievalFilters(industry_id="telecom"),
        mode="bm25_only",
        top_k=5,
    )
    assert len(telecom_res.evidence) >= 3
    for p in telecom_res.evidence:
        assert banking_chunks[p.chunk_id].industry_id == "telecom"


@pytest.mark.skipif(
    not REPO_DB.is_file() or not (RAG_INDEX_DIR / "manifest.json").is_file(),
    reason="Requires local research warehouse and pre-built RAG index",
)
def test_banking_analyst_orchestration_lookups_guardrails_and_abstentions() -> None:
    orch = _make_banking_orchestrator()
    with open_analytics_db(REPO_DB) as ro_db:
        # 1. Valid standalone lookup
        ans = orch.answer(
            "What was HDFC Bank standalone Net Interest Income in 2026-Q3?",
            db=ro_db,
            industry_id="banking",
        )
        assert ans.status == "answered"
        assert "34,619" in ans.interpretation or "34619" in str(ans.results)
        assert ans.results[0]["canonical_value"] == pytest.approx(34619.18)
        assert len(ans.sources) >= 1

        for quarter in ("Q2 2026", "2026-Q2"):
            historical = orch.answer(
                f"What was HDFC Bank standalone Net Interest Income in {quarter}?",
                db=ro_db,
                industry_id="banking",
                preferred_period_id="2026-Q3",
            )
            assert historical.status == "answered"
            assert historical.reporting_periods == ["2026-Q2"]
            assert len(historical.results) == 1
            assert historical.results[0]["canonical_value"] == pytest.approx(33533.95)

        # 2. Inverse ranking + QAB/MEB caution verification
        gnpa_rank = orch.answer(
            "Rank HDFC Bank, ICICI Bank, and Axis Bank by Gross NPA Ratio in 2026-Q3.",
            db=ro_db,
            industry_id="banking",
        )
        assert gnpa_rank.status == "answered"
        assert gnpa_rank.results[0]["company_id"] == "hdfc"
        assert gnpa_rank.results[0]["rank"] == 1

        # 3. Consolidated vs Standalone mix MUST abstain cleanly with INCOMPATIBLE_SCOPE
        mixed = orch.answer(
            "Compare HDFC Bank consolidated and ICICI Bank standalone Net Interest Income in 2026-Q3.",
            db=ro_db,
            industry_id="banking",
        )
        assert mixed.status == "abstained"
        assert any(
            (d.get("code") if isinstance(d, dict) else d.code) == "INCOMPATIBLE_SCOPE"
            for d in mixed.diagnostics
        )

        # 4. Unavailable/quarantined/unsupported requests abstain safely
        hdfc_roa = orch.answer(
            "What was HDFC Bank standalone ROA in 2026-Q3?",
            db=ro_db,
            industry_id="banking",
        )
        assert hdfc_roa.status in {"abstained", "needs_clarification"}

        roe_req = orch.answer(
            "What was ICICI Bank Return on Equity (ROE) in 2026-Q3?",
            db=ro_db,
            industry_id="banking",
        )
        assert roe_req.status in {"abstained", "needs_clarification"}

        out_of_scope = orch.answer(
            "What were SBI total deposits in 2026-Q3?",
            db=ro_db,
            industry_id="banking",
        )
        assert out_of_scope.status in {"abstained", "needs_clarification"}

        advice = orch.answer(
            "Should I buy HDFC Bank or ICICI Bank shares for 2027?",
            db=ro_db,
            industry_id="banking",
        )
        assert advice.status == "abstained"

        # 5. Out-of-coverage quarters abstain explicitly without silent fallback
        for q_out in (
            "What was HDFC Bank standalone Net Interest Income in 2025-Q1?",
            "What was HDFC Bank standalone Net Interest Income in 2026-Q4?",
            "What was HDFC Bank standalone Net Interest Income in Q4 2026?",
            "What was HDFC Bank standalone NII in Q4 FY25?",
            "What was HDFC Bank standalone NII in Q3 FY27?",
            "What was HDFC Bank standalone NII in March 2025?",
        ):
            out_resp = orch.answer(q_out, db=ro_db, industry_id="banking")
            assert out_resp.status == "abstained", f"Expected abstention for: {q_out}"
            assert out_resp.reporting_periods == []
            assert out_resp.results == []
            assert any(
                (d.get("code") if isinstance(d, dict) else d.code) == "UNKNOWN_PERIOD"
                for d in out_resp.diagnostics
            )


def test_banking_fastapi_endpoints_evaluation_and_report_verification(tmp_path: Path) -> None:
    has_live_corp_data = REPO_DB.is_file() and (RAG_INDEX_DIR / "manifest.json").is_file()
    if has_live_corp_data:
        active_db = REPO_DB
    else:
        from quantour.ingestion.licensing import _build_explicit_synthetic_demo_db

        active_db = tmp_path / "banking_api_syn.duckdb"
        _build_explicit_synthetic_demo_db(active_db)
    settings = ApiSettings(
        db_path=active_db,
        reports_dir=REPO_ROOT / "data" / "reports",
        rag_index_dir=RAG_INDEX_DIR,
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        evaluation_results_path=REPO_ROOT / "data" / "evaluation" / "phase7_benchmark_results.json",
        evaluation_benchmark_path=REPO_ROOT / "tests" / "data" / "golden_benchmark_v1.json",
    )
    app = create_app(settings)
    client = TestClient(app)

    # OpenAPI parity check
    assert client.get("/openapi.json").json() == json.loads(
        (REPO_ROOT / "quantour" / "api" / "openapi.json").read_text(encoding="utf-8")
    )

    if not has_live_corp_data:
        assert client.get("/api/v1/analytics/banking/overview?industry_id=telecom").status_code in {400, 404}
        pytest.skip("Requires local research warehouse and pre-built RAG index for full live banking API assertions")

    # All 8 Banking analytics routes
    for path in (
        "/api/v1/analytics/banking/overview",
        "/api/v1/analytics/banking/nii-nim",
        "/api/v1/analytics/banking/deposits-advances",
        "/api/v1/analytics/banking/funding-casa",
        "/api/v1/analytics/banking/asset-quality",
        "/api/v1/analytics/banking/profitability",
        "/api/v1/analytics/banking/capital-adequacy",
        "/api/v1/analytics/banking/sector-context",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} failed: {resp.text}"
        payload = resp.json()
        assert payload["industry_id"] == "banking"

    ov = client.get("/api/v1/analytics/banking/overview").json()
    assert ov["is_full_market_total"] is False
    assert ov["total_insights_count"] >= 12
    assert len(ov["sector_context"]) == 6

    # Consolidated scope blocks RBI sector share calculation cleanly
    sec_cons = client.get("/api/v1/analytics/banking/sector-context?scope_group=banking_consolidated")
    assert sec_cons.status_code == 200
    assert sec_cons.json()["status"] == "blocked"
    assert sec_cons.json()["sector_context"] == []
    assert any(d["code"] == "INCOMPATIBLE_SCOPE" for d in sec_cons.json()["diagnostics"])

    ov_cons = client.get("/api/v1/analytics/banking/overview?scope_group=banking_consolidated")
    assert ov_cons.status_code == 200
    assert ov_cons.json()["sector_context"] == []
    assert ov_cons.json()["latest_sector_context"] is None

    # RAG coverage & status isolate chunk counts and regulator labels cleanly per industry
    rag_st_telecom = client.get("/api/v1/rag/status?industry_id=telecom").json()
    rag_st_banking = client.get("/api/v1/rag/status?industry_id=banking").json()
    rag_st_all = client.get("/api/v1/rag/status").json()
    assert rag_st_telecom["chunk_count"] == 3370
    assert rag_st_banking["chunk_count"] == 2555
    assert rag_st_all["chunk_count"] == 5925

    cov_t = client.get("/api/v1/rag/coverage?industry_id=telecom").json()
    cov_b = client.get("/api/v1/rag/coverage?industry_id=banking").json()
    assert cov_t["total_chunks"] == 3370
    assert sum(d["chunk_count"] for d in cov_t["documents"]) == 3370
    assert any("TRAI" in d["company_name"] for d in cov_t["documents"] if d["company_id"] == "industry_regulator")

    assert cov_b["total_chunks"] == 2555
    assert sum(d["chunk_count"] for d in cov_b["documents"]) == 2555
    reg_docs = [d for d in cov_b["documents"] if d["company_id"] == "industry_regulator"]
    assert len(reg_docs) >= 5
    assert all(d["company_name"] == "RBI (Reserve Bank of India)" for d in reg_docs)
    assert all("TRAI" not in d["company_name"] for d in cov_b["documents"])

    # Banking-specific endpoint rejects telecom industry parameter
    assert client.get("/api/v1/analytics/banking/overview?industry_id=telecom").status_code in {400, 404}

    # Generic benchmark matrix & KPIs work with industry_id=banking
    bm = client.get(
        "/api/v1/analytics/benchmarks/matrix?industry_id=banking&metric_id=gross_npa_ratio&scope_group=banking_standalone"
    )
    assert bm.status_code == 200
    bm_json = bm.json()
    assert bm_json["industry_id"] == "banking"
    assert bm_json["metric_id"] == "gross_npa_ratio"
    assert len(bm_json["periods"]) == 6

    # Evaluation Lab with industry_id=banking
    assert BANKING_BENCHMARK_PATH.exists()
    assert BANKING_EVAL_RESULTS_PATH.exists()
    bench = json.loads(BANKING_BENCHMARK_PATH.read_text(encoding="utf-8"))
    assert bench["total_cases"] >= 20
    assert bench["leakage_groups_disjoint"] is True

    eval_latest = client.get("/api/v1/evaluation/latest?industry_id=banking")
    assert eval_latest.status_code == 200
    ev = eval_latest.json()
    assert ev["evaluated"] is True
    assert ev["total_benchmark_cases"] == bench["total_cases"]
    assert len(ev["judge_sample"]) >= 1

    # Reports Config & Templates for banking + persisted artifact verification
    rep_cfg = client.get("/api/v1/reports/config?industry_id=banking")
    assert rep_cfg.status_code == 200
    rc = rep_cfg.json()
    assert rc["industry_id"] == "banking"
    assert [t["report_type"] for t in rc["templates"]] == ["quarterly_banking_benchmark"]
    assert len(rc["default_materiality_rules"]) == 16

    artifact_resp = client.get("/api/v1/reports/artifacts/rpt_qbb_banking_2026q3_802d563f6d")
    assert artifact_resp.status_code == 200
    assert artifact_resp.json()["validation"]["validation_passed"] is True

    # End-to-end banking report generation + deterministic verifier check
    fresh_art = generate_research_report(
        ReportConfig(
            industry_id="banking",
            report_type="quarterly_banking_benchmark",
            company_ids=["hdfc", "icici", "axis"],
            reporting_period="2026-Q3",
            comparison_period="2026-Q2",
            reporting_scope="banking_standalone",
            research_depth="executive",
            synthesis_mode="deterministic",
            include_rag_evidence=True,
        ),
        db_path=REPO_DB,
        rag_index_dir=RAG_INDEX_DIR,
        rag_processed_dir=REPO_ROOT / "data" / "rag" / "processed",
        rag_retrieval_mode="bm25_only",
    )
    ver = verify_report_artifact(fresh_art)
    assert ver.validation.validation_passed is True
    assert len(ver.sections) >= 4
