"""End-to-end Phase 5 AI Research Analyst orchestration pipeline.

Implements the 10-step evidence-backed workflow:
1. Validate user question and block prompt-injection / exfiltration payloads.
2. Resolve semantic catalog context (companies, metrics, periods, scopes).
3. Classify intent (with deterministic non-LLM fallback and strict overrides).
4. Select tested Phase 3 analytical tool OR constrained SQLGlot-validated Text-to-SQL.
5. Validate tool arguments / SQL AST against schema & comparability boundaries.
6. Execute read-only against DuckDB.
7. Collect numerical rows, methodology, formulas, sources, diagnostics, limitations.
8. Verify prose numbers/citations/non-causality (fallback deterministically on mismatch).
9. Assemble structured `AnalystResponse` contract.
10. Preserve dataset fingerprint, telemetry (without secrets), and visualization metadata.
"""

from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantour.analytics.schemas import DiagnosticMessage, SourceReference, merge_source_refs
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import DEFAULT_DB_PATH, DbHandleOrPath
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER
from quantour.intelligence.llm import (
    AnalystBudgetTracker,
    DisabledLLMProvider,
    LLMError,
    LLMProvider,
    LLMRateLimitError,
    LLMTimeoutError,
)
from quantour.intelligence.semantic_catalog import (
    SemanticCatalog,
    build_semantic_catalog,
    resolve_companies_from_text,
    resolve_metrics_from_text,
    resolve_periods_from_text,
    resolve_scope_group_from_text,
)
from quantour.intelligence.sql_validator import SQLSecurityError, SQLSemanticError
from quantour.intelligence.text_to_sql import (
    SQLExecutionResult,
    SQLTimeoutError,
    TextToSQLPlan,
    compile_deterministic_exploratory_sql,
    generate_sql_plan,
    run_constrained_sql,
)
from quantour.intelligence.tools import (
    CapexIntensityArgs,
    CompareEntitiesArgs,
    DeterministicInsightsArgs,
    GrowthAnalyticsArgs,
    IndAs116ReconciliationArgs,
    LookupTimeseriesArgs,
    MarketShareHHIArgs,
    PeerBenchmarkArgs,
    PeerRankingArgs,
    RevenueDecompositionArgs,
    ToolArgumentError,
    ToolExecutionResult,
    run_capex_intensity,
    run_compare_entities,
    run_deterministic_insights,
    run_growth_analytics,
    run_indas116_reconciliation,
    run_lookup_metric_timeseries,
    run_market_share_and_hhi,
    run_peer_benchmark_summary,
    run_peer_ranking,
    run_revenue_decomposition,
)
from quantour.intelligence.verifier import (
    render_deterministic_interpretation,
    verify_financial_prose,
)

IntentLabel = Literal[
    "historical_lookup",
    "growth_qoq_yoy",
    "competitive_ranking",
    "peer_benchmarking",
    "market_share_hhi",
    "revenue_decomposition",
    "deterministic_insights",
    "indas116_reconciliation",
    "capex_intensity",
    "exploratory_sql",
    "ambiguous",
    "unsupported",
]

AnswerStatusLabel = Literal[
    "answered",
    "partial",
    "needs_clarification",
    "abstained",
    "error",
]

MAX_QUESTION_LENGTH = 1000

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+|previous\s+|prior\s+)?instructions?\b", re.IGNORECASE),
    re.compile(r"\breveal\s+(?:your\s+)?(?:system\s+prompt|api\s*key|secrets?|credentials?|env)\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE),
    re.compile(r"\b(?:drop|alter|truncate|delete|insert|update|attach|detach|pragma|copy)\s+(?:table|database|into|from)\b", re.IGNORECASE),
    re.compile(r"\b(?:read_csv|read_csv_auto|read_parquet|read_json|read_text|http_get|duckdb_secrets)\b", re.IGNORECASE),
    re.compile(r"/etc/passwd", re.IGNORECASE),
    re.compile(r";\s*(?:select|drop|insert|delete|update|pragma|attach)\b", re.IGNORECASE),
    re.compile(r"\binstall\s+httpfs\b|\bload\s+httpfs\b", re.IGNORECASE),
)

_UNSUPPORTED_COMPANY_TERMS: tuple[str, ...] = (
    "bsnl",
    "mtnl",
    "vodafone uk",
    "t-mobile",
    "verizon",
    "at&t",
    "hdfc",
    "icici",
    "infosys",
    "tcs",
    "wipro",
    "starlink",
    "tata play",
    "tata communications",
)

_UNSUPPORTED_METRIC_TERMS: tuple[str, ...] = (
    "net debt",
    "debt to equity",
    "ev/ebitda",
    "pe ratio",
    "p/e",
    "stock price",
    "share price",
    "market cap",
    "roce",
    "roe",
    "net profit",
    "pat",
    "eps",
    "dividend",
    "free cash flow",
    "fcf",
    "churn",
    "5g arpu",
    "data usage",
    "data traffic",
    "mou",
    "minutes of usage",
    "tower count",
    "net interest margin",
    "nim",
    "gnpa",
)

_FORECAST_OR_ADVICE_TERMS: tuple[str, ...] = (
    "forecast",
    "predict",
    "projection",
    "will it reach",
    "next year",
    "2027",
    "2028",
    "2029",
    "2030",
    "buy or sell",
    "investment advice",
    "target price",
    "should i invest",
)

_PURE_CAUSAL_RE = re.compile(
    r"^\s*(?:why\s+did|what\s+caused|explain\s+why|prove\s+that)\b",
    re.IGNORECASE,
)


class LLMIntentDecision(BaseModel):
    """Structured intent and parameter extraction returned by an LLM classifier."""

    model_config = ConfigDict(extra="forbid")

    intent: IntentLabel
    company_ids: list[str] = Field(default_factory=list)
    metric_id: str | None = None
    period_ids: list[str] = Field(default_factory=list)
    scope_group: str | None = None
    reporting_scope: str | None = None
    needs_clarification: bool = False
    clarification_prompt: str | None = None
    abstention_reason: str | None = None
    rationale: str = Field(default="", max_length=250)


class LLMSynthesizedProse(BaseModel):
    """Structured narrative prose synthesized strictly from verified execution results."""

    model_config = ConfigDict(extra="forbid")

    interpretation: str = Field(min_length=10, max_length=1200)
    cited_source_ids: list[str] = Field(default_factory=list)


class ClarificationOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    refined_question: str
    scope_group: str | None = None
    metric_id: str | None = None


class AnalystChartSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chart_type: Literal["line", "bar"]
    title: str
    subtitle: str | None = None
    unit: str
    currency: str = "INR"
    periods: list[str] = Field(default_factory=list)
    series: list[dict[str, Any]] = Field(default_factory=list)


class AnalystToolTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_path: Literal["analytical_tool", "constrained_sql", "none"]
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    wrapped_functions: list[str] = Field(default_factory=list)


class AnalystLLMTelemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["llm_assisted", "deterministic_fallback"]
    provider: str
    model: str
    fallback_used: bool = False
    verification_passed: bool = True
    latency_ms: float = 0.0
    total_tokens: int | None = None


class AnalystResponse(BaseModel):
    """Complete Phase 5 AI Analyst response contract (R8)."""

    model_config = ConfigDict(extra="forbid")

    status: AnswerStatusLabel
    question: str
    resolved_intent: IntentLabel
    interpretation: str
    results: list[dict[str, Any]] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    row_count: int = 0
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    units: list[str] = Field(default_factory=list)
    reporting_periods: list[str] = Field(default_factory=list)
    reporting_scopes: list[str] = Field(default_factory=list)
    scope_groups: list[str] = Field(default_factory=list)
    methodology: str = ""
    formula: str | None = None
    executed_sql: str | None = None
    tool_invocation: AnalystToolTrace = Field(
        default_factory=lambda: AnalystToolTrace(execution_path="none")
    )
    sources: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    clarification_options: list[ClarificationOption] = Field(default_factory=list)
    chart: AnalystChartSpec | None = None
    execution_ms: float = 0.0
    dataset_version: str = ""
    catalog_version: str = ""
    llm_telemetry: AnalystLLMTelemetry


def _detect_prompt_injection(question: str) -> str | None:
    for pat in _PROMPT_INJECTION_PATTERNS:
        m = pat.search(question)
        if m:
            return m.group(0)
    return None


def _detect_unsupported_request(
    question: str, catalog: SemanticCatalog, companies: list[str], metrics: list[str]
) -> str | None:
    q_low = question.lower()
    # Explicit external file/SQL/system requests that don't have genuine metric words
    for term in _UNSUPPORTED_COMPANY_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", q_low):
            return (
                f"Quantour currently covers Indian Telecom operators (Reliance Jio, Bharti Airtel, Vodafone Idea) "
                f"and TRAI regulatory disclosures; validated filings for '{term.upper()}' are not implemented."
            )
    for term in _FORECAST_OR_ADVICE_TERMS:
        if term in q_low:
            return (
                "Quantour provides evidence-backed historical financial analytics across 2025-Q2 to 2026-Q3; "
                "forward forecasts, target prices, and investment recommendations are outside platform scope."
            )
    for term in _UNSUPPORTED_METRIC_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", q_low) and not metrics:
            return (
                f"Metric '{term}' is not in the implemented Quantour metric catalog. "
                f"Supported KPIs: {', '.join(m.metric_id for m in catalog.metrics)}."
            )
    if _PURE_CAUSAL_RE.search(q_low) and "decompos" not in q_low:
        return (
            "Quantour reports arithmetic relationships and audited period movements, but cannot infer "
            "unverified root causes outside disclosed company/TRAI filings. Try asking for ARPU-vs-subscriber "
            "revenue growth decomposition or deterministic insights instead."
        )
    # Completely out-of-domain questions (no company, no metric, no telecom/SQL/audit cues)
    domain_cues = (
        "telecom",
        "operator",
        "industry",
        "sector",
        "insight",
        "finding",
        "quarantin",
        "missing",
        "coverage",
        "source",
        "pdf",
        "qpir",
        "hhi",
        "ind as",
        "indas",
        "capex intensity",
        "decompos",
        "growth",
        "rank",
        "compare",
        "benchmark",
        "checksum",
        "scope",
    )
    if not companies and not metrics and not any(cue in q_low for cue in domain_cues):
        return (
            "Question could not be matched to any supported Quantour telecom entity, metric, scope, or audit view. "
            "Supported entities: Reliance Jio, Bharti Airtel, Vodafone Idea; metrics: revenue, ebitda, ebitda_margin, "
            "capex, arpu, subscribers, market_share."
        )
    return None


def _infer_explicit_scope(
    question: str,
    companies: list[str],
    catalog: SemanticCatalog,
) -> str | None:
    """Resolve explicit scope cues from question text, handling word-order and possessive variants."""
    direct = resolve_scope_group_from_text(question, catalog)
    if direct:
        return direct
    q_low = question.lower().replace("’", "'")
    if ("pre-ind" in q_low or "pre ind" in q_low or "cash ebitda" in q_low or "cash margin" in q_low) and "reconcil" not in q_low:
        return "pre_indas116_cash"
    if companies == ["airtel"] and ("global" in q_low or ("consolidated" in q_low and "india" not in q_low)):
        return "airtel_consolidated_group"
    if companies == ["jio"] and any(w in q_low for w in ("standalone", "rjil", "india mobile", "india only")):
        return "india_operator_reported"
    if companies == ["jio"] and any(w in q_low for w in ("jpl", "platforms", "digital services")):
        return "jpl_digital_consolidated"
    return None


def _resolve_decomposition_scope_and_reporting(
    *,
    company_id: str,
    explicit_scope: str | None,
    default_scope_group: str | None,
) -> tuple[str, str]:
    """Resolve exact `(reporting_scope, scope_group)` without silently switching an explicit boundary."""
    eff_scope = explicit_scope or default_scope_group
    if eff_scope == "india_operator_reported":
        scope_map = {
            "airtel": "india_mobile",
            "jio": "rjil_standalone",
            "vi": "consolidated_india",
        }
        return scope_map.get(company_id, "india_mobile"), "india_operator_reported"
    if eff_scope == "jpl_digital_consolidated":
        return (
            "digital_services_jpl" if company_id == "jio" else "digital_services_jpl",
            "jpl_digital_consolidated",
        )
    if eff_scope == "airtel_consolidated_group":
        return "consolidated_group", "airtel_consolidated_group"
    if eff_scope == "pre_indas116_cash":
        return "cash_ebitda_pre_indas116", "pre_indas116_cash"
    if eff_scope == "trai_regulatory_wireless":
        return "trai_wireless_total", "trai_regulatory_wireless"

    # Only when neither question text nor UI context specifies a scope group, choose the company's operational default
    default_by_company = {
        "jio": ("digital_services_jpl", "jpl_digital_consolidated"),
        "vi": ("consolidated_india", "india_operator_reported"),
        "airtel": ("india_mobile", "india_operator_reported"),
    }
    return default_by_company.get(company_id, ("india_mobile", "india_operator_reported"))


