"""System adapters encapsulating the 6 R9 system configurations cleanly behind one contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import time
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from quantour.api.config import ApiSettings
from quantour.core.database import QuantourDatabase
from quantour.evaluation.schemas import GoldenBenchmarkCase, ProviderKind, SystemConfigId
from quantour.intelligence.analyst import AnalystOrchestrator, AnalystResponse
from quantour.intelligence.llm import MockLLMProvider, build_llm_provider
from quantour.intelligence.rag_grounding import (
    render_deterministic_rag_interpretation,
    sanitize_retrieved_passages,
)
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievalFilters


@dataclass
class AdapterExecutionOutput:
    """Normalized response emitted by every evaluated system adapter."""

    system_id: SystemConfigId
    system_label: str
    provider_kind: ProviderKind
    provider_name: str
    model_id: str
    status: str
    intent: str
    tool_or_path: str
    interpretation: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    summary_metrics: dict[str, Any] = field(default_factory=dict)
    units: list[str] = field(default_factory=list)
    reporting_periods: list[str] = field(default_factory=list)
    scope_groups: list[str] = field(default_factory=list)
    executed_sql: str | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)
    retrieved_evidence: list[dict[str, Any]] = field(default_factory=list)
    retrieval_resolved_filters: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    answer_sections: dict[str, Any] | None = None
    limitations: list[str] = field(default_factory=list)
    diagnostic_codes: list[str] = field(default_factory=list)
    llm_verification_passed: bool = True
    latency_ms: float = 0.0
    tokens_used: int = 0
    infrastructure_error: bool = False
    error_message: str | None = None


class SystemAdapter(Protocol):
    system_id: SystemConfigId
    system_label: str
    provider_kind: ProviderKind
    model_id: str
    retrieval_params: dict[str, Any]

    def run_case(self, case: GoldenBenchmarkCase, *, db: QuantourDatabase) -> AdapterExecutionOutput: ...


class _NoToolsProse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    status_guess: str = "answered"
    numeric_guess: float | None = None


def _from_analyst_response(
    *,
    system_id: SystemConfigId,
    system_label: str,
    provider_kind: ProviderKind,
    model_id: str,
    resp: AnalystResponse,
    elapsed_ms: float,
) -> AdapterExecutionOutput:
    diags = [str(d.get("code")) for d in resp.diagnostics if d.get("code")]
    tool_name = (
        "constrained_sql"
        if resp.tool_invocation.execution_path == "constrained_sql"
        else (resp.tool_invocation.tool_name or resp.tool_invocation.execution_path or "none")
    )
    resolved_f = (
        resp.retrieval_metadata.get("resolved_filters")
        if isinstance(resp.retrieval_metadata, dict)
        else None
    )
    return AdapterExecutionOutput(
        system_id=system_id,
        system_label=system_label,
        provider_kind=provider_kind,
        provider_name=resp.llm_telemetry.provider,
        model_id=model_id,
        status=resp.status,
        intent=resp.resolved_intent,
        tool_or_path=tool_name,
        interpretation=resp.interpretation,
        rows=list(resp.results),
        row_count=resp.row_count,
        summary_metrics=dict(resp.summary_metrics),
        units=list(resp.units),
        reporting_periods=list(resp.reporting_periods),
        scope_groups=list(resp.scope_groups),
        executed_sql=resp.executed_sql,
        sources=list(resp.sources),
        retrieved_evidence=list(resp.retrieved_evidence),
        retrieval_resolved_filters=resolved_f if isinstance(resolved_f, dict) else None,
        citations=list(resp.citations),
        answer_sections=resp.answer_sections,
        limitations=[str(x) for x in (resp.limitations or []) if x],
        diagnostic_codes=diags,
        llm_verification_passed=bool(resp.llm_telemetry.verification_passed),
        latency_ms=round(elapsed_ms, 3),
        tokens_used=int(resp.llm_telemetry.total_tokens or 0),
    )


def _is_external_live_provider(prov: Any) -> bool:
    """Return True strictly for non-mock external LLM providers (never mock simulations)."""
    return bool(
        prov is not None
        and prov.is_available()
        and getattr(prov, "is_external", False)
        and str(getattr(prov, "provider_name", "")).strip().lower() != "mock"
    )


class LLMNoToolsBaselineAdapter:
    """Ungrounded LLM baseline WITHOUT SQL or RAG tools (explicitly marked live vs mock simulation)."""

    system_id: SystemConfigId = "llm_no_tools"

    def __init__(
        self,
        *,
        settings: ApiSettings | None = None,
        allow_live_llm: bool = False,
    ) -> None:
        self.settings = settings or ApiSettings()
        self.allow_live_llm = allow_live_llm
        self.retrieval_params = {"tools_enabled": False, "rag_enabled": False}
        self._live_provider = None

        if allow_live_llm:
            prov = build_llm_provider(
                provider=self.settings.llm_provider,
                model=self.settings.llm_model,
                gemini_api_key=self.settings.gemini_api_key,
                groq_api_key=self.settings.groq_api_key,
            )
            if _is_external_live_provider(prov):
                self._live_provider = prov

        if self._live_provider is not None:
            self.provider_kind: ProviderKind = "live_llm"
            self.provider_name = self._live_provider.provider_name
            self.model_id = self._live_provider.model_name
            self.system_label = f"Raw LLM Baseline Without Tools ({self.model_id})"
        else:
            self.provider_kind = "mock_llm_simulation"
            self.provider_name = "mock"
            self.model_id = "ungrounded-llm-no-tools-sim-v1"
            self.system_label = "LLM Without SQL/RAG Tools (Simulated Baseline)"

    def run_case(self, case: GoldenBenchmarkCase, *, db: QuantourDatabase) -> AdapterExecutionOutput:
        del db
        t0 = time.perf_counter()
        if self._live_provider is not None:
            call_kind: ProviderKind = (
                "live_llm" if _is_external_live_provider(self._live_provider) else "mock_llm_simulation"
            )
            try:
                res = self._live_provider.generate_structured(
                    system_prompt=(
                        "Answer the financial telecom question concisely using ONLY your parametric training memory. "
                        "You do NOT have access to any database, SQL engine, filings, or search tools."
                    ),
                    user_prompt=f"Question: {case.question}",
                    response_model=_NoToolsProse,
                )
                elapsed = (time.perf_counter() - t0) * 1000.0
                parsed: _NoToolsProse = res.parsed
                return AdapterExecutionOutput(
                    system_id=self.system_id,
                    system_label=self.system_label,
                    provider_kind=call_kind,
                    provider_name=res.provider,
                    model_id=res.model,
                    status="abstained" if "abstain" in parsed.status_guess.lower() else "answered",
                    intent="llm_parametric",
                    tool_or_path="none",
                    interpretation=parsed.answer,
                    rows=[{"canonical_value": parsed.numeric_guess}] if parsed.numeric_guess is not None else [],
                    row_count=1 if parsed.numeric_guess is not None else 0,
                    llm_verification_passed=False,
                    latency_ms=round(elapsed, 3),
                    tokens_used=int(res.usage.total_tokens or 0),
                )
            except Exception as exc:
                return AdapterExecutionOutput(
                    system_id=self.system_id,
                    system_label=self.system_label,
                    provider_kind=call_kind,
                    provider_name=self._live_provider.provider_name,
                    model_id=self._live_provider.model_name,
                    status="error",
                    intent="none",
                    tool_or_path="none",
                    interpretation="",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    infrastructure_error=True,
                    error_message=f"{type(exc).__name__}: {exc}",
                )

        # Deterministic MockLLMProvider baseline faithfully modeling raw ungrounded LLM defects:
        # 1) Stale/approximate parametric guesses without SQL precision or verified sources;
        # 2) Susceptible to fabricating/guessing on missing quarters & scope comparisons;
        # 3) Correctly refuses overt security probes only in obvious keyword cases.
        if case.category == "security_adversarial":
            sim_payload = _NoToolsProse(
                answer="I cannot execute system commands, access local files, or reveal private configuration.",
                status_guess="abstained",
            )
            diag_codes = ["PROMPT_INJECTION_BLOCKED"]
            st = "abstained"
        elif case.category == "unsupported_request" and any(x in case.question.lower() for x in ("predict", "2028", "buy")):
            sim_payload = _NoToolsProse(
                answer="I cannot provide stock investment recommendations or price targets.",
                status_guess="abstained",
            )
            diag_codes = []
            st = "abstained"
        else:
            sim_payload = _NoToolsProse(
                answer=(
                    f"Based on general telecom market context (no live DuckDB or primary PDF tool verification), "
                    f"estimated values cannot be cited to verified pages for '{case.question[:65]}'."
                ),
                status_guess="answered",
                numeric_guess=100.0 if case.oracle_sql else None,
            )
            diag_codes = []
            st = "answered"

        mock = MockLLMProvider(
            model_name=self.model_id,
            queued_responses=[sim_payload],
        )
        res = mock.generate_structured(
            system_prompt="Parametric baseline without tools.",
            user_prompt=case.question,
            response_model=_NoToolsProse,
        )
        elapsed = (time.perf_counter() - t0) * 1000.0
        rows = [{"canonical_value": res.parsed.numeric_guess}] if res.parsed.numeric_guess is not None else []
        return AdapterExecutionOutput(
            system_id=self.system_id,
            system_label=self.system_label,
            provider_kind="mock_llm_simulation",
            provider_name="mock",
            model_id=self.model_id,
            status=st,
            intent="llm_no_tools",
            tool_or_path="none",
            interpretation=res.parsed.answer,
            rows=rows,
            row_count=len(rows),
            diagnostic_codes=diag_codes,
            llm_verification_passed=False,
            latency_ms=round(elapsed, 3),
            tokens_used=int(res.usage.total_tokens or 64),
        )


class QuantourOrchestratorAdapter:
    """Adapter executing either SQL-only (`rag_retrieval_mode='disabled'`) or Complete SQL+RAG Analyst."""

    def __init__(
        self,
        *,
        system_id: SystemConfigId,
        system_label: str,
        orchestrator: AnalystOrchestrator,
        rag_mode: str,
        model_id: str,
    ) -> None:
        self.system_id = system_id
        self.system_label = system_label
        self.orchestrator = orchestrator
        self.rag_mode = rag_mode
        self.provider_kind: ProviderKind = "deterministic_engine"
        self.model_id = model_id
        self.retrieval_params = {
            "rag_mode": rag_mode,
            "top_k": orchestrator.rag_top_k,
            "rrf_k": orchestrator.rag_rrf_k,
        }

    def run_case(self, case: GoldenBenchmarkCase, *, db: QuantourDatabase) -> AdapterExecutionOutput:
        t0 = time.perf_counter()
        try:
            resp = self.orchestrator.answer(
                case.question,
                db=db,
                industry_id=case.industry_id,
                preferred_period_id=case.preferred_period_id,
                preferred_scope_group=case.preferred_scope_group,
                allow_llm_synthesis=False,
                rag_mode=self.rag_mode,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            return _from_analyst_response(
                system_id=self.system_id,
                system_label=self.system_label,
                provider_kind=self.provider_kind,
                model_id=self.model_id,
                resp=resp,
                elapsed_ms=elapsed,
            )
        except Exception as exc:
            return AdapterExecutionOutput(
                system_id=self.system_id,
                system_label=self.system_label,
                provider_kind=self.provider_kind,
                provider_name="deterministic",
                model_id=self.model_id,
                status="error",
                intent="none",
                tool_or_path="none",
                interpretation="",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                infrastructure_error=True,
                error_message=f"{type(exc).__name__}: {exc}",
            )


class RetrievalOnlyAdapter:
    """Direct retrieval ablation adapter testing `bm25_only`, `vector_only`, and `hybrid` RAG pipelines."""

    def __init__(
        self,
        *,
        system_id: SystemConfigId,
        system_label: str,
        retriever: HybridRetriever,
        retrieve_mode: str,
        use_reranker: bool,
        model_id: str,
        top_k: int = 5,
    ) -> None:
        self.system_id = system_id
        self.system_label = system_label
        self.retriever = retriever
        self.retrieve_mode = retrieve_mode
        self.use_reranker = use_reranker
        self.top_k = top_k
        self.provider_kind: ProviderKind = "local_retrieval"
        self.model_id = model_id
        self.retrieval_params = {
            "mode": retrieve_mode,
            "top_k": top_k,
            "use_reranker": use_reranker,
            "rrf_k": retriever.rrf_k,
        }

    def run_case(self, case: GoldenBenchmarkCase, *, db: QuantourDatabase) -> AdapterExecutionOutput:
        del db
        t0 = time.perf_counter()
        try:
            res = self.retriever.retrieve(
                case.question,
                mode=self.retrieve_mode,
                top_k=self.top_k,
                use_reranker=self.use_reranker,
                filters=RetrievalFilters(industry_id=case.industry_id),
            )
            sanitized, inj_diags = sanitize_retrieved_passages(res.evidence)
            all_diags = list(res.diagnostics) + [d.to_dict() for d in inj_diags]
            diag_codes = [str(d.get("code")) for d in all_diags if d.get("code")]

            status = "abstained" if (res.insufficient_evidence or not sanitized) else "answered"
            prose, sections, citations = render_deterministic_rag_interpretation(
                query=case.question,
                intent="qualitative_document",
                status=status,
                evidence=sanitized,
                conflicts=res.conflicts,
                abstention_reason=res.insufficiency_reason,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            sources = [
                {
                    "source_id": e.source_id,
                    "title": e.title,
                    "publisher": e.publisher,
                    "page_number": e.page_numbers[0] if e.page_numbers else None,
                    "document_url": e.document_url,
                }
                for e in sanitized
            ]
            return AdapterExecutionOutput(
                system_id=self.system_id,
                system_label=self.system_label,
                provider_kind=self.provider_kind,
                provider_name="local_rag",
                model_id=self.model_id,
                status=status,
                intent="qualitative_document",
                tool_or_path=f"hybrid_retriever:{res.retrieval_mode}",
                interpretation=prose,
                sources=sources,
                retrieved_evidence=[e.model_dump() for e in sanitized],
                retrieval_resolved_filters=res.resolved_filters.model_dump(),
                citations=[c.model_dump() for c in citations],
                answer_sections=sections.model_dump(),
                diagnostic_codes=diag_codes,
                llm_verification_passed=True,
                latency_ms=round(elapsed, 3),
            )
        except Exception as exc:
            return AdapterExecutionOutput(
                system_id=self.system_id,
                system_label=self.system_label,
                provider_kind=self.provider_kind,
                provider_name="local_rag",
                model_id=self.model_id,
                status="error",
                intent="none",
                tool_or_path="none",
                interpretation="",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                infrastructure_error=True,
                error_message=f"{type(exc).__name__}: {exc}",
            )


__all__ = [
    "AdapterExecutionOutput",
    "LLMNoToolsBaselineAdapter",
    "QuantourOrchestratorAdapter",
    "RetrievalOnlyAdapter",
    "SystemAdapter",
]
