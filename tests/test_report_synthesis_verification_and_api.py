"""Phase 8 verification, human-review separation, AI-assisted fallback, export rendering, CLI, and API contract tests."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from quantour.api.config import ApiSettings
from quantour.api.main import create_app
from quantour.intelligence.llm import AnalystBudgetTracker, DisabledLLMProvider, MockLLMProvider
from quantour.reports import (
    ReportArtifact,
    ReportClaimRecord,
    ReportConfig,
    apply_human_review,
    generate_research_report,
    load_saved_report_artifact,
    load_saved_report_artifacts,
    render_individual_table_csvs,
    render_report_csv_bundle,
    render_report_html,
    render_report_json,
    render_report_markdown,
    verify_report_artifact,
    write_report_exports,
)
from quantour.reports.synthesis import (
    LLMReportNarrativeDraft,
    LLMSectionDraft,
    synthesize_report_narratives,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"
FLAGSHIP_JSON = REPO_ROOT / "data" / "reports" / "quarterly_telecom_benchmark_2026_q3.json"


@pytest.fixture(scope="module")
def sample_airtel_artifact() -> ReportArtifact:
    """Deterministic Airtel single-company artifact generated once in lightweight bm25_only mode."""
    cfg = ReportConfig(
        report_type="company_intelligence_briefing",
        company_ids=["airtel"],
        reporting_period="2026-Q3",
        comparison_period="2026-Q2",
        reporting_scope="india_operator_reported",
        research_depth="standard",
    )
    return generate_research_report(cfg, db_path=REPO_DB, rag_retrieval_mode="bm25_only")


def _inject_claim(artifact: ReportArtifact, section_key: str, claim: ReportClaimRecord) -> ReportArtifact:
    updated_sections = [
        sec.model_copy(update={"analytical_interpretation": [*sec.analytical_interpretation, claim]})
        if sec.section_key == section_key
        else sec
        for sec in artifact.sections
    ]
    return artifact.model_copy(update={"sections": updated_sections})


def test_verifier_catches_sign_flip_number_pp_delta_causal_forecast_and_citation(
    sample_airtel_artifact: ReportArtifact,
) -> None:
    # 1. Sign inversion detection: flip the sign of an observed Airtel delta/value
    rev_obs = [
        o for o in sample_airtel_artifact.financial_observations
        if o.company_id == "airtel" and o.metric_id == "revenue" and o.value is not None
    ]
    assert rev_obs
    flipped_val = -abs(float(rev_obs[0].value))
    sign_claim = ReportClaimRecord(
        claim_id="test_sign_flip",
        section_key="revenue_performance",
        claim_type="analytical_interpretation",
        statement=f"Bharti Airtel revenue recorded {flipped_val:.2f} INR Cr in 2026-Q3.",
        company_ids=["airtel"],
        period_id="2026-Q3",
    )
    sign_audit = verify_report_artifact(_inject_claim(sample_airtel_artifact, "revenue_performance", sign_claim))
    assert sign_audit.validation.validation_passed is False
    assert sign_audit.validation.review_state == "validation_failed"
    assert any(f.code == "SIGN_CONTRADICTION" for f in sign_audit.validation.findings)

    # 2. Ungrounded numeric, pp delta, causal phrase, future forecast, and hallucinated [DOC-999]
    bad_claim = ReportClaimRecord(
        claim_id="test_multi_defect",
        section_key="revenue_performance",
        claim_type="analytical_interpretation",
        statement=(
            "Airtel margin will reach 88.8 pp by 2027-Q4 because of tariff hikes [DOC-999] "
            "with target price 1450 and phantom revenue 98765.43 INR Cr."
        ),
        company_ids=["airtel"],
        period_id="2026-Q3",
        cited_doc_ids=["DOC-999"],
    )
    bad_audit = verify_report_artifact(_inject_claim(sample_airtel_artifact, "revenue_performance", bad_claim))
    codes = {f.code for f in bad_audit.validation.findings}
    assert bad_audit.validation.validation_passed is False
    assert "HALLUCINATED_DOC_CITATION" in codes
    assert "UNSUPPORTED_CAUSAL_CLAIM" in codes
    assert "UNSUPPORTED_FORECAST_CLAIM" in codes
    assert "UNGROUNDED_PP_DELTA" in codes
    assert "UNGROUNDED_NUMERIC_CLAIM" in codes


def test_verifier_formula_invariants_and_flagship_stateless_revalidation() -> None:
    flagship = ReportArtifact.model_validate_json(FLAGSHIP_JSON.read_text(encoding="utf-8"))
    reverified = verify_report_artifact(flagship)
    assert reverified.validation.validation_passed is True
    assert reverified.validation.formula_checks_passed is True
    assert reverified.validation.scope_compatibility_passed is True
    assert reverified.validation.period_alignment_passed is True

    # Tamper a decomposition component in calculated_metrics so formula fails
    tampered_calcs = []
    mutated = False
    for calc in flagship.calculated_metrics:
        if not mutated and calc.operation == "revenue_growth_decomposition" and calc.metric_id == "arpu_effect":
            tampered_calcs.append(calc.model_copy(update={"value": (calc.value or 0.0) + 5000.0}))
            mutated = True
        else:
            tampered_calcs.append(calc)
    assert mutated is True
    tampered_art = flagship.model_copy(update={"calculated_metrics": tampered_calcs})
    failed_formula = verify_report_artifact(tampered_art)
    assert failed_formula.validation.validation_passed is False
    assert failed_formula.validation.formula_checks_passed is False
    assert any(f.code == "FORMULA_DECOMPOSITION_MISMATCH" for f in failed_formula.validation.findings)


def test_human_review_separation_and_hard_block(sample_airtel_artifact: ReportArtifact) -> None:
    assert sample_airtel_artifact.validation.automated_validation_is_not_human_review is True
    assert sample_airtel_artifact.validation.review_state == "validated"
    assert sample_airtel_artifact.validation.human_review is None

    # Blank reviewer or failed validation must block review
    with pytest.raises(ValueError, match="reviewer_name"):
        apply_human_review(sample_airtel_artifact, reviewer_name="   ")

    bad_claim = ReportClaimRecord(
        claim_id="test_ungrounded",
        section_key="revenue_performance",
        claim_type="analytical_interpretation",
        statement="Airtel revenue totaled 777777.0 INR Cr in 2026-Q3.",
        company_ids=["airtel"],
    )
    failed = verify_report_artifact(_inject_claim(sample_airtel_artifact, "revenue_performance", bad_claim))
    assert failed.validation.validation_passed is False
    with pytest.raises(ValueError, match="failed automated"):
        apply_human_review(failed, reviewer_name="Lead Analyst")

    reviewed = apply_human_review(
        sample_airtel_artifact,
        reviewer_name="Senior Analyst",
        notes="Checked revenue and ARPU against IR PDF.",
        approved=True,
    )
    assert reviewed.validation.validation_passed is True
    assert reviewed.validation.review_state == "reviewed"
    assert reviewed.validation.human_review is not None
    assert reviewed.validation.human_review.reviewer_name == "Senior Analyst"


def test_ai_assisted_synthesis_valid_hallucinated_and_provider_unavailable_fallbacks(
    sample_airtel_artifact: ReportArtifact,
) -> None:
    ai_art = sample_airtel_artifact.model_copy(
        update={"config": sample_airtel_artifact.config.model_copy(update={"synthesis_mode": "ai_assisted"})}
    )

    # 1. Disabled provider -> deterministic fallback
    dis_art, dis_diag = synthesize_report_narratives(
        ai_art,
        llm_provider=DisabledLLMProvider(),
        rag_retrieval_mode="bm25_only",
    )
    assert dis_diag is not None and dis_diag.code == "REPORT_LLM_UNAVAILABLE_FALLBACK"
    assert dis_art.generation_metadata.synthesis_mode_effective == "deterministic"
    assert dis_art.generation_metadata.llm_fallback_used is True

    # 2. Grounded MockLLMProvider reusing verified claim figures succeeds
    grounded_stmt = sample_airtel_artifact.executive_takeaways[0].statement
    grounded_sources = list(sample_airtel_artifact.executive_takeaways[0].cited_source_ids)
    good_draft = LLMReportNarrativeDraft(
        executive_summary_text=(
            "Bharti Airtel 2026-Q3 executive briefing synthesized from verified quarterly financials."
        ),
        section_drafts=[
            LLMSectionDraft(
                section_key="executive_summary",
                summary="Deterministic disclosures summarize Bharti Airtel operating metrics for 2026-Q3.",
                analytical_interpretation=[grounded_stmt],
                cited_source_ids=grounded_sources,
            )
        ],
    )
    ok_art, ok_diag = synthesize_report_narratives(
        ai_art,
        llm_provider=MockLLMProvider(queued_responses=[good_draft]),
        rag_retrieval_mode="bm25_only",
    )
    assert ok_diag is None
    assert ok_art.generation_metadata.synthesis_mode_effective == "ai_assisted"
    assert ok_art.generation_metadata.llm_used is True
    assert ok_art.generation_metadata.llm_fallback_used is False
    assert ok_art.validation.validation_passed is True

    # 3. Hallucinated MockLLMProvider (causal phrase + fake number) automatically reverts to deterministic prose
    hallucinated_draft = LLMReportNarrativeDraft(
        executive_summary_text=(
            "Airtel revenue surged to 999999.99 INR Cr because of emergency spectrum allocation."
        ),
        section_drafts=[],
    )
    fb_art, fb_diag = synthesize_report_narratives(
        ai_art,
        llm_provider=MockLLMProvider(queued_responses=[hallucinated_draft]),
        rag_retrieval_mode="bm25_only",
    )
    assert fb_diag is not None and fb_diag.code == "REPORT_LLM_VERIFICATION_FALLBACK"
    assert fb_art.generation_metadata.synthesis_mode_effective == "deterministic"
    assert fb_art.generation_metadata.llm_used is True
    assert fb_art.generation_metadata.llm_fallback_used is True
    assert fb_art.executive_summary_text == sample_airtel_artifact.executive_summary_text

    # 4. Daily LLM budget exhausted -> budget fallback
    tracker = AnalystBudgetTracker(max_requests_per_minute=20, max_daily_external_calls=0)
    b_art, b_diag = synthesize_report_narratives(
        ai_art,
        llm_provider=MockLLMProvider(queued_responses=[good_draft]),
        budget_tracker=tracker,
        rag_retrieval_mode="bm25_only",
    )
    assert b_diag is not None and b_diag.code == "REPORT_LLM_BUDGET_FALLBACK"
    assert b_art.generation_metadata.synthesis_mode_effective == "deterministic"


def test_renderer_exports_formats_and_path_traversal_guard(
    sample_airtel_artifact: ReportArtifact,
    tmp_path: Path,
) -> None:
    reviewed = apply_human_review(
        sample_airtel_artifact,
        reviewer_name="QA Reviewer",
        notes="Export validation test",
    )

    html_doc = render_report_html(reviewed)
    assert "<!DOCTYPE html>" in html_doc
    assert "<svg" in html_doc
    assert "@media print" in html_doc
    assert reviewed.report_id in html_doc
    assert "QA Reviewer" in html_doc

    md_doc = render_report_markdown(reviewed)
    assert f"# {reviewed.report_title}" in md_doc
    assert "## Methodology Appendix" in md_doc
    assert "\n| --- |" in md_doc
    assert "| | --- |" not in md_doc
    assert "\n- " in md_doc

    csv_bundle = render_report_csv_bundle(reviewed)
    assert csv_bundle.startswith("\ufeffreport_id,dataset_version,section_key,table_id,table_title,row_index,row_data_pairs")
    assert reviewed.report_id in csv_bundle

    per_tables = render_individual_table_csvs(reviewed)
    assert len(per_tables) >= 1
    assert all(csv_text.startswith("\ufeff") for csv_text in per_tables.values())

    json_doc = render_report_json(reviewed)
    parsed = ReportArtifact.model_validate_json(json_doc)
    assert parsed.report_id == reviewed.report_id

    written = write_report_exports(
        reviewed,
        json_path=tmp_path / f"{reviewed.report_id}.json",
        markdown_path=tmp_path / "briefing.md",
        html_path=tmp_path / "briefing.html",
        csv_dir=tmp_path / "tables",
    )
    assert Path(written["json"]).exists()
    assert Path(written["markdown"]).exists()
    assert Path(written["html"]).exists()
    assert len(load_saved_report_artifacts(tmp_path)) == 1
    assert load_saved_report_artifact(tmp_path, reviewed.report_id) is not None

    with pytest.raises(ValueError, match="Invalid report_id"):
        load_saved_report_artifact(tmp_path, "../../etc/passwd")


def test_reports_api_contracts_review_gate_stateless_guard_and_rate_limit() -> None:
    settings = ApiSettings(
        db_path=REPO_DB,
        reports_dir=REPO_ROOT / "data" / "reports",
        rag_retrieval_mode="bm25_only",
        llm_provider="disabled",
        reports_allow_disk_save=False,
        reports_rate_limit_rpm=20,
    )
    app = create_app(settings)
    client = TestClient(app)

    # OpenAPI snapshot parity check
    live_openapi = client.get("/openapi.json").json()
    stored_openapi = json.loads((REPO_ROOT / "quantour" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert live_openapi == stored_openapi

    # GET /config & /templates
    cfg_resp = client.get("/api/v1/reports/config?industry_id=telecom")
    assert cfg_resp.status_code == 200
    cfg_data = cfg_resp.json()
    assert cfg_data["industry_id"] == "telecom"
    assert len(cfg_data["templates"]) == 4
    assert len(cfg_data["sections"]) == 13
    assert len(cfg_data["default_materiality_rules"]) == 16
    assert cfg_data["disk_save_enabled"] is False

    tmpl_resp = client.get("/api/v1/reports/templates?industry_id=telecom")
    assert tmpl_resp.status_code == 200
    assert tmpl_resp.json()["total"] == 4

    all_tmpl_resp = client.get("/api/v1/reports/templates")
    assert all_tmpl_resp.status_code == 200
    assert all_tmpl_resp.json()["total"] >= 5

    # GET /artifacts & /artifacts/{id} & /artifacts/{id}/export
    list_resp = client.get("/api/v1/reports/artifacts")
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert len(items) >= 4
    first_id = items[0]["report_id"]

    art_resp = client.get(f"/api/v1/reports/artifacts/{first_id}")
    assert art_resp.status_code == 200
    assert art_resp.json()["report_id"] == first_id

    for fmt in ("markdown", "html", "csv", "json"):
        exp_resp = client.get(f"/api/v1/reports/artifacts/{first_id}/export?format={fmt}")
        assert exp_resp.status_code == 200
        assert len(exp_resp.text) > 100

    assert client.get("/api/v1/reports/artifacts/nonexistent_report_id").status_code == 404
    bad_id_resp = client.get("/api/v1/reports/artifacts/bad..id")
    assert bad_id_resp.status_code == 400
    assert bad_id_resp.json()["error"]["code"] == "INVALID_REPORT_ID"
    assert client.get("/api/v1/reports/artifacts/..%2F..%2Fsecret").status_code in {400, 404}

    # POST /generate rejects save_artifact=True when disk_save is disabled
    forbidden_resp = client.post(
        "/api/v1/reports/generate",
        json={
            "config": {
                "report_type": "company_intelligence_briefing",
                "company_ids": ["airtel"],
                "reporting_period": "2026-Q3",
                "comparison_period": "2026-Q2",
                "reporting_scope": "india_operator_reported",
            },
            "save_artifact": True,
        },
    )
    assert forbidden_resp.status_code == 403
    assert forbidden_resp.json()["error"]["code"] == "REPORT_DISK_SAVE_DISABLED"

    # POST /generate statelessly succeeds
    gen_resp = client.post(
        "/api/v1/reports/generate",
        json={
            "config": {
                "report_type": "company_intelligence_briefing",
                "company_ids": ["airtel"],
                "reporting_period": "2026-Q3",
                "comparison_period": "2026-Q2",
                "reporting_scope": "india_operator_reported",
                "research_depth": "executive",
            },
            "save_artifact": False,
        },
    )
    assert gen_resp.status_code == 200
    generated = gen_resp.json()
    assert generated["validation"]["validation_passed"] is True
    assert generated["validation"]["review_state"] == "validated"

    # POST /validate, POST /review (valid -> 200, tampered -> 422), POST /export
    val_resp = client.post("/api/v1/reports/validate", json={"artifact": generated})
    assert val_resp.status_code == 200
    assert val_resp.json()["validation"]["validation_passed"] is True

    rev_resp = client.post(
        "/api/v1/reports/review",
        json={
            "artifact": generated,
            "reviewer_name": "API Reviewer",
            "notes": "Verified through API contract test",
            "approved": True,
        },
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["validation"]["review_state"] == "reviewed"

    # Inject hallucinated numeric claim -> review endpoint returns HTTP 422
    tampered_art = ReportArtifact.model_validate(generated)
    bad_claim = ReportClaimRecord(
        claim_id="api_tamper",
        section_key="revenue_performance",
        claim_type="analytical_interpretation",
        statement="Airtel revenue totaled 555555.0 INR Cr in 2026-Q3.",
        company_ids=["airtel"],
    )
    tampered_payload = _inject_claim(tampered_art, "revenue_performance", bad_claim).model_dump()
    blocked_resp = client.post(
        "/api/v1/reports/review",
        json={"artifact": tampered_payload, "reviewer_name": "Blocked Reviewer", "approved": True},
    )
    assert blocked_resp.status_code == 422
    assert blocked_resp.json()["error"]["code"] == "REPORT_VALIDATION_FAILED"

    stateless_html = client.post(
        "/api/v1/reports/export",
        json={"artifact": rev_resp.json(), "format": "html"},
    )
    assert stateless_html.status_code == 200
    assert "<svg" in stateless_html.text

    # Dedicated low-RPM app triggers HTTP 429 cleanly
    limited_client = TestClient(
        create_app(
            ApiSettings(
                db_path=REPO_DB,
                reports_dir=REPO_ROOT / "data" / "reports",
                rag_retrieval_mode="bm25_only",
                reports_rate_limit_rpm=1,
            )
        )
    )
    req_body = {
        "config": {
            "report_type": "company_intelligence_briefing",
            "company_ids": ["airtel"],
            "reporting_period": "2026-Q3",
            "comparison_period": "2026-Q2",
            "reporting_scope": "india_operator_reported",
            "research_depth": "executive",
        },
        "save_artifact": False,
    }
    assert limited_client.post("/api/v1/reports/generate", json=req_body).status_code == 200
    rate_resp = limited_client.post("/api/v1/reports/generate", json=req_body)
    assert rate_resp.status_code == 429
    assert rate_resp.json()["error"]["code"] == "REPORT_RATE_LIMIT_EXCEEDED"


def test_cli_generate_and_validate_report_roundtrip(tmp_path: Path) -> None:
    json_out = tmp_path / "cli_airtel.json"
    md_out = tmp_path / "cli_airtel.md"
    html_out = tmp_path / "cli_airtel.html"
    csv_dir = tmp_path / "tables"

    gen_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "quantour.cli",
            "generate-report",
            "--type",
            "company_intelligence_briefing",
            "--companies",
            "airtel",
            "--period",
            "2026-Q3",
            "--depth",
            "executive",
            "--retrieval-mode",
            "bm25_only",
            "--json-out",
            str(json_out),
            "--markdown-out",
            str(md_out),
            "--html-out",
            str(html_out),
            "--csv-dir",
            str(csv_dir),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert gen_proc.returncode == 0, f"CLI generate-report failed: {gen_proc.stderr}\n{gen_proc.stdout}"
    assert json_out.exists() and md_out.exists() and html_out.exists()
    assert any(csv_dir.glob("*.csv"))

    val_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "quantour.cli",
            "validate-report",
            str(json_out),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert val_proc.returncode == 0, f"CLI validate-report failed: {val_proc.stderr}\n{val_proc.stdout}"
    assert "passed=True" in val_proc.stdout
