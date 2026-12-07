"""Phase 4 FastAPI contract, error-envelope, read-only DuckDB, and numeric parity tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest

from quantour.analytics.engine import (
    compare_entities,
    compute_cagr,
    compute_growth_series,
    compute_peer_aggregates,
    compute_peer_ranking,
)
from quantour.api.config import ApiSettings
from quantour.api.dependencies import get_ro_db
from quantour.api.main import app, create_app
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import open_analytics_db
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_ebitda_margin,
    analyze_market_share,
    benchmark_arpu,
    compare_indas116_vs_cash_ebitda,
    decompose_revenue_growth,
)
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER, generate_telecom_insights

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
OPENAPI_SNAPSHOT_PATH = REPO_ROOT / "quantour" / "api" / "openapi.json"


@pytest.fixture(scope="module")
def db_integrity_guard() -> dict[str, str]:
    """Snapshot DuckDB bytes and SHA-256 before API tests and verify bit-for-bit equality after."""
    before_bytes = REPO_DB.read_bytes()
    before_sha = hashlib.sha256(before_bytes).hexdigest()
    yield {"sha256": before_sha, "size": str(len(before_bytes))}
    after_bytes = REPO_DB.read_bytes()
    after_sha = hashlib.sha256(after_bytes).hexdigest()
    assert after_sha == before_sha, "Read-only API tests mutated quantour.duckdb SHA-256!"
    assert after_bytes == before_bytes, "Read-only API tests mutated quantour.duckdb bytes!"


@pytest.fixture(scope="module")
def client(db_integrity_guard: dict[str, str]) -> TestClient:
    """FastAPI TestClient backed by the repository's read-only DuckDB."""
    return TestClient(app)


def _assert_error_envelope(
    resp,
    *,
    expected_status: int,
    expected_code: str,
    expected_path: str | None = None,
) -> dict:
    assert resp.status_code == expected_status, f"Expected {expected_status}, got {resp.status_code}: {resp.text}"
    payload = resp.json()
    assert "error" in payload
    err = payload["error"]
    assert err["code"] == expected_code
    assert err["status_code"] == expected_status
    assert isinstance(err["message"], str) and err["message"]
    if expected_path is not None:
        assert err["path"] == expected_path
    return err


