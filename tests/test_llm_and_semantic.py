"""Tests for Phase 5 provider-independent LLM layer and schema-grounding semantic catalog."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict
import pytest

from quantour.api.config import ApiSettings
from quantour.intelligence.llm import (
    AnalystBudgetTracker,
    DisabledLLMProvider,
    GeminiProvider,
    GroqProvider,
    LLMConfig,
    LLMOutputValidationError,
    LLMProviderUnavailableError,
    LLMRateLimitError,
    LLMTimeoutError,
    MockLLMProvider,
    build_llm_provider,
)
from quantour.intelligence.semantic_catalog import (
    build_semantic_catalog,
    resolve_companies_from_text,
    resolve_metrics_from_text,
    resolve_periods_from_text,
    resolve_scope_group_from_text,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO_DB = REPO_ROOT / "data" / "processed" / "quantour.duckdb"


class _SamplePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str
    metric_id: str


def test_secret_exclusion_and_disabled_auto_resolution() -> None:
    cfg = LLMConfig(provider="gemini", model="gemini-2.5-flash", api_key="SUPER_SECRET_KEY_123")
    assert "SUPER_SECRET_KEY_123" not in repr(cfg)
    safe_meta = cfg.safe_metadata()
    assert safe_meta["has_api_key"] is True
    assert "SUPER_SECRET_KEY_123" not in json.dumps(safe_meta)

    settings = ApiSettings(db_path=REPO_DB, gemini_api_key="SECRET_GEM", groq_api_key="SECRET_GRQ")
    assert "SECRET_GEM" not in repr(settings)
    assert "SECRET_GRQ" not in repr(settings)

    disabled = build_llm_provider(provider="auto", gemini_api_key=None, groq_api_key=None)
    assert isinstance(disabled, DisabledLLMProvider)
    assert disabled.is_available() is False
    with pytest.raises(LLMProviderUnavailableError):
        disabled.generate_structured(
            system_prompt="sys", user_prompt="usr", response_model=_SamplePayload
        )


def test_mock_llm_provider_structured_output_and_validation() -> None:
    mock = MockLLMProvider(
        queued_responses=[
            {"company_id": "airtel", "metric_id": "revenue"},
            '```json\n{"company_id": "jio", "metric_id": "arpu"}\n```',
            "{not valid json",
        ]
    )
    res1 = mock.generate_structured(
        system_prompt="sys", user_prompt="u1", response_model=_SamplePayload
    )
    assert res1.parsed == _SamplePayload(company_id="airtel", metric_id="revenue")
    assert res1.usage.total_tokens is not None and res1.usage.total_tokens > 0

    res2 = mock.generate_structured(
        system_prompt="sys", user_prompt="u2", response_model=_SamplePayload
    )
    assert res2.parsed == _SamplePayload(company_id="jio", metric_id="arpu")

    with pytest.raises(LLMOutputValidationError):
        mock.generate_structured(
            system_prompt="sys", user_prompt="u3", response_model=_SamplePayload
        )
    assert len(mock.calls) == 3


def test_gemini_and_groq_providers_http_rate_limit_timeout_and_fallback() -> None:
    attempts = {"gemini": 0}

    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        attempts["gemini"] += 1
        assert request.headers["x-goog-api-key"] == "FAKE_GEMINI_KEY"
        if attempts["gemini"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"error": {"message": "Quota exceeded"}})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"company_id":"vi","metric_id":"ebitda"}'}]}}],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 12, "totalTokenCount": 62},
            },
        )

    gem = GeminiProvider(
        api_key="FAKE_GEMINI_KEY",
        max_retries=1,
        transport=httpx.MockTransport(_gemini_handler),
    )
    res = gem.generate_structured(
        system_prompt="sys", user_prompt="usr", response_model=_SamplePayload
    )
    assert res.parsed == _SamplePayload(company_id="vi", metric_id="ebitda")
    assert res.retries == 1
    assert res.usage.total_tokens == 62

    # Exhausted 429 raises LLMRateLimitError cleanly without exposing key
    gem_429 = GeminiProvider(
        api_key="SECRET_MUST_NOT_LEAK",
        max_retries=0,
        transport=httpx.MockTransport(lambda req: httpx.Response(429, headers={"retry-after": "5"})),
    )
    with pytest.raises(LLMRateLimitError) as exc_info:
        gem_429.generate_structured(
            system_prompt="sys", user_prompt="usr", response_model=_SamplePayload
        )
    assert "SECRET_MUST_NOT_LEAK" not in str(exc_info.value)
    assert exc_info.value.retry_after_seconds == 5.0

    # Timeout raises LLMTimeoutError cleanly
    gem_to = GeminiProvider(
        api_key="SECRET_TO",
        max_retries=0,
        timeout_seconds=0.5,
        transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timed out"))),
    )
    with pytest.raises(LLMTimeoutError):
        gem_to.generate_structured(
            system_prompt="sys", user_prompt="usr", response_model=_SamplePayload
        )

    # Groq falls back from `json_schema` HTTP 400 to `json_object` automatically
    groq_modes: list[str] = []

    def _groq_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        fmt = body["response_format"]["type"]
        groq_modes.append(fmt)
        if fmt == "json_schema":
            return httpx.Response(400, json={"error": {"message": "response_format json_schema unsupported"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"company_id":"airtel","metric_id":"arpu"}'}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
            },
        )

    groq = GroqProvider(
        api_key="FAKE_GROQ_KEY",
        max_retries=0,
        transport=httpx.MockTransport(_groq_handler),
    )
    g_res = groq.generate_structured(
        system_prompt="sys", user_prompt="usr", response_model=_SamplePayload
    )
    assert groq_modes == ["json_schema", "json_object"]
    assert g_res.parsed == _SamplePayload(company_id="airtel", metric_id="arpu")
    assert g_res.usage.total_tokens == 50


def test_budget_tracker_rpm_and_daily_limits() -> None:
    tracker = AnalystBudgetTracker(max_requests_per_minute=2, max_daily_external_calls=1)
    assert tracker.check_request_rate()[0] is True
    assert tracker.check_request_rate()[0] is True
    assert tracker.check_request_rate()[0] is False

    assert tracker.check_and_reserve_external_call()[0] is True
    assert tracker.check_and_reserve_external_call()[0] is False
    snap = tracker.snapshot()
    assert snap["daily_llm_calls_remaining"] == 0


def test_semantic_catalog_grounding_security_and_resolvers() -> None:
    cat = build_semantic_catalog(db_path=REPO_DB)
    assert cat.supported_industries == ["telecom", "banking"]
    assert [c.company_id for c in cat.companies if c.industry_id == "telecom"] == ["airtel", "jio", "vi"]
    assert len([m for m in cat.metrics if m.industry_id == "telecom"]) == 7
    assert [c.company_id for c in cat.companies if c.industry_id == "banking"] == ["axis", "hdfc", "icici"]
    assert len([m for m in cat.metrics if m.industry_id == "banking"]) == 20
    assert len(cat.reporting_periods) == 6
    view_names = cat.allowed_view_names()
    assert view_names == {
        "v_analytics_observations",
        "v_kpi_timeseries",
        "v_peer_benchmarks",
        "v_comparable_peer_groups",
        "v_data_coverage_gaps",
        "v_observation_audit",
        "v_source_provenance",
    }
    # Verify local server path column is stripped from v_source_provenance
    prov_cols = cat.view_columns_map()["v_source_provenance"]
    assert "local_path" not in prov_cols
    assert "source_id" in prov_cols

    # Verify compact prompt fits free-tier Groq/Gemini TPM budgets cleanly
    compact = cat.to_compact_prompt_context(industry_id="telecom")
    assert len(compact) <= 5800
    assert "local_path" not in compact
    assert "india_operator_reported" in compact

    assert resolve_companies_from_text("Compare Bharti Airtel and RJIL vs VIL", cat) == ["airtel", "jio", "vi"]
    assert resolve_metrics_from_text("What is customer ARPU excluding M2M and EBITDA margin?", cat) == ["arpu", "ebitda_margin"]
    assert resolve_periods_from_text("From Q1 FY26 to Q2 FY27", cat) == ["2025-Q2", "2026-Q3"]
    assert resolve_periods_from_text("Compare Q2/2026 with 2025-Q3", cat) == ["2026-Q2", "2025-Q3"]
    assert resolve_periods_from_text("Compare Q2 2026 with Q4 2026", cat) == ["2026-Q2"]
    assert resolve_scope_group_from_text("Vodafone Idea Pre-Ind AS 116 cash EBITDA", cat) == "pre_indas116_cash"