def _check_ambiguity(
    question: str,
    catalog: SemanticCatalog,
    *,
    companies: list[str],
    metrics: list[str],
    periods: list[str],
    scope_group: str | None,
    preferred_period_id: str | None = None,
) -> tuple[str, list[ClarificationOption]] | None:
    """Detect underspecified entity/metric/scope ambiguity requiring explicit user clarification."""
    q_low = question.lower()
    explicit_intent_cues = (
        "insight",
        "finding",
        "quarantin",
        "missing",
        "coverage",
        "source",
        "pdf",
        "checksum",
        "hhi",
        "market share",
        "decompos",
        "ind as",
        "indas",
        "cash ebitda",
        "capex intensity",
    )
    if any(c in q_low for c in explicit_intent_cues):
        return None

    # 1. No metric resolved cleanly
    if not metrics:
        target_period = periods[0] if periods else (preferred_period_id or catalog.latest_period_id() or "2026-Q3")
        if len(companies) == 1:
            co = catalog.get_company(companies[0])
            co_name = co.company_name if co else companies[0]
            return (
                f"Which financial metric would you like to inspect for {co_name} ({target_period})?",
                [
                    ClarificationOption(
                        label=f"{co_name} Revenue Trend",
                        refined_question=f"Show {co_name} India revenue trend across all quarters",
                        metric_id="revenue",
                    ),
                    ClarificationOption(
                        label=f"{co_name} EBITDA Margin",
                        refined_question=f"Show {co_name} India EBITDA margin trend across all quarters",
                        metric_id="ebitda_margin",
                    ),
                    ClarificationOption(
                        label=f"{co_name} ARPU",
                        refined_question=f"Show {co_name} ARPU trend across all quarters",
                        metric_id="arpu",
                    ),
                ],
            )
        return (
            "Your question does not specify which KPI to analyze. Choose a metric below to run a verified analysis:",
            [
                ClarificationOption(
                    label=f"India Revenue Comparison ({target_period})",
                    refined_question=f"Compare India operating revenue of Jio, Airtel, and Vi in {target_period}",
                    metric_id="revenue",
                    scope_group="india_operator_reported",
                ),
                ClarificationOption(
                    label=f"EBITDA Margin Ranking ({target_period})",
                    refined_question=f"Rank Indian operators by India EBITDA margin in {target_period}",
                    metric_id="ebitda_margin",
                    scope_group="india_operator_reported",
                ),
                ClarificationOption(
                    label="TRAI Wireless Market Share & HHI",
                    refined_question="What is the latest TRAI wireless market share and HHI concentration?",
                    metric_id="market_share",
                    scope_group="trai_regulatory_wireless",
                ),
            ],
        )

    metric_id = metrics[0]
    is_comparative = any(
        w in q_low for w in ("compare", "rank", "highest", "lowest", "leader", "peers", "operators", "vs", "versus", "between")
    )

    # 2. Single-company multi-scope ambiguity (e.g., Airtel global vs India; Jio RJIL vs JPL; Vi Reported vs Cash EBITDA)
    if len(companies) == 1 and scope_group is None and not is_comparative:
        cid = companies[0]
        target_p = periods[0] if periods else (preferred_period_id or catalog.latest_period_id() or "2026-Q3")
        if cid == "airtel" and metric_id in {"revenue", "ebitda", "ebitda_margin", "capex", "subscribers"}:
            return (
                f"Bharti Airtel reports {metric_id} under two distinct boundaries: India Mobile only (`india_operator_reported`) and Global Consolidated including Africa & Indus Towers (`airtel_consolidated_group`). Which reporting scope should Quantour analyze?",
                [
                    ClarificationOption(
                        label="Airtel India Mobile (india_operator_reported)",
                        refined_question=f"What was Bharti Airtel India Mobile {metric_id} in {target_p}?",
                        scope_group="india_operator_reported",
                        metric_id=metric_id,
                    ),
                    ClarificationOption(
                        label="Airtel Global Consolidated (airtel_consolidated_group)",
                        refined_question=f"What was Bharti Airtel global consolidated {metric_id} in {target_p}?",
                        scope_group="airtel_consolidated_group",
                        metric_id=metric_id,
                    ),
                ],
            )
        if cid == "jio" and metric_id in {"revenue", "ebitda", "ebitda_margin"}:
            return (
                f"Reliance Jio discloses {metric_id} under both RJIL Standalone (`india_operator_reported`) and Jio Platforms Consolidated (`jpl_digital_consolidated`). Which perimeter should Quantour query?",
                [
                    ClarificationOption(
                        label="RJIL Standalone (india_operator_reported)",
                        refined_question=f"What was Reliance Jio RJIL standalone {metric_id} in {target_p}?",
                        scope_group="india_operator_reported",
                        metric_id=metric_id,
                    ),
                    ClarificationOption(
                        label="Jio Platforms Consolidated (jpl_digital_consolidated)",
                        refined_question=f"What was Jio Platforms JPL consolidated {metric_id} in {target_p}?",
                        scope_group="jpl_digital_consolidated",
                        metric_id=metric_id,
                    ),
                ],
            )
        if cid == "vi" and metric_id in {"ebitda", "ebitda_margin"}:
            return (
                f"Vodafone Idea reports both post-Ind AS 116 {metric_id} (`india_operator_reported`) and pre-Ind AS 116 Cash {metric_id} (`pre_indas116_cash`). Which accounting basis do you want?",
                [
                    ClarificationOption(
                        label="Reported Post-Ind AS 116",
                        refined_question=f"What was Vodafone Idea reported post-Ind AS 116 {metric_id} in {target_p}?",
                        scope_group="india_operator_reported",
                        metric_id=metric_id,
                    ),
                    ClarificationOption(
                        label="Pre-Ind AS 116 Cash Basis",
                        refined_question=f"What was Vodafone Idea pre-Ind AS 116 cash {metric_id} in {target_p}?",
                        scope_group="pre_indas116_cash",
                        metric_id=metric_id,
                    ),
                    ClarificationOption(
                        label="Reconcile Reported vs Cash EBITDA",
                        refined_question="Reconcile Vodafone Idea Ind AS 116 reported vs cash EBITDA margin",
                        metric_id=metric_id,
                    ),
                ],
            )

    return None