def test_system_root_health_meta_docs_and_openapi(client: TestClient) -> None:
    root = client.get("/")
    assert root.status_code == 200
    root_data = root.json()
    assert root_data["read_only"] is True
    assert root_data["links"]["health"] == "/api/v1/health"
    assert root_data["links"]["industries"] == "/api/v1/industries"

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["database_ready"] is True
    assert h["read_only"] is True
    assert h["supported_industries"] == ["telecom", "banking"]
    assert len(h["dataset_version"]) == 16

    meta = client.get("/api/v1/meta/dataset")
    assert meta.status_code == 200
    m = meta.json()
    assert m["read_only"] is True
    assert m["dataset_version"] == h["dataset_version"]
    assert m["supported_industries"] == ["telecom", "banking"]
    assert m["counts"] == {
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
    assert m["period_span"] == {
        "min_period_id": "2025-Q2",
        "max_period_id": "2026-Q3",
        "period_count": 6,
    }
    assert m["non_causal_disclaimer"] == NON_CAUSAL_DISCLAIMER

    openapi_resp = client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    live_spec = openapi_resp.json()
    stored_spec = json.loads(OPENAPI_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert live_spec == stored_spec

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200
    assert "Swagger UI" in docs_resp.text


def test_cors_headers_for_frontend_origins(client: TestClient) -> None:
    for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
        resp = client.get("/api/v1/health", headers={"Origin": origin})
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == origin

        preflight = client.options(
            "/api/v1/analytics/market-overview",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == origin


def test_catalog_endpoints_and_unsupported_industries(client: TestClient) -> None:
    ind_resp = client.get("/api/v1/industries")
    assert ind_resp.status_code == 200
    ind_data = ind_resp.json()
    assert ind_data["total"] == 2
    by_ind = {item["industry_id"]: item for item in ind_data["items"]}
    assert set(by_ind.keys()) == {"telecom", "banking"}
    assert by_ind["telecom"]["company_count"] == 3
    assert by_ind["telecom"]["metric_count"] == 8
    assert by_ind["telecom"]["valid_observation_count"] == 281
    assert by_ind["banking"]["company_count"] == 3
    assert by_ind["banking"]["metric_count"] == 21
    assert by_ind["banking"]["valid_observation_count"] == 576

    for bad_path in (
        "/api/v1/industries/it_services/companies",
        "/api/v1/industries/retail/metrics",
        "/api/v1/industries/it_services/periods",
        "/api/v1/industries/retail/scopes",
    ):
        _assert_error_envelope(
            client.get(bad_path),
            expected_status=404,
            expected_code="UNSUPPORTED_INDUSTRY",
            expected_path=bad_path,
        )

    comp_resp = client.get("/api/v1/industries/telecom/companies")
    assert comp_resp.status_code == 200
    comp_ids = [c["company_id"] for c in comp_resp.json()["items"]]
    assert comp_ids == ["airtel", "jio", "vi"]

    periods_resp = client.get("/api/v1/industries/telecom/periods")
    assert periods_resp.status_code == 200
    period_items = periods_resp.json()["items"]
    assert [p["period_id"] for p in period_items] == [
        "2025-Q2",
        "2025-Q3",
        "2025-Q4",
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
    ]
    assert [p["period_seq"] for p in period_items] == [1, 2, 3, 4, 5, 6]

    metrics_resp = client.get("/api/v1/industries/telecom/metrics")
    assert metrics_resp.status_code == 200
    metrics_by_id = {m["metric_id"]: m for m in metrics_resp.json()["items"]}
    assert set(metrics_by_id) == {
        "revenue",
        "ebitda",
        "ebitda_margin",
        "arpu",
        "subscribers",
        "capex",
        "market_share",
        "rural_wireless_mix",
    }
    assert metrics_by_id["revenue"]["is_peer_summable"] is True
    assert metrics_by_id["revenue"]["is_additive_over_time"] is True
    assert metrics_by_id["arpu"]["is_peer_summable"] is False
    assert metrics_by_id["ebitda_margin"]["is_peer_summable"] is False

    scopes_resp = client.get("/api/v1/industries/telecom/scopes")
    assert scopes_resp.status_code == 200
    scopes_data = scopes_resp.json()
    assert scopes_data["total_series"] == 48
    assert scopes_data["peer_comparable_series"] == 36
    group_ids = {g["scope_group"] for g in scopes_data["scope_groups"]}
    assert {
        "india_operator_reported",
        "airtel_consolidated_group",
        "jpl_digital_consolidated",
        "pre_indas116_cash",
        "trai_regulatory_wireless",
    }.issubset(group_ids)


def test_market_overview_contracts_and_numeric_parity(client: TestClient) -> None:
    resp = client.get("/api/v1/analytics/market-overview")
    assert resp.status_code == 200
    ov = resp.json()

    assert ov["industry_id"] == "telecom"
    assert ov["period_id"] == "2026-Q3"
    assert ov["scope_group"] == "india_operator_reported"
    assert ov["is_full_market_total"] is False
    assert ov["non_causal_disclaimer"] == NON_CAUSAL_DISCLAIMER

    kpis = ov["headline_kpis"]
    assert kpis["is_full_market_total"] is False
    assert kpis["revenue_aggregate"]["aggregate_sum"] == pytest.approx(78134.1, abs=1e-6)
    assert kpis["revenue_aggregate"]["companies"] == ["airtel", "jio", "vi"]
    assert kpis["ebitda_aggregate"]["aggregate_sum"] == pytest.approx(44359.5, abs=1e-6)
    assert kpis["ebitda_margin_weighted"]["weighted_mean"] == pytest.approx(56.784495, abs=1e-5)

    # JPL consolidated ARPU is isolated from india_operator_reported peer benchmark
    arpu_bench = kpis["arpu_benchmark"]
    assert [r["company_id"] for r in arpu_bench["rankings"]] == ["airtel", "vi"]
    jpl_ref = kpis["jpl_reference_arpu"]
    assert jpl_ref is not None
    assert jpl_ref["company_id"] == "jio"
    assert jpl_ref["reporting_scope"] == "digital_services_jpl"
    assert jpl_ref["scope_group"] == "jpl_digital_consolidated"
    assert jpl_ref["value"] == pytest.approx(218.8, abs=1e-6)

    # Direct numeric parity with Phase 3 analytics engine
    with open_analytics_db(REPO_DB) as ro_db:
        py_rev = compute_peer_aggregates(
            metric_id="revenue",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            include_sum=True,
            db=ro_db,
        )
        py_margin = analyze_ebitda_margin(
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db=ro_db,
        )["peer_aggregates_by_period"][0]
        py_arpu = benchmark_arpu(
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db=ro_db,
        )
        py_ms = analyze_market_share(db=ro_db)

    assert kpis["revenue_aggregate"]["aggregate_sum"] == pytest.approx(py_rev.aggregate_sum, abs=1e-6)
    assert kpis["ebitda_margin_weighted"]["weighted_mean"] == pytest.approx(py_margin["weighted_mean"], abs=1e-6)
    assert arpu_bench["aggregate"]["weighted_mean"] == pytest.approx(
        py_arpu["aggregate"]["weighted_mean"], abs=1e-6
    )

    hhi_by_period = {h["period"]: h for h in ov["trai_market_share"]["hhi_concentration"]}
    assert hhi_by_period["2026-Q3"]["status"] == "ok"
    assert hhi_by_period["2025-Q4"]["status"] == "insufficient_data"
    assert hhi_by_period["2026-Q2"]["status"] == "ok"
    assert hhi_by_period["2026-Q2"]["hhi_lower_bound"] == pytest.approx(3242.17, abs=0.01)
    assert hhi_by_period["2026-Q2"]["hhi_upper_bound"] == pytest.approx(3293.58, abs=0.01)
    assert ov["trai_market_share"]["latest_valid_hhi"]["period"] == "2026-Q3"

    py_hhi_26q2 = next(h for h in py_ms["hhi_concentration"] if h["period"] == "2026-Q2")
    assert hhi_by_period["2026-Q2"]["hhi_lower_bound"] == pytest.approx(py_hhi_26q2["hhi_lower_bound"], abs=1e-6)
    assert hhi_by_period["2026-Q2"]["hhi_upper_bound"] == pytest.approx(py_hhi_26q2["hhi_upper_bound"], abs=1e-6)

    matching = [
        item for item in generate_telecom_insights(db_path=REPO_DB)
        if item.scope_group == ov["scope_group"]
        and item.period_range.replace("->", "..").split("..")[-1] == ov["period_id"]
    ]
    assert ov["total_insights_count"] == len(matching)
    assert [item["insight_id"] for item in ov["top_insights"]] == [item.insight_id for item in matching[:5]]
    assert len(ov["top_insights"]) == 5

    # Switching period_id cleanly returns 2026-Q2 overview
    ov_q2 = client.get("/api/v1/analytics/market-overview?period_id=2026-Q2")
    assert ov_q2.status_code == 200
    assert ov_q2.json()["period_id"] == "2026-Q2"


def test_historical_overview_excludes_future_and_other_scopes(client: TestClient) -> None:
    overview = client.get(
        "/api/v1/analytics/market-overview",
        params={"period_id": "2025-Q4", "scope_group": "airtel_consolidated_group"},
    ).json()
    assert overview["headline_kpis"]["revenue_aggregate"]["companies"] == ["airtel"]
    assert overview["trai_market_share"]["latest_valid_hhi"]["period"] == "2025-Q3"
    assert overview["top_insights"] == []
    assert overview["total_insights_count"] == 0


def test_timeseries_growth_benchmarks_matrix_and_compare_parity(client: TestClient) -> None:
    # 1. Timeseries includes the backfilled June-quarter capex and a 1Y CAGR override.
    ts_resp = client.get(
        "/api/v1/analytics/timeseries",
        params={
            "metric_id": "capex",
            "company_ids": "vi",
            "reporting_scope": "consolidated_india",
            "min_cagr_periods": 5,
            "min_cagr_years": 1.0,
        },
    )
    assert ts_resp.status_code == 200
    ts = ts_resp.json()
    by_period = {g["period"]: g for g in ts["growth_series"]}
    assert by_period["2026-Q3"]["qoq_pct"] == pytest.approx((3946 / 1930 - 1) * 100)
    assert by_period["2026-Q3"]["yoy_pct"] is not None
    assert ts["cagr_results"][0]["status"] == "ok"

    # Default strict CAGR (8 quarters / 2.0 years) remains insufficient_data
    ts_strict = client.get(
        "/api/v1/analytics/timeseries",
        params={"metric_id": "revenue", "company_ids": "airtel", "reporting_scope": "india_mobile"},
    )
    assert ts_strict.status_code == 200
    assert ts_strict.json()["cagr_results"][0]["status"] == "insufficient_data"

    # Parity on growth series
    with open_analytics_db(REPO_DB) as ro_db:
        py_growth = compute_growth_series(
            metric_id="capex",
            company_id="vi",
            reporting_scope="consolidated_india",
            db=ro_db,
        )
        py_cagr = compute_cagr(
            company_id="vi",
            metric_id="capex",
            reporting_scope="consolidated_india",
            min_periods=5,
            min_years=1.0,
            db=ro_db,
        )
        py_rank = compute_peer_ranking(
            metric_id="ebitda_margin",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db=ro_db,
        )
        py_cmp = compare_entities(
            company_a="airtel",
            company_b="vi",
            metric_id="ebitda_margin",
            period_id="2026-Q3",
            scope_group="india_operator_reported",
            db=ro_db,
        )

    assert by_period["2026-Q3"]["yoy_pct"] == pytest.approx(
        next(g.yoy_pct for g in py_growth if g.period == "2026-Q3"),
        abs=1e-6,
    )
    assert ts["cagr_results"][0]["cagr_pct"] == pytest.approx(py_cagr.cagr_pct, abs=1e-6)

    # 2. Growth endpoint
    gr_resp = client.get(
        "/api/v1/analytics/growth",
        params={
            "metric_id": "revenue",
            "scope_group": "india_operator_reported",
            "company_id": "airtel",
            "start_period_id": "2025-Q2",
            "end_period_id": "2026-Q3",
        },
    )
    assert gr_resp.status_code == 200
    gr = gr_resp.json()
    assert gr["status"] == "ok"
    assert len(gr["growth_series"]) == 6
    assert len(gr["period_comparisons"]) == 1
    assert gr["period_comparisons"][0]["abs_change"] == pytest.approx(3546.5, abs=1e-6)

    # 3. Benchmarks + Benchmark Matrix + Compare Entities
    bench_resp = client.get(
        "/api/v1/analytics/benchmarks",
        params={
            "metric_id": "ebitda_margin",
            "period_id": "2026-Q3",
            "scope_group": "india_operator_reported",
        },
    )
    assert bench_resp.status_code == 200
    bench = bench_resp.json()
    assert [r["company_id"] for r in bench["rankings"]] == [r.company_id for r in py_rank]
    for api_r, py_r in zip(bench["rankings"], py_rank):
        assert api_r["value"] == pytest.approx(py_r.value, abs=1e-6)
        assert api_r["rank"] == py_r.rank

    matrix_resp = client.get(
        "/api/v1/analytics/benchmarks/matrix",
        params={"metric_id": "revenue", "scope_group": "india_operator_reported"},
    )
    assert matrix_resp.status_code == 200
    matrix = matrix_resp.json()
    assert len(matrix["periods"]) == 6
    assert len(matrix["coverage_cells"]) > 0

    cmp_resp = client.get(
        "/api/v1/analytics/compare/entities",
        params={
            "company_a": "airtel",
            "company_b": "vi",
            "metric_id": "ebitda_margin",
            "period_id": "2026-Q3",
            "scope_group": "india_operator_reported",
        },
    )
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["status"] == "ok"
    assert cmp_data["pp_change"] == pytest.approx(py_cmp.pp_change, abs=1e-6)
    assert cmp_data["bps_change"] == pytest.approx(py_cmp.bps_change, abs=1e-6)
    assert cmp_data["pct_change"] == pytest.approx(py_cmp.pct_change, abs=1e-6)


def test_telecom_specialized_endpoints_and_parity(client: TestClient) -> None:
    ms_resp = client.get("/api/v1/analytics/telecom/market-share")
    assert ms_resp.status_code == 200
    ms = ms_resp.json()
    assert ms["latest_valid_hhi"]["period"] == "2026-Q3"
    assert len(ms["quarantined_records"]) >= 4

    decomp_resp = client.get(
        "/api/v1/analytics/telecom/decomposition",
        params={"start_period_id": "2025-Q2", "end_period_id": "2026-Q3"},
    )
    assert decomp_resp.status_code == 200
    decomp_items = {
        (i["company_id"], i["reporting_scope"]): i for i in decomp_resp.json()["items"]
    }
    assert decomp_items[("airtel", "consolidated_group")]["status"] == "blocked"
    assert decomp_items[("jio", "rjil_standalone")]["status"] == "insufficient_data"

    with open_analytics_db(REPO_DB) as ro_db:
        for comp, rscope in (
            ("airtel", "india_mobile"),
            ("vi", "consolidated_india"),
            ("jio", "digital_services_jpl"),
        ):
            item = decomp_items[(comp, rscope)]
            assert item["status"] == "ok"
            py_d = decompose_revenue_growth(
                company_id=comp,
                reporting_scope=rscope,
                start_period_id="2025-Q2",
                end_period_id="2026-Q3",
                db=ro_db,
            )
            assert item["reported_revenue_change"] == pytest.approx(py_d.reported_revenue_change, abs=1e-6)
            assert item["model_revenue_change"] == pytest.approx(py_d.model_revenue_change, abs=1e-6)
            assert item["subscriber_effect"] == pytest.approx(py_d.subscriber_effect, abs=1e-6)
            assert item["arpu_effect"] == pytest.approx(py_d.arpu_effect, abs=1e-6)
            assert item["interaction_effect"] == pytest.approx(py_d.interaction_effect, abs=1e-6)

        py_indas = compare_indas116_vs_cash_ebitda(company_id="vi", db=ro_db)
        py_capex = analyze_capex_intensity(scope_group="india_operator_reported", db=ro_db)

    indas_resp = client.get("/api/v1/analytics/telecom/indas116-reconciliation", params={"company_id": "vi"})
    assert indas_resp.status_code == 200
    indas = indas_resp.json()
    assert indas["status"] == "ok"
    assert len(indas["items"]) == len(py_indas) == 6
    for api_i, py_i in zip(indas["items"], py_indas):
        assert api_i["value"]["accounting_margin_wedge_pp"] == pytest.approx(
            py_i.value["accounting_margin_wedge_pp"], abs=1e-6
        )

    capex_resp = client.get("/api/v1/analytics/telecom/capex-intensity")
    assert capex_resp.status_code == 200
    capex = capex_resp.json()
    assert capex["ok_count"] == 12
    assert capex["insufficient_data_count"] == 6
    assert len(capex["items"]) == len(py_capex) == 18


def test_insights_filters_citations_and_parity(client: TestClient) -> None:
    resp = client.get("/api/v1/insights")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 10
    assert data["non_causal_disclaimer"] == NON_CAUSAL_DISCLAIMER

    with open_analytics_db(REPO_DB) as ro_db:
        py_insights = generate_telecom_insights(db=ro_db)
    assert [i["insight_id"] for i in data["items"]] == [i.insight_id for i in py_insights]
    for item in data["items"]:
        assert len(item["sources"]) >= 1
        assert item["non_causal_note"]

    # Filter by company, category, metric, period
    assert client.get("/api/v1/insights", params={"company_id": "vi"}).json()["total"] >= 1
    cat_resp = client.get("/api/v1/insights", params={"category": "accounting_reconciliation"})
    assert cat_resp.status_code == 200
    assert all(i["category"] == "accounting_reconciliation" for i in cat_resp.json()["items"])
    assert cat_resp.json()["total"] >= 1

    met_resp = client.get("/api/v1/insights", params={"metric_id": "market_share"})
    assert met_resp.status_code == 200
    assert met_resp.json()["total"] >= 1

    per_resp = client.get("/api/v1/insights", params={"period_id": "2026-Q3"})
    assert per_resp.status_code == 200
    assert per_resp.json()["total"] >= 1


def test_evidence_observations_and_sources_contracts(client: TestClient) -> None:
    obs_resp = client.get(
        "/api/v1/evidence/observations",
        params={"validation_status": "quarantined", "limit": 5, "offset": 0},
    )
    assert obs_resp.status_code == 200
    obs_data = obs_resp.json()
    assert obs_data["total"] == 15
    assert len(obs_data["items"]) == 5

    first_id = obs_data["items"][0]["observation_id"]
    single_obs = client.get(f"/api/v1/evidence/observations/{first_id}")
    assert single_obs.status_code == 200
    assert single_obs.json()["observation_id"] == first_id

    search_resp = client.get(
        "/api/v1/evidence/observations",
        params={"search": "M2M", "validation_status": "quarantined"},
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] >= 1

    sources_resp = client.get("/api/v1/evidence/sources")
    assert sources_resp.status_code == 200
    sources = sources_resp.json()
    assert sources["total"] == 29

    cached_sources = [s for s in sources["items"] if s["download_status"] == "cached"]
    assert len(cached_sources) == 29
    for src in cached_sources:
        assert src["document_url"]
        assert src["sha256_checksum"] and len(src["sha256_checksum"]) == 64

    qpir = client.get("/api/v1/evidence/sources/trai_qpir_2026_q3")
    assert qpir.status_code == 200
    qpir_data = qpir.json()
    assert qpir_data["source"]["download_status"] == "cached"
    assert qpir_data["source"]["document_url"].endswith("QPIR_01122026.pdf")
    assert qpir_data["observation_count"] == 21

    pr_sub = client.get("/api/v1/evidence/sources/trai_sub_pr_2026_q3")
    assert pr_sub.status_code == 200
    pr_data = pr_sub.json()
    assert pr_data["source"]["download_status"] == "cached"
    assert pr_data["observation_count"] == 6
    assert all(obs["validation_status"] == "quarantined" for obs in pr_data["observations"])

    _assert_error_envelope(
        client.get("/api/v1/evidence/observations/nonexistent_obs_999"),
        expected_status=404,
        expected_code="OBSERVATION_NOT_FOUND",
    )
    _assert_error_envelope(
        client.get("/api/v1/evidence/sources/nonexistent_src_999"),
        expected_status=404,
        expected_code="SOURCE_NOT_FOUND",
    )


def test_quality_overview_counts_and_only_gaps(client: TestClient) -> None:
    resp = client.get("/api/v1/quality/overview")
    assert resp.status_code == 200
    q = resp.json()

    counts = q["counts"]
    assert counts["total_observations"] == 308
    assert counts["valid_count"] == 281
    assert counts["quarantined_count"] == 15
    assert counts["missing_count"] == 12
    assert counts["coverage_cells_total"] == 318
    assert (
        counts["validation_errors"] + counts["validation_warnings"] + counts["validation_info"]
        == 28
    )
    assert len(q["coverage_matrix"]) == 318
    assert len(q["quarantined_records"]) == 15
    assert len(q["missing_records"]) == 12
    assert len(q["validation_issues"]) == 28
    assert len(q["unresolved_limitations"]) >= 5

    gaps_only = client.get("/api/v1/quality/overview", params={"only_gaps": True})
    assert gaps_only.status_code == 200
    gap_cells = gaps_only.json()["coverage_matrix"]
    assert len(gap_cells) == 318 - counts["coverage_valid_count"]
    assert all(cell["coverage_status"] != "valid" for cell in gap_cells)


def test_error_states_invalid_params_and_comparability_guards(client: TestClient) -> None:
    # Unknown metric / period / scope_group / company -> 404
    _assert_error_envelope(
        client.get("/api/v1/analytics/timeseries", params={"metric_id": "nonexistent_metric"}),
        expected_status=404,
        expected_code="UNKNOWN_METRIC",
    )
    _assert_error_envelope(
        client.get("/api/v1/analytics/market-overview", params={"period_id": "2099-Q1"}),
        expected_status=404,
        expected_code="UNKNOWN_PERIOD",
    )
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/benchmarks",
            params={"metric_id": "revenue", "period_id": "2026-Q3", "scope_group": "invalid_scope_grp"},
        ),
        expected_status=404,
        expected_code="UNKNOWN_SCOPE_GROUP",
    )
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/benchmarks",
            params={"metric_id": "revenue", "period_id": "2026-Q3", "company_ids": "bsnl"},
        ),
        expected_status=404,
        expected_code="UNKNOWN_COMPANY",
    )

    # Reversed period range on /growth -> 400 INVALID_PERIOD_RANGE
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/growth",
            params={
                "metric_id": "revenue",
                "scope_group": "india_operator_reported",
                "start_period_id": "2026-Q3",
                "end_period_id": "2025-Q2",
            },
        ),
        expected_status=400,
        expected_code="INVALID_PERIOD_RANGE",
    )

    # include_sum=true on non-additive ARPU -> 422 COMPARABILITY_ERROR
    err_sum = _assert_error_envelope(
        client.get(
            "/api/v1/analytics/benchmarks",
            params={
                "metric_id": "arpu",
                "period_id": "2026-Q3",
                "scope_group": "india_operator_reported",
                "include_sum": True,
                "strict": True,
            },
        ),
        expected_status=422,
        expected_code="COMPARABILITY_ERROR",
    )
    assert len(err_sum["diagnostics"]) >= 1

    # Mixing incompatible scopes (strict=true, no scope_group) -> 422 COMPARABILITY_ERROR
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/benchmarks",
            params={"metric_id": "arpu", "period_id": "2026-Q3", "strict": True},
        ),
        expected_status=422,
        expected_code="COMPARABILITY_ERROR",
    )
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/compare/entities",
            params={
                "company_a": "airtel",
                "company_b": "jio",
                "metric_id": "arpu",
                "period_id": "2026-Q3",
            },
        ),
        expected_status=422,
        expected_code="COMPARABILITY_ERROR",
    )

    # FastAPI query validation error -> 422 REQUEST_VALIDATION_ERROR
    _assert_error_envelope(
        client.get(
            "/api/v1/analytics/benchmarks",
            params={"metric_id": "revenue", "period_id": "2026-Q3", "tie_method": "bogus"},
        ),
        expected_status=422,
        expected_code="REQUEST_VALIDATION_ERROR",
    )


