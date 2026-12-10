"""Comprehensive verification suite for Quantour Part 3: Regulatory & Macroeconomic Intelligence.

Includes:
- Unit & fixture tests (zero network dependencies, temporary DuckDB) covering:
  * Unified registry YAML integrity & FX JPY per-100 scaling rules
  * RBI ReferenceRateArchive HTML table parsing & HBS/SIBC hierarchical sectoral parsing
  * RBI MMO sign convention preservation (+ = injection/deficit in Sec F vs + = surplus in Sec I)
  * Yield scope segregation (SGL secondary vs primary auction cutoff vs FBIL 10Y par, no curve interpolation)
  * CPI Base-2012 vs Base-2024 isolation
  * TRAI monthly methodology breaks (2025 FWA split & Dec 2025 Airtel +71.72M M2M break) & inroamer VLR >100%
  * Validators, Stock vs Flow temporal resampling, point-in-time `as_of_date`, revision tracking & partial cursor safety
  * Cadence-aware freshness (monthly TRAI not marked stale at 7 days)
  * FastAPI routes, loopback-only local acquisition guards, MCP 11-tool baseline parity + `--regulatory` opt-in,
    AI Analyst deterministic routing + advice refusal, CLI, Textual Terminal `#regulatory` tab, and all 6 Report presets.
- `@pytest.mark.live_source` tests verifying the populated real-source DuckDB & BM25 index alongside untouched Part 1 & baseline DBs.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
import io
import json
from pathlib import Path
import zipfile

import duckdb
from fastapi.testclient import TestClient
import pytest

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.cli import main as cli_main
from quantour.intelligence.analyst import AnalystOrchestrator
from quantour.mcp.server import create_mcp_server
from quantour.regulatory.providers.rbi import (
    RbiRegulatoryProvider,
    _match_sectoral_series,
    _parse_fx_archive_table,
)
from quantour.regulatory.providers.trai import _parse_trai_period_and_pub_date
from quantour.regulatory.registry import get_regulatory_registry
from quantour.regulatory.reports import REGULATORY_REPORT_SPECS, generate_regulatory_report
from quantour.regulatory.service import RegulatoryService
from quantour.regulatory.storage import RegulatoryStore
from quantour.regulatory.temporal import diagnose_missing_dates, resample_series
from quantour.regulatory.validators import validate_regulatory_observations

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_DB_PATH = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
REG_DB_PATH = REPO_ROOT / "data" / "provider_cache" / "regulatory_intelligence.duckdb"
REG_INDEX_DIR = REPO_ROOT / "data" / "rag" / "regulatory_index"


def _seed_sample_service(tmp_path: Path) -> RegulatoryService:
    db_path = tmp_path / "reg_test.duckdb"
    store = RegulatoryStore(db_path=db_path, read_only=False)
    svc = RegulatoryService(store=store, allow_market_cache=False)
    svc.ensure_initialized()

    # Seed realistic FX (including JPY scaled per 100 -> *0.01), Policy, Liquidity, Yields, Banking, Sectoral, TRAI
    rbi = svc.rbi
    obs = []
    # FX over Dec 2025 .. Dec 2026
    for i, (d_str, usd, jpy100) in enumerate([
        ("2025-12-31", 89.50, 56.80),
        ("2026-11-30", 93.10, 58.90),
        ("2026-12-04", 93.95, 59.10),
        ("2026-12-07", 94.01, 59.20),
        ("2026-12-08", 94.125, 59.40),
    ]):
        d = date.fromisoformat(d_str)
        obs.append(rbi._make_obs("fx_usd_inr_ref", d, usd, source_url="https://www.rbi.org.in/Scripts/ReferenceRateArchive.aspx", publication_date=d))
        obs.append(rbi._make_obs("fx_jpy_inr_ref", d, jpy100, source_url="https://www.rbi.org.in/Scripts/ReferenceRateArchive.aspx", publication_date=d))

    # Policy corridor
    for d_str, repo, sdf, msf, crr in [
        ("2025-06-06", 5.50, 5.25, 5.75, 4.0),
        ("2025-12-05", 5.25, 5.00, 5.50, 3.0),
    ]:
        d = date.fromisoformat(d_str)
        obs.append(rbi._make_obs("policy_repo_rate", d, repo, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("sdf_rate", d, sdf, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("msf_rate", d, msf, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("crr_ratio", d, crr, source_url="https://www.rbi.org.in/"))

    # Liquidity (preserve RBI Sec F negative = surplus vs Sec I positive = durable surplus)
    obs.append(rbi._make_obs("net_liquidity_outstanding", date(2026, 12, 8), -16062.0, source_url="https://www.rbi.org.in/", publication_date=date(2026, 12, 9)))
    obs.append(rbi._make_obs("net_durable_liquidity", date(2026, 11, 15), 630863.0, source_url="https://www.rbi.org.in/", publication_date=date(2026, 12, 9)))
    obs.append(rbi._make_obs("wacr_call_rate", date(2026, 12, 8), 5.45, source_url="https://www.rbi.org.in/", publication_date=date(2026, 12, 9)))
    obs.append(rbi._make_obs("treps_overnight_rate", date(2026, 12, 8), 5.35, source_url="https://www.rbi.org.in/", publication_date=date(2026, 12, 9)))

    # Yields (only 91D and 10Y SGL present -> 2Y/5Y remain None without interpolation!)
    obs.append(rbi._make_obs("tbill_91d_yield", date(2026, 6, 30), 5.17, source_url="https://www.rbi.org.in/", reporting_scope="sgl_secondary_market"))
    obs.append(rbi._make_obs("gsec_10y_sgl_yield", date(2026, 6, 30), 6.72, source_url="https://www.rbi.org.in/", reporting_scope="sgl_secondary_market"))
    obs.append(rbi._make_obs("tbill_91d_yield", date(2026, 11, 27), 5.39, source_url="https://www.rbi.org.in/", reporting_scope="primary_auction_cutoff"))
    obs.append(rbi._make_obs("gsec_10y_par_yield", date(2026, 11, 27), 6.48, source_url="https://www.rbi.org.in/"))

    # Banking SCB & Monetary/Reserves
    for d_str, dep, dem, tim, cred, cdr, res_usd in [
        ("2025-11-14", 24092988.0, 2991112.0, 21101876.0, 19450000.0, 80.7, 686228.0),
        ("2026-11-15", 28046926.0, 3353329.0, 24693597.0, 23111541.0, 82.4, 699390.0),
    ]:
        d = date.fromisoformat(d_str)
        obs.append(rbi._make_obs("scb_aggregate_deposits", d, dep, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("scb_demand_deposits", d, dem, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("scb_time_deposits", d, tim, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("scb_bank_credit", d, cred, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("scb_cd_ratio", d, cdr, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("fx_reserves_total_usd", d, res_usd, source_url="https://www.rbi.org.in/"))

    # Sectoral hierarchy (parents + child telecom)
    for d_str, nf, ind, inf, tel in [
        ("2025-10-31", 19323284.0, 4221347.0, 1391028.0, 110034.0),
        ("2026-10-31", 23059232.0, 4985495.0, 1520000.0, 121500.0),
    ]:
        d = date.fromisoformat(d_str)
        obs.append(rbi._make_obs("sectoral_non_food_credit", d, nf, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("sectoral_industry", d, ind, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("sectoral_industry_infrastructure", d, inf, source_url="https://www.rbi.org.in/"))
        obs.append(rbi._make_obs("sectoral_industry_telecom", d, tel, source_url="https://www.rbi.org.in/"))

    # TRAI monthly national & operators (with future publication_date for Dec 2026 pit test + Dec 2025 Airtel break)
    trai = svc.trai
    for d_str, pub_str, jio_s, jio_sh, art_s, art_sh, vi_s, vi_sh, bsnl_s, bsnl_sh in [
        ("2025-11-30", "2026-01-15", 482.0, 40.5, 391.0, 32.8, 210.0, 17.6, 92.0, 7.7),
        ("2025-12-31", "2026-02-15", 485.0, 38.4, 463.0, 36.7, 209.0, 16.5, 93.0, 7.4),
        ("2026-10-31", "2026-12-01", 511.14, 39.32, 494.29, 38.02, 200.12, 15.39, 94.30, 7.25),
    ]:
        d = date.fromisoformat(d_str)
        pub_d = date.fromisoformat(pub_str)
        obs.append(trai._make_obs("trai_wireless_subs", d, 1325.52, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", publication_date=pub_d))
        obs.append(trai._make_obs("trai_mobile_only_subs", d, 1305.99, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", publication_date=pub_d))
        obs.append(trai._make_obs("trai_fwa_5g_subs", d, 13.72, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", publication_date=pub_d))
        obs.append(trai._make_obs("trai_active_vlr_pct", d, 93.29, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", publication_date=pub_d))
        for op, s_v, sh_v in (("jio", jio_s, jio_sh), ("airtel", art_s, art_sh), ("vi", vi_s, vi_sh), ("bsnl", bsnl_s, bsnl_sh)):
            obs.append(trai._make_obs("trai_operator_wireless_subs", d, s_v, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", operator_id=op, reporting_scope="trai_regulatory_mobile", publication_date=pub_d))
            obs.append(trai._make_obs("trai_operator_market_share", d, sh_v, source_url="https://www.trai.gov.in/", source_provider="trai_monthly", operator_id=op, reporting_scope="trai_regulatory_mobile", publication_date=pub_d))

    val_obs, _ = validate_regulatory_observations(obs)
    store.upsert_observations(val_obs)
    return svc


# =====================================================================
# Offline Unit & Fixture Tests
# =====================================================================
def test_registry_loads_and_preserves_jpy_scale_and_sectoral_hierarchy() -> None:
    reg = get_regulatory_registry()
    assert len(reg.list_series()) >= 100
    jpy = reg.require("fx_jpy_inr_ref")
    assert jpy.original_unit == "INR_PER_100_JPY"
    assert jpy.canonical_unit == "INR_PER_1_JPY"
    assert jpy.unit_scale == pytest.approx(0.01)

    tel = reg.require("sectoral_industry_telecom")
    assert tel.hierarchy_parent_id == "sectoral_industry_infrastructure"
    assert tel.hierarchy_level == 4
    assert tel.is_rollup_parent is False


def test_rbi_fx_archive_table_parser_and_jpy_normalization(tmp_path: Path) -> None:
    html = """
    <table>
      <tr><th>Date</th><th>USD</th><th>GBP</th><th>EUR</th><th>JPY</th></tr>
      <tr><td>08 Dec 2026</td><td>94.1250</td><td>126.40</td><td>109.85</td><td>59.40</td></tr>
    </table>
    """
    rows = _parse_fx_archive_table(html)
    assert len(rows) == 1
    assert rows[0]["date"] == date(2026, 12, 8)
    assert rows[0]["JPY"] == pytest.approx(59.40)

    rbi = RbiRegulatoryProvider(cache_dir=tmp_path)
    jpy_rec = rbi._make_obs("fx_jpy_inr_ref", date(2026, 12, 8), rows[0]["JPY"], source_url="https://www.rbi.org.in/")
    assert jpy_rec.original_value == pytest.approx(59.40)
    assert jpy_rec.canonical_value == pytest.approx(0.5940)

    # Unscaled JPY accidentally supplied as 59.40 canonical MUST be quarantined!
    bad_rec = jpy_rec.model_copy(update={"canonical_value": 59.40})
    checked, findings = validate_regulatory_observations([bad_rec])
    assert checked[0].validation_status == "quarantined"
    assert findings


def test_rbi_mmo_sign_convention_and_sectoral_memo_skip(tmp_path: Path) -> None:
    html = """
    <table>
      <tr><td>I. Call Money</td><td>16,917.72</td><td>5.97</td><td>4.90-6.10</td></tr>
      <tr><td>II. Triparty Repo</td><td>5,60,266.95</td><td>5.85</td><td>5.50-6.00</td></tr>
      <tr><td>F. Net liquidity injected (outstanding)</td><td></td><td></td><td>-16,062.00</td></tr>
      <tr><td>I. Net durable liquidity [surplus (+) / deficit (-)]</td><td>November 15, 2026</td><td>6,30,863.00</td></tr>
    </table>
    """
    rbi = RbiRegulatoryProvider(cache_dir=tmp_path)
    recs = rbi._parse_mmo_html(html, date(2026, 12, 8), "https://www.rbi.org.in/", "sha")
    by_id = {r.series_id: r for r in recs}
    # Section F preserves negative (-) for absorption/surplus; Section I preserves positive (+) for durable surplus
    assert by_id["net_liquidity_outstanding"].canonical_value == pytest.approx(-16062.0)
    assert by_id["net_durable_liquidity"].canonical_value == pytest.approx(630863.0)
    assert by_id["wacr_call_rate"].canonical_value == pytest.approx(5.97)

    # Sectoral priority memo section 5 rows must be skipped so they never double-count Housing/Agri
    assert _match_sectoral_series("5.4 Housing") is None
    assert _match_sectoral_series("4.2 Housing (Including Priority)") == "sectoral_personal_housing"
    assert _match_sectoral_series("2.18.2 Telecommunications") == "sectoral_industry_telecom"


def test_trai_period_parsing_and_airtel_dec2025_methodology_break(tmp_path: Path) -> None:
    p1 = (
        "TELECOM REGULATORY AUTHORITY OF INDIA New Delhi, 01st December 2026 "
        "Highlights of Telecom Subscription Data at the end of October 2026"
    )
    obs_d, pub_d = _parse_trai_period_and_pub_date(p1)
    assert obs_d == date(2026, 10, 31)
    assert pub_d == date(2026, 12, 1)

    svc = _seed_sample_service(tmp_path)
    tel = svc.get_telecom_regulatory_analytics()
    airtel_hist = [r for r in tel["operator_share_history"]["airtel"] if r["period_id"] == "2025-12"]
    assert airtel_hist and airtel_hist[0]["revision_status"] == "methodology_break"
    # Full-market HHI computed over shares ~100%
    assert tel["market_concentration"]["hhi_index"] is not None
    assert 2000 < tel["market_concentration"]["hhi_index"] < 4000


def test_temporal_stock_vs_flow_and_point_in_time_lookahead_guard(tmp_path: Path) -> None:
    svc = _seed_sample_service(tmp_path)
    reg = svc.registry
    # 1) Balance-sheet stocks must NEVER sum across months when resampled to annual/quarterly
    dep_spec = reg.require("scb_aggregate_deposits")
    rows, _ = svc.store.query_observations(series_id="scb_aggregate_deposits")
    res_q = resample_series(rows, series_spec=dep_spec, target_frequency="annual")
    assert all(item["aggregation_applied"] == "period_end" for item in res_q)
    assert res_q[-1]["value"] == pytest.approx(28046926.0)

    # 2) Point-in-time availability guard: querying on 2026-11-20 MUST exclude October TRAI released on 2026-12-01!
    pit_rows, _ = svc.store.query_observations(series_id="trai_wireless_subs", as_of_date=date(2026, 11, 20))
    periods = {r["period_id"] for r in pit_rows}
    assert "2026-10" not in periods
    assert "2025-12" in periods

    # 3) Missing weekend check distinguishes non_publication_day
    fx_spec = reg.require("fx_usd_inr_ref")
    fx_rows, _ = svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=date(2026, 12, 4), end_date=date(2026, 12, 8))
    gaps = diagnose_missing_dates(fx_rows, series_spec=fx_spec, start_date=date(2026, 12, 4), end_date=date(2026, 12, 8))
    assert gaps["non_publication_days_count"] == 2
    assert gaps["missing_trading_days_count"] == 0
    assert gaps["missing_reason"] == "non_publication_day"


def test_revision_history_and_partial_failure_preserves_cursor(tmp_path: Path) -> None:
    svc = _seed_sample_service(tmp_path)
    # Re-upsert same FX date with a revised value -> must record revision log entry
    rev = svc.rbi._make_obs("fx_usd_inr_ref", date(2026, 12, 8), 94.250, source_url="https://www.rbi.org.in/revised")
    res = svc.store.upsert_observations([rev])
    assert res["revisions_recorded"] == 1
    revs = svc.store.query_revisions(series_id="fx_usd_inr_ref")
    assert len(revs) == 1
    assert revs[0]["previous_value"] == pytest.approx(94.125)
    assert revs[0]["new_value"] == pytest.approx(94.250)

    # Partial failure must NOT advance cursor!
    from quantour.regulatory.models import RegulatoryFetchResult

    svc.store.update_cursor("rbi_fx", "fx", cursor_date=date(2026, 12, 1), records_total=5)
    failed_fetch = RegulatoryFetchResult(provider_id="rbi_fx", category="fx")
    failed_fetch.mark_failed("rbi_reference_rate_archive", "Simulated 503 outage")
    commit_info = svc._commit_fetch_result(failed_fetch, operation="incremental", started_at=datetime.now(UTC))
    assert commit_info["status"] == "failed"
    assert svc.store.get_cursor("rbi_fx", "fx") == date(2026, 12, 1)


@pytest.mark.parametrize(
    "interrupted_statement",
    ["INSERT OR REPLACE INTO regulatory_observation_revisions", "UPDATE regulatory_observations SET revision_number"],
    ids=["rewrite-history", "update-active-revision"],
)
def test_interrupted_regulatory_revision_rewrite_preserves_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted_statement: str,
) -> None:
    store = RegulatoryStore(db_path=tmp_path / "regulatory.duckdb")
    svc = RegulatoryService(store=store, allow_market_cache=False)
    svc.ensure_initialized()
    series_id = "fx_usd_inr_ref"
    observation_date = date(2026, 6, 30)

    def release(value: float, publication_date: date):
        return svc.rbi._make_obs(
            series_id,
            observation_date,
            value,
            publication_date=publication_date,
            source_url="https://www.rbi.org.in/fixture",
        )

    july = release(90.0, date(2026, 7, 8))
    august = release(91.0, date(2026, 8, 5))
    september = release(92.0, date(2026, 9, 5))
    store.upsert_observations([july, september])
    history = store.query_revisions(series_id=series_id)
    july_cutoff = date(2026, 7, 31)

    class InterruptedConnection:
        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def executemany(self, sql, parameters):
            if interrupted_statement in sql:
                raise OSError("simulated revision write failure")
            return self.connection.executemany(sql, parameters)

    connect = store._connect

    @contextmanager
    def interrupted_connect(*, write=False):
        with connect(write=write) as conn:
            yield InterruptedConnection(conn) if write else conn

    with monkeypatch.context() as scoped:
        scoped.setattr(store, "_connect", interrupted_connect)
        with pytest.raises(OSError, match="simulated revision write failure"):
            store.upsert_observations([august])

    assert store.query_revisions(series_id=series_id) == history
    latest, _ = store.query_observations(series_id=series_id)
    assert (latest[0]["canonical_value"], latest[0]["revision_number"]) == (92.0, 2)
    july_view, _ = store.query_observations(series_id=series_id, as_of_date=july_cutoff)
    assert [row["canonical_value"] for row in july_view] == [90.0]

    assert store.upsert_observations([august])["revisions_recorded"] == 1
    assert len(store.query_revisions(series_id=series_id)) == 2
    august_view, _ = store.query_observations(series_id=series_id, as_of_date=date(2026, 8, 31))
    assert [row["canonical_value"] for row in august_view] == [91.0]
    latest, _ = store.query_observations(series_id=series_id)
    assert (latest[0]["canonical_value"], latest[0]["revision_number"]) == (92.0, 3)


def test_freshness_monthly_trai_not_stale_at_7_days_and_no_yield_interpolation(tmp_path: Path) -> None:
    svc = _seed_sample_service(tmp_path)
    # Replace FX date to 45 days ago & keep TRAI date 35 days ago -> TRAI is NOT stale at <=60d!
    fresh_map = {f.category: f for f in svc.get_freshness()}
    assert fresh_map["telecom_regulatory"].freshness_state == "recently_updated"

    ylds = svc.get_yield_analytics()
    by_sid = {p["series_id"]: p for p in ylds["yield_curve_sgl"]}
    assert by_sid["gsec_2y_sgl_yield"]["yield_pct"] is None
    assert "never interpolated" in by_sid["gsec_2y_sgl_yield"]["missing_note"].lower()

    liq = svc.get_liquidity_analytics()
    assert liq["headline_liquidity"]["latest_net_liquidity_cr"] == pytest.approx(-16062.0)
    assert "surplus" in liq["headline_liquidity"]["regime_label"].lower()


def test_manual_csv_import_api_loopback_guard_mcp_cli_reports_analyst_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = _seed_sample_service(tmp_path)
    monkeypatch.setenv("QUANTOUR_REGULATORY_DB_PATH", str(svc.store.db_path))

    # 1) Manual authorized CSV import
    csv_payload = "series_id,observation_date,original_value,source_url\nfx_eur_inr_ref,2026-12-08,109.85,https://www.fbil.org.in/\n"
    imp = svc.import_manual(payload_text=csv_payload)
    assert imp["run"]["status"] == "completed"
    assert imp["run"]["observations_upserted"] == 1

    # 2) All 6 deterministic reports generate valid Markdown without errors
    for rtype in REGULATORY_REPORT_SPECS:
        rep = generate_regulatory_report(svc, rtype, format="markdown")
        assert rep["title"] in rep["markdown"]
        assert rep["limitations"]

    # 3) FastAPI public vs local security boundaries
    pub_app = create_app(ApiSettings(db_path=BASE_DB_PATH, deployment_mode="public", local_market_enabled=False))
    with TestClient(pub_app) as pub_c:
        # Local mutating sync disabled in public mode!
        assert pub_c.post("/api/v1/local/regulatory/sync", json={"mode": "incremental"}).status_code == 404

    loc_app = create_app(ApiSettings(db_path=BASE_DB_PATH, deployment_mode="local", local_market_enabled=True))
    with TestClient(loc_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5000)) as loc_read:
        assert loc_read.get("/api/v1/macro/fx").status_code == 200
        assert loc_read.get("/api/v1/macro/policy").status_code == 200
        assert loc_read.get("/api/v1/macro/liquidity").status_code == 200
        assert loc_read.get("/api/v1/macro/yields").status_code == 200
        assert loc_read.get("/api/v1/banking/system").status_code == 200
        assert loc_read.get("/api/v1/banking/sectoral-credit").status_code == 200
        assert loc_read.get("/api/v1/telecom/regulatory").status_code == 200
    with TestClient(loc_app, base_url="http://localhost:8000", client=("198.51.100.5", 5000)) as ext_c:
        assert ext_c.post("/api/v1/local/regulatory/sync", json={"mode": "incremental"}).status_code == 404
    with TestClient(loc_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5000)) as loc_c:
        r_imp = loc_c.post("/api/v1/local/regulatory/import", json={"payload_text": csv_payload})
        assert r_imp.status_code == 200

    # 4) MCP server: default remains 11 tools; local_regulatory=True registers Part 3 read-only tools
    base_tools = asyncio.run(create_mcp_server().list_tools())
    assert len(base_tools) == 11
    reg_mcp = create_mcp_server(local_regulatory=True)
    reg_names = {t.name for t in asyncio.run(reg_mcp.list_tools())}
    assert {
        "get_regulatory_overview",
        "get_fx_reference_rates",
        "get_monetary_policy_and_liquidity",
        "get_gsec_yield_curve",
        "get_banking_system_health",
        "get_sectoral_credit_breakdown",
        "get_telecom_regulatory_summary",
    }.issubset(reg_names)

    # 5) AI Analyst routes regulatory questions & still refuses investment advice
    from quantour.ops.maintenance import initialize_local_workspace

    demo_wh_dir = tmp_path / "analyst_reg_demo_wh"
    initialize_local_workspace(data_dir=demo_wh_dir, demo=True)
    demo_wh_db = demo_wh_dir / "processed" / "quantour.duckdb"
    orch = AnalystOrchestrator(local_regulatory_enabled=True, regulatory_db_path=svc.store.db_path)
    adv = orch.answer("Should I buy HDFC Bank because the repo rate fell?", db_path=demo_wh_db)
    assert adv.status == "abstained"
    fx_ans = orch.answer("What is the latest USD/INR official reference rate?", db_path=demo_wh_db)
    assert fx_ans.status == "answered"
    assert "94." in fx_ans.interpretation
    trai_ans = orch.answer("Show TRAI active VLR and wireless market share across Jio and Airtel", db_path=demo_wh_db)
    assert trai_ans.status == "answered"

    # 6) CLI subcommand
    assert cli_main(["regulatory", "status", "--format", "json"]) == 0


def test_terminal_includes_regulatory_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("textual")
    from textual.widgets import TabPane, TabbedContent
    from quantour.terminal.app import QuantourTerminal

    async def _run() -> None:
        mock_api = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    json={
                        "database_ready": True,
                        "is_synthetic_demo": False,
                        "data_origin": "owner_full_data",
                        "dataset_version": "test-v1",
                        "supported_industries": ["telecom"],
                        "industries": [{"industry_id": "telecom", "industry_name": "Telecom"}],
                        "periods": [],
                        "metrics": [],
                        "companies": [],
                        "scope_groups": [],
                        "items": [],
                        "freshness": [],
                        "provider_health": [],
                        "series": [],
                        "categories": [],
                        "operators": [],
                    },
                )
            ),
            base_url="http://127.0.0.1:8000/api/v1/",
        )
        app = QuantourTerminal(mock_api, location="Test")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            tabs = app.query_one("#workspaces", TabbedContent)
            panes = [p.id for p in tabs.query(TabPane)]
            assert "regulatory" in panes
            await pilot.press("f10")
            await pilot.pause(0.2)
            assert tabs.active == "regulatory"
        await mock_api.aclose()

    import httpx
    asyncio.run(_run())


@pytest.mark.live_source
def test_live_regulatory_warehouse_and_baseline_isolation() -> None:
    """Verify real RBI (>=5y where available) + TRAI (>=36m + QPIR) cache integrity & baseline isolation."""
    # Baseline fundamental warehouse MUST stay completely intact at 914 observations & 133 sources
    base_conn = duckdb.connect(str(BASE_DB_PATH), read_only=True)
    try:
        obs_cnt = base_conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        src_cnt = base_conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    finally:
        base_conn.close()
    assert obs_cnt == 914
    assert src_cnt == 133

    assert REG_DB_PATH.is_file(), f"Run `quantour regulatory backfill` first to populate {REG_DB_PATH}"
    assert (REG_INDEX_DIR / "manifest.json").is_file(), "Regulatory BM25 RAG index must be built"

    svc = RegulatoryService(
        store=RegulatoryStore(db_path=REG_DB_PATH, read_only=True),
        allow_market_cache=True,
    )
    cov = svc.store.coverage_summary()
    assert cov["counts"]["series_registered"] == 113
    assert cov["counts"]["observations_total"] >= 15000
    assert cov["counts"]["observations_quarantined"] == 0
    by_cat = {c["category"]: c for c in cov["by_category"]}
    assert "fx" in by_cat and by_cat["fx"]["observations"] >= 4000
    assert "monetary_policy" in by_cat and by_cat["monetary_policy"]["observations"] >= 1000
    assert "liquidity" in by_cat and by_cat["liquidity"]["observations"] >= 500
    assert "banking_system" in by_cat and by_cat["banking_system"]["observations"] >= 1000
    assert "sectoral_credit" in by_cat and by_cat["sectoral_credit"]["observations"] >= 2000
    assert "telecom_regulatory" in by_cat and by_cat["telecom_regulatory"]["observations"] >= 1000

    # Verify point-in-time historical cutoff excludes 2025/2026 events and company KPIs
    mp24 = svc.get_monetary_policy_analytics(as_of_date=date(2024, 1, 31))
    assert all(ev["announcement_date"] <= "2024-01-31" for ev in mp24["events"])
    assert mp24["covered_bank_nims"] == []
    assert svc.get_banking_system_analytics(as_of_date=date(2024, 1, 31))["covered_banks_vs_system"] == []
    assert svc.get_telecom_regulatory_analytics(as_of_date=date(2024, 1, 31))["company_fundamentals_context"] == []

    # Verify Airtel Dec 2025 does NOT report fake +74.05M across scope/period/M2M break
    tl_dec25 = svc.get_telecom_regulatory_analytics(as_of_date=date(2025, 12, 31))
    air_dec25 = next(op for op in tl_dec25["operators"] if op["operator_id"] == "airtel")
    assert air_dec25["mom_net_add_mn"] is None
    assert "comparability_note" in air_dec25

    # Verify FX vs Nifty correlation, MPC event windows, and limit=1 Nov gap check on live local DBs
    fx_live = svc.get_fx_analytics()
    assert len(fx_live["mpc_event_windows"]) >= 1
    assert all(
        (w["t5_rate"] is None) == (w["t5_date"] is None)
        and (w["t5_date"] is None or w["t5_date"] > w["t0_date"])
        for w in fx_live["mpc_event_windows"]
    )
    if svc.market_service is not None:
        assert fx_live["benchmark_correlation"]["available"] is True
        assert fx_live["benchmark_correlation"]["overlap_sessions"] >= 200
    nov_gaps = svc.get_series_observations(
        series_id="fx_usd_inr_ref",
        reporting_scope="official_daily_reference_rate",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        limit=1,
    )
    assert len(nov_gaps["observations"]) == 1
    assert nov_gaps["total"] >= 18
    assert nov_gaps["gap_diagnostics"]["missing_trading_days_count"] == 0

    tel = svc.get_telecom_regulatory_analytics()
    assert len(tel["methodology_breaks"]) >= 1
    doc_hits = svc.search_documents("Policy Repo Rate liquidity", top_k=5)
    assert doc_hits["index_ready"] is True
    assert doc_hits["total_indexed_chunks"] >= 2000


def test_point_in_time_revisions_preserved_and_cutoffs_enforced(tmp_path: Path) -> None:
    svc = _seed_sample_service(tmp_path)

    # Initial July release published July 31 -> later revised on August 31
    orig = svc.rbi._make_obs(
        "scb_aggregate_deposits",
        date(2025, 7, 31),
        21000000.0,
        publication_date=date(2025, 7, 31),
        source_url="https://www.rbi.org.in/wss_jul",
        source_provider="rbi_wss",
    )
    assert svc.store.upsert_observations([orig])["upserted"] == 1

    rev = svc.rbi._make_obs(
        "scb_aggregate_deposits",
        date(2025, 7, 31),
        21250000.0,
        publication_date=date(2025, 8, 31),
        source_url="https://www.rbi.org.in/wss_aug_rev",
        source_provider="rbi_wss",
    )
    assert svc.store.upsert_observations([rev])["revisions_recorded"] == 1

    # Querying as of July 31 MUST still return original 21,000,000.0 (never vanish!)
    rows_jul, tot_jul = svc.store.query_observations(
        series_id="scb_aggregate_deposits",
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 31),
        as_of_date=date(2025, 7, 31),
    )
    assert tot_jul == 1
    assert rows_jul[0]["canonical_value"] == pytest.approx(21000000.0)
    assert rows_jul[0]["publication_date"] == "2025-07-31"
    assert rows_jul[0]["is_latest_revision"] is False

    # Querying as of August 31 returns revised value 21,250,000.0
    rows_aug, _ = svc.store.query_observations(
        series_id="scb_aggregate_deposits",
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 31),
        as_of_date=date(2025, 8, 31),
    )
    assert rows_aug[0]["canonical_value"] == pytest.approx(21250000.0)
    assert rows_aug[0]["revision_number"] == 2

    # MPC policy events + warehouse KPIs must respect historical as_of_date cutoff (Jan 2024)
    from quantour.regulatory.models import MonetaryPolicyEventRecord

    svc.store.upsert_policy_events(
        [
            MonetaryPolicyEventRecord(
                event_id="mpc_2023_02",
                event_type="mpc_resolution",
                policy_instrument="policy_repo_rate",
                announcement_date=date(2023, 2, 8),
                effective_date=date(2023, 2, 8),
                previous_rate=6.25,
                new_rate=6.50,
                change_bps=25.0,
                title="MPC Feb 2023 Hike",
                source_institution="RBI",
                source_url="https://www.rbi.org.in/mpc_2023",
                acquired_at_utc=datetime.now(UTC),
            ),
            MonetaryPolicyEventRecord(
                event_id="mpc_2026_02",
                event_type="mpc_resolution",
                policy_instrument="policy_repo_rate",
                announcement_date=date(2026, 2, 6),
                effective_date=date(2026, 2, 6),
                previous_rate=6.50,
                new_rate=6.25,
                change_bps=-25.0,
                title="MPC Feb 2026 Cut",
                source_institution="RBI",
                source_url="https://www.rbi.org.in/mpc_2026",
                acquired_at_utc=datetime.now(UTC),
            ),
        ]
    )
    mp24 = svc.get_monetary_policy_analytics(as_of_date=date(2024, 1, 31))
    assert [e["event_id"] for e in mp24["events"]] == ["mpc_2023_02"]
    assert mp24["covered_bank_nims"] == []
    assert svc.get_banking_system_analytics(as_of_date=date(2024, 1, 31))["covered_banks_vs_system"] == []
    assert svc.get_telecom_regulatory_analytics(as_of_date=date(2024, 1, 31))["company_fundamentals_context"] == []


def test_trai_growth_suppresses_cross_scope_gaps_and_methodology_breaks(tmp_path: Path) -> None:
    svc = RegulatoryService(store=RegulatoryStore(db_path=tmp_path / "trai_comp.duckdb", read_only=False), allow_market_cache=False)
    svc.ensure_initialized()
    obs = [
        svc.trai._make_obs(
            "trai_operator_wireless_subs",
            date(2025, 9, 30),
            392.412,
            operator_id="airtel",
            reporting_scope="trai_regulatory_mobile",
            methodology_version="fwa_split_2025_v2",
            publication_date=date(2025, 10, 27),
            source_provider="trai_monthly",
            source_url="https://www.trai.gov.in/sep2025",
        ),
        svc.trai._make_obs(
            "trai_operator_wireless_subs",
            date(2025, 12, 31),
            466.46,
            operator_id="airtel",
            reporting_scope="trai_regulatory_wireless",
            methodology_version="dec2025_airtel_m2m_v3",
            revision_status="methodology_break",
            publication_date=date(2025, 12, 31),
            source_provider="trai_qpir",
            source_url="https://www.trai.gov.in/dec2025",
        ).model_copy(
            update={
                "quarantine_reason": "TRAI Dec 2025 structural break: Airtel M2M cellular connections consolidated (+71.72M)."
            }
        ),
        svc.trai._make_obs(
            "trai_operator_wireless_subs",
            date(2026, 9, 30),
            494.2912,
            operator_id="airtel",
            reporting_scope="trai_regulatory_mobile",
            methodology_version="dec2025_airtel_m2m_v3",
            publication_date=date(2026, 10, 27),
            source_provider="trai_monthly",
            source_url="https://www.trai.gov.in/sep2026",
        ),
        svc.trai._make_obs(
            "trai_operator_wireless_subs",
            date(2026, 10, 31),
            496.9141,
            operator_id="airtel",
            reporting_scope="trai_regulatory_mobile",
            methodology_version="dec2025_airtel_m2m_v3",
            publication_date=date(2026, 11, 27),
            source_provider="trai_monthly",
            source_url="https://www.trai.gov.in/oct2026",
        ),
    ]
    svc.store.upsert_observations(obs)

    dec25_view = svc.get_telecom_regulatory_analytics(as_of_date=date(2025, 12, 31))
    air_dec = next(o for o in dec25_view["operators"] if o["operator_id"] == "airtel")
    assert air_dec["mom_net_add_mn"] is None
    assert air_dec["yoy_growth_pct"] is None
    assert "non-adjacent" in air_dec["comparability_note"].lower()
    assert "scope changed" in air_dec["comparability_note"].lower()

    oct26_view = svc.get_telecom_regulatory_analytics(as_of_date=date(2026, 12, 1))
    air_oct = next(o for o in oct26_view["operators"] if o["operator_id"] == "airtel")
    assert air_oct["mom_net_add_mn"] == pytest.approx(2.623, abs=0.001)


def test_fx_correlation_gap_pagination_and_dynamic_sectoral_years(tmp_path: Path) -> None:
    from quantour.market.models import MarketCandleRecord
    from quantour.market.service import MarketService
    from quantour.market.storage import MarketStore
    from quantour.regulatory.models import RegulatoryFetchResult

    svc = _seed_sample_service(tmp_path)
    mkt_store = MarketStore(db_path=tmp_path / "mkt.duckdb", read_only=False)
    # Seed 25 overlapping IST trading sessions in Nov 2026 for ^NSEI and FX USD/INR
    fx_nov = []
    candles = []
    start = date(2026, 11, 2)
    idx = 0
    for offset in range(35):
        d = date.fromordinal(start.toordinal() + offset)
        if d.weekday() >= 5:
            continue
        fx_v = 89.0 + (idx * 0.05) + (0.15 if idx % 3 == 0 else -0.08)
        fx_nov.append(svc.rbi._make_obs("fx_usd_inr_ref", d, fx_v, source_url="https://www.rbi.org.in/fx"))
        # Simulate India exchange 1d bar (previous UTC day 18:30 -> IST YYYY-MM-DDT00:00:00+05:30)
        prev_utc = datetime(d.year, d.month, d.day, tzinfo=UTC) - timedelta(hours=5, minutes=30)
        close_v = 25000.0 - (idx * 20.0) + (-40.0 if idx % 3 == 0 else 25.0)
        candles.append(
            MarketCandleRecord(
                instrument_id="idx_nifty50",
                symbol="^NSEI",
                interval="1d",
                timestamp_utc=prev_utc,
                timestamp_exchange=f"{d.isoformat()}T00:00:00+05:30",
                open=close_v,
                high=close_v + 50.0,
                low=close_v - 50.0,
                close=close_v,
                volume=0.0,
                is_provisional=False,
                is_finalized=True,
                adjustment_policy="raw_unadjusted",
                data_source="yahoo_test",
                acquired_at_utc=datetime.now(UTC),
            )
        )
        idx += 1
    svc.store.upsert_observations(fx_nov)
    mkt_store.upsert_candles(candles)
    svc._market_service = MarketService(store=mkt_store, read_only=True)
    svc.allow_market_cache = True

    fx_an = svc.get_fx_analytics()
    assert fx_an["benchmark_correlation"]["available"] is True
    assert fx_an["benchmark_correlation"]["overlap_sessions"] >= 20
    assert fx_an["benchmark_correlation"]["daily_return_correlation"] is not None

    # Paginated query with limit=1 must evaluate gap diagnostics across all cached November days
    nov_obs = svc.get_series_observations(
        series_id="fx_usd_inr_ref",
        reporting_scope="official_daily_reference_rate",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
        limit=1,
    )
    assert len(nov_obs["observations"]) == 1
    assert nov_obs["total"] == len([r for r in fx_nov if r.observation_date.month == 11])
    assert nov_obs["gap_diagnostics"]["missing_trading_days_count"] == 0

    # Simulate Feb 2027 sectoral sync -> must request [2027, 2026], never hardcoded [2026, 2025]
    seen_years: list[list[int]] = []

    def _mock_sectoral(*, years=None, max_releases_per_year=12):
        seen_years.append(list(years or []))
        return RegulatoryFetchResult(provider_id="rbi_sectoral", category="sectoral_credit")

    svc.rbi.fetch_sectoral_credit = _mock_sectoral  # type: ignore[method-assign]
    svc.sync(categories=["sectoral_credit"], mode="incremental", process_docs=False, reference_date=date(2027, 2, 15))
    assert seen_years == [[2027, 2026]]


def test_public_bundle_includes_regulatory_for_owner_and_excludes_strict(tmp_path: Path) -> None:
    from quantour.core.database import QuantourDatabase
    from quantour.core.models import DownloadRecord, ObservationRecord, SourceSpec
    from quantour.industries.registry import get_adapter
    from quantour.ingestion.licensing import build_public_deployment_bundle
    from quantour.rag.index_store import build_and_save_index
    from quantour.rag.schemas import ChunkerConfig, DocumentChunk, EmbeddingConfig

    # Build minimal real-ish warehouse source DB so bundle runs under non-synthetic policy
    src_db = tmp_path / "src_warehouse.duckdb"
    telecom = get_adapter("telecom")
    periods = telecom.get_periods()[:1]
    companies = [c for c in telecom.get_companies() if c.company_id == "airtel"]
    metrics = [m for m in telecom.get_metrics() if m.metric_id == "revenue"]
    with QuantourDatabase(src_db) as db:
        db.initialize_schema()
        db.upsert_industries([telecom.get_industry()])
        db.upsert_companies(companies)
        db.upsert_periods(periods)
        db.upsert_metrics(metrics)
        src = SourceSpec(
            source_id="src_airtel_bundle_test",
            industry_id="telecom",
            company_id="airtel",
            period_id=periods[0].period_id,
            source_type="nse_xbrl_filing",
            publisher="NSE",
            title="Airtel Filing",
            document_url="https://www.nseindia.com/test.xml",
            landing_page_url="https://www.nseindia.com",
            publication_date=periods[0].period_end_date,
            local_relative_path="data/raw/telecom/test.xml",
        )
        db.upsert_sources(
            [src],
            download_records={
                src.source_id: DownloadRecord(
                    source_id=src.source_id,
                    download_status="downloaded",
                    local_path="/tmp/test.xml",
                    sha256_checksum="a" * 64,
                )
            },
        )
        db.upsert_observations(
            [
                ObservationRecord(
                    observation_id="obs_airtel_1",
                    industry_id="telecom",
                    company_id="airtel",
                    period_id=periods[0].period_id,
                    metric_id="revenue",
                    source_id=src.source_id,
                    raw_value="35000",
                    raw_unit="INR_CRORE",
                    canonical_value=35000.0,
                    canonical_unit="INR_CRORE",
                    reporting_scope="airtel_india",
                    scope_group="india_operator_reported",
                    accounting_standard="Ind AS",
                    extraction_method="xbrl_tag",
                    source_page_number=1,
                    evidence_snippet="Airtel India revenue 35,000 Cr",
                    confidence_score=0.98,
                    review_status="verified",
                    validation_status="valid",
                    ingested_at=datetime.now(UTC),
                )
            ]
        )

    reg_svc = _seed_sample_service(tmp_path)
    reg_rag_src = tmp_path / "reg_rag_src"
    build_and_save_index(
        reg_rag_src,
        [
            DocumentChunk(
                chunk_id="reg_chk_1",
                source_id="doc_mpc_1",
                industry_id="regulatory",
                company_id="rbi",
                company_name="Reserve Bank of India",
                document_title="MPC Resolution Test",
                document_url="https://www.rbi.org.in/mpc",
                publisher="RBI",
                page_numbers=[1],
                page_start=1,
                page_end=1,
                reporting_period="2026-12",
                reporting_scope="rbi_mpc",
                section_heading="Policy Decision",
                document_type="mpc_resolution",
                chunk_type="narrative",
                extraction_quality_status="good",
                token_count=12,
                char_count=79,
                chunk_index_in_source=0,
                content_hash="b" * 64,
                text="Monetary Policy Committee kept Policy Repo Rate unchanged with neutral stance.",
                retrieval_text="Monetary Policy Committee kept Policy Repo Rate unchanged with neutral stance.",
            )
        ],
        vectors=None,
        chunking_config=ChunkerConfig(),
        db_path=None,
        embedding_config=EmbeddingConfig(backend="disabled", model_id="disabled", model_version="1.0", device="cpu"),
    )

    owner_dir = tmp_path / "owner_bundle"
    res_owner = build_public_deployment_bundle(
        src_db,
        owner_dir,
        source_rag_index_dir=None,
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=None,
        source_eval_dir=None,
        source_benchmark_dir=None,
        source_regulatory_db_path=reg_svc.store.db_path,
        source_regulatory_rag_dir=reg_rag_src,
        web_public_dir=None,
        deployment_policy="owner_full_data",
    )
    assert res_owner.regulatory_observations_included > 0
    assert res_owner.regulatory_rag_chunks_included == 1
    assert (owner_dir / "regulatory_public.duckdb").is_file()
    man = json.loads(Path(res_owner.manifest_path).read_text(encoding="utf-8"))
    assert "regulatory_public.duckdb" in man["optional_artifact_sha256"]

    pub_app = create_app(
        ApiSettings(
            deployment_mode="public",
            deployment_policy="owner_full_data",
            public_snapshot_manifest_path=Path(res_owner.manifest_path),
            local_market_enabled=False,
        )
    )
    with TestClient(pub_app) as c:
        ov = c.get("/api/v1/regulatory/overview")
        assert ov.status_code == 200
        assert ov.json()["coverage"]["counts"]["observations_total"] == res_owner.regulatory_observations_included
        fx = c.get("/api/v1/macro/fx")
        assert fx.status_code == 200
        fx_j = fx.json()
        assert fx_j["latest"]["rate"] == pytest.approx(94.125)
        assert fx_j["is_synthetic_demo"] is False
        assert "FBIL Reference Rate" in fx_j["source_attribution"]

    # Real fundamentals + absent regulatory cache must NEVER inject synthetic FX into a real-data bundle!
    mixed_dir = tmp_path / "real_fund_absent_reg"
    res_mixed = build_public_deployment_bundle(
        src_db,
        mixed_dir,
        source_rag_index_dir=None,
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=None,
        source_eval_dir=None,
        source_benchmark_dir=None,
        source_regulatory_db_path=tmp_path / "does_not_exist_reg.duckdb",
        source_regulatory_rag_dir=tmp_path / "does_not_exist_rag",
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
        deployment_policy="owner_full_data",
    )
    assert res_mixed.is_synthetic_demo is False
    assert res_mixed.regulatory_data_origin == "absent"
    assert res_mixed.is_synthetic_regulatory is False
    mixed_app = create_app(
        ApiSettings(
            deployment_mode="public",
            deployment_policy="owner_full_data",
            public_snapshot_manifest_path=Path(res_mixed.manifest_path),
            local_market_enabled=False,
        )
    )
    with TestClient(mixed_app) as mc:
        mh = mc.get("/api/v1/health").json()
        assert mh["is_synthetic_demo"] is False
        assert mh["data_origin"] == "owner_full_data"
        mfx = mc.get("/api/v1/macro/fx").json()
        assert mfx["status"] == "unavailable"
        doc = c.get("/api/v1/regulatory/documents/search", params={"q": "Repo Rate"})
        assert doc.status_code == 200
        assert doc.json()["index_ready"] is True

    # Under strict_licensing (even with synthetic fallback), RBI/TRAI assets must be excluded!
    strict_dir = tmp_path / "strict_bundle"
    res_strict = build_public_deployment_bundle(
        src_db,
        strict_dir,
        source_rag_index_dir=None,
        source_processed_dir=None,
        source_raw_dir=None,
        source_reports_dir=None,
        source_eval_dir=None,
        source_benchmark_dir=None,
        source_regulatory_db_path=reg_svc.store.db_path,
        source_regulatory_rag_dir=reg_rag_src,
        web_public_dir=None,
        include_synthetic_demo_if_empty=True,
        deployment_policy="strict_licensing",
    )
    assert res_strict.regulatory_observations_included == 0
    assert not (strict_dir / "regulatory_public.duckdb").exists()
    assert res_strict.exclusion_reasons.get("excluded_regulatory_observations_unresolved_licensing", 0) > 0

    strict_app = create_app(
        ApiSettings(
            deployment_mode="public",
            deployment_policy="strict_licensing",
            public_snapshot_manifest_path=Path(res_strict.manifest_path),
            local_market_enabled=False,
        )
    )
    with TestClient(strict_app) as sc:
        sov = sc.get("/api/v1/regulatory/overview")
        assert sov.status_code == 200
        assert sov.json()["coverage"]["counts"]["observations_total"] == 0


def test_stale_july_replay_never_overwrites_august_revision_and_fx_t5_requires_six_sessions(tmp_path: Path) -> None:
    from quantour.regulatory.models import MonetaryPolicyEventRecord

    svc = _seed_sample_service(tmp_path)

    # 1. Exact reproduction: July 90 -> August 91 -> replay July 90 -> must keep 91 & no 3rd revision!
    jul = svc.rbi._make_obs(
        "fx_usd_inr_ref",
        date(2026, 7, 31),
        90.0,
        publication_date=date(2026, 7, 31),
        source_url="https://www.rbi.org.in/jul90",
    )
    aug = svc.rbi._make_obs(
        "fx_usd_inr_ref",
        date(2026, 7, 31),
        91.0,
        publication_date=date(2026, 8, 31),
        source_url="https://www.rbi.org.in/aug91",
    )
    assert svc.store.upsert_observations([jul])["upserted"] == 1
    assert svc.store.upsert_observations([aug])["revisions_recorded"] == 1

    # Replay stale July release -> MUST NOT overwrite 91 or log revision #3!
    replay_res = svc.store.upsert_observations([jul])
    assert replay_res["revisions_recorded"] == 0
    assert replay_res["upserted"] == 0

    latest_rows, _ = svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=date(2026, 7, 31), end_date=date(2026, 7, 31))
    assert latest_rows[0]["canonical_value"] == pytest.approx(91.0)
    assert latest_rows[0]["revision_number"] == 2
    assert len(svc.store.query_revisions(series_id="fx_usd_inr_ref")) == 1

    # Point-in-time July view must STILL return 90.0
    jul_pit, _ = svc.store.query_observations(
        series_id="fx_usd_inr_ref",
        start_date=date(2026, 7, 31),
        end_date=date(2026, 7, 31),
        as_of_date=date(2026, 7, 31),
    )
    assert jul_pit[0]["canonical_value"] == pytest.approx(90.0)

    # Also test reverse-order single batch ([Aug 91, Jul 90]) for a separate date
    jul2 = svc.rbi._make_obs("fx_usd_inr_ref", date(2026, 7, 30), 89.5, publication_date=date(2026, 7, 30), source_url="https://www.rbi.org.in/j2")
    aug2 = svc.rbi._make_obs("fx_usd_inr_ref", date(2026, 7, 30), 90.5, publication_date=date(2026, 8, 30), source_url="https://www.rbi.org.in/a2")
    svc.store.upsert_observations([aug2, jul2])
    batch_latest, _ = svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=date(2026, 7, 30), end_date=date(2026, 7, 30))
    assert batch_latest[0]["canonical_value"] == pytest.approx(90.5)
    batch_pit, _ = svc.store.query_observations(
        series_id="fx_usd_inr_ref",
        start_date=date(2026, 7, 30),
        end_date=date(2026, 7, 30),
        as_of_date=date(2026, 7, 30),
    )
    assert batch_pit[0]["canonical_value"] == pytest.approx(89.5)

    # Also test June 30 period: published July -> revised September -> backfill August (middle revision out of order)
    mid_d = date(2026, 6, 30)
    mid_jul = svc.rbi._make_obs("fx_usd_inr_ref", mid_d, 90.0, publication_date=date(2026, 7, 15), source_url="https://www.rbi.org.in/mj")
    mid_sep = svc.rbi._make_obs("fx_usd_inr_ref", mid_d, 92.0, publication_date=date(2026, 9, 15), source_url="https://www.rbi.org.in/ms")
    mid_aug = svc.rbi._make_obs("fx_usd_inr_ref", mid_d, 91.0, publication_date=date(2026, 8, 15), source_url="https://www.rbi.org.in/ma")
    svc.store.upsert_observations([mid_jul])
    svc.store.upsert_observations([mid_sep])
    mid_res = svc.store.upsert_observations([mid_aug])
    assert mid_res["revisions_recorded"] == 1

    mid_latest, _ = svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=mid_d, end_date=mid_d)
    assert mid_latest[0]["canonical_value"] == pytest.approx(92.0)
    assert mid_latest[0]["revision_number"] == 3
    assert svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=mid_d, end_date=mid_d, as_of_date=date(2026, 7, 20))[0][0]["canonical_value"] == pytest.approx(90.0)
    aug_pit = svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=mid_d, end_date=mid_d, as_of_date=date(2026, 8, 20))[0]
    assert aug_pit[0]["canonical_value"] == pytest.approx(91.0)
    assert aug_pit[0]["publication_date"] == "2026-08-15"
    assert svc.store.query_observations(series_id="fx_usd_inr_ref", start_date=mid_d, end_date=mid_d, as_of_date=date(2026, 9, 20))[0][0]["canonical_value"] == pytest.approx(92.0)

    # 2. FX MPC event window: true NSE trading-calendar T+5 (missing FX day must NEVER shift T+5!)
    # Event 2026-10-07 (Wed): T+1=Oct 8, T+2=Oct 9, T+3=Oct 12, T+4=Oct 13, T+5=Oct 14 (Oct 15 is T+6).
    fx_only_t0 = [
        svc.rbi._make_obs("fx_usd_inr_ref", date(2026, 10, 5), 91.0, source_url="https://www.rbi.org.in/fx"),
        svc.rbi._make_obs("fx_usd_inr_ref", date(2026, 10, 7), 91.4, source_url="https://www.rbi.org.in/fx"),
    ]
    svc.store.upsert_observations(fx_only_t0)
    svc.store.upsert_policy_events(
        [
            MonetaryPolicyEventRecord(
                event_id="evt_gov_oct26",
                event_type="governor_statement",
                policy_instrument="MPC",
                announcement_date=date(2026, 10, 7),
                effective_date=date(2026, 10, 7),
                title="Governor's Statement: October 7, 2026",
                source_institution="RBI",
                source_url="https://www.rbi.org.in/gov_oct",
                acquired_at_utc=datetime.now(UTC),
            )
        ]
    )
    fx_win_t0 = svc.get_fx_analytics(start_date=date(2026, 10, 1), end_date=date(2026, 10, 7))
    assert len(fx_win_t0["mpc_event_windows"]) == 1
    w0 = fx_win_t0["mpc_event_windows"][0]
    assert w0["event_type"] == "governor_statement"
    assert w0["t0_date"] == "2026-10-07"
    assert w0["t0_rate"] == pytest.approx(91.4)
    assert w0["t5_date"] is None
    assert w0["t5_rate"] is None
    assert w0["t5_change_pct"] is None

    # Insert Oct 8, 9, 13, 14, 15 (INTENTIONALLY OMITTING Oct 12!): T+5 must STILL be Oct 14, never Oct 15!
    post_days_missing_one = [
        (date(2026, 10, 8), 92.0),
        (date(2026, 10, 9), 92.1),
        (date(2026, 10, 13), 92.3),
        (date(2026, 10, 14), 92.4),
        (date(2026, 10, 15), 93.0),
    ]
    svc.store.upsert_observations(
        [svc.rbi._make_obs("fx_usd_inr_ref", d, v, source_url="https://www.rbi.org.in/fx") for d, v in post_days_missing_one]
    )
    fx_win_t5 = svc.get_fx_analytics(start_date=date(2026, 10, 1), end_date=date(2026, 10, 15))
    w5 = fx_win_t5["mpc_event_windows"][0]
    assert w5["t5_date"] == "2026-10-14"
    assert w5["t5_rate"] == pytest.approx(92.4)

    # Also verify if Oct 14 itself is excluded (via end_date=Oct 13 or missing), Oct 15 is NOT promoted to T+5
    fx_win_no_14 = svc.get_fx_analytics(start_date=date(2026, 10, 1), end_date=date(2026, 10, 13))
    assert fx_win_no_14["mpc_event_windows"][0]["t5_date"] is None
    assert fx_win_no_14["mpc_event_windows"][0]["t5_rate"] is None


def test_clean_checkout_public_bundle_includes_explicit_synthetic_regulatory_demo(tmp_path: Path) -> None:
    from quantour.ingestion.licensing import build_public_deployment_bundle

    for policy in ("owner_full_data", "strict_licensing"):
        bdir = tmp_path / f"clean_{policy}"
        res = build_public_deployment_bundle(
            tmp_path / "missing_warehouse.duckdb",
            bdir,
            source_rag_index_dir=None,
            source_processed_dir=None,
            source_raw_dir=None,
            source_reports_dir=None,
            source_eval_dir=None,
            source_benchmark_dir=None,
            source_regulatory_db_path=tmp_path / "missing_reg.duckdb",
            source_regulatory_rag_dir=tmp_path / "missing_reg_rag",
            web_public_dir=None,
            include_synthetic_demo_if_empty=True,
            deployment_policy=policy,
        )
        assert res.regulatory_data_origin == "synthetic_demo"
        assert res.is_synthetic_regulatory is True
        assert res.regulatory_observations_included >= 75
        assert res.regulatory_rag_chunks_included == 2

        pub_app = create_app(
            ApiSettings(
                deployment_mode="public",
                deployment_policy=policy,
                public_snapshot_manifest_path=Path(res.manifest_path),
                local_market_enabled=False,
            )
        )
        with TestClient(pub_app) as c:
            h = c.get("/api/v1/health").json()
            assert h["is_synthetic_demo"] is True
            assert h["data_origin"] == "synthetic_demo"
            ov = c.get("/api/v1/regulatory/overview").json()
            assert ov["is_synthetic_demo"] is True
            assert ov["data_origin"] == "synthetic_demo"
            assert ov["coverage"]["counts"]["observations_total"] == res.regulatory_observations_included
            assert ov["coverage"]["counts"]["policy_events"] >= 2
            assert ov["coverage"]["counts"]["documents"] >= 2
            fx = c.get("/api/v1/macro/fx").json()
            assert fx["is_synthetic_demo"] is True
            assert fx["data_origin"] == "synthetic_demo"
            assert "SYNTHETIC_DEMO" in fx["source_attribution"]
            assert "FBIL Reference Rate" not in fx["source_attribution"]
            assert fx["synthetic_demo_warning"]
            assert fx["latest"]["rate"] > 80.0
            assert len(fx["mpc_event_windows"]) >= 1
            assert fx["mpc_event_windows"][0]["t5_rate"] is not None
            doc = c.get("/api/v1/regulatory/documents/search", params={"q": "Policy Repo Rate"}).json()
            assert doc["index_ready"] is True and doc["total_indexed_chunks"] == 2


def test_rbi_sibc_and_hbs_respect_publication_dates_no_lookahead(tmp_path: Path) -> None:
    from unittest.mock import patch
    import httpx
    from quantour.regulatory.providers.rbi import RbiRegulatoryProvider, RBI_SIBC_URL, _extract_rbi_pr_date, _extract_rbi_url_date
    from quantour.regulatory.service import RegulatoryService

    # Unit check PR HTML & URL date extractors on authentic RBI filenames (2021-2026)
    assert _extract_rbi_pr_date("<html><body>Date : Sep 30, 2026</body></html>") == date(2026, 9, 30)
    assert _extract_rbi_url_date("https://rbidocs.rbi.org.in/rdocs/content/docs/SIBC30092026ENG.xlsx") == date(2026, 9, 30)
    assert _extract_rbi_url_date("https://rbidocs.rbi.org.in/rdocs/content/docs/PR1000SIBC290825.xlsx") == date(2025, 8, 29)
    assert _extract_rbi_url_date("https://rbidocs.rbi.org.in/rdocs/content/docs/PR116826022021_S1.xlsx") == date(2021, 2, 26)
    assert _extract_rbi_url_date("https://rbidocs.rbi.org.in/rdocs/content/docs/SDC31032021FL_S1.xlsx") == date(2021, 3, 31)
    assert _extract_rbi_url_date("https://rbidocs.rbi.org.in/rdocs/Publications/DOCs/158T_HBIE310720269B3D.XLSX") == date(2026, 7, 31)

    pr_url = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=63697"
    xlsx_url = "https://rbidocs.rbi.org.in/rdocs/content/docs/SIBC30092026ENG.xlsx"

    def _handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == RBI_SIBC_URL and request.method == "GET":
            return httpx.Response(200, text="<html><input type='hidden' name='k' value='v'></html>")
        if u == RBI_SIBC_URL and request.method == "POST":
            return httpx.Response(200, text="<html><a href='BS_PressReleaseDisplay.aspx?prid=63697'>Aug 2026</a></html>")
        if u == pr_url:
            return httpx.Response(200, text=f"<html><body>Date : Sep 30, 2026 <a href='{xlsx_url}'>XLS</a></body></html>")
        if u == xlsx_url:
            return httpx.Response(200, content=b"PK\x03\x04_mock_xlsx")
        return httpx.Response(404)

    mock_sheets = {
        "Sheet1": [
            ["", "Oct 31, 2025", "Aug 31, 2026"],
            ["Non-food Credit", "18000000", "22275525"],
        ]
    }
    svc = RegulatoryService(
        db_path=tmp_path / "reg.duckdb",
        index_dir=tmp_path / "reg_idx",
        rbi_provider=RbiRegulatoryProvider(cache_dir=tmp_path / "rbi_cache", client=httpx.Client(transport=httpx.MockTransport(_handler))),
    )
    svc.ensure_initialized()
    with patch("quantour.regulatory.providers.rbi.read_xlsx_sheets", return_value=mock_sheets):
        res = svc.rbi.fetch_sectoral_credit(years=[2026], max_releases_per_year=1)
    aug_obs = [o for o in res.observations if o.series_id == "sectoral_non_food_credit" and o.observation_date == date(2026, 8, 31)]
    assert len(aug_obs) == 1
    assert aug_obs[0].publication_date == date(2026, 9, 30)
    svc.store.upsert_observations(res.observations)

    # Querying as of August 31, 2026 must NOT leak the September 30 press release!
    pre_release, _ = svc.store.query_observations(series_id="sectoral_non_food_credit", as_of_date=date(2026, 8, 31))
    assert all(r["observation_date"] != "2026-08-31" for r in pre_release)
    post_release, _ = svc.store.query_observations(series_id="sectoral_non_food_credit", as_of_date=date(2026, 9, 30))
    assert any(r["observation_date"] == "2026-08-31" and r["publication_date"] == "2026-09-30" for r in post_release)