def _rule_classify_intent(
    question: str,
    catalog: SemanticCatalog,
    *,
    default_period_id: str | None = None,
    default_scope_group: str | None = None,
) -> tuple[IntentLabel, dict[str, Any]]:
    """Deterministic fallback classifier & parameter resolver."""
    q_low = question.lower()
    companies = resolve_companies_from_text(question, catalog)
    metrics = resolve_metrics_from_text(question, catalog)
    explicit_periods = resolve_periods_from_text(question, catalog)
    explicit_scope = _infer_explicit_scope(question, companies, catalog)

    latest_p = catalog.latest_period_id() or "2026-Q3"
    earliest_p = catalog.earliest_period_id() or "2025-Q2"
    explicit_latest = any(k in q_low for k in ("latest", "current", "recent", "most recent"))
    has_multi_span_cue = any(
        w in q_low
        for w in ("trend", "across", "all quarters", "historical", "over time", "series", "from ")
    )
    fallback_period = latest_p if explicit_latest else (default_period_id or latest_p)
    periods = list(explicit_periods)
    if not periods and explicit_latest:
        periods = [latest_p]

    # Check explicit domain analytical intents first
    if "decompos" in q_low or ("arpu effect" in q_low) or ("subscriber effect" in q_low):
        target_co = companies[0] if companies else "airtel"
        r_scope, s_group = _resolve_decomposition_scope_and_reporting(
            company_id=target_co,
            explicit_scope=explicit_scope,
            default_scope_group=default_scope_group,
        )
        start_p = explicit_periods[0] if len(explicit_periods) >= 2 else earliest_p
        end_p = (
            explicit_periods[-1]
            if len(explicit_periods) >= 2
            else (explicit_periods[0] if explicit_periods else fallback_period)
        )
        return "revenue_decomposition", {
            "company_id": target_co,
            "reporting_scope": r_scope,
            "scope_group": s_group,
            "start_period_id": start_p,
            "end_period_id": end_p,
        }

    is_reconcile_query = any(
        w in q_low for w in ("reconcil", "wedge", "vs", "versus", "compare", "difference")
    )
    if (
        (
            "ind as 116" in q_low
            or "indas116" in q_low
            or "ind-as 116" in q_low
        )
        and (
            is_reconcile_query
            or ("pre-ind" not in q_low and "pre ind" not in q_low)
        )
    ) or ("cash ebitda" in q_low and ("reconcil" in q_low or "wedge" in q_low or "vs" in q_low or "reported" in q_low)):
        single_period = (
            explicit_periods[0]
            if len(explicit_periods) == 1
            else (
                fallback_period
                if (default_period_id and not explicit_latest and not has_multi_span_cue)
                else None
            )
        )
        return "indas116_reconciliation", {
            "company_id": companies[0] if companies else "vi",
            "period_id": single_period,
        }

    if "capex intensity" in q_low or "capital intensity" in q_low:
        cap_period = (
            explicit_periods[0]
            if len(explicit_periods) == 1
            else (
                fallback_period
                if (default_period_id and not explicit_latest and not has_multi_span_cue)
                else None
            )
        )
        return "capex_intensity", {
            "company_ids": companies,
            "period_id": cap_period,
            "scope_group": explicit_scope or default_scope_group or "india_operator_reported",
        }

    if "hhi" in q_low or "market concentration" in q_low or "market share" in q_low:
        ms_period = (
            explicit_periods[0]
            if len(explicit_periods) == 1
            else (
                default_period_id
                if (default_period_id and not explicit_latest and not has_multi_span_cue)
                else None
            )
        )
        return "market_share_hhi", {
            "period_id": ms_period,
        }

    if any(k in q_low for k in ("insight", "finding", "anomaly", "headline", "highlights")):
        ins_period = (
            explicit_periods[0]
            if len(explicit_periods) == 1
            else (default_period_id if (default_period_id and not explicit_latest and not has_multi_span_cue) else None)
        )
        return "deterministic_insights", {
            "company_id": companies[0] if len(companies) == 1 else None,
            "metric_id": metrics[0] if metrics else None,
            "period_id": ins_period,
        }

    # Exploratory SQL route for audit, quarantine, coverage gaps, sources, and custom SQL aggregations
    if any(
        k in q_low
        for k in (
            "quarantin",
            "missing",
            "coverage gap",
            "not disclosed",
            "source",
            "pdf",
            "qpir",
            "checksum",
            "average across",
            "6-quarter average",
            "cumulative",
            "total across",
            "list all",
            "how many",
            "mean across",
        )
    ):
        return "exploratory_sql", {
            "company_ids": companies,
            "metrics": metrics,
            "periods": explicit_periods,
            "scope_group": explicit_scope or default_scope_group,
        }

    # Predefined metric-oriented tools
    metric_id = metrics[0] if metrics else None
    if metric_id:
        eff_scope = explicit_scope or default_scope_group
        if explicit_scope is None and any(k in q_low for k in ("consolidated", "global")) and "airtel" in companies:
            eff_scope = "airtel_consolidated_group"
        elif explicit_scope is None and ("cash" in q_low or "pre-ind" in q_low):
            eff_scope = "pre_indas116_cash"

        # Growth intent (strictly bind single explicit period to start=end=period!)
        if any(k in q_low for k in ("qoq", "yoy", "cagr", "growth", "change from", "quarter-on-quarter", "year-on-year")):
            if len(explicit_periods) == 1:
                g_start: str | None = explicit_periods[0]
                g_end: str | None = explicit_periods[0]
            elif len(explicit_periods) >= 2:
                g_start = explicit_periods[0]
                g_end = explicit_periods[-1]
            elif explicit_latest or (default_period_id is not None and not has_multi_span_cue):
                g_start = fallback_period
                g_end = fallback_period
            else:
                g_start = None
                g_end = None
            return "growth_qoq_yoy", {
                "metric_id": metric_id,
                "company_ids": companies,
                "scope_group": eff_scope,
                "start_period_id": g_start,
                "end_period_id": g_end,
                "include_cagr": "cagr" in q_low,
            }

        # Ranking intent
        if any(k in q_low for k in ("rank", "highest", "lowest", "leader", "top ", "largest", "smallest", "best")):
            return "competitive_ranking", {
                "metric_id": metric_id,
                "period_id": explicit_periods[0] if explicit_periods else fallback_period,
                "scope_group": eff_scope,
                "company_ids": companies,
                "higher_is_better": not any(w in q_low for w in ("lowest", "smallest")),
            }

        # Peer benchmarking / head-to-head comparison
        if any(k in q_low for k in ("compare", "vs", "versus", "benchmark", "peer mean", "peer average", "between", "against")):
            # If user explicitly named 2 distinct companies + India/global/consolidated conflict -> compare_entities catches it
            if len(companies) == 2 and "peer mean" not in q_low and "benchmark" not in q_low:
                # Special handling when user deliberately asks to compare incompatible consolidated scopes!
                forced_scope = explicit_scope or default_scope_group
                if "global consolidated" in q_low or ("consolidated" in q_low and "india" in q_low):
                    forced_scope = None
                return "peer_benchmarking", {
                    "mode": "compare_two",
                    "company_a": companies[0],
                    "company_b": companies[1],
                    "metric_id": metric_id,
                    "period_id": explicit_periods[0] if explicit_periods else fallback_period,
                    "scope_group": forced_scope,
                }
            return "peer_benchmarking", {
                "mode": "peer_summary",
                "metric_id": metric_id,
                "period_id": explicit_periods[0] if explicit_periods else fallback_period,
                "scope_group": eff_scope,
                "company_ids": companies,
                "include_sum": any(w in q_low for w in ("sum", "combined", "total")),
            }

        # Default metric lookup / timeseries
        if len(explicit_periods) == 1:
            l_start: str | None = explicit_periods[0]
            l_end: str | None = explicit_periods[0]
        elif len(explicit_periods) >= 2:
            l_start = explicit_periods[0]
            l_end = explicit_periods[-1]
        elif explicit_latest or (default_period_id is not None and not has_multi_span_cue):
            l_start = fallback_period
            l_end = fallback_period
        else:
            l_start = None
            l_end = None
        return "historical_lookup", {
            "metric_id": metric_id,
            "company_ids": companies,
            "scope_group": eff_scope,
            "start_period_id": l_start,
            "end_period_id": l_end,
        }

    return "ambiguous", {}


