"""Phase 11 tests: operating modes, caching, lazy ML imports, public bundles, and MCP preservation."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from quantour.api.cache import ReadonlyApiCache, clear_ro_cache
from quantour.api.config import ApiSettings
from quantour.api.main import _warm_public_caches, create_app
from quantour.api.schemas import BankingOverviewResponse, MarketOverviewResponse
from quantour.core.database import QuantourDatabase
from quantour.core.models import DownloadRecord, ObservationRecord, SourceSpec
from quantour.industries.registry import get_adapter
from quantour.ingestion.licensing import build_public_deployment_bundle
from quantour.mcp.config import QuantourMCPConfig
from quantour.mcp.server import create_mcp_server, run_mcp_cli
from quantour.rag.index_store import LoadedRAGIndex, load_index
from quantour.rag.schemas import ChunkerConfig, DocumentChunk, EmbeddingConfig


def _create_restricted_source_fixture(tmp_path: Path) -> dict[str, Path]:
    """Create minimal restricted DuckDB + CSV + RAG + report + eval fixtures."""
    src_db = tmp_path / "restricted.duckdb"
    telecom = get_adapter("telecom")
    periods = telecom.get_periods()[:2]
    companies = [c for c in telecom.get_companies() if c.company_id == "airtel"]
    metrics = [m for m in telecom.get_metrics() if m.metric_id == "revenue"]

    with QuantourDatabase(src_db) as db:
        db.initialize_schema()
        db.upsert_industries([telecom.get_industry()])
        db.upsert_companies(companies)
        db.upsert_periods(periods)
        db.upsert_metrics(metrics)
        src = SourceSpec(
            source_id="src_airtel_restricted_ir",
            industry_id="telecom",
            company_id="airtel",
            period_id=periods[0].period_id,
            source_type="investor_presentation",
            publisher="Bharti Airtel Limited",
            title="Restricted Investor Presentation",
            document_url="https://www.airtel.in/restricted.pdf",
            landing_page_url="https://www.airtel.in",
            publication_date=periods[0].period_end_date,
            local_relative_path="data/raw/telecom/airtel_restricted.pdf",
        )
        dl = DownloadRecord(
            source_id=src.source_id,
            download_status="downloaded",
            local_path="/secret/host/path/airtel_restricted.pdf",
            sha256_checksum="a" * 64,
        )
        db.upsert_sources([src], download_records={src.source_id: dl})
        db.upsert_observations(
            [
                ObservationRecord(
                    observation_id="obs_airtel_restricted",
                    industry_id="telecom",
                    company_id="airtel",
                    period_id=periods[0].period_id,
                    metric_id="revenue",
                    source_id=src.source_id,
                    raw_value="30000",
                    raw_unit="INR_CRORE",
                    canonical_value=30000.0,
                    canonical_unit="INR_CRORE",
                    reporting_scope="airtel_india",
                    scope_group="india_operator_reported",
                    accounting_standard="Ind AS",
                    extraction_method="pdf_table",
                    source_page_number=4,
                    evidence_snippet="Mobile Services India revenue 30,000 Cr",
                    confidence_score=0.95,
                    review_status="verified",
                    validation_status="valid",
                    ingested_at=datetime.now(timezone.utc),
                )
            ]
        )

    proc_dir = tmp_path / "processed"
    proc_dir.mkdir(parents=True, exist_ok=True)
    (proc_dir / "telecom_cleaned_observations.csv").write_text("col\n1\n", encoding="utf-8")

    rag_dir = tmp_path / "rag" / "index"
    rag_dir.mkdir(parents=True, exist_ok=True)
    chunk = DocumentChunk(
        chunk_id="chk_restricted_1",
        source_id="src_airtel_restricted_ir",
        industry_id="telecom",
        company_id="airtel",
        company_name="Bharti Airtel Limited",
        document_title="Restricted Investor Presentation",
        publisher="Bharti Airtel Limited",
        page_numbers=[4],
        page_start=4,
        page_end=4,
        reporting_period=periods[0].period_id,
        reporting_scope="airtel_india",
        section_heading="Highlights",
        document_type="investor_presentation",
        chunk_type="narrative",
        extraction_quality_status="good",
        token_count=6,
        char_count=35,
        chunk_index_in_source=0,
        content_hash="h1" * 16,
        text="Restricted Airtel quarterly excerpt",
        retrieval_text="Restricted Airtel quarterly excerpt",
    )
    (rag_dir / "chunks.jsonl").write_text(chunk.model_dump_json() + "\n", encoding="utf-8")

    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "briefing.md").write_text("# Private Report\n", encoding="utf-8")

    eval_dir = tmp_path / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / "phase7_benchmark_results.json").write_text(
        json.dumps(
            {
                "benchmark_version": "v1",
                "systems": {"hybrid": {"accuracy": 0.9}},
                "case_details": [{"raw_sql": "SELECT secret"}],
                "retrieved_passages": ["Sensitive snippet"],
            }
        ),
        encoding="utf-8",
    )

    return {
        "db": src_db,
        "processed": proc_dir,
        "rag": rag_dir,
        "reports": reports_dir,
        "eval": eval_dir,
    }


def test_api_settings_profiles_and_production_cors_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUANTOUR_ENVIRONMENT", raising=False)
    monkeypatch.delenv("QUANTOUR_DEPLOYMENT_MODE", raising=False)
    local_cfg = ApiSettings()
    assert local_cfg.environment == "development"
    assert local_cfg.deployment_mode == "local"

    with pytest.raises(ValidationError, match="Wildcard CORS origin '\\*'"):
        ApiSettings(environment="production", cors_origins=["*"])

    pub_cfg = ApiSettings(
        environment="production",
        deployment_mode="public",
        cors_origins=["https://quantour.vercel.app"],
        reports_allow_disk_save=True,
        rag_retrieval_mode="hybrid",
        rag_embedding_backend="sentence_transformers",
    )
    assert pub_cfg.reports_allow_disk_save is False
    assert pub_cfg.rag_retrieval_mode == "bm25_only"
    assert pub_cfg.rag_embedding_backend == "disabled"


def test_lazy_ml_imports_on_startup_and_bm25_mode(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, quantour.api.main; "
                "heavy = [m for m in ('torch', 'sentence_transformers', 'faiss', 'yfinance', 'matplotlib') if m in sys.modules]; "
                "assert not heavy, heavy"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

    rag_dir = tmp_path / "bm25_idx"
    rag_dir.mkdir(parents=True, exist_ok=True)
    chunks = [
        DocumentChunk(
            chunk_id="chk_1",
            source_id="syn_telecom_jio_2026_q3",
            industry_id="telecom",
            company_id="jio",
            company_name="Reliance Jio Infocomm",
            document_title="Synthetic Telecom Profile",
            publisher="Quantour Synthetic Demonstration Generator",
            page_numbers=[1],
            page_start=1,
            page_end=1,
            reporting_period="2026-Q3",
            reporting_scope="rjil_standalone",
            section_heading="Summary",
            document_type="synthetic_demo",
            chunk_type="narrative",
            extraction_quality_status="good",
            token_count=10,
            char_count=76,
            chunk_index_in_source=0,
            content_hash="h2" * 16,
            text="Synthetic telecom ARPU and subscriber trajectory for benchmark verification.",
            retrieval_text="Synthetic telecom ARPU and subscriber trajectory for benchmark verification.",
        )
    ]
    from quantour.rag.index_store import build_and_save_index

    build_and_save_index(
        rag_dir,
        chunks,
        vectors=None,
        embedding_config=EmbeddingConfig(
            backend="disabled", model_id="disabled", model_version="1.0", device="cpu"
        ),
        chunking_config=ChunkerConfig(),
    )
    loaded = load_index(rag_dir, load_vectors=False)
    assert isinstance(loaded, LoadedRAGIndex)
    assert loaded.faiss_index is None
    assert len(loaded.chunks) == 1


def test_readonly_api_cache_hits_and_fingerprint_invalidation(tmp_path: Path) -> None:
    db_file = tmp_path / "cache_test.duckdb"
    db_file.write_bytes(b"v1")
    cache = ReadonlyApiCache(maxsize=8)
    calls = 0

    def _compute() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"count": calls}

    first = cache.get_or_compute(db_path=db_file, namespace="ns", key=("k",), builder=_compute)
    second = cache.get_or_compute(db_path=db_file, namespace="ns", key=("k",), builder=_compute)
    assert first == second == {"count": 1}
    assert calls == 1

    db_file.write_bytes(b"v2_longer")
    os.utime(db_file, ns=(db_file.stat().st_atime_ns, db_file.stat().st_mtime_ns + 1_000_000))
    third = cache.get_or_compute(db_path=db_file, namespace="ns", key=("k",), builder=_compute)
    assert third == {"count": 2}
    assert calls == 2


def test_public_bundle_fail_closed_and_synthetic_api_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject_private_rbi_workbook(**_: object) -> None:
        pytest.fail("A public bundle must never load a local RBI workbook")

    monkeypatch.setattr(
        "quantour.industries.banking.analytics.extract_rbi_scb_benchmarks", reject_private_rbi_workbook
    )
    fixtures = _create_restricted_source_fixture(tmp_path)

    with pytest.raises(PermissionError, match="Fail-closed public (?:snapshot|bundle) aborted"):
        build_public_deployment_bundle(
            fixtures["db"],
            tmp_path / "fail_closed_bundle",
            source_rag_index_dir=fixtures["rag"],
            source_processed_dir=fixtures["processed"],
            source_reports_dir=fixtures["reports"],
            source_eval_dir=fixtures["eval"],
            web_public_dir=None,
            include_synthetic_demo_if_empty=False,
            fail_if_empty=True,
            deployment_policy="strict_licensing",
        )

    bundle_dir = tmp_path / "pub_bundle"
    res = build_public_deployment_bundle(
        fixtures["db"],
        bundle_dir,
        source_rag_index_dir=fixtures["rag"],
        source_processed_dir=fixtures["processed"],
        source_reports_dir=fixtures["reports"],
        source_eval_dir=fixtures["eval"],
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
        deployment_policy="strict_licensing",
    )
    assert res.is_synthetic_demo is True
    assert res.data_origin == "synthetic_demo"
    assert res.excluded_observations == 1
    assert res.included_observations == 378
    assert res.rag_chunks_included > 0 and res.rag_chunks_excluded == 1
    assert res.static_exports_included == 0 and res.static_exports_excluded == 1
    assert res.reports_included == 4 and res.reports_excluded == 1
    assert res.evaluation_included == 0 and res.evaluation_excluded == 1
    assert not (bundle_dir / "evaluation").exists()

    static_snap = json.loads(Path(res.static_overview_path or "").read_text())
    assert static_snap["is_synthetic_demo"] is True
    MarketOverviewResponse.model_validate(static_snap["telecom_overview"])
    BankingOverviewResponse.model_validate(static_snap["banking_overview"])

    pub_settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        deployment_policy="strict_licensing",
        cors_origins=["https://quantour.vercel.app"],
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        evaluation_results_path=fixtures["eval"] / "phase7_benchmark_results.json",
        reports_dir=fixtures["reports"],
        public_snapshot_manifest_path=Path(res.manifest_path),
    )
    app = create_app(pub_settings)

    for bad_settings in (
        pub_settings.model_copy(update={"public_snapshot_manifest_path": None}),
        pub_settings.model_copy(update={"db_path": fixtures["db"]}),
    ):
        with TestClient(create_app(bad_settings)) as client:
            assert client.get("/api/v1/ready").status_code == 503
            assert client.get("/api/v1/evidence/sources").status_code == 503

    with TestClient(app) as client:
        ready = client.get("/api/v1/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        assert ready.json()["deployment_mode"] == "public"
        assert ready.headers["X-Quantour-Mode"] == "production/public"
        assert "X-Process-Time-Ms" in ready.headers
        assert ready.headers["Cache-Control"] == "no-store"

        health = client.get("/api/v1/health").json()
        assert health["db_path"] == "quantour_public.duckdb"
        assert health["data_origin"] == "synthetic_demo"
        assert health["is_synthetic_demo"] is True
        assert health["rag_retrieval_mode"] == "bm25_only"

        meta = client.get("/api/v1/meta/dataset").json()
        assert meta["is_synthetic_demo"] is True
        assert meta["public_warning"]
        assert meta["counts"]["observations_valid"] == 378

        t_ov = client.get("/api/v1/analytics/market-overview?industry_id=telecom")
        assert t_ov.status_code == 200
        b_ov = client.get("/api/v1/analytics/banking/overview?industry_id=banking")
        assert b_ov.status_code == 200
        historical = client.get("/api/v1/analytics/banking/overview?period_id=2025-Q2")
        assert historical.status_code == 200 and historical.json()["period_id"] == "2025-Q2"
        scopes = client.get("/api/v1/industries/telecom/scopes")
        assert scopes.status_code == 200 and scopes.json()["total_series"] > 0

        ev = client.get("/api/v1/evidence/observations?industry_id=telecom&limit=5")
        assert ev.status_code == 200
        assert all(item["local_path"] is None for item in ev.json()["items"])
        srcs = client.get("/api/v1/evidence/sources?industry_id=telecom")
        assert srcs.status_code == 200
        assert all(item["local_path"] is None for item in srcs.json()["items"])

        search = client.post(
            "/api/v1/rag/search", json={"query": "telecom revenue EBITDA", "industry_id": "telecom"}
        )
        assert search.status_code == 200
        assert search.json()["evidence"]
        assert "SYNTHETIC" in search.json()["evidence"][0]["title"]
        reports = client.get("/api/v1/reports/artifacts?industry_id=telecom").json()
        assert reports["reports_dir"] == "reports" and reports["total"] == 1
        assert str(tmp_path) not in json.dumps(reports)
        generated = client.post("/api/v1/reports/generate", json={"config": {}})
        assert generated.status_code == 200
        assert generated.json()["report_id"] == reports["items"][0]["report_id"]
        assert generated.json()["report_title"].startswith("Synthetic demonstration")
        assert str(tmp_path) not in generated.text
        custom = client.post("/api/v1/reports/generate", json={"config": {"research_depth": "deep_dive"}})
        assert custom.status_code == 400
        assert custom.json()["error"]["code"] == "PUBLIC_REPORT_PRESET_REQUIRED"
        assert client.get("/api/v1/evaluation/latest").json()["evaluated"] is False
        assert client.get("/api/v1/evaluation/cases").json()["total"] == 0
        assert client.get("/api/v1/evaluation/benchmark-meta").json()["available"] is False

        # A replacement after readiness has succeeded must invalidate the verified bundle cache.
        with (bundle_dir / "rag/index/chunks.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("\n")
        rejected = client.get("/api/v1/ready")
        assert rejected.status_code == 503
        assert rejected.json()["error"]["code"] == "PUBLIC_BUNDLE_UNAVAILABLE"
        assert str(tmp_path) not in rejected.text


def test_verified_public_bundle_index_matches_its_snapshot(tmp_path: Path) -> None:
    fixture = _create_restricted_source_fixture(tmp_path)
    with QuantourDatabase(fixture["db"]) as db:
        db.conn.execute(
            "UPDATE sources SET source_type = 'edgar_filing', document_url = ?",
            ["https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/fixture.htm"],
        )
        db.conn.execute("UPDATE observations SET extraction_method = 'automated_edgar'")
    chunks_path = fixture["rag"] / "chunks.jsonl"
    chunk = DocumentChunk.model_validate_json(chunks_path.read_text(encoding="utf-8"))
    chunk = chunk.model_copy(update={
        "document_title": "Mock SEC filing",
        "text": "Mock annual disclosure of audited telecom revenue.",
        "retrieval_text": "Mock annual disclosure of audited telecom revenue.",
    })
    chunks_path.write_text(chunk.model_dump_json() + "\n", encoding="utf-8")
    result = build_public_deployment_bundle(
        fixture["db"], tmp_path / "public", source_rag_index_dir=fixture["rag"],
        source_processed_dir=None, source_reports_dir=None, source_eval_dir=None, web_public_dir=None,
        fail_if_empty=True,
        deployment_policy="strict_licensing",
    )
    settings = ApiSettings(
        deployment_mode="public",
        deployment_policy="strict_licensing",
        public_snapshot_manifest_path=Path(result.manifest_path),
    )
    assert result.data_origin == "verified_public"
    assert result.rag_chunks_included == 1
    with TestClient(create_app(settings)) as client:
        status_response = client.get("/api/v1/rag/status").json()
        assert status_response["dataset_version_match"]
        assert status_response["bm25_ready"]


def test_timeout_504_preserves_cors_headers_and_caches_heavy_routes(tmp_path: Path) -> None:
    import time as py_time

    clear_ro_cache()
    bundle_dir = tmp_path / "cors_timeout_bundle"
    res = build_public_deployment_bundle(
        tmp_path / "absent.duckdb",
        bundle_dir,
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
    )
    pub_settings = ApiSettings(
        db_path=Path(res.output_db_path),
        environment="production",
        deployment_mode="public",
        cors_origins=["https://quantour.vercel.app"],
        rag_index_dir=bundle_dir / "rag" / "index",
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        public_snapshot_manifest_path=Path(res.manifest_path),
    )
    app = create_app(pub_settings)
    with TestClient(app) as client:
        # Cached heavy endpoints should answer cleanly with CORS headers and stay fast on repeats.
        r1 = client.get("/api/v1/insights?industry_id=telecom", headers={"Origin": "https://quantour.vercel.app"})
        assert r1.status_code == 200
        assert r1.headers.get("access-control-allow-origin") == "https://quantour.vercel.app"
        assert r1.json()["total"] > 0

        r_q = client.get("/api/v1/quality/overview?industry_id=telecom", headers={"Origin": "https://quantour.vercel.app"})
        assert r_q.status_code == 200
        assert r_q.headers.get("access-control-allow-origin") == "https://quantour.vercel.app"

        # Every bundled public report preset (telecom + banking) must pass automated verification cleanly.
        for ind_id in ("telecom", "banking"):
            art_list = client.get(f"/api/v1/reports/artifacts?industry_id={ind_id}")
            assert art_list.status_code == 200
            items = art_list.json()["items"]
            assert items, f"Expected bundled report preset for {ind_id}"
            art_resp = client.get(f"/api/v1/reports/artifacts/{items[0]['report_id']}")
            assert art_resp.status_code == 200
            art_body = art_resp.json()
            assert art_body["validation"]["validation_passed"] is True
            assert art_body["validation"]["findings"] == []
            assert art_body["validation"]["verified_claims_count"] == art_body["validation"]["total_claims_checked"]
            assert "+-" not in art_resp.text
            reval = client.post("/api/v1/reports/validate", json={"artifact": art_body})
            assert reval.status_code == 200
            reval_body = reval.json()
            assert reval_body["validation"]["validation_passed"] is True
            assert reval_body["validation"]["findings"] == []

    # Simulate timeout in middleware directly -> 504 MUST still include Access-Control-Allow-Origin.
    slow_settings = ApiSettings(
        db_path=Path(res.output_db_path),
        environment="production",
        deployment_mode="public",
        cors_origins=["https://quantour.vercel.app"],
        rag_index_dir=bundle_dir / "rag" / "index",
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        public_snapshot_manifest_path=Path(res.manifest_path),
        request_timeout_seconds=1.0,
    )
    slow_app = create_app(slow_settings)

    @slow_app.get("/api/v1/_test_slow")
    async def _slow_route() -> dict[str, bool]:
        import asyncio
        await asyncio.sleep(1.3)
        return {"ok": True}

    with TestClient(slow_app) as slow_client:
        t_resp = slow_client.get("/api/v1/_test_slow", headers={"Origin": "https://quantour.vercel.app"})
        assert t_resp.status_code == 504
        assert t_resp.json()["error"]["code"] == "REQUEST_TIMEOUT"
        assert t_resp.headers.get("access-control-allow-origin") == "https://quantour.vercel.app"
        assert t_resp.headers["Cache-Control"] == "no-store"
        assert "X-Process-Time-Ms" in t_resp.headers


def test_public_cache_warmup_and_probes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantour.api import dependencies
    from quantour.api.routers import system

    bundle_dir = tmp_path / "public"
    result = build_public_deployment_bundle(
        tmp_path / "absent.duckdb",
        bundle_dir,
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
    )
    settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        db_path=Path(result.output_db_path),
        public_snapshot_manifest_path=Path(result.manifest_path),
        rag_index_dir=bundle_dir / "rag" / "index",
    )
    application = create_app(settings)
    warmed_routes: dict[tuple[str, str | None], int] = {}

    @application.middleware("http")
    async def record_status(request, call_next):
        response = await call_next(request)
        warmed_routes[(request.url.path, request.query_params.get("industry_id"))] = response.status_code
        return response

    def unexpected_connection(*args, **kwargs):
        pytest.fail("A cached probe or bundled route tried to open DuckDB")

    client = TestClient(application)
    clear_ro_cache()
    with monkeypatch.context() as patch:
        patch.setattr(dependencies, "open_analytics_db", unexpected_connection)
        for industry in ("telecom", "banking"):
            insights = client.get("/api/v1/insights", params={"industry_id": industry})
            assert insights.status_code == 200
            assert insights.json()["items"]
            params = {"industry_id": industry}
            quality = client.get("/api/v1/quality/overview", params=params)
            gaps = client.get("/api/v1/quality/overview", params={**params, "only_gaps": "true"})
            assert quality.status_code == gaps.status_code == 200
            assert gaps.json()["only_gaps"] is True
            assert gaps.json()["coverage_matrix"] == [
                cell for cell in quality.json()["coverage_matrix"] if cell["coverage_status"] != "valid"
            ]

    asyncio.run(_warm_public_caches(application, settings.api_prefix))
    assert set(warmed_routes.values()) == {200}
    for industry in ("telecom", "banking"):
        for path in ("insights", "evidence/sources", "quality/overview"):
            assert warmed_routes[(f"{settings.api_prefix}/{path}", industry)] == 200

    head = client.head("/")
    assert head.status_code == 200
    assert head.content == b""
    assert client.get("/").json()["read_only"] is True
    assert client.get("/api/v1/ready").status_code == 200

    monkeypatch.setattr(dependencies, "open_analytics_db", unexpected_connection)
    monkeypatch.setattr(system, "time", SimpleNamespace(monotonic=lambda: 1_000_000_000_000))
    assert client.get("/api/v1/ready").status_code == 200
    for industry in ("telecom", "banking"):
        for path in ("insights", "evidence/sources", "quality/overview"):
            assert client.get(f"/api/v1/{path}", params={"industry_id": industry}).status_code == 200

    Path(result.manifest_path).write_text("{}", encoding="utf-8")
    assert client.head("/").status_code == 503
    assert client.get("/api/v1/ready").status_code == 503


def test_mcp_server_preservation_in_phase11(tmp_path: Path) -> None:
    fixtures = _create_restricted_source_fixture(tmp_path)
    cfg = QuantourMCPConfig(
        db_path=fixtures["db"],
        rag_index_dir=fixtures["rag"],
        rag_processed_dir=fixtures["processed"],
        rag_retrieval_mode="bm25_only",
    )
    server = create_mcp_server(cfg)

    async def _discover() -> tuple[int, int, int]:
        tools = await server.list_tools()
        resources = await server.list_resources()
        templates = await server.list_resource_templates()
        return len(tools), len(resources), len(templates)

    tool_cnt, res_cnt, tmpl_cnt = asyncio.run(_discover())
    assert tool_cnt == 11
    assert res_cnt == 7
    assert tmpl_cnt == 3

    with pytest.raises(ValueError, match="non-loopback"):
        run_mcp_cli(
            argparse.Namespace(
                transport="streamable-http",
                host="0.0.0.0",
                port=8765,
                db_path=str(fixtures["db"]),
                rag_index_dir=str(fixtures["rag"]),
                rag_mode="bm25_only",
                device="cpu",
            )
        )


def test_owner_policy_and_optional_bundle_integrity(tmp_path: Path) -> None:
    fixtures = _create_restricted_source_fixture(tmp_path)
    report = fixtures["reports"] / "fixture.json"
    report.write_text('{"fixture":0}', encoding="utf-8")
    bundle_dir = tmp_path / "owner_bundle"
    result = build_public_deployment_bundle(
        fixtures["db"],
        bundle_dir,
        source_rag_index_dir=fixtures["rag"],
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=fixtures["reports"],
        source_eval_dir=None,
        source_benchmark_dir=None,
        web_public_dir=None,
        fail_if_empty=True,
        deployment_policy="owner_full_data",
    )
    assert result.included_observations == result.unresolved_licensing_observations_included == 1
    assert result.rag_chunks_included == result.reports_included == 1
    settings = ApiSettings(
        deployment_mode="public",
        deployment_policy="owner_full_data",
        public_snapshot_manifest_path=Path(result.manifest_path),
    )
    client = TestClient(create_app(settings))
    assert client.get("/api/v1/ready").status_code == 200

    bundled_report = bundle_dir / "reports" / report.name
    original = bundled_report.stat()
    bundled_report.write_text('{"fixture":1}', encoding="utf-8")
    os.utime(bundled_report, ns=(original.st_atime_ns, original.st_mtime_ns))
    tampered = client.get("/api/v1/ready")
    assert tampered.status_code == 503
    assert tampered.json()["error"]["code"] == "PUBLIC_BUNDLE_UNAVAILABLE"

    bundled_report.write_bytes(report.read_bytes())
    assert client.get("/api/v1/ready").status_code == 200
    bundled_report.unlink()
    assert client.get("/api/v1/ready").status_code == 503


def test_owner_full_data_public_bundle_full_parity(tmp_path: Path) -> None:
    """Verify default owner_full_data public deployment achieves complete real-data parity & security."""
    repo_root = Path(__file__).resolve().parents[1]
    real_db = repo_root / "data" / "processed" / "quantour.duckdb"
    if not real_db.is_file() or not (repo_root / "data" / "rag" / "index" / "chunks.jsonl").is_file():
        pytest.skip("Full parity uses the local research warehouse and RAG index")

    clear_ro_cache()
    bundle_dir = tmp_path / "full_owner_bundle"
    static_out = tmp_path / "static_overview_snapshot.json"
    result = build_public_deployment_bundle(
        real_db,
        bundle_dir,
        source_rag_index_dir=repo_root / "data" / "rag" / "index",
        source_processed_dir=repo_root / "data" / "processed",
        source_raw_dir=repo_root / "data" / "raw",
        source_reports_dir=repo_root / "data" / "reports",
        source_eval_dir=repo_root / "data" / "evaluation",
        source_benchmark_dir=repo_root / "tests" / "data",
        web_public_dir=repo_root / "web" / "public",
        static_overview_out=static_out,
        fail_if_empty=True,
    )

    assert result.deployment_policy == "owner_full_data"
    assert result.policy_selected_by == "project_owner"
    assert result.data_origin == "owner_full_data"
    assert result.is_synthetic_demo is False
    assert result.source_observations_total == 914
    assert result.included_observations == 914
    assert result.excluded_observations == 0
    assert result.rag_chunks_included == 5925
    assert result.rag_chunks_excluded == 0
    assert result.rbi_workbooks_included == 9
    assert result.reports_included >= 5
    assert result.evaluation_included == 4
    assert result.strict_eligible_observations == 0
    assert result.unresolved_licensing_observations_included == 914

    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["source_eligibility"]["deployment_policy"] == "owner_full_data"
    assert manifest["source_eligibility"]["policy_selected_by"] == "project_owner"
    assert manifest["source_eligibility"]["yahoo_finance"] == "excluded_unofficial_restricted"
    nse_cls = manifest["source_eligibility"]["original_licensing_classification"]["nse_xbrl_filing"]
    assert nse_cls["redistribution_verified"] is False
    assert nse_cls["restricted"] is True

    static_snap = json.loads(static_out.read_text(encoding="utf-8"))
    assert static_snap["is_synthetic_demo"] is False
    assert static_snap["data_origin"] == "owner_full_data"
    assert static_snap["deployment_policy"] == "owner_full_data"
    assert static_snap["policy_selected_by"] == "project_owner"
    assert static_snap["banking_overview"]["latest_sector_context"] is not None

    # Strictly enforcing strict_licensing against an owner_full_data bundle must refuse serving it.
    strict_settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        deployment_policy="strict_licensing",
        cors_origins=["https://quantour.vercel.app"],
        public_snapshot_manifest_path=Path(result.manifest_path),
    )
    with TestClient(create_app(strict_settings)) as strict_client:
        assert strict_client.get("/api/v1/ready").status_code == 503
        assert strict_client.get("/api/v1/analytics/market-overview").status_code == 503

    pub_settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        cors_origins=["https://quantour.vercel.app"],
        llm_provider="disabled",
        public_snapshot_manifest_path=Path(result.manifest_path),
    )
    assert pub_settings.deployment_policy == "owner_full_data"
    assert pub_settings.reports_allow_disk_save is False
    assert pub_settings.rag_retrieval_mode == "bm25_only"

    with TestClient(create_app(pub_settings)) as client:
        assert client.get("/api/v1/ready").status_code == 200
        health = client.get("/api/v1/health").json()
        assert health["data_origin"] == "owner_full_data"
        assert health["deployment_policy"] == "owner_full_data"
        assert health["policy_selected_by"] == "project_owner"
        assert health["is_synthetic_demo"] is False
        assert health["rag_retrieval_mode"] == "bm25_only"

        meta = client.get("/api/v1/meta/dataset").json()
        assert meta["data_origin"] == "owner_full_data"
        assert meta["is_synthetic_demo"] is False
        assert meta["counts"] == {
            "industries": 2,
            "companies": 6,
            "periods": 6,
            "metrics": 29,
            "sources": 133,
            "observations_total": 914,
            "observations_valid": 857,
            "observations_quarantined": 21,
            "observations_missing": 36,
            "validation_issues": 73,
        }

        # Banking sector context + RBI stats
        sec = client.get("/api/v1/analytics/banking/sector-context").json()
        assert len(sec["sector_context"]) == 6
        assert client.get("/api/v1/analytics/market-overview?industry_id=telecom&period_id=2025-Q2").status_code == 200

        # Deterministic insights including RBI sector divergence rule
        bank_insights = client.get("/api/v1/insights?industry_id=banking").json()
        assert any(it["rule_id"] == "BANK_SECTOR_SCALE_AND_CD_DIVERGENCE" for it in bank_insights["items"])

        # Evidence Explorer + path redaction preserved
        ev = client.get("/api/v1/evidence/observations?industry_id=banking&limit=10").json()
        assert ev["total"] == 606
        assert all(item["local_path"] is None for item in ev["items"])
        srcs = client.get("/api/v1/evidence/sources?industry_id=telecom").json()
        assert any(s["source_id"] == "trai_qpir_2026_q3" and s["valid_count"] == 21 for s in srcs["items"])
        assert all(s["local_path"] is None for s in srcs["items"])

        # Corporate Intelligence owner_full_data parity + local_path & yahoo filtering
        if (repo_root / "data" / "provider_cache" / "corporate_intelligence.duckdb").is_file():
            corp_ev = client.get("/api/v1/corporate/events?limit=10").json()
            assert corp_ev["total"] > 0 and corp_ev["items"]
            corp_docs = client.get("/api/v1/corporate/documents?entity_id=hdfc&limit=20").json()
            assert all(doc["local_path"] is None for doc in corp_docs["items"])
            corp_acts = client.get("/api/v1/corporate/actions?limit=200").json()
            assert all("yahoo" not in str(a["primary_provider"]).lower() for a in corp_acts["items"])
            corp_prov = client.get("/api/v1/corporate/providers/status").json()
            assert corp_prov["coverage"]["storage_ready"] is True
            assert corp_prov["coverage"]["counts"]["entities"] >= 8
            assert corp_prov["coverage"]["counts"]["events"] > 0

        # Data Integrity preserves all validation issues
        qual = client.get("/api/v1/quality/overview?industry_id=telecom").json()
        assert qual["counts"]["missing_count"] == 12
        assert len(qual["validation_issues"]) == 28

        # RAG BM25 index parity & search
        rag_status = client.get("/api/v1/rag/status").json()
        assert rag_status["bm25_ready"] is True
        assert rag_status["dataset_version_match"] is True
        assert rag_status["chunk_count"] == 5925
        assert "trai_qpir_2026_q3" not in rag_status["inaccessible_sources"]
        rag_search = client.post(
            "/api/v1/rag/search",
            json={"query": "Jio AirFiber 5G subscribers", "industry_id": "telecom"},
        )
        assert rag_search.status_code == 200 and rag_search.json()["evidence"]

        # AI Analyst deterministic SQL parity & security
        analyst_ok = client.post(
            "/api/v1/analyst/ask",
            json={"question": "What is Jio ARPU in 2026-Q3?", "industry_id": "telecom"},
        )
        assert analyst_ok.status_code == 200
        assert analyst_ok.json()["status"] == "answered"
        assert analyst_ok.json()["results"]

        # Research Studio saved reports + custom live generation (save_artifact still blocked)
        reports_list = client.get("/api/v1/reports/artifacts").json()
        assert reports_list["reports_dir"] == "reports"
        assert reports_list["total"] >= 5
        custom_gen = client.post(
            "/api/v1/reports/generate",
            json={
                "config": {
                    "industry_id": "telecom",
                    "company_ids": ["jio", "airtel", "vi"],
                    "reporting_period": "2026-Q3",
                    "research_depth": "executive",
                    "include_rag_evidence": True,
                }
            },
        )
        assert custom_gen.status_code == 200
        assert custom_gen.json()["validation"]["validation_passed"] is True

        selected_peers = client.post(
            "/api/v1/reports/generate",
            json={
                "config": {
                    "industry_id": "telecom",
                    "company_ids": ["jio", "airtel"],
                    "reporting_period": "2026-Q3",
                    "research_depth": "executive",
                    "selected_sections": ["executive_summary", "competitive_benchmarking"],
                    "include_rag_evidence": False,
                }
            },
        )
        assert selected_peers.status_code == 200
        selected_validation = selected_peers.json()["validation"]
        assert selected_validation["validation_passed"], selected_validation["findings"]

        save_blocked = client.post(
            "/api/v1/reports/generate",
            json={"config": {"industry_id": "telecom"}, "save_artifact": True},
        )
        assert save_blocked.status_code == 403
        assert save_blocked.json()["error"]["code"] == "REPORT_DISK_SAVE_DISABLED"

        # Evaluation Lab full parity for both telecom & banking
        for ind in ("telecom", "banking"):
            eval_latest = client.get(f"/api/v1/evaluation/latest?industry_id={ind}").json()
            assert eval_latest["evaluated"] is True and eval_latest["status"] == "ready"
            eval_cases = client.get(f"/api/v1/evaluation/cases?industry_id={ind}&limit=5").json()
            assert eval_cases["evaluated"] is True and eval_cases["total"] > 0
            eval_meta = client.get(f"/api/v1/evaluation/benchmark-meta?industry_id={ind}").json()
            assert eval_meta["available"] is True

        # Optional artifact integrity guard still trips on tampering
        first_eval = next((bundle_dir / "evaluation").glob("*.json"))
        first_eval.write_text("{}", encoding="utf-8")
        tampered = client.get("/api/v1/ready")
        assert tampered.status_code == 503
        assert tampered.json()["error"]["code"] == "PUBLIC_BUNDLE_UNAVAILABLE"


def test_public_concurrent_burst_under_constrained_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify v_kpi_timeseries at 64MB and cold concurrent multi-DB requests at 128MB succeed cleanly."""
    from concurrent.futures import ThreadPoolExecutor

    import duckdb

    bundle_dir = tmp_path / "constrained_bundle"
    res = build_public_deployment_bundle(
        tmp_path / "absent.duckdb",
        bundle_dir,
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
    )

    # 1) Optimized v_analytics_observations / v_kpi_timeseries fits inside 64MB single-thread DuckDB.
    con = duckdb.connect(
        str(res.output_db_path),
        read_only=True,
        config={"threads": 1, "memory_limit": "64MB"},
    )
    try:
        kpi_df = con.execute("SELECT * FROM v_kpi_timeseries WHERE industry_id = 'banking'").df()
        assert not kpi_df.empty
    finally:
        con.close()

    # 2) Cold concurrent burst across analytics + evidence + regulatory + health stays 200 under 128MB/1 thread.
    monkeypatch.setenv("QUANTOUR_DUCKDB_THREADS", "1")
    monkeypatch.setenv("QUANTOUR_DUCKDB_MEMORY_LIMIT", "128MB")
    monkeypatch.setenv("QUANTOUR_ANALYST_SQL_MEMORY_LIMIT", "128MB")

    reg_db = Path(res.regulatory_db_path) if getattr(res, "regulatory_db_path", None) else (bundle_dir / "regulatory_public.duckdb")
    reg_rag = bundle_dir / "rag" / "regulatory_index"
    settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        deployment_policy="owner_full_data",
        db_path=Path(res.output_db_path),
        regulatory_db_path=reg_db,
        regulatory_rag_index_dir=reg_rag,
        rag_index_dir=bundle_dir / "rag" / "index",
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        public_snapshot_manifest_path=Path(res.manifest_path),
    )
    app = create_app(settings)
    clear_ro_cache()

    paths = [
        "/api/v1/analytics/timeseries?industry_id=telecom&metric_id=revenue&scope_group=india_operator_reported",
        "/api/v1/analytics/timeseries?industry_id=banking&metric_id=deposits&scope_group=banking_standalone",
        "/api/v1/analytics/banking/deposits-advances?scope_group=banking_standalone",
        "/api/v1/analytics/banking/nii-nim?scope_group=banking_standalone",
        "/api/v1/analytics/banking/capital-adequacy?scope_group=banking_standalone",
        "/api/v1/evidence/observations?industry_id=banking&limit=500&offset=0",
        "/api/v1/evidence/sources?industry_id=banking",
        "/api/v1/regulatory/overview",
        "/api/v1/macro/fx?series_id=fx_usd_inr_ref",
        "/api/v1/macro/context",
        "/api/v1/macro/policy",
        "/api/v1/macro/liquidity",
        "/api/v1/macro/yields",
        "/api/v1/health",
    ]

    with TestClient(app) as client:
        def _hit(p: str) -> tuple[str, int]:
            resp = client.get(p)
            return p, resp.status_code

        with ThreadPoolExecutor(max_workers=14) as ex:
            results = list(ex.map(_hit, paths))
        assert all(code == 200 for _, code in results), results
        assert client.get("/api/v1/health").json()["database_ready"] is True


