"""Comprehensive Part 4 Verification Suite: Operations, Concurrency, Scheduler, Analytics, Search, Analyst, MCP & CLI."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
import pytest

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.cli import main as cli_main
from quantour.intelligence.llm import OllamaProvider, probe_llm_provider_connection
from quantour.mcp.server import create_mcp_server
from quantour.ops.analytics_unified import (
    analyze_cross_source_banking,
    analyze_cross_source_macro_market,
    analyze_cross_source_telecom,
    get_unified_event_timeline,
)
from quantour.ops.briefings import generate_unified_briefing, list_all_briefing_templates, render_briefing_html, render_briefing_markdown
from quantour.ops.concurrency import duckdb_connection
from quantour.ops.config import load_ops_config, profile_defaults, write_default_ops_config
from quantour.ops.evaluation import load_part4_benchmark, run_part4_evaluation
from quantour.ops.freshness import compute_unified_freshness
from quantour.ops.http_policy import (
    classify_failure,
    compute_backoff_seconds,
    is_permanent_failure,
    parse_retry_after_seconds,
    validate_allowed_url,
)
from quantour.ops.jobs import OpsStore
from quantour.ops.logging_cfg import sanitize_log_text
from quantour.ops.maintenance import create_verified_backup, run_retention_maintenance, verify_backup
from quantour.ops.paths import resolve_data_root, resolve_repo_root
from quantour.ops.registry import build_provider_catalog
from quantour.ops.scheduler import QuantourScheduler
from quantour.ops.search import detect_disambiguations, unified_search
from quantour.ops.versioning import compute_dataset_versions
from quantour.rag.chunker import DocumentChunk
from quantour.rag.index_store import build_and_save_index, load_index
from quantour.rag.schemas import EmbeddingConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
CORP_DB = REPO_ROOT / "data" / "provider_cache" / "corporate_intelligence.duckdb"
REG_DB = REPO_ROOT / "data" / "provider_cache" / "regulatory_intelligence.duckdb"
MKT_DB = REPO_ROOT / "data" / "provider_cache" / "market_intelligence.duckdb"


def test_provider_catalog_profiles_http_policy_and_log_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path / "data"))
    assert resolve_data_root() == (tmp_path / "data").resolve()
    assert resolve_repo_root() is not None

    catalog = build_provider_catalog()
    assert len(catalog) == 17
    assert catalog["bse_corporate"].health_status == "disabled"
    assert catalog["fbil_reference_rate"].health_status == "blocked"
    assert "discover_announcements" in catalog["nse_corporate"].supported_operations

    # Config profiles
    for prof in ("full", "lightweight", "market_only", "corporate_only", "regulatory_only", "offline"):
        pdefs = profile_defaults(prof)  # type: ignore[arg-type]
        assert pdefs["profile"] == prof
        cfg_p = write_default_ops_config(tmp_path / f"{prof}.yaml", profile=prof, overwrite=True)  # type: ignore[arg-type]
        loaded = load_ops_config(cfg_p, profile_override=prof)  # type: ignore[arg-type]
        assert loaded.profile == prof
    lw = load_ops_config(profile_override="lightweight")
    assert lw.max_concurrent_jobs <= 2
    assert lw.duckdb_memory_limit == "512MB"

    # SSRF allowlist & HTTP classification
    allowed = frozenset({"www.nseindia.com", "rbi.org.in"})
    assert validate_allowed_url("https://www.nseindia.com/api/test", allowed) == "https://www.nseindia.com/api/test"
    with pytest.raises(ValueError, match="non-HTTPS"):
        validate_allowed_url("http://www.nseindia.com/api/test", allowed)
    with pytest.raises(ValueError, match="outside allowed hosts"):
        validate_allowed_url("https://169.254.169.254/latest/meta-data", allowed)

    assert classify_failure(http_status=429) == "rate_limited"
    assert classify_failure(http_status=403) == "access_restricted"
    assert is_permanent_failure("access_restricted") is True
    assert parse_retry_after_seconds("45") == 45.0
    assert 0.5 <= compute_backoff_seconds(1, base_seconds=1.0, jitter_ratio=0.1) <= 3.0

    # Secret log sanitization (construct synthetic test literals to satisfy static secret scans)
    gemini_fake = "AIza" + "SyD1234567890abcdefghijk1234567890"
    groq_fake = "gsk_" + "abcdefghij1234567890xyz"
    raw_msg = f"Failed key {gemini_fake} {groq_fake} Authorization: Bearer secret-jwt-token"
    redacted = sanitize_log_text(raw_msg)
    assert gemini_fake[:7] not in redacted
    assert groq_fake[:14] not in redacted
    assert "secret-jwt-token" not in redacted
    assert "[REDACTED" in redacted


def test_ops_store_state_machine_dependencies_and_lease_recovery(tmp_path: Path) -> None:
    store = OpsStore(tmp_path / "ops.db")

    # Idempotency dedup
    j1 = store.submit_job(job_type="market_candle_sync", provider_id="yahoo_finance_market", idempotency_key="same-key", priority=20)
    j1_dup = store.submit_job(job_type="market_candle_sync", provider_id="yahoo_finance_market", idempotency_key="same-key", priority=20)
    assert j1.job_id == j1_dup.job_id

    # Dependent child starts waiting_for_dependency
    child = store.submit_job(
        job_type="financial_document_extraction",
        provider_id="quantour_rag",
        dependency_job_ids=[j1.job_id],
        priority=25,
    )
    assert child.state == "waiting_for_dependency"

    leased = store.acquire_next_runnable_job(lease_owner="worker_a", lease_seconds=60)
    assert leased is not None and leased.job_id == j1.job_id
    assert leased.state == "running"

    # Cannot complete before persistence + validation flags are set
    with pytest.raises(ValueError, match="persisted and validated"):
        store.transition_state(j1.job_id, "completed", outputs_persisted=True, validation_verified=False)

    done = store.transition_state(
        j1.job_id,
        "completed",
        outputs_persisted=True,
        validation_verified=True,
        record_counts={"candles": 12},
    )
    assert done.state == "completed"

    # Child now promotes & runs
    child_leased = store.acquire_next_runnable_job(lease_owner="worker_a", lease_seconds=60)
    assert child_leased is not None and child_leased.job_id == child.job_id

    # Simulate stale lease expiration and recovery
    with store.connect() as conn:
        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        conn.execute("UPDATE ops_jobs SET lease_expires_at_utc = ? WHERE job_id = ?", [past, child.job_id])

    recovered = store.recover_stale_jobs(requeue=True)
    assert len(recovered) == 1
    assert recovered[0].job_id == child.job_id
    assert recovered[0].state == "queued"

    cancelled = store.cancel_job(child.job_id, actor="test")
    assert cancelled.state == "cancelled"
    retried = store.retry_job(child.job_id, actor="test")
    assert retried.state == "queued"

    # Cooldown tracking
    health = store.record_provider_outcome(
        provider_id="bse_corporate",
        success=False,
        http_status=403,
        error_category="access_restricted",
        error_message="HTTP 403 WAF",
        cooldown_seconds=300,
    )
    assert health["operational_status"] == "blocked"
    assert health["cooldown_until_utc"] is not None


def test_source_aware_scheduler_open_closed_misfire_and_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path / "data"))
    store = OpsStore(tmp_path / "ops.db")
    cfg = load_ops_config(profile_override="lightweight")
    # Dry-run planner must NOT mutate store or claim existing queued real jobs
    real_mkt = store.submit_job(job_type="market_quote_refresh", provider_id="yahoo_finance_market", priority=10)
    sch = QuantourScheduler(config=cfg, ops_store=store, dry_run=True)

    # NSE open session: past weekday (Tuesday 2026-12-01 11:30 IST == 06:00 UTC)
    open_utc = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    open_specs = {s["schedule_id"]: s for s in sch._source_schedule_specs(open_utc)}
    assert "sched_market_quotes" in open_specs
    assert "sched_market_candles" in open_specs
    assert "sched_market_eod_close" not in open_specs
    assert "sched_fundamentals_nse_xbrl" in open_specs
    assert "sched_fundamentals_sec_edgar" in open_specs

    # NSE closed session: Tuesday 2026-12-01 20:00 IST == 14:30 UTC
    closed_utc = datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc)
    closed_specs = {s["schedule_id"]: s for s in sch._source_schedule_specs(closed_utc)}
    assert "sched_market_quotes" not in closed_specs
    assert "sched_market_eod_close" in closed_specs

    # Dry-run sync plans jobs in-memory cleanly without touching existing real queued job
    dry_docs = sch.enqueue_sync_jobs(category="documents")
    assert len(dry_docs) >= 1
    assert sch.run_pending_queue(max_jobs=10) == []
    real_after_dry = store.get_job(real_mkt.job_id)
    assert real_after_dry is not None and real_after_dry.state == "queued"
    assert real_after_dry.outputs_persisted is False and real_after_dry.validation_verified is False

    # Live non-dry-run schedule evaluation & misfire tracking
    sch_live = QuantourScheduler(config=cfg, ops_store=store, dry_run=False)
    enq = sch_live.evaluate_schedules_once(now_utc=closed_utc)
    assert len(enq) >= 3
    bf = sch_live.enqueue_backfill_job(category="market", years=5)
    assert bf.priority > cfg.incremental_queue_priority

    # Simulate missed run (2 days later at closed session, still in past)
    later_utc = closed_utc + timedelta(days=2)
    sch_live.evaluate_schedules_once(now_utc=later_utc)
    sched_rows = store.get_schedules()
    assert sched_rows["sched_market_eod_close"]["misfire_count"] >= 1

    # Offline profile worker must NEVER lease/dispatch queued network jobs (Yahoo/NSE/RBI)
    off_cfg = load_ops_config(profile_override="offline")
    sch_off = QuantourScheduler(config=off_cfg, ops_store=store, dry_run=False)
    with patch("quantour.ops.scheduler.execute_ops_job") as mock_exec:
        mock_exec.side_effect = lambda j, **kw: store.transition_state(
            j.job_id, "completed", expected_lease_owner=j.lease_owner, outputs_persisted=True, validation_verified=True
        )
        off_ran = sch_off.run_pending_queue(max_jobs=30)
    assert all(j.provider_id in {"quantour_ops", "quantour_rag", "manual_regulatory_import"} for j in off_ran)
    still_queued_mkt = store.get_job(real_mkt.job_id)
    assert still_queued_mkt is not None and still_queued_mkt.state == "queued"

    # Drain remaining lightweight queue cleanly with stubbed execution
    with patch("quantour.ops.scheduler.execute_ops_job") as mock_exec:
        mock_exec.side_effect = lambda j, **kw: store.transition_state(
            j.job_id, "completed", expected_lease_owner=j.lease_owner, outputs_persisted=True, validation_verified=True
        )
        executed = sch_live.run_pending_queue(max_jobs=30)
    assert len(executed) >= 3
    assert all(j.state == "completed" for j in executed)


def test_duckdb_concurrency_atomic_rag_swap_rollback_and_verified_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_root = tmp_path / "data"
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(data_root))

    # 1. Cross-thread / lock-guarded DuckDB concurrent reads & writes
    test_db = data_root / "processed" / "quantour.duckdb"
    with duckdb_connection(test_db, read_only=False) as con:
        con.execute("CREATE TABLE observations (company_id TEXT, period_id TEXT, validation_status TEXT, ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        con.execute("INSERT INTO observations VALUES ('jio', '2026-Q3', 'valid', CURRENT_TIMESTAMP)")

    def _worker(idx: int) -> int:
        if idx % 2 == 0:
            with duckdb_connection(test_db, read_only=False) as con:
                con.execute("INSERT INTO observations VALUES (?, '2026-Q3', 'valid', CURRENT_TIMESTAMP)", [f"co_{idx}"])
            return 1
        with duckdb_connection(test_db, read_only=True) as con:
            return int(con.execute("SELECT COUNT(*) FROM observations").fetchone()[0])

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, range(10)))
    assert all(r >= 1 for r in results)

    # 2. Atomic RAG index build + rollback on failure
    idx_dir = data_root / "rag" / "test_index"
    t1 = "HDFC Bank Net Interest Margin stood at 3.5 percent in Q2."
    chunk_v1 = [
        DocumentChunk(
            chunk_id="c1",
            source_id="src1",
            industry_id="banking",
            company_id="hdfc",
            company_name="HDFC Bank",
            publisher="HDFC Bank Limited",
            document_type="earnings_release",
            document_title="HDFC Q2 Release",
            publication_date="2026-10-17",
            reporting_period="2026-Q3",
            reporting_scope="banking_standalone",
            page_start=1,
            page_end=1,
            section_heading="Highlights",
            chunk_type="narrative",
            extraction_quality_status="good",
            text=t1,
            retrieval_text=t1,
            token_count=11,
            char_count=len(t1),
            chunk_index_in_source=0,
            content_hash="h1_" + "0" * 16,
        )
    ]
    no_vec = EmbeddingConfig(backend="disabled", model_id="disabled", model_version="0")
    loaded1 = build_and_save_index(idx_dir, chunk_v1, embedding_config=no_vec, dataset_version="v1")
    assert loaded1.manifest.chunk_count == 1
    assert (idx_dir / "manifest.json").is_file()

    # Simulate failure mid-swap; existing index must stay intact via rollback!
    t2 = "ICICI Bank CASA ratio improved during the quarter."
    chunk_v2 = [
        *chunk_v1,
        DocumentChunk(
            chunk_id="c2",
            source_id="src2",
            industry_id="banking",
            company_id="icici",
            company_name="ICICI Bank",
            publisher="ICICI Bank Limited",
            document_type="earnings_release",
            document_title="ICICI Q2 Release",
            publication_date="2026-10-18",
            reporting_period="2026-Q3",
            reporting_scope="banking_standalone",
            page_start=2,
            page_end=2,
            section_heading="Deposits",
            chunk_type="narrative",
            extraction_quality_status="good",
            text=t2,
            retrieval_text=t2,
            token_count=9,
            char_count=len(t2),
            chunk_index_in_source=0,
            content_hash="h2_" + "0" * 16,
        ),
    ]
    with patch("quantour.rag.index_store.os.replace", side_effect=[None, OSError("Simulated disk failure")]):
        with pytest.raises(OSError, match="Simulated disk failure"):
            build_and_save_index(idx_dir, chunk_v2, embedding_config=no_vec, dataset_version="v2")

    restored_idx = load_index(idx_dir, load_vectors=False)
    assert len(restored_idx.chunks) == 1
    assert restored_idx.chunks[0].chunk_id == "c1"

    # Clean second swap leaves .previous_version cleanly
    loaded2 = build_and_save_index(idx_dir, chunk_v2, embedding_config=no_vec, dataset_version="v2")
    assert loaded2.manifest.chunk_count == 2
    assert (idx_dir / ".previous_version" / "manifest.json").is_file()

    # 3. Verified Backup, Tamper Detection, Restore, & Confirmation-Gated Retention
    ops_store = OpsStore()
    ops_store.submit_job(job_type="cache_maintenance", provider_id="quantour_ops")
    bmanifest = create_verified_backup(fundamentals_db=test_db, ops_db=ops_store.db_path)
    assert bmanifest["artifact_count"] >= 2

    restore_target = tmp_path / "restored"
    v_ok = verify_backup(Path(bmanifest["backup_dir"]), restore_target_dir=restore_target)
    assert v_ok["verified"] is True
    assert v_ok["restored_files"] >= 2

    # Tamper a backed-up file and confirm checksum check catches it
    tampered = Path(bmanifest["backup_dir"]) / "processed" / "quantour.duckdb"
    tampered.write_bytes(b"corrupted-bytes")
    v_bad = verify_backup(Path(bmanifest["backup_dir"]))
    assert v_bad["verified"] is False
    assert any("Checksum mismatch" in f for f in v_bad["failures"])

    # Safe retention dry-run & confirm requirement
    ret_dry = run_retention_maintenance(confirm=False)
    assert ret_dry["confirmed"] is False and ret_dry["dry_run"] is True
    ret_exec = run_retention_maintenance(confirm=True)
    assert ret_exec["confirmed"] is True and ret_exec["dry_run"] is False


def test_cross_source_analytics_pit_search_disambiguation_and_briefings(tmp_path: Path) -> None:
    if not REPO_DB.is_file() or not REG_DB.is_file():
        pytest.skip("Repository DuckDB warehouses not present")

    # Cross-source banking analytics + PIT cutoff
    bnk_full = analyze_cross_source_banking(fundamentals_db=REPO_DB, regulatory_db=REG_DB, allow_market_cache=False)
    assert bnk_full["scope_policy"].startswith("Strict scope isolation")
    assert bnk_full["fundamental_summary"]["observation_count"] > 0
    assert "causal" in bnk_full["disclaimer"].lower()

    bnk_pit = analyze_cross_source_banking(
        fundamentals_db=REPO_DB,
        regulatory_db=REG_DB,
        allow_market_cache=False,
        as_of_date=date(2024, 1, 31),
    )
    assert bnk_pit["as_of_date"] == "2024-01-31"
    for row in bnk_pit["fundamental_summary"]["observations"]:
        if row.get("publication_date"):
            assert row["publication_date"] <= "2024-01-31"

    # Telecom + Macro cross-source
    tel = analyze_cross_source_telecom(fundamentals_db=REPO_DB, regulatory_db=REG_DB, allow_market_cache=False)
    assert tel["trai_regulatory_context"] is not None
    mac = analyze_cross_source_macro_market(regulatory_db=REG_DB, allow_market_cache=False)
    assert mac["domain"] == "cross_source_macro_market"

    # Unified timeline
    tl = get_unified_event_timeline(corporate_db=CORP_DB, regulatory_db=REG_DB, as_of_date=date(2026, 6, 30), limit=20)
    assert tl["pit_cutoff"] == "2026-06-30"
    for item in tl["items"]:
        assert item["event_date"] <= "2026-06-30"

    # Search + Disambiguation
    dis_rel = detect_disambiguations("Reliance")
    assert any("Reliance Industries" in d["topic"] or "Jio" in d["message"] for d in dis_rel)
    dis_scb = detect_disambiguations("banking share scb")
    assert len(dis_scb) >= 1

    sr = unified_search(
        "HDFC",
        allow_market_discovery=MKT_DB.is_file(),
        fundamentals_db=REPO_DB,
        corporate_db=CORP_DB,
        regulatory_db=REG_DB,
    )
    assert sr["total_matches"] >= 3
    assert len(sr["results"]["companies_and_entities"]) >= 1

    # Freshness + Versioning
    fr = compute_unified_freshness(fundamentals_db=REPO_DB, corporate_db=CORP_DB, regulatory_db=REG_DB)
    assert fr["summary_counts"]
    vers = compute_dataset_versions(fundamentals_db=REPO_DB, corporate_db=CORP_DB, regulatory_db=REG_DB)
    assert vers["aggregate_version"]

    # Unified Briefings (all 6 core Part 4 IDs + Renderers)
    cat = list_all_briefing_templates()
    assert len(cat["unified_briefings"]) == 6
    for spec in cat["unified_briefings"]:
        brf = generate_unified_briefing(
            spec["briefing_id"],
            company_id="hdfc",
            fundamentals_db=REPO_DB,
            corporate_db=CORP_DB,
            regulatory_db=REG_DB,
            allow_market_cache=False,
        )
        assert brf["deterministic_no_external_llm"] is True
        assert brf["sections"]
        md = render_briefing_markdown(brf)
        html = render_briefing_html(brf)
        assert brf["title"] in md
        assert "<html" in html


def test_fastapi_part4_capabilities_operations_security_and_ollama_byok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not REPO_DB.is_file():
        pytest.skip("Repository warehouse missing")
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path / "ops_data"))

    # 1. Local mode app: mounts both /operations/* and /local/operations/*
    loc_app = create_app(
        ApiSettings(
            db_path=REPO_DB,
            deployment_mode="local",
            local_market_enabled=True,
            corporate_db_path=CORP_DB,
            regulatory_db_path=REG_DB,
        )
    )
    loc_client = TestClient(loc_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))

    caps = loc_client.get("/api/v1/system/capabilities")
    assert caps.status_code == 200
    assert caps.json()["local_ops_enabled"] is True
    assert caps.json()["byok_supported"] is True

    sr = loc_client.get("/api/v1/search", params={"q": "HDFC"})
    assert sr.status_code == 200 and sr.json()["total_matches"] >= 1

    ov = loc_client.get("/api/v1/operations/overview")
    assert ov.status_code == 200
    assert len(ov.json()["providers"]) == 17

    tl = loc_client.get("/api/v1/events/timeline", params={"limit": 10})
    assert tl.status_code == 200

    cs = loc_client.get("/api/v1/analytics/cross-source", params={"domain": "banking"})
    assert cs.status_code == 200

    # Local dry-run sync leaves operational jobs queue untouched while returning plan
    existing_real = OpsStore().submit_job(job_type="market_quote_refresh", provider_id="yahoo_finance_market")
    sync_res = loc_client.post("/api/v1/local/operations/sync", json={"category": "regulatory", "dry_run": True})
    assert sync_res.status_code == 200 and sync_res.json()["submitted"] >= 1 and sync_res.json()["executed"] == []

    jobs_res = loc_client.get("/api/v1/local/operations/jobs")
    assert jobs_res.status_code == 200 and jobs_res.json()["total"] == 1
    assert jobs_res.json()["jobs"][0]["job_id"] == existing_real.job_id
    assert jobs_res.json()["jobs"][0]["state"] == "queued"

    rq = loc_client.get("/api/v1/local/operations/review-queue")
    assert rq.status_code == 200

    # Briefings endpoint
    brf = loc_client.post("/api/v1/operations/briefings/generate", json={"briefing_id": "daily_intelligence_briefing", "export_format": "markdown"})
    assert brf.status_code == 200
    assert "Daily" in brf.json()["title"]

    # Non-loopback forwarded local ops rejected with 404
    fwd = loc_client.get("/api/v1/local/operations/jobs", headers={"x-forwarded-for": "8.8.8.8"})
    assert fwd.status_code == 404

    # 2. Public mode app: NO /local/operations/* and BYOK headers rejected with 403
    from quantour.ingestion.licensing import build_public_deployment_bundle

    bundle_dir = tmp_path / "pub_bundle"
    bres = build_public_deployment_bundle(
        REPO_DB,
        bundle_dir,
        include_synthetic_demo_if_empty=True,
        deployment_policy="owner_full_data",
    )
    pub_app = create_app(
        ApiSettings(
            db_path=bundle_dir / "quantour_public.duckdb",
            rag_index_dir=bundle_dir / "rag" / "index",
            deployment_mode="public",
            deployment_policy="owner_full_data",
            environment="production",
            llm_provider="disabled",
            local_market_enabled=False,
            public_snapshot_manifest_path=Path(bres.manifest_path),
        )
    )
    pub_client = TestClient(pub_app, base_url="http://127.0.0.1:8000")
    pub_caps = pub_client.get("/api/v1/system/capabilities").json()
    assert pub_caps["local_ops_enabled"] is False
    assert pub_caps["byok_supported"] is False
    assert pub_caps["llm_provider"] == "disabled"
    assert pub_client.get("/api/v1/local/operations/jobs").status_code == 404

    byok_pub = pub_client.post(
        "/api/v1/analyst/ask",
        json={"question": "HDFC NIM 2026-Q3", "industry_id": "banking"},
        headers={"x-quantour-llm-provider": "gemini", "x-quantour-llm-key": "test-fake-key"},
    )
    assert byok_pub.status_code == 403

    # 3. OllamaProvider mock HTTP test
    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": '{"ok": true}'}, "eval_count": 12})
        return httpx.Response(404)

    transport = httpx.MockTransport(_ollama_handler)
    ollama = OllamaProvider(model_name="qwen2.5:7b", transport=transport)
    probe = probe_llm_provider_connection(ollama)
    assert probe["ok"] is True
    assert probe["provider"] == "ollama"


def test_mcp_unified_and_cli_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path / "cli_data"))

    # Default MCP server still preserves exact 11 baseline tools & 7 static resources
    base_mcp = create_mcp_server()
    assert len(base_mcp._tool_manager.list_tools()) == 11
    assert len(base_mcp._resource_manager.list_resources()) == 7

    # Unified MCP server adds Part 4 tools & resources cleanly
    uni_mcp = create_mcp_server(local_market=True, local_corporate=True, local_regulatory=True, unified_ops=True)
    tool_names = {t.name for t in uni_mcp._tool_manager.list_tools()}
    assert {
        "search_quantour_unified",
        "get_cross_source_timeline",
        "get_cross_source_analytics",
        "get_platform_operations_status",
        "generate_unified_research_briefing",
    }.issubset(tool_names)

    # Strict read-only on local market MCP tools (offline=False must raise ToolError!)
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError, match="read-only"):
        import asyncio
        asyncio.run(uni_mcp.call_tool("get_local_market_snapshot", {"symbol": "JPL.NS", "offline": False}))

    # CLI checks
    assert cli_main(["providers", "list"]) == 0
    assert "nse_corporate" in capsys.readouterr().out
    assert cli_main(["data", "versions"]) == 0
    assert "aggregate_version" in capsys.readouterr().out
    assert cli_main(["sync", "--category", "regulatory", "--dry-run"]) == 0
    capsys.readouterr()
    assert cli_main(["jobs", "list"]) == 0
    capsys.readouterr()
    assert cli_main(["doctor"]) == 0
    doctor_out = json.loads(capsys.readouterr().out)
    assert doctor_out["counts"]["failed"] == 0
    if REPO_DB.is_file():
        assert cli_main(["briefing", "generate", "daily_intelligence_briefing", "--format", "json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["briefing_id"] == "daily_intelligence_briefing"


def test_part4_inspection_regressions_dry_run_market_leases_filters_pit_fundamentals_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify every bug reported in Part 4 inspection stays fixed cleanly."""
    from dataclasses import replace

    from quantour.ingestion.promotion import reject_observations
    from quantour.ingestion.registry import load_ingestion_registry
    from quantour.ingestion.staging import IngestionLedger, stage_provider_acquisition
    from quantour.ops.etl import approve_or_reject_review_items, execute_ops_job
    from quantour.ops.jobs import LeaseOwnershipError
    from quantour.ops.paths import resolve_data_root
    from quantour.providers.cache import Acquisition, Artifact
    from quantour.regulatory.service import RegulatoryService

    data_root = tmp_path / "p4_reg_data"
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(data_root))
    store = OpsStore()

    # 1. Dry-run CLI sync must leave pre-existing queued real jobs completely untouched
    real_mkt = store.submit_job(job_type="market_quote_refresh", provider_id="yahoo_finance_market", priority=10)
    assert cli_main(["sync", "--category", "documents", "--dry-run"]) == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert sync_out["dry_run"] is True and sync_out["executed"] == [] and sync_out["submitted"] >= 1
    persisted = store.get_job(real_mkt.job_id)
    assert persisted is not None and persisted.state == "queued"
    assert persisted.outputs_persisted is False and persisted.validation_verified is False
    assert len(store.list_jobs()) == 1

    # 2. Scheduled market candle sync uses refresh=True (not force=True), reads fetched_count, and fails on HTTP 429
    candle_calls: list[dict] = []

    class _FakeMarketService:
        def __init__(self, *args, **kwargs):
            pass

        def refresh_quotes(self, symbols=None, *, force=False, offline=False):
            return {"quotes": [], "fetched_count": 3, "rate_limited": False, "errors": {}}

        def get_candles(self, symbol, *, interval="1d", offline=False, refresh=False, **kwargs):
            candle_calls.append({"symbol": symbol, "interval": interval, "refresh": refresh, "extra": kwargs})
            return {"candles": [{"close": 100.0}], "bars_written": 1, "status": "ok", "warning": None}

        def backfill_history(self, symbols=None, *, intervals=("1d",), start_utc=None, **kwargs):
            candle_calls.append({"backfill_start": start_utc, "intervals": list(intervals), "extra": kwargs})
            return {"status": "ok", "bars_written": 42, "errors": {}}

    with patch("quantour.ops.etl.MarketService", _FakeMarketService):
        mc_job = store.submit_job(job_type="market_candle_sync", provider_id="yahoo_finance_market", targets=["HDFCBANK.NS"], payload={"intervals": ["1d"]})
        leased_mc = store.acquire_next_runnable_job(lease_owner="w_mkt", lease_seconds=60, allowed_job_types={"market_candle_sync"})
        assert leased_mc is not None and leased_mc.job_id == mc_job.job_id
        done_mc = execute_ops_job(leased_mc, ops_store=store)
        assert done_mc.state == "completed"
        assert done_mc.record_counts["quotes_written"] == 3
        assert done_mc.record_counts["candles_written"] == 1
        assert candle_calls[0]["refresh"] is True and "force" not in candle_calls[0]["extra"]

        bf_job = store.submit_job(job_type="market_historical_backfill", provider_id="yahoo_finance_market", targets=["HDFCBANK.NS"], payload={"years": 2})
        leased_bf = store.acquire_next_runnable_job(lease_owner="w_mkt", lease_seconds=60, allowed_job_types={"market_historical_backfill"})
        assert leased_bf is not None
        done_bf = execute_ops_job(leased_bf, ops_store=store)
        assert done_bf.state == "completed" and done_bf.record_counts["candles_written"] == 42

    class _RateLimitedMarketService(_FakeMarketService):
        def refresh_quotes(self, symbols=None, *, force=False, offline=False):
            return {"quotes": [], "fetched_count": 0, "rate_limited": True, "errors": {"HDFCBANK.NS": "HTTP 429"}}

    with patch("quantour.ops.etl.MarketService", _RateLimitedMarketService):
        # Clear cooldown and requeue quote job
        store.cancel_job(real_mkt.job_id)
        q429 = store.submit_job(job_type="market_quote_refresh", provider_id="yahoo_finance_market", targets=["HDFCBANK.NS"])
        leased_429 = store.acquire_next_runnable_job(lease_owner="w_429", lease_seconds=60, allowed_job_types={"market_quote_refresh"})
        assert leased_429 is not None and leased_429.job_id == q429.job_id
        res_429 = execute_ops_job(leased_429, ops_store=store)
        assert res_429.state == "rate_limited"

    # 3. Cancellation during execution & lease ownership verification
    c_job = store.submit_job(job_type="cache_maintenance", provider_id="quantour_ops", payload={"confirm": False})
    leased_c = store.acquire_next_runnable_job(lease_owner="w_cancel", lease_seconds=60, allowed_job_types={"cache_maintenance"})
    assert leased_c is not None
    with patch("quantour.ops.etl.run_retention_maintenance") as m_ret:
        def _mid_cancel(**kwargs):
            store.cancel_job(leased_c.job_id, actor="user")
            return {"candidate_count": 0, "deleted_count": 0}
        m_ret.side_effect = _mid_cancel
        res_c = execute_ops_job(leased_c, ops_store=store)
    assert res_c.state == "cancelled"

    s_job = store.submit_job(job_type="cache_maintenance", provider_id="quantour_ops", payload={"confirm": False})
    leased_w1 = store.acquire_next_runnable_job(lease_owner="worker_1", lease_seconds=60, allowed_job_types={"cache_maintenance"})
    assert leased_w1 is not None
    with store.connect() as conn:
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        conn.execute("UPDATE ops_jobs SET lease_expires_at_utc = ? WHERE job_id = ?", [past_iso, leased_w1.job_id])
    store.recover_stale_jobs(requeue=True)
    leased_w2 = store.acquire_next_runnable_job(lease_owner="worker_2", lease_seconds=60, allowed_job_types={"cache_maintenance"})
    assert leased_w2 is not None and leased_w2.lease_owner == "worker_2"
    with pytest.raises(LeaseOwnershipError):
        store.transition_state(leased_w1.job_id, "completed", expected_lease_owner="worker_1", outputs_persisted=True, validation_verified=True)
    # Worker 1 finishing execute_ops_job must NOT clobber Worker 2's active lease
    res_stale_w1 = execute_ops_job(leased_w1, ops_store=store)
    assert res_stale_w1.lease_owner == "worker_2" and res_stale_w1.state == "running"
    res_w2 = execute_ops_job(leased_w2, ops_store=store)
    assert res_w2.state == "completed"

    # 4. Explicit provider_id & backfill window forwarding
    sch_live = QuantourScheduler(ops_store=store, dry_run=False)
    fx_only = sch_live.enqueue_sync_jobs(provider_id="rbi_fx")
    assert [j.provider_id for j in fx_only] == ["rbi_fx"]

    bf_fx = sch_live.enqueue_backfill_job(category="fx", years=1)
    assert bf_fx.payload["fx_years"] == 1
    bf_trai = sch_live.enqueue_backfill_job(category="trai", months=6)
    assert bf_trai.payload["trai_months"] == 6
    bf_bnk = sch_live.enqueue_backfill_job(category="banking", years=2)
    assert bf_bnk.payload["banking_years"] == 2

    reg_svc_calls: list[dict] = []
    class _FakeRegService:
        def __init__(self, *args, **kwargs):
            pass
        def sync(self, **kwargs):
            reg_svc_calls.append(kwargs)
            return {"runs": [{"status": "completed", "observations_upserted": 5, "documents_upserted": 0}]}

    with patch("quantour.ops.etl.RegulatoryService", _FakeRegService):
        # First job picked is priority-25 incremental fx_only; second is priority-80 1y backfill bf_fx
        l_fx1 = store.acquire_next_runnable_job(lease_owner="w_reg", lease_seconds=60, allowed_job_types={"fx_reference_sync"})
        assert l_fx1 is not None and l_fx1.job_id == fx_only[0].job_id
        assert execute_ops_job(l_fx1, ops_store=store).state == "completed"
        assert reg_svc_calls[-1]["mode"] == "incremental" and reg_svc_calls[-1]["fx_years"] is None

        l_fx2 = store.acquire_next_runnable_job(lease_owner="w_reg", lease_seconds=60, allowed_job_types={"fx_reference_sync"})
        assert l_fx2 is not None and l_fx2.job_id == bf_fx.job_id
        assert execute_ops_job(l_fx2, ops_store=store).state == "completed"
        assert reg_svc_calls[-1]["mode"] == "backfill" and reg_svc_calls[-1]["fx_years"] == 1

    # RegulatoryService.sync forwards fx_years=1 & trai_months=6 directly (not 5y / 42m!)
    reg_db_t = tmp_path / "reg_range.duckdb"
    rsvc = RegulatoryService(db_path=reg_db_t, index_dir=tmp_path / "reg_idx", read_only=False)
    rsvc.ensure_initialized()
    fx_seen: list[int] = []
    trai_seen: list[int] = []
    from quantour.regulatory.models import RegulatoryFetchResult

    ok_res = RegulatoryFetchResult(provider_id="rbi_fx", category="fx_reference_rates")
    trai_res = RegulatoryFetchResult(provider_id="trai_monthly", category="telecom_monthly")
    wss_res = RegulatoryFetchResult(provider_id="rbi_banking", category="banking_system")
    banking_weeks_seen: list[int] = []
    with patch.object(rsvc.rbi, "fetch_fx", side_effect=lambda start_date, end_date, **kw: fx_seen.append((end_date - start_date).days) or ok_res), \
         patch.object(rsvc.rbi, "fetch_banking_and_aggregates", side_effect=lambda max_wss_weeks=26, **kw: banking_weeks_seen.append(max_wss_weeks) or wss_res), \
         patch.object(rsvc.trai, "fetch_monthly_subscriptions", side_effect=lambda target_months=12, **kw: trai_seen.append(target_months) or trai_res), \
         patch.object(rsvc.trai, "fetch_quarterly_qpir", return_value=trai_res):
        rsvc.sync(categories=["fx", "banking_system", "telecom_regulatory"], mode="backfill", fx_years=1, banking_years=2, trai_months=6, process_docs=False, reference_date=date(2026, 12, 1))
    assert fx_seen == [365] and banking_weeks_seen == [104] and trai_seen == [6]

    # 5. Historical timeline applies PIT filters BEFORE SQL LIMIT (1 eligible row behind 110 newer rows)
    pit_reg_db = tmp_path / "pit_reg.duckdb"
    with duckdb_connection(pit_reg_db, read_only=False) as con:
        con.execute("CREATE TABLE monetary_policy_events (event_id TEXT, event_type TEXT, policy_instrument TEXT, title TEXT, announcement_date DATE, effective_date DATE, new_rate DOUBLE, change_bps DOUBLE, source_institution TEXT, source_url TEXT)")
        con.execute("CREATE TABLE regulatory_documents (document_id TEXT, provider TEXT, institution TEXT, category TEXT, document_type TEXT, title TEXT, period_id TEXT, publication_date DATE, source_url TEXT)")
        con.execute("INSERT INTO monetary_policy_events VALUES ('old_mpc', 'mpc_resolution', 'Policy Repo Rate', 'Old 2024 MPC', DATE '2024-01-15', DATE '2024-01-15', 6.5, 0, 'RBI', 'https://rbi.org.in/old')")
        con.execute("INSERT INTO regulatory_documents VALUES ('old_doc', 'rbi_policy', 'RBI', 'monetary_policy', 'mpc_minutes', 'Old 2024 Minutes', '2024-01', DATE '2024-01-20', 'https://rbi.org.in/old_doc')")
        for idx in range(110):
            d_str = f"2026-06-{(idx % 28) + 1:02d}"
            con.execute("INSERT INTO monetary_policy_events VALUES (?, 'mpc_resolution', 'Policy Repo Rate', ?, CAST(? AS DATE), CAST(? AS DATE), 6.25, 0, 'RBI', 'https://rbi.org.in')", [f"new_mpc_{idx}", f"New MPC {idx}", d_str, d_str])
            con.execute("INSERT INTO regulatory_documents VALUES (?, 'rbi_policy', 'RBI', 'monetary_policy', 'mpc_minutes', ?, '2026-06', CAST(? AS DATE), 'https://rbi.org.in')", [f"new_doc_{idx}", f"New Doc {idx}", d_str])
    pit_tl = get_unified_event_timeline(corporate_db=tmp_path / "missing_corp.duckdb", regulatory_db=pit_reg_db, as_of_date=date(2024, 3, 1), limit=20)
    assert pit_tl["total"] == 2
    assert {item["timeline_id"] for item in pit_tl["items"]} == {"reg_pol_old_mpc", "reg_doc_old_doc"}

    # 6. Docker Compose opt-in bridge loopback works ONLY in local mode with container gateway & loopback Host
    assert ApiSettings(deployment_mode="public", allow_docker_bridge_loopback=True, docker_bridge_gateway_ips=["172.18.0.1"]).allow_docker_bridge_loopback is False
    assert ApiSettings(deployment_mode="public", docker_bridge_gateway_ips=["172.18.0.1"]).docker_bridge_gateway_ips == []
    if REPO_DB.is_file():
        compose_app = create_app(
            ApiSettings(
                db_path=REPO_DB,
                deployment_mode="local",
                local_market_enabled=True,
                allow_docker_bridge_loopback=True,
                docker_bridge_gateway_ips=["172.18.0.1"],
            )
        )
        bridge_client = TestClient(compose_app, base_url="http://127.0.0.1:8000", client=("172.18.0.1", 49152))
        assert bridge_client.get("/api/v1/system/capabilities").json()["local_ops_enabled"] is True
        assert bridge_client.get("/api/v1/local/operations/jobs").status_code == 200
        assert bridge_client.get("/api/v1/local/operations/jobs", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 404
        # Arbitrary private IPs outside exact container gateway must still be rejected (404)
        for denied_ip in ("192.168.1.50", "172.18.0.5", "10.0.0.5", "8.8.8.8"):
            denied_client = TestClient(compose_app, base_url="http://127.0.0.1:8000", client=(denied_ip, 49152))
            assert denied_client.get("/api/v1/local/operations/jobs").status_code == 404
            assert denied_client.get("/api/v1/system/capabilities").json()["local_ops_enabled"] is False

    # 7. Unattended fundamentals filing discovery & staging (SEC EDGAR + approval boundary)
    if REPO_DB.is_file():
        wh_copy = data_root / "processed" / "quantour.duckdb"
        wh_copy.parent.mkdir(parents=True, exist_ok=True)
        wh_copy.write_bytes(REPO_DB.read_bytes())
        before_sha = wh_copy.read_bytes()
        edgar_job = store.submit_job(job_type="fundamentals_filing_sync", provider_id="sec_edgar", targets=["aapl"], payload={"offline": True})
        leased_ed = store.acquire_next_runnable_job(lease_owner="w_fund", lease_seconds=60, allowed_job_types={"fundamentals_filing_sync"})
        assert leased_ed is not None
        fake_art = Artifact(
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
            sha256="a" * 64,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            path=tmp_path / "aapl_facts.json",
            cache_status="cached",
        )
        fake_art.path.write_text("{}", encoding="utf-8")
        fake_acq = Acquisition(
            provider="edgar",
            dataset="facts",
            entity="0000320193",
            artifacts=(fake_art,),
            records=[
                {
                    "entity_id": "0000320193",
                    "entity_name": "Apple Inc.",
                    "taxonomy": "us-gaap",
                    "metric": "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "value": 95_000_000_000.0,
                    "unit": "USD",
                    "currency": "USD",
                    "scope": "filing_entity",
                    "period_start": "2026-07-01",
                    "period_end": "2026-09-30",
                    "period_type": "duration",
                    "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/a10q.htm",
                    "accession": "0000320193-26-000010",
                    "source_sha256": "a" * 64,
                    "form": "10-Q",
                    "filed_at": "2026-10-30",
                    "fiscal_year": 2026,
                    "fiscal_period": "Q4",
                }
            ],
        )
        with patch("quantour.ops.etl.EdgarProvider.facts", return_value=fake_acq):
            ed_res = execute_ops_job(
                leased_ed,
                ops_store=store,
                paths={
                    "fundamentals_db": wh_copy,
                    "market_db": data_root / "provider_cache" / "market.duckdb",
                    "corporate_db": data_root / "provider_cache" / "corp.duckdb",
                    "corporate_rag_dir": data_root / "rag" / "corp",
                    "regulatory_db": data_root / "provider_cache" / "reg.duckdb",
                    "regulatory_rag_dir": data_root / "rag" / "reg",
                    "rag_index_dir": data_root / "rag" / "index",
                    "rag_processed_dir": data_root / "rag" / "processed",
                    "staging_ledger": resolve_data_root() / "provider_cache" / "staging" / "ingestion_ledger.db",
                },
            )
        assert ed_res.state == "requires_review"
        assert ed_res.record_counts["filings_discovered"] >= 1
        assert wh_copy.read_bytes() == before_sha

        refresh = store.submit_job(
            job_type="analytical_refresh",
            provider_id="quantour_ops",
            dependency_job_ids=[edgar_job.job_id],
        )
        ledger_path = data_root / "provider_cache" / "staging" / "ingestion_ledger.db"
        ledger = IngestionLedger(ledger_path)
        pending = ledger.fetch_observations(approval_status="pending")
        assert len(pending) == 1
        other_filing = replace(fake_acq, records=[{
            **fake_acq.records[0],
            "period_start": "2026-04-01",
            "period_end": "2026-06-30",
            "accession": "0000320193-26-000009",
            "filing_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019326000009/a10q.htm",
            "source_sha256": "b" * 64,
            "filed_at": "2026-07-30",
            "fiscal_period": "Q3",
        }])
        unrelated_batch = stage_provider_acquisition(
            ledger, other_filing, load_ingestion_registry(),
            company_identifier="aapl", source_key="edgar:aapl:unrelated",
        )
        assert ed_res.cursor_json["review_batch_ids"] == [pending[0]["batch_id"]]
        result = approve_or_reject_review_items(
            action="reject",
            staged_ids=[pending[0]["staged_id"]],
            staging_ledger=ledger_path,
        )
        assert result["rejected_count"] == 1
        assert ledger.review_counts_by_batch() == {pending[0]["batch_id"]: 0, unrelated_batch.batch_id: 1}
        finished = store.get_job(edgar_job.job_id)
        assert finished is not None and finished.state == "completed"
        assert finished.record_counts["pending_review_total"] == 0
        next_job = store.acquire_next_runnable_job(
            lease_owner="w_refresh", allowed_job_ids={refresh.job_id},
        )
        assert next_job is not None and next_job.job_id == refresh.job_id
        assert wh_copy.read_bytes() == before_sha

        # Recover a legacy job if the decision was persisted separately from the operations queue.
        legacy_job = store.submit_job(job_type="fundamentals_filing_sync", provider_id="sec_edgar")
        legacy_lease = store.acquire_next_runnable_job(
            lease_owner="w_legacy", allowed_job_ids={legacy_job.job_id},
        )
        assert legacy_lease is not None
        store.transition_state(legacy_job.job_id, "requires_review", outputs_persisted=True)
        scheduler = QuantourScheduler(ops_store=store)
        scheduler.run_pending_queue(allowed_job_ids=set())
        assert store.get_job(legacy_job.job_id).state == "requires_review"
        reject_observations(ledger, reviewer="test", reason="Resolve the unrelated batch")
        scheduler.run_pending_queue(allowed_job_ids=set())
        assert store.get_job(legacy_job.job_id).state == "completed"


def test_part4_reinspection_blockers_real_services_and_starvation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify real MarketService status keys, offline doc flags, dry-run loop, EDGAR errors, TRAI isolation, and queue starvation."""
    from quantour.market.models import MarketCandleRecord
    from quantour.market.registry import get_instrument_registry
    from quantour.market.service import MarketService
    from quantour.market.yahoo_client import BatchDownloadResult
    from quantour.ops.etl import execute_ops_job
    from quantour.ops.scheduler import scheduler_state_file
    from quantour.providers.cache import ProviderError
    from quantour.regulatory.models import RegulatoryDocumentRecord, RegulatoryFetchResult, RegulatoryObservationRecord
    from quantour.regulatory.service import RegulatoryService

    data_root = tmp_path / "reinsp_data"
    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(data_root))
    store = OpsStore()

    # 1. Real MarketService candle sync (success reads 'status' == 'ok' & rate-limit -> 'rate_limited')
    msvc = MarketService(db_path=data_root / "provider_cache" / "market_intelligence.duckdb", read_only=False)
    hdfc_spec = get_instrument_registry().require("HDFCBANK.NS")
    sample_bar = MarketCandleRecord(
        instrument_id=hdfc_spec.instrument_id,
        symbol="HDFCBANK.NS",
        interval="1d",
        timestamp_utc=datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc),
        timestamp_exchange="2026-12-08T00:00:00+05:30",
        open=1700.0,
        high=1710.0,
        low=1695.0,
        close=1705.0,
        volume=100000,
        is_provisional=False,
    )
    msvc.ensure_initialized()
    msvc.store.upsert_candles([sample_bar.model_copy(update={
        "timestamp_utc": sample_bar.timestamp_utc - timedelta(days=1),
        "timestamp_exchange": "2026-12-07T00:00:00+05:30",
    })])
    with patch("quantour.ops.etl.MarketService", return_value=msvc), \
         patch.object(msvc.client, "fetch_quotes_batch", return_value=({}, {}, False)), \
         patch.object(msvc.client, "fetch_candles_batch", return_value=BatchDownloadResult(candles_by_symbol={"HDFCBANK.NS": [sample_bar]}, errors_by_symbol={})):
        j_ok = store.submit_job(job_type="market_candle_sync", provider_id="yahoo_finance_market", targets=["HDFCBANK.NS"], payload={"intervals": ["1d"]})
        leased_ok = store.acquire_next_runnable_job(lease_owner="w_real_ok", lease_seconds=60, allowed_job_ids={j_ok.job_id})
        assert leased_ok is not None
        res_ok = execute_ops_job(leased_ok, ops_store=store)
        assert res_ok.state == "completed" and res_ok.record_counts["candles_written"] == 1
        assert msvc.get_candles("HDFCBANK.NS", offline=True)["bar_count"] == 2

    # Simulated 429 on real MarketService get_candles even when bars already cached -> rate_limited, NEVER completed
    with patch("quantour.ops.etl.MarketService", return_value=msvc), \
         patch.object(msvc.client, "fetch_quotes_batch", return_value=({}, {}, False)), \
         patch.object(msvc.client, "fetch_candles_batch", return_value=BatchDownloadResult(candles_by_symbol={}, errors_by_symbol={"HDFCBANK.NS": "HTTP 429"}, rate_limited=True)):
        j_rl = store.submit_job(job_type="market_candle_sync", provider_id="yahoo_finance_market", targets=["HDFCBANK.NS"], payload={"intervals": ["1d"]})
        leased_rl = store.acquire_next_runnable_job(lease_owner="w_real_rl", lease_seconds=60, allowed_job_ids={j_rl.job_id})
        assert leased_rl is not None
        res_rl = execute_ops_job(leased_rl, ops_store=store)
        assert res_rl.state == "rate_limited"

    # 2. Offline rag_index_refresh passes download_missing=False & download_xbrl=False
    off_cfg = load_ops_config(profile_override="offline")
    corp_db_p = data_root / "provider_cache" / "corporate_intelligence.duckdb"
    corp_db_p.parent.mkdir(parents=True, exist_ok=True)
    with duckdb_connection(corp_db_p, read_only=False) as con:
        con.execute("CREATE TABLE IF NOT EXISTS _stub (x INT)")
    seen_flags: dict[str, Any] = {}
    with patch("quantour.ops.etl.CorporateDocumentProcessor") as mock_proc_cls, \
         patch("quantour.ops.etl.process_earnings_releases", side_effect=lambda *a, **kw: seen_flags.update({"download_xbrl": kw.get("download_xbrl")}) or {"processed": 0, "staged": 0}):
        def _proc_docs(*a, **kw):
            seen_flags["download_missing"] = kw.get("download_missing")
            return {"indexed": 0, "indexed_chunks": 0}
        mock_proc_cls.return_value.process_documents.side_effect = _proc_docs
        j_rag = store.submit_job(job_type="rag_index_refresh", provider_id="quantour_rag")
        leased_rag = store.acquire_next_runnable_job(lease_owner="w_off", lease_seconds=60, allowed_job_ids={j_rag.job_id})
        assert leased_rag is not None
        execute_ops_job(leased_rag, config=off_cfg, ops_store=store)
    assert seen_flags["download_missing"] is False and seen_flags["download_xbrl"] is False

    # 3. Scheduler run_forever(..., dry_run=True) does NOT recover stale jobs or write scheduler_state.json
    stale_j = store.submit_job(job_type="cache_maintenance", provider_id="quantour_ops", payload={"confirm": False})
    leased_stale = store.acquire_next_runnable_job(lease_owner="stale_w", lease_seconds=60, allowed_job_ids={stale_j.job_id})
    assert leased_stale is not None
    with store.connect() as conn:
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        conn.execute("UPDATE ops_jobs SET lease_expires_at_utc = ? WHERE job_id = ?", [past_iso, stale_j.job_id])
    jobs_before = len(store.list_jobs(limit=500))
    sch_dry = QuantourScheduler(config=load_ops_config(profile_override="lightweight"), ops_store=store, dry_run=True)
    assert sch_dry.run_forever(poll_seconds=0.01, max_ticks=1) == 0
    assert not scheduler_state_file(store.db_path).exists()
    assert store.get_job(stale_j.job_id).state == "running"  # untouched by dry-run loop
    assert len(store.list_jobs(limit=500)) == jobs_before
    # Clean up stale running row cleanly so later queue checks stay deterministic
    with store.connect() as conn:
        conn.execute("UPDATE ops_jobs SET state = 'cancelled', lease_owner = NULL, lease_expires_at_utc = NULL WHERE job_id = ?", [stale_j.job_id])

    # 4. EDGAR failures mark job retrying/failed & record provider unhealthy (NOT completed/healthy!)
    if REPO_DB.is_file():
        wh_p = data_root / "processed" / "quantour.duckdb"
        wh_p.parent.mkdir(parents=True, exist_ok=True)
        wh_p.write_bytes(REPO_DB.read_bytes())
    ed_fail_job = store.submit_job(job_type="fundamentals_filing_sync", provider_id="sec_edgar", targets=["aapl"], payload={"offline": False})
    leased_edf = store.acquire_next_runnable_job(lease_owner="w_edf", lease_seconds=60, allowed_job_ids={ed_fail_job.job_id})
    assert leased_edf is not None
    with patch("quantour.ops.etl.EdgarProvider.facts", side_effect=ProviderError("HTTP 503 SEC error", transient=True)):
        res_edf = execute_ops_job(leased_edf, ops_store=store)
    assert res_edf.state in {"retrying", "failed"}
    assert store.list_provider_health()["sec_edgar"]["consecutive_failures"] >= 1

    # 5. TRAI monthly job runs ONLY monthly acquisition (not quarterly), counts documents_registered, and flags partial failure
    reg_db_p = data_root / "provider_cache" / "regulatory_intelligence.duckdb"
    rsvc_real = RegulatoryService(db_path=reg_db_p, index_dir=data_root / "rag" / "regulatory_index", read_only=False)
    rsvc_real.ensure_initialized()
    monthly_doc = RegulatoryDocumentRecord(
        document_id="doc_trai_m1",
        provider="trai_monthly",
        institution="TRAI",
        category="telecom_monthly",
        document_type="trai_monthly_release",
        title="TRAI Monthly Telecom Release",
        period_id="2026-10",
        publication_date=date(2026, 11, 15),
        source_url="https://www.trai.gov.in/test.pdf",
    )
    trai_s = next(s for s in rsvc_real.registry.list_series() if s.provider_id == "trai_monthly")
    monthly_obs = RegulatoryObservationRecord(
        observation_id="obs_trai_m1",
        series_id=trai_s.series_id,
        category=trai_s.category,
        observation_date=date(2026, 10, 31),
        period_id="2026-10",
        observation_frequency=trai_s.observation_frequency,
        reporting_scope=trai_s.reporting_scope,
        original_value=1200.0,
        canonical_value=1200.0,
        original_unit=trai_s.original_unit,
        canonical_unit=trai_s.canonical_unit,
        source_institution=trai_s.institution,
        source_provider="trai_monthly",
        source_url="https://www.trai.gov.in/test.pdf",
    )
    ok_monthly = RegulatoryFetchResult(provider_id="trai_monthly", category="telecom_monthly", observations=[monthly_obs], documents=[monthly_doc], succeeded_datasets={"monthly"})
    with patch("quantour.ops.etl.RegulatoryService", return_value=rsvc_real), \
         patch.object(rsvc_real.doc_manager, "process_and_index", return_value={}), \
         patch.object(rsvc_real.trai, "fetch_monthly_subscriptions", return_value=ok_monthly), \
         patch.object(rsvc_real.trai, "fetch_quarterly_qpir", side_effect=AssertionError("trai_monthly_sync must NOT call fetch_quarterly_qpir")) as q_mock:
        tm_job = store.submit_job(job_type="trai_monthly_sync", provider_id="trai_monthly")
        leased_tm = store.acquire_next_runnable_job(lease_owner="w_tm", lease_seconds=60, allowed_job_ids={tm_job.job_id})
        assert leased_tm is not None
        res_tm = execute_ops_job(leased_tm, ops_store=store)
        assert q_mock.call_count == 0
        assert res_tm.state == "completed" and res_tm.record_counts["documents"] == 1

    fail_monthly = RegulatoryFetchResult(provider_id="trai_monthly", category="telecom_monthly")
    fail_monthly.mark_failed("monthly", "TRAI portal 503")
    qpir_doc = monthly_doc.model_copy(update={"document_id": "doc_trai_q1", "provider": "trai_qpir"})
    ok_qpir = RegulatoryFetchResult(provider_id="trai_qpir", category="telecom_quarterly", observations=[monthly_obs], documents=[qpir_doc], succeeded_datasets={"qpir"})
    with patch("quantour.ops.etl.RegulatoryService", return_value=rsvc_real), \
         patch.object(rsvc_real.doc_manager, "process_and_index", return_value={}), \
         patch.object(rsvc_real.trai, "fetch_monthly_subscriptions", return_value=fail_monthly), \
         patch.object(rsvc_real.trai, "fetch_quarterly_qpir", return_value=ok_qpir):
        t_both = store.submit_job(job_type="trai_monthly_sync", provider_id="trai_monthly", targets=["telecom_regulatory"])
        leased_tb = store.acquire_next_runnable_job(lease_owner="w_tb", lease_seconds=60, allowed_job_ids={t_both.job_id})
        assert leased_tb is not None
        res_tb = execute_ops_job(leased_tb, ops_store=store)
        assert res_tb.state == "partially_successful"
        assert res_tb.record_counts == {"observations": 1, "documents": 1}
        assert res_tb.output_artifacts == [reg_db_p.name]

    # 6. CLI provider-scoped sync executes ONLY its submitted job (leaves pre-existing Yahoo job queued),
    #    AND offline worker finds eligible job #56 behind 55 excluded high-priority Yahoo jobs!
    yahoo_jobs = [
        store.submit_job(job_type="market_quote_refresh", provider_id="yahoo_finance_market", priority=5)
        for _ in range(55)
    ]
    assert all(j.state == "queued" for j in yahoo_jobs)

    with patch("quantour.ops.etl.RegulatoryService", return_value=rsvc_real), \
         patch.object(rsvc_real.doc_manager, "process_and_index", return_value={}), \
         patch.object(rsvc_real.rbi, "fetch_fx", return_value=RegulatoryFetchResult(provider_id="rbi_fx", category="fx_reference_rates", succeeded_datasets={"fx"})):
        assert cli_main(["sync", "--category", "regulatory", "--provider", "rbi_fx"]) == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert len(cli_out["executed"]) == 1 and cli_out["executed"][0]["provider_id"] == "rbi_fx"
    # Earlier queued Yahoo jobs were NOT executed by the RBI-filtered one-shot CLI sync
    assert all((store.get_job(j.job_id) or j).state == "queued" for j in yahoo_jobs)

    target_ops = store.submit_job(job_type="cache_maintenance", provider_id="quantour_ops", priority=60, payload={"confirm": False})
    sch_off = QuantourScheduler(config=off_cfg, ops_store=store, dry_run=False)
    off_done = sch_off.run_pending_queue(max_jobs=1)
    assert len(off_done) == 1 and off_done[0].job_id == target_ops.job_id and off_done[0].state == "completed"


def test_analyst_document_answers_preserve_indexed_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantour.core.database import QuantourDatabase
    from quantour.corporate.storage import CorporateStore
    from quantour.regulatory.storage import RegulatoryStore

    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path / "data"))
    warehouse = tmp_path / "fundamentals.duckdb"
    corporate_db = tmp_path / "corporate.duckdb"
    regulatory_db = tmp_path / "regulatory.duckdb"
    corporate_index = tmp_path / "configured-corporate-index"
    regulatory_index = tmp_path / "configured-regulatory-index"
    with QuantourDatabase(warehouse) as db:
        db.initialize_schema()
    CorporateStore(db_path=corporate_db).initialize()
    RegulatoryStore(db_path=regulatory_db).ensure_initialized()

    passages = [
        (
            "What management commentary accompanied Airtel latest results?",
            "search_corporate_and_base_rag",
            corporate_index,
            "telecom",
            "airtel",
            "Bharti Airtel",
            "Airtel quarterly release",
            "Management commentary on quarterly results and financial performance.",
            "https://example.com/airtel.pdf",
            "Highlights",
            [4],
        ),
        (
            "Find an RBI policy statement on the repo rate.",
            "search_regulatory_documents",
            regulatory_index,
            "banking",
            "regulatory",
            "Reserve Bank of India",
            "RBI policy statement",
            "The RBI policy statement discusses the policy repo rate.",
            "https://example.com/policy.html",
            "Policy summary",
            [],
        ),
    ]
    for _, _, index, industry, entity, publisher, title, passage, url, heading, _ in passages:
        build_and_save_index(index, [DocumentChunk(
            chunk_id=f"chunk_{entity}",
            source_id=f"source_{entity}",
            industry_id=industry,
            company_id=entity,
            company_name=publisher,
            publisher=publisher,
            document_type="release",
            document_title=title,
            document_url=url,
            publication_date="2026-10-17",
            reporting_period="2026-Q3",
            reporting_scope="official_disclosure",
            page_numbers=[4],
            page_start=4,
            page_end=4,
            section_heading=heading,
            chunk_type="narrative",
            extraction_quality_status="ocr_noisy",
            text=passage,
            retrieval_text=passage,
            token_count=len(passage.split()),
            char_count=len(passage),
            chunk_index_in_source=0,
            content_hash=f"hash_{entity}",
        )], embedding_config=EmbeddingConfig(backend="disabled"))

    app = create_app(ApiSettings(
        db_path=warehouse,
        deployment_mode="local",
        llm_provider="disabled",
        rag_retrieval_mode="bm25_only",
        rag_index_dir=tmp_path / "unused-core-index",
        corporate_db_path=corporate_db,
        corporate_rag_index_dir=corporate_index,
        regulatory_db_path=regulatory_db,
        regulatory_rag_index_dir=regulatory_index,
    ))
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    for question, tool, _, industry, entity, publisher, title, passage, url, _, pages in passages:
        response = client.post("/api/v1/analyst/ask", json={"question": question, "industry_id": industry})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "answered" and result["tool_invocation"]["tool_name"] == tool
        citation, = result["citations"]
        evidence, = result["retrieved_evidence"]
        assert citation["citation_id"] == evidence["citation_id"] == result["results"][0]["citation_id"]
        assert citation["source_id"] == evidence["source_id"] == f"source_{entity}"
        assert citation["publisher"] == publisher
        assert citation["document_title"] == title
        assert citation["document_url"] == url
        assert citation["page_numbers"] == evidence["page_numbers"] == pages
        assert citation["extraction_quality_status"] == "ocr_noisy"
        assert citation["excerpt"] == evidence["text"] == passage


def test_unified_queries_share_configured_readonly_warehouse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantour.core.database import QuantourDatabase, connect_readonly

    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("QUANTOUR_DUCKDB_THREADS", "2")
    monkeypatch.setenv("QUANTOUR_DUCKDB_MEMORY_LIMIT", "512MB")
    warehouse = tmp_path / "fundamentals.duckdb"
    with QuantourDatabase(warehouse) as db:
        db.initialize_schema()
    app = create_app(ApiSettings(db_path=warehouse, deployment_mode="local"))
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    with connect_readonly(warehouse) as open_reader:
        assert open_reader.execute("SELECT current_setting('threads')").fetchone() == (2,)
        assert client.get("/api/v1/search", params={"q": "HDFC"}).status_code == 200
        assert client.get("/api/v1/analytics/cross-source", params={"domain": "banking"}).status_code == 200


def test_rbi_macro_jobs_refresh_macro_context_including_queued_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantour.regulatory.models import RegulatoryFetchResult
    from quantour.regulatory.service import RegulatoryService

    monkeypatch.setenv("QUANTOUR_DATA_DIR", str(tmp_path))
    scheduler = QuantourScheduler()
    scheduled = next(job for job in scheduler.evaluate_schedules_once() if job.provider_id == "rbi_macro")
    one_shot, = scheduler.enqueue_sync_jobs(category="regulatory", provider_id="rbi_macro")
    legacy = scheduler.store.submit_job(job_type="monetary_aggregate_sync", provider_id="rbi_macro")
    assert scheduled.job_type == one_shot.job_type == "macro_context_sync"

    service = RegulatoryService()
    macro_result = RegulatoryFetchResult(provider_id="rbi_macro", category="macro_context", succeeded_datasets={"cpi"})
    with (
        patch("quantour.ops.etl.RegulatoryService", return_value=service),
        patch.object(service.rbi, "fetch_macro_context", return_value=macro_result) as macro,
        patch.object(service.rbi, "fetch_banking_and_aggregates", side_effect=AssertionError("wrong RBI fetcher")),
        patch.object(service.doc_manager, "process_and_index", return_value={}),
    ):
        jobs = scheduler.run_pending_queue(allowed_job_ids={scheduled.job_id, one_shot.job_id, legacy.job_id})
    assert len(jobs) == macro.call_count == 3
    assert all(job.state == "completed" for job in jobs)


def test_part4_unified_20_question_evaluation_suite() -> None:
    if not REPO_DB.is_file():
        pytest.skip("Repository warehouse missing")
    cases = load_part4_benchmark()
    assert len(cases) == 20
    ev = run_part4_evaluation(mode="deterministic")
    assert ev["total_cases"] == 20
    assert ev["passed_cases"] >= 19, f"Unexpected failures: {[c for c in ev['cases'] if not c['passed']]}"


@pytest.mark.live_source
def test_live_source_part4_verification(tmp_path: Path) -> None:
    """Real-source checks verifying live Yahoo quotes, NSE/BSE HTTP probes, RBI/FBIL honesty without mutating clean baselines."""
    from quantour.market.service import MarketService
    from quantour.corporate.providers.bse import BseCorporateProvider
    from quantour.corporate.providers.nse import NseCorporateProvider
    from quantour.corporate.registry import get_corporate_registry
    from quantour.regulatory.registry import get_regulatory_registry

    # 1. Market quote live read into isolated tmp DuckDB (does not touch shared cache)
    svc = MarketService(db_path=tmp_path / "live_mkt.duckdb", read_only=False)
    res = svc.snapshot("HDFCBANK.NS", interval="1d", offline=False)
    assert res.get("bars") or res.get("quote")

    # 2. BSE HTTP 403 remains honestly blocked rather than spoofed
    reg = get_corporate_registry()
    bse = BseCorporateProvider(reg.providers["bse_corporate"])
    bse_h = bse.health_check()
    assert bse_h.status == "blocked_403" and bse_h.http_status == 403

    # 3. NSE corporate live endpoint check
    nse = NseCorporateProvider(reg.providers["nse_corporate"])
    nse_h = nse.health_check()
    assert nse_h.status in {"healthy", "degraded", "rate_limited"}

    # 4. FBIL reCAPTCHA honesty in registry
    assert get_regulatory_registry().provider_health("fbil_reference_rate").status == "blocked"