def test_missing_db_503_and_writable_db_403_via_app_factory(tmp_path: Path) -> None:
    missing_db = tmp_path / "does_not_exist.duckdb"
    missing_app = create_app(ApiSettings(db_path=missing_db))
    missing_client = TestClient(missing_app)
    _assert_error_envelope(
        missing_client.get("/api/v1/health"),
        expected_status=503,
        expected_code="DATABASE_UNAVAILABLE",
        expected_path="/api/v1/health",
    )

    # Copy DuckDB to tmp_path and inject a writable handle to verify PermissionError -> 403
    tmp_db = tmp_path / "copy.duckdb"
    shutil.copy2(REPO_DB, tmp_db)
    writable_app = create_app(ApiSettings(db_path=tmp_db))

    def _yield_writable_db():
        rw_db = QuantourDatabase(tmp_db, read_only=False)
        try:
            yield rw_db
        finally:
            rw_db.close()

    writable_app.dependency_overrides[get_ro_db] = _yield_writable_db
    rw_client = TestClient(writable_app)
    _assert_error_envelope(
        rw_client.get("/api/v1/health"),
        expected_status=403,
        expected_code="READONLY_PERMISSION_DENIED",
        expected_path="/api/v1/health",
    )
    _assert_error_envelope(
        rw_client.get("/api/v1/analytics/market-overview"),
        expected_status=403,
        expected_code="READONLY_PERMISSION_DENIED",
        expected_path="/api/v1/analytics/market-overview",
    )