def test_corporate_public_bundle_owner_vs_strict_licensing(tmp_path: Path) -> None:
    """Verify corporate_public.duckdb packages cleanly in owner_full_data and is rejected in strict_licensing."""
    from datetime import date, datetime, timezone

    from quantour.corporate.models import CorporateActionRecord, CorporateAnnouncementRecord, CorporateDocumentRecord, CorporateEventRecord
    from quantour.corporate.storage import CorporateStore

    corp_src = tmp_path / "corp_src.duckdb"
    cstore = CorporateStore(db_path=corp_src)
    cstore.initialize()
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    cstore.upsert_announcements(
        [
            CorporateAnnouncementRecord(
                announcement_id="ann_pub_1",
                entity_id="hdfc",
                company_id="hdfc",
                provider="nse_corporate",
                exchange="NSE",
                original_source_id="nse_1",
                original_title="HDFC Bank Q3 Results",
                normalized_title="hdfc bank q3 results",
                original_category="Financial Results",
                normalized_category="financial_results",
                multi_label_categories=["financial_results"],
                publication_timestamp_utc=now,
                publication_timestamp_exchange=now.isoformat(),
                source_timezone="Asia/Kolkata",
                first_discovered_at_utc=now,
                acquired_at_utc=now,
                last_updated_at_utc=now,
                canonical_event_id="ev_pub_1",
                source_url="https://nsearchives.nseindia.com/corporate/test.pdf",
            )
        ]
    )
    cstore.replace_entity_events(
        "hdfc",
        [
            CorporateEventRecord(
                event_id="ev_pub_1",
                entity_id="hdfc",
                company_id="hdfc",
                event_type="financial_results",
                primary_category="financial_results",
                categories=["financial_results"],
                materiality="financial_results",
                canonical_title="HDFC Bank Q3 Results",
                publication_timestamp_utc=now,
                publication_timestamp_exchange=now.isoformat(),
                providers=["nse_corporate"],
            )
        ],
        [],
    )
    cstore.upsert_actions(
        [
            CorporateActionRecord(
                action_id="act_nse_1",
                entity_id="hdfc",
                company_id="hdfc",
                action_type="dividend",
                original_description="Dividend Rs 13",
                ex_date=date(2026, 6, 19),
                dividend_amount=13.0,
                primary_provider="nse_corporate",
            ),
            CorporateActionRecord(
                action_id="act_yahoo_1",
                entity_id="hdfc",
                company_id="hdfc",
                action_type="dividend",
                original_description="Yahoo dividend",
                ex_date=date(2026, 6, 19),
                dividend_amount=13.0,
                primary_provider="yahoo_actions",
            ),
        ]
    )
    cstore.upsert_documents(
        [
            CorporateDocumentRecord(
                document_id="doc_pub_1",
                entity_id="hdfc",
                company_id="hdfc",
                provider="nse_corporate",
                document_type="financial_results",
                file_format="pdf",
                title="HDFC Result PDF",
                local_path="/tmp/secret/host/hdfc.pdf",
                lifecycle_status="indexed",
                acquired_at_utc=now,
            )
        ]
    )

    fixtures = _create_restricted_source_fixture(tmp_path)
    owner_dir = tmp_path / "owner_corp"
    owner_res = build_public_deployment_bundle(
        fixtures["db"],
        owner_dir,
        source_rag_index_dir=fixtures["rag"],
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=None,
        source_eval_dir=None,
        source_benchmark_dir=None,
        source_regulatory_db_path=None,
        source_regulatory_rag_dir=None,
        source_corporate_db_path=corp_src,
        web_public_dir=None,
        fail_if_empty=True,
        deployment_policy="owner_full_data",
    )
    assert owner_res.corporate_data_origin == "owner_full_data"
    assert owner_res.corporate_events_included == 1

    pub_settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        deployment_policy="owner_full_data",
        public_snapshot_manifest_path=Path(owner_res.manifest_path),
    )
    with TestClient(create_app(pub_settings)) as client:
        entities = client.get("/api/v1/corporate/entities")
        assert entities.status_code == 200
        assert any(entity["entity_id"] == "hdfc" for entity in entities.json()["items"])
        events = client.get("/api/v1/corporate/events?limit=60")
        assert events.status_code == 200
        assert [event["event_id"] for event in events.json()["items"]] == ["ev_pub_1"]
        acts = client.get("/api/v1/corporate/actions").json()["items"]
        assert [a["action_id"] for a in acts] == ["act_nse_1"]
        docs = client.get("/api/v1/corporate/documents").json()["items"]
        assert docs[0]["local_path"] is None
        prov = client.get("/api/v1/corporate/providers/status").json()
        assert prov["coverage"]["storage_ready"] is True
        assert prov["coverage"]["counts"]["events"] == 1

        wal = owner_dir / "corporate_public.duckdb.wal"
        wal.touch()
        assert client.get("/api/v1/corporate/events").status_code == 503
        wal.unlink()

    # A public API must never fall back to an unverified local provider cache.
    with TestClient(create_app(pub_settings.model_copy(update={"corporate_db_path": corp_src}))) as client:
        assert client.get("/api/v1/corporate/entities").status_code == 503

    strict_dir = tmp_path / "strict_corp"
    strict_res = build_public_deployment_bundle(
        fixtures["db"],
        strict_dir,
        source_rag_index_dir=fixtures["rag"],
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=None,
        source_eval_dir=None,
        source_benchmark_dir=None,
        source_regulatory_db_path=None,
        source_regulatory_rag_dir=None,
        source_corporate_db_path=corp_src,
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
        deployment_policy="strict_licensing",
    )
    assert strict_res.corporate_data_origin == "excluded"
    assert not (strict_dir / "corporate_public.duckdb").exists()

    # Copying corporate_public.duckdb into a strict_licensing bundle must fail closed with 503
    import shutil as _shutil

    strict_settings = ApiSettings(
        environment="production",
        deployment_mode="public",
        deployment_policy="strict_licensing",
        public_snapshot_manifest_path=Path(strict_res.manifest_path),
    )
    with TestClient(create_app(strict_settings)) as strict_client:
        assert strict_client.get("/api/v1/ready").status_code == 200
        coverage = strict_client.get("/api/v1/corporate/providers/status").json()["coverage"]
        assert coverage["storage_ready"] is False
        _shutil.copy2(owner_dir / "corporate_public.duckdb", strict_dir / "corporate_public.duckdb")
        assert strict_client.get("/api/v1/ready").status_code == 503