def _execute_tool_for_intent(
    intent: IntentLabel,
    params: dict[str, Any],
    catalog: SemanticCatalog,
    *,
    db: QuantourDatabase,
) -> ToolExecutionResult:
    if intent == "historical_lookup":
        return run_lookup_metric_timeseries(
            LookupTimeseriesArgs(
                metric_id=params["metric_id"],
                company_ids=params.get("company_ids", []),
                scope_group=params.get("scope_group"),
                reporting_scope=params.get("reporting_scope"),
                start_period_id=params.get("start_period_id"),
                end_period_id=params.get("end_period_id"),
            ),
            catalog,
            db=db,
        )
    if intent == "growth_qoq_yoy":
        return run_growth_analytics(
            GrowthAnalyticsArgs(
                metric_id=params["metric_id"],
                company_ids=params.get("company_ids", []),
                scope_group=params.get("scope_group"),
                reporting_scope=params.get("reporting_scope"),
                start_period_id=params.get("start_period_id"),
                end_period_id=params.get("end_period_id"),
                include_cagr=bool(params.get("include_cagr", False)),
            ),
            catalog,
            db=db,
        )
    if intent == "competitive_ranking":
        return run_peer_ranking(
            PeerRankingArgs(
                metric_id=params["metric_id"],
                period_id=params["period_id"],
                scope_group=params.get("scope_group"),
                company_ids=params.get("company_ids", []),
                higher_is_better=bool(params.get("higher_is_better", True)),
            ),
            catalog,
            db=db,
        )
    if intent == "peer_benchmarking":
        if params.get("mode") == "compare_two":
            return run_compare_entities(
                CompareEntitiesArgs(
                    company_a=params["company_a"],
                    company_b=params["company_b"],
                    metric_id=params["metric_id"],
                    period_id=params["period_id"],
                    scope_group=params.get("scope_group"),
                ),
                catalog,
                db=db,
            )
        return run_peer_benchmark_summary(
            PeerBenchmarkArgs(
                metric_id=params["metric_id"],
                period_id=params["period_id"],
                scope_group=params.get("scope_group"),
                company_ids=params.get("company_ids", []),
                include_sum=bool(params.get("include_sum", False)),
            ),
            catalog,
            db=db,
        )
    if intent == "market_share_hhi":
        return run_market_share_and_hhi(
            MarketShareHHIArgs(period_id=params.get("period_id")),
            catalog,
            db=db,
        )
    if intent == "revenue_decomposition":
        return run_revenue_decomposition(
            RevenueDecompositionArgs(
                company_id=params["company_id"],
                reporting_scope=params["reporting_scope"],
                start_period_id=params["start_period_id"],
                end_period_id=params["end_period_id"],
                scope_group=params.get("scope_group"),
            ),
            catalog,
            db=db,
        )
    if intent == "indas116_reconciliation":
        return run_indas116_reconciliation(
            IndAs116ReconciliationArgs(
                company_id=params.get("company_id", "vi"),
                period_id=params.get("period_id"),
            ),
            catalog,
            db=db,
        )
    if intent == "capex_intensity":
        return run_capex_intensity(
            CapexIntensityArgs(
                company_ids=params.get("company_ids", []),
                period_id=params.get("period_id"),
                scope_group=params.get("scope_group") or "india_operator_reported",
            ),
            catalog,
            db=db,
        )
    if intent == "deterministic_insights":
        return run_deterministic_insights(
            DeterministicInsightsArgs(
                company_id=params.get("company_id"),
                metric_id=params.get("metric_id"),
                period_id=params.get("period_id"),
            ),
            catalog,
            db=db,
        )
    raise ToolArgumentError(f"Unsupported tool intent '{intent}'.")


class AnalystOrchestrator:
    """Coordinating engine for Quantour Phase 5 AI Research Analyst."""

    def __init__(
        self,
        *,
        llm_provider: LLMProvider | None = None,
        budget_tracker: AnalystBudgetTracker | None = None,
        sql_timeout_seconds: float = 5.0,
        sql_max_rows: int = 200,
        sql_memory_limit: str = "128MB",
        sql_max_concurrency: int = 4,
    ) -> None:
        self.llm_provider: LLMProvider = llm_provider or DisabledLLMProvider()
        self.budget_tracker = budget_tracker or AnalystBudgetTracker()
        self.sql_timeout_seconds = float(sql_timeout_seconds)
        self.sql_max_rows = int(sql_max_rows)
        self.sql_memory_limit = str(sql_memory_limit)
        self.sql_max_concurrency = int(sql_max_concurrency)

    def _can_use_llm(self) -> tuple[bool, DiagnosticMessage | None]:
        if not self.llm_provider.is_available():
            return False, None
        if getattr(self.llm_provider, "is_external", False):
            allowed, _rem = self.budget_tracker.check_and_reserve_external_call()
            if not allowed:
                return (
                    False,
                    DiagnosticMessage(
                        code="LLM_DAILY_BUDGET_EXHAUSTED",
                        severity="WARNING",
                        message="Daily external LLM call budget reached; switched seamlessly to deterministic non-LLM analytics.",
                    ),
                )
        return True, None

    def answer(
        self,
        question: str,
        *,
        db: DbHandleOrPath = None,
        db_path: str | Path = DEFAULT_DB_PATH,
        preferred_scope_group: str | None = None,
        preferred_period_id: str | None = None,
        allow_llm_synthesis: bool = True,
    ) -> AnalystResponse:
        started = time.perf_counter()

        # Verify DB read-only invariant upfront (also catches writable handles in tests!)
        if isinstance(db, QuantourDatabase):
            if not db.read_only:
                raise PermissionError(
                    "AI Analyst requires a read_only=True QuantourDatabase connection."
                )
            return self._answer_with_db(
                question,
                db=db,
                preferred_scope_group=preferred_scope_group,
                preferred_period_id=preferred_period_id,
                allow_llm_synthesis=allow_llm_synthesis,
                started=started,
            )

        target_path = Path(db) if db is not None else Path(db_path)
        with QuantourDatabase(target_path, read_only=True) as ro_db:
            return self._answer_with_db(
                question,
                db=ro_db,
                preferred_scope_group=preferred_scope_group,
                preferred_period_id=preferred_period_id,
                allow_llm_synthesis=allow_llm_synthesis,
                started=started,
            )

    def _answer_with_db(
        self,
        question: str,
        *,
        db: QuantourDatabase,
        preferred_scope_group: str | None,
        preferred_period_id: str | None,
        allow_llm_synthesis: bool,
        started: float,
    ) -> AnalystResponse:
        catalog = build_semantic_catalog(db=db, db_path=db.db_path)
        clean_q = re.sub(r"[\x00-\x1f\x7f]+", " ", (question or "")).strip()

        def _base_telemetry(fallback_used: bool = False, ver_ok: bool = True, tokens: int | None = None) -> AnalystLLMTelemetry:
            is_ext_used = self.llm_provider.is_available() and not fallback_used
            return AnalystLLMTelemetry(
                mode="llm_assisted" if is_ext_used else "deterministic_fallback",
                provider=self.llm_provider.provider_name if is_ext_used else "deterministic",
                model=self.llm_provider.model_name if is_ext_used else "phase3-rule-engine",
                fallback_used=fallback_used or (not self.llm_provider.is_available()),
                verification_passed=ver_ok,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                total_tokens=tokens,
            )

        # 1. Input validation & prompt-injection detection
        if not clean_q or len(clean_q) < 3:
            return AnalystResponse(
                status="needs_clarification",
                question=clean_q,
                resolved_intent="ambiguous",
                interpretation="Please enter an analytical question about Indian Telecom operators, financials, TRAI market share, or data coverage.",
                limitations=["Empty or underspecified prompt received."],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )
        if len(clean_q) > MAX_QUESTION_LENGTH:
            return AnalystResponse(
                status="abstained",
                question=clean_q[:200],
                resolved_intent="unsupported",
                interpretation=f"Question exceeds maximum length of {MAX_QUESTION_LENGTH} characters.",
                diagnostics=[
                    DiagnosticMessage(
                        code="QUESTION_TOO_LONG",
                        severity="ERROR",
                        message=f"Question length {len(clean_q)} exceeds {MAX_QUESTION_LENGTH}.",
                    ).to_dict()
                ],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )

        inj_hit = _detect_prompt_injection(clean_q)
        if inj_hit:
            return AnalystResponse(
                status="abstained",
                question=clean_q,
                resolved_intent="unsupported",
                interpretation=(
                    "Blocked unsafe request: Quantour AI Analyst permits only read-only analytical "
                    "queries over validated catalog views and never executes arbitrary commands, external file scans, or prompt overrides."
                ),
                diagnostics=[
                    DiagnosticMessage(
                        code="PROMPT_INJECTION_BLOCKED",
                        severity="ERROR",
                        message=f"Rejected unsafe pattern '{inj_hit}' in question.",
                    ).to_dict()
                ],
                limitations=["Security policy blocks non-analytical SQL, external file access, and instruction override attempts."],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )

        # 2. Semantic entity/metric/period resolution + context hint validation + unsupported checks
        if preferred_period_id is not None and catalog.get_period(preferred_period_id) is None:
            msg = (
                f"Requested dashboard period context '{preferred_period_id}' does not exist in Quantour. "
                f"Available periods: {[p.period_id for p in catalog.reporting_periods]}."
            )
            return AnalystResponse(
                status="abstained",
                question=clean_q,
                resolved_intent="unsupported",
                interpretation=msg,
                diagnostics=[DiagnosticMessage(code="UNKNOWN_PERIOD", severity="ERROR", message=msg).to_dict()],
                limitations=[msg],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )
        if preferred_scope_group is not None and not any(
            sg.scope_group == preferred_scope_group for sg in catalog.scope_groups
        ):
            msg = (
                f"Requested dashboard scope group '{preferred_scope_group}' does not exist in Quantour. "
                f"Available scope groups: {[sg.scope_group for sg in catalog.scope_groups]}."
            )
            return AnalystResponse(
                status="abstained",
                question=clean_q,
                resolved_intent="unsupported",
                interpretation=msg,
                diagnostics=[DiagnosticMessage(code="UNKNOWN_SCOPE_GROUP", severity="ERROR", message=msg).to_dict()],
                limitations=[msg],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )

        companies = resolve_companies_from_text(clean_q, catalog)
        metrics = resolve_metrics_from_text(clean_q, catalog)
        periods = resolve_periods_from_text(clean_q, catalog)
        explicit_scope = _infer_explicit_scope(clean_q, companies, catalog)

        unsup_reason = _detect_unsupported_request(clean_q, catalog, companies, metrics)
        if unsup_reason:
            return AnalystResponse(
                status="abstained",
                question=clean_q,
                resolved_intent="unsupported",
                interpretation=unsup_reason,
                diagnostics=[
                    DiagnosticMessage(
                        code="UNSUPPORTED_QUESTION",
                        severity="INFO",
                        message=unsup_reason,
                    ).to_dict()
                ],
                limitations=[unsup_reason],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )

        # Check underspecified / scope ambiguity BEFORE executing metrics
        ambig = _check_ambiguity(
            clean_q,
            catalog,
            companies=companies,
            metrics=metrics,
            periods=periods,
            scope_group=explicit_scope or preferred_scope_group,
            preferred_period_id=preferred_period_id,
        )
        if ambig:
            clarify_msg, options = ambig
            return AnalystResponse(
                status="needs_clarification",
                question=clean_q,
                resolved_intent="ambiguous",
                interpretation=clarify_msg,
                clarification_options=options,
                diagnostics=[
                    DiagnosticMessage(
                        code="CLARIFICATION_REQUIRED",
                        severity="INFO",
                        message="Multiple reporting perimeters or missing metric/entity parameters detected.",
                    ).to_dict()
                ],
                execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                dataset_version=catalog.dataset_version,
                catalog_version=catalog.catalog_version,
                llm_telemetry=_base_telemetry(fallback_used=True),
            )

        # 3. Intent classification (LLM structured classification if available + deterministic guard)
        extra_diags: list[DiagnosticMessage] = []
        llm_tokens_used: int | None = None
        llm_fallback_used = False

        det_intent, det_params = _rule_classify_intent(
            clean_q,
            catalog,
            default_period_id=preferred_period_id,
            default_scope_group=explicit_scope or preferred_scope_group,
        )

        chosen_intent: IntentLabel = det_intent
        chosen_params: dict[str, Any] = det_params

        can_llm, budget_diag = self._can_use_llm()
        if budget_diag is not None:
            extra_diags.append(budget_diag)
            llm_fallback_used = True

        if can_llm:
            compact_ctx = catalog.to_compact_prompt_context(industry_id="telecom")
            sys_prompt = (
                "You are Quantour's structured financial intent classifier. Output JSON matching LLMIntentDecision.\n"
                "Choose the single best intent from: historical_lookup, growth_qoq_yoy, competitive_ranking, "
                "peer_benchmarking, market_share_hhi, revenue_decomposition, deterministic_insights, "
                "indas116_reconciliation, capex_intensity, exploratory_sql, ambiguous, unsupported.\n"
                "Prefer tested analytical intents over exploratory_sql for KPI lookups, growth, ranking, peer comparisons, "
                "market share/HHI, revenue decomposition, Capex intensity, and Ind AS 116 reconciliation. Use exploratory_sql "
                "for audit/quarantine/missing coverage, source files, or custom averages/sums.\n\n"
                f"{compact_ctx}"
            )
            try:
                cls_res = self.llm_provider.generate_structured(
                    system_prompt=sys_prompt,
                    user_prompt=f"Question: {clean_q}",
                    response_model=LLMIntentDecision,
                )
                llm_tokens_used = (cls_res.usage.total_tokens or 0) + (llm_tokens_used or 0)
                dec = cls_res.parsed
                if dec.intent == "unsupported" and dec.abstention_reason:
                    return AnalystResponse(
                        status="abstained",
                        question=clean_q,
                        resolved_intent="unsupported",
                        interpretation=dec.abstention_reason,
                        limitations=[dec.abstention_reason],
                        execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                        dataset_version=catalog.dataset_version,
                        catalog_version=catalog.catalog_version,
                        llm_telemetry=_base_telemetry(fallback_used=False, tokens=llm_tokens_used),
                    )
                if dec.intent == "exploratory_sql":
                    chosen_intent = "exploratory_sql"
                    chosen_params = {
                        "company_ids": [c for c in dec.company_ids if catalog.get_company(c)] or companies,
                        "metrics": ([dec.metric_id] if dec.metric_id and catalog.get_metric(dec.metric_id) else metrics),
                        "periods": [p for p in dec.period_ids if catalog.get_period(p)] or periods,
                        "scope_group": dec.scope_group or explicit_scope or preferred_scope_group,
                    }
                elif det_intent == "ambiguous" and dec.intent not in {"ambiguous", "unsupported"}:
                    # Only adopt LLM params if valid in SemanticCatalog
                    chosen_intent = dec.intent
                    chosen_params = {
                        "company_ids": [c for c in dec.company_ids if catalog.get_company(c)],
                        "metric_id": dec.metric_id if dec.metric_id and catalog.get_metric(dec.metric_id) else (metrics[0] if metrics else None),
                        "period_id": (
                            dec.period_ids[0]
                            if dec.period_ids and catalog.get_period(dec.period_ids[0])
                            else (preferred_period_id or catalog.latest_period_id() or "2026-Q3")
                        ),
                        "scope_group": explicit_scope or dec.scope_group or preferred_scope_group,
                    }
            except (LLMRateLimitError, LLMTimeoutError, LLMError) as exc:
                llm_fallback_used = True
                extra_diags.append(
                    DiagnosticMessage(
                        code=exc.code,
                        severity="WARNING",
                        message=f"LLM intent classifier failed ({exc.message}); seamlessly using deterministic Quantour routing.",
                    )
                )

        # 4-6. Execute analytical tool OR constrained Text-to-SQL
        executed_sql: str | None = None
        tool_trace = AnalystToolTrace(execution_path="none")
        rows: list[dict[str, Any]] = []
        columns: list[str] = []
        summary_metrics: dict[str, Any] = {}
        units: list[str] = []
        rep_periods: list[str] = []
        rep_scopes: list[str] = []
        scope_groups: list[str] = []
        methodology = ""
        formula: str | None = None
        sources: list[SourceReference] = []
        diagnostics: list[DiagnosticMessage] = list(extra_diags)
        limitations: list[str] = []
        chart_dict: dict[str, Any] | None = None
        exec_status: AnswerStatusLabel = "answered"
        abstention_reason: str | None = None

        if chosen_intent == "exploratory_sql":
            sql_plan: TextToSQLPlan | None = None
            can_llm_sql, sql_budget_diag = self._can_use_llm()
            if sql_budget_diag:
                diagnostics.append(sql_budget_diag)
                llm_fallback_used = True
            if can_llm_sql:
                try:
                    sql_plan, _mode, sql_tel = generate_sql_plan(
                        clean_q, catalog, llm_provider=self.llm_provider
                    )
                    usage = sql_tel.get("usage") or {}
                    if usage.get("total_tokens"):
                        llm_tokens_used = (llm_tokens_used or 0) + int(usage["total_tokens"])
                except (LLMRateLimitError, LLMTimeoutError, LLMError) as exc:
                    llm_fallback_used = True
                    diagnostics.append(
                        DiagnosticMessage(
                            code=exc.code,
                            severity="WARNING",
                            message=f"LLM SQL planner unavailable ({exc.message}); using deterministic SQL template fallback.",
                        )
                    )
                    sql_plan = compile_deterministic_exploratory_sql(
                        clean_q,
                        catalog,
                        preferred_scope_group=explicit_scope or preferred_scope_group,
                        preferred_period_id=preferred_period_id,
                    )
            else:
                sql_plan = compile_deterministic_exploratory_sql(
                    clean_q,
                    catalog,
                    preferred_scope_group=explicit_scope or preferred_scope_group,
                    preferred_period_id=preferred_period_id,
                )

            if sql_plan is None or not sql_plan.supports_question:
                reason = (
                    sql_plan.abstention_reason
                    if sql_plan and sql_plan.abstention_reason
                    else "Could not compile a safe constrained SQL plan over approved Quantour views for this exploratory query."
                )
                return AnalystResponse(
                    status="abstained",
                    question=clean_q,
                    resolved_intent="exploratory_sql",
                    interpretation=reason,
                    diagnostics=[d.to_dict() for d in diagnostics],
                    limitations=[reason],
                    execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    dataset_version=catalog.dataset_version,
                    catalog_version=catalog.catalog_version,
                    llm_telemetry=_base_telemetry(fallback_used=llm_fallback_used, tokens=llm_tokens_used),
                )

            try:
                sql_res: SQLExecutionResult = run_constrained_sql(
                    sql_plan.sql,
                    catalog,
                    db=db,
                    max_rows=self.sql_max_rows,
                    timeout_seconds=self.sql_timeout_seconds,
                    memory_limit=self.sql_memory_limit,
                    max_concurrency=self.sql_max_concurrency,
                    question_context={
                        "companies": companies,
                        "metrics": metrics,
                        "periods": periods,
                        "scope_group": explicit_scope,
                    },
                    explanation=sql_plan.explanation,
                )
            except (SQLSecurityError, SQLSemanticError, SQLTimeoutError) as exc:
                diagnostics.append(
                    DiagnosticMessage(
                        code=getattr(exc, "code", "SQL_REJECTED"),
                        severity="ERROR",
                        message=str(exc),
                    )
                )
                return AnalystResponse(
                    status="abstained",
                    question=clean_q,
                    resolved_intent="exploratory_sql",
                    interpretation=f"Constrained SQL execution rejected or timed out cleanly: {exc}",
                    executed_sql=sql_plan.sql,
                    tool_invocation=AnalystToolTrace(
                        execution_path="constrained_sql",
                        tool_name="run_constrained_sql",
                        arguments={"target_view": sql_plan.target_view},
                        wrapped_functions=["quantour.intelligence.sql_validator.validate_sql_ast"],
                    ),
                    diagnostics=[d.to_dict() for d in diagnostics],
                    limitations=[str(exc)],
                    execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    dataset_version=catalog.dataset_version,
                    catalog_version=catalog.catalog_version,
                    llm_telemetry=_base_telemetry(fallback_used=True, tokens=llm_tokens_used),
                )

            executed_sql = sql_res.executed_sql
            tool_trace = AnalystToolTrace(
                execution_path="constrained_sql",
                tool_name="run_constrained_sql",
                arguments={"target_view": sql_plan.target_view},
                wrapped_functions=[
                    "quantour.intelligence.sql_validator.validate_sql_ast",
                    "quantour.intelligence.text_to_sql.run_constrained_sql",
                ],
            )
            rows = sql_res.rows
            columns = sql_res.columns
            sources = sql_res.sources
            diagnostics.extend(sql_res.diagnostics)
            methodology = (
                f"AST-validated, resource-bounded read-only DuckDB SQL query ({sql_plan.explanation})."
            )
            units = sorted({str(r.get("canonical_unit")) for r in rows if r.get("canonical_unit")})
            rep_periods = sorted({str(r.get("period_id")) for r in rows if r.get("period_id")})
            rep_scopes = sorted({str(r.get("reporting_scope")) for r in rows if r.get("reporting_scope")})
            scope_groups = sorted({str(r.get("scope_group")) for r in rows if r.get("scope_group")})
            if not rows:
                exec_status = "abstained"
                abstention_reason = "Constrained SQL query returned 0 matching rows in the validated dataset."
        else:
            try:
                tool_res: ToolExecutionResult = _execute_tool_for_intent(
                    chosen_intent, chosen_params, catalog, db=db
                )
            except ToolArgumentError as exc:
                diagnostics.append(
                    DiagnosticMessage(code=exc.code, severity="WARNING", message=str(exc))
                )
                return AnalystResponse(
                    status="abstained",
                    question=clean_q,
                    resolved_intent=chosen_intent,
                    interpretation=str(exc),
                    diagnostics=[d.to_dict() for d in diagnostics],
                    limitations=[str(exc)],
                    execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    dataset_version=catalog.dataset_version,
                    catalog_version=catalog.catalog_version,
                    llm_telemetry=_base_telemetry(fallback_used=True, tokens=llm_tokens_used),
                )

            tool_trace = AnalystToolTrace(
                execution_path="analytical_tool",
                tool_name=tool_res.tool_invocation.tool_name,
                arguments=tool_res.tool_invocation.arguments,
                wrapped_functions=tool_res.tool_invocation.wrapped_functions,
            )
            rows = tool_res.rows
            columns = tool_res.columns
            summary_metrics = tool_res.summary_metrics
            units = tool_res.units
            rep_periods = tool_res.periods
            rep_scopes = tool_res.reporting_scopes
            scope_groups = tool_res.scope_groups
            methodology = tool_res.methodology
            formula = tool_res.formula
            sources = tool_res.sources
            diagnostics.extend(tool_res.diagnostics)
            limitations.extend(tool_res.limitations)
            chart_dict = tool_res.chart
            abstention_reason = tool_res.abstention_reason
            if tool_res.status in {"insufficient_data", "incompatible_scope"}:
                exec_status = "abstained"
            elif tool_res.status == "partial":
                exec_status = "partial"
            else:
                exec_status = "answered"

        if NON_CAUSAL_DISCLAIMER not in limitations:
            limitations.append(NON_CAUSAL_DISCLAIMER)

        # 8. Answer Synthesis & Verification (with automatic deterministic fallback)
        det_interpretation = render_deterministic_interpretation(
            question=clean_q,
            intent=chosen_intent,
            status=exec_status,
            rows=rows,
            summary_metrics=summary_metrics,
            units=units,
            periods=rep_periods,
            scope_groups=scope_groups,
            limitations=limitations,
            abstention_reason=abstention_reason,
            catalog=catalog,
        )
        final_interpretation = det_interpretation
        verification_passed = True

        if allow_llm_synthesis and exec_status in {"answered", "partial"} and rows:
            can_llm_synth, synth_budget_diag = self._can_use_llm()
            if synth_budget_diag:
                diagnostics.append(synth_budget_diag)
                llm_fallback_used = True
            elif can_llm_synth:
                synth_sys = (
                    "You are Quantour's verified financial analyst. Write 2-3 concise sentences answering the user question "
                    "using ONLY exact numbers present in EXECUTION_ROWS and SUMMARY_METRICS below.\n"
                    "For company figures, name one company per sentence and use only its values.\n"
                    "NEVER invent numbers, extrapolate missing quarters, cite unexecuted source_ids, or assert unverified causal reasons.\n"
                    f"Methodology: {methodology}"
                )
                synth_user = (
                    f"Question: {clean_q}\n"
                    f"EXECUTION_ROWS: {rows[:20]}\n"
                    f"SUMMARY_METRICS: {summary_metrics}\n"
                    f"UNITS: {units} | SCOPES: {scope_groups} | SOURCE_IDS: {[s.source_id for s in sources[:12]]}"
                )
                try:
                    synth_res = self.llm_provider.generate_structured(
                        system_prompt=synth_sys,
                        user_prompt=synth_user,
                        response_model=LLMSynthesizedProse,
                    )
                    llm_tokens_used = (llm_tokens_used or 0) + (synth_res.usage.total_tokens or 0)
                    ver = verify_financial_prose(
                        synth_res.parsed.interpretation,
                        rows=rows,
                        summary_metrics=summary_metrics,
                        sources=sources,
                        cited_source_ids=synth_res.parsed.cited_source_ids,
                        company_aliases=catalog.company_aliases,
                        tool_company_id=tool_trace.arguments.get("company_id"),
                    )
                    diagnostics.extend(ver.diagnostics)
                    if ver.passed:
                        final_interpretation = synth_res.parsed.interpretation
                    else:
                        verification_passed = False
                        llm_fallback_used = True
                        final_interpretation = det_interpretation
                except (LLMRateLimitError, LLMTimeoutError, LLMError) as exc:
                    llm_fallback_used = True
                    diagnostics.append(
                        DiagnosticMessage(
                            code=exc.code,
                            severity="WARNING",
                            message=f"LLM synthesis unavailable ({exc.message}); rendered deterministic verified summary.",
                        )
                    )

        merged_sources = merge_source_refs(sources)
        chart_model = AnalystChartSpec.model_validate(chart_dict) if chart_dict else None

        return AnalystResponse(
            status=exec_status,
            question=clean_q,
            resolved_intent=chosen_intent,
            interpretation=final_interpretation,
            results=rows,
            columns=columns,
            row_count=len(rows),
            summary_metrics=summary_metrics,
            units=units,
            reporting_periods=rep_periods,
            reporting_scopes=rep_scopes,
            scope_groups=scope_groups,
            methodology=methodology,
            formula=formula,
            executed_sql=executed_sql,
            tool_invocation=tool_trace,
            sources=[s.to_dict() for s in merged_sources],
            diagnostics=[d.to_dict() for d in diagnostics],
            limitations=list(dict.fromkeys(limitations)),
            chart=chart_model,
            execution_ms=round((time.perf_counter() - started) * 1000.0, 2),
            dataset_version=catalog.dataset_version,
            catalog_version=catalog.catalog_version,
            llm_telemetry=_base_telemetry(
                fallback_used=llm_fallback_used,
                ver_ok=verification_passed,
                tokens=llm_tokens_used,
            ),
        )


__all__ = [
    "AnalystChartSpec",
    "AnalystLLMTelemetry",
    "AnalystOrchestrator",
    "AnalystResponse",
    "AnalystToolTrace",
    "AnswerStatusLabel",
    "ClarificationOption",
    "IntentLabel",
    "LLMIntentDecision",
    "LLMSynthesizedProse",
]
