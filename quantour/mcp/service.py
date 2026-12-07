"""Read-only Phase 10 MCP service orchestrating existing Quantour domain modules.

Every analytical metric, comparability check, growth series, insight, RAG lookup,
quality diagnostic, and deterministic report delegates directly to Quantour's
existing implementations with zero duplicated financial math and zero DB writes.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
import re
from typing import Any, Literal

import pandas as pd

from quantour.analytics.engine import (
    get_comparable_scopes,
    get_coverage_diagnostics,
    get_peer_benchmark_summary,
)
from quantour.analytics.quality_report import run_full_profile
from quantour.analytics.schemas import AnalyticsResult, DiagnosticMessage
from quantour.api.converters import (
    coverage_cells_from_df,
    observation_evidence_from_frames,
    source_provenance_from_df,
)
from quantour.api.utils import clean_int, clean_iso_datetime, clean_req_str
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    execute_readonly_sql,
    query_comparable_peer_groups,
    query_data_coverage_gaps,
    query_observation_audit,
    query_source_provenance,
)
from quantour.industries.banking.analytics import (
    analyze_asset_quality_trend,
    analyze_capital_adequacy,
    analyze_deposits_and_advances,
    analyze_funding_and_casa,
    analyze_nii_and_nim,
    analyze_profitability_and_efficiency,
    compute_banking_sector_context,
    summarize_banking_overview,
)
from quantour.industries.registry import get_adapter, list_supported_industries
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER
from quantour.intelligence.rag_grounding import sanitize_retrieved_passages
from quantour.intelligence.semantic_catalog import (
    BANKING_FORMULAS,
    TELECOM_FORMULAS,
    SemanticCatalog,
    build_semantic_catalog,
)
from quantour.intelligence.tools import (
    CapexIntensityArgs,
    CompareEntitiesArgs,
    DeterministicInsightsArgs,
    GrowthAnalyticsArgs,
    IndAs116ReconciliationArgs,
    LookupTimeseriesArgs,
    MarketShareHHIArgs,
    RevenueDecompositionArgs,
    ToolExecutionResult,
    run_capex_intensity,
    run_compare_entities,
    run_deterministic_insights,
    run_growth_analytics,
    run_indas116_reconciliation,
    run_lookup_metric_timeseries,
    run_market_share_and_hhi,
    run_revenue_decomposition,
)
from quantour.mcp.config import (
    QuantourMCPConfig,
    redact_sensitive_fields,
    validate_identifier,
)
from quantour.rag.document_processor import load_processed_documents
from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider
from quantour.rag.index_store import (
    IndexCompatibilityError,
    IndexIntegrityError,
    LoadedRAGIndex,
    compute_dataset_version,
    load_index,
)
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievalFilters
from quantour.reports.orchestrator import generate_research_report
from quantour.reports.renderer import render_report_markdown
from quantour.reports.schemas import ReportConfig, ReportType, ResearchDepth
from quantour.reports.templates import list_report_templates, validate_report_config

VerticalAnalysisType = Literal[
    "telecom_market_share_hhi",
    "telecom_revenue_decomposition",
    "telecom_indas116_reconciliation",
    "telecom_capex_intensity",
    "banking_overview",
    "banking_nii_nim",
    "banking_deposits_advances",
    "banking_funding_casa",
    "banking_asset_quality",
    "banking_profitability_efficiency",
    "banking_capital_adequacy",
    "banking_sector_context",
]


class InvalidVerticalPeriod(ValueError):
    """A request supplied incompatible date arguments for a vertical analysis."""


def _normalize_industry(industry_id: str) -> str:
    clean = validate_identifier(industry_id, field_name="industry_id").lower()
    supported = list_supported_industries()
    if clean not in supported:
        raise ValueError(f"Unsupported industry_id '{clean}'. Supported industries: {supported}.")
    return clean


def _normalize_id_list(values: list[str] | None, *, field_name: str) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    for item in values:
        clean = validate_identifier(item, field_name=field_name).lower()
        if clean not in out:
            out.append(clean)
    return out


def _clamp_limit(limit: int, *, maximum: int, field_name: str = "limit") -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > maximum:
        raise ValueError(f"{field_name} must be an integer between 1 and {maximum} (got {limit!r}).")
    return limit


def _serialize_source_refs(refs: list[Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for ref in refs:
        raw = ref.to_dict() if hasattr(ref, "to_dict") else (asdict(ref) if is_dataclass(ref) else dict(ref))
        items.append(raw)
    return redact_sensitive_fields(items)


def _filter_observation_audit_df(
    df: pd.DataFrame,
    *,
    source_id: str | None = None,
    company_id: str | None = None,
    period_id: str | None = None,
    metric_id: str | None = None,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
    validation_status: str | None = None,
) -> pd.DataFrame:
    """Filter an audit/observations DataFrame consistently across optional parameters."""
    if df.empty:
        return df
    out = df
    for col, wanted in (
        ("source_id", source_id),
        ("company_id", company_id),
        ("period_id", period_id),
        ("metric_id", metric_id),
        ("reporting_scope", reporting_scope),
        ("scope_group", scope_group),
        ("validation_status", validation_status),
    ):
        if wanted is not None and col in out.columns:
            out = out[out[col].astype(str) == wanted]
    return out


_ISSUE_PERIOD_RE = re.compile(r"\b(\d{4}-Q[1-4])\b")


def _matches_validation_issue(
    row: Any,
    *,
    catalog: SemanticCatalog,
    company_id: str | None = None,
    period_id: str | None = None,
    metric_id: str | None = None,
    reporting_scope: str | None = None,
    scope_group: str | None = None,
) -> bool:
    """Determine whether a validation_issues row matches the caller's entity/period/metric/scope filters."""
    if not any([company_id, period_id, metric_id, reporting_scope, scope_group]):
        return True

    ent = str(row.get("entity_ref") or "").strip()
    ent_low = ent.lower()
    raw_details = row.get("details_json")
    try:
        details = json.loads(str(raw_details)) if raw_details else {}
        if not isinstance(details, dict):
            details = {}
    except (TypeError, ValueError):
        details = {}

    known_companies = {c.company_id for c in catalog.companies}
    known_metrics = sorted({m.metric_id for m in catalog.metrics}, key=len, reverse=True)
    known_scopes = sorted(
        {rs for c in catalog.companies for rs in c.observed_reporting_scopes},
        key=len,
        reverse=True,
    )

    issue_co = details.get("company_id")
    if issue_co is not None:
        issue_co = str(issue_co).strip().lower()
    elif ent_low:
        first_tok = re.split(r"[_|]", ent_low, maxsplit=1)[0]
        if first_tok in known_companies:
            issue_co = first_tok

    issue_period = details.get("period_id")
    if issue_period is not None:
        issue_period = str(issue_period).strip()
    else:
        pm = _ISSUE_PERIOD_RE.search(ent)
        if pm:
            issue_period = pm.group(1)

    issue_metric = details.get("metric_id")
    if issue_metric is not None:
        issue_metric = str(issue_metric).strip().lower()
    elif ent_low in set(known_metrics):
        issue_metric = ent_low
    else:
        pipe_parts = ent_low.split("|")
        if len(pipe_parts) >= 3 and pipe_parts[2] in set(known_metrics):
            issue_metric = pipe_parts[2]
        else:
            for mid in known_metrics:
                if f"_{mid}_" in ent_low:
                    issue_metric = mid
                    break

    issue_scope = details.get("reporting_scope")
    if issue_scope is not None:
        issue_scope = str(issue_scope).strip().lower()
    else:
        pipe_parts = ent_low.split("|")
        if len(pipe_parts) >= 4 and pipe_parts[3] in set(known_scopes):
            issue_scope = pipe_parts[3]
        else:
            for rs in known_scopes:
                if ent_low.endswith(f"_{rs}") or f"_{rs}_" in ent_low:
                    issue_scope = rs
                    break

    raw_sgs = details.get("scope_groups")
    issue_sgs = (
        {str(s).strip().lower() for s in raw_sgs}
        if isinstance(raw_sgs, list)
        else set()
    )

    if company_id is not None and issue_co != company_id:
        return False
    if period_id is not None and issue_period != period_id:
        return False
    if metric_id is not None and issue_metric != metric_id:
        return False
    if reporting_scope is not None and issue_scope != reporting_scope:
        return False
    if scope_group is not None:
        sg_obj = next((sg for sg in catalog.scope_groups if sg.scope_group == scope_group), None)
        compat = set(sg_obj.compatible_scopes) if sg_obj else set()
        if not ((issue_scope and issue_scope in compat) or (scope_group in issue_sgs)):
            return False
    return True


def _extract_catalog_constraints(
    catalog: SemanticCatalog,
    *,
    metric_id: str | None = None,
    company_ids: list[str] | None = None,
    period_ids: list[str] | None = None,
    ordered_range: tuple[str | None, str | None] | None = None,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
) -> DiagnosticMessage | None:
    """Validate entities, metrics, periods, and scopes against an industry-scoped SemanticCatalog.

    Returns a DiagnosticMessage only when inputs are individually valid within the industry
    but incompatible with one another (e.g. a reporting_scope outside the selected scope_group).
    Raises ValueError immediately on unknown/cross-industry/out-of-coverage arguments.
    """
    if metric_id is not None:
        norm_m = validate_identifier(metric_id, field_name="metric_id").lower()
        if catalog.get_metric(norm_m) is None:
            raise ValueError(
                f"Metric '{norm_m}' does not exist in industry '{catalog.industries[0].industry_id if catalog.industries else 'selected'}'. "
                f"Available metrics: {[m.metric_id for m in catalog.metrics]}."
            )

    known_companies = {c.company_id for c in catalog.companies}
    if company_ids:
        for cid in company_ids:
            norm_c = validate_identifier(cid, field_name="company_id").lower()
            if norm_c not in known_companies:
                raise ValueError(
                    f"Company '{norm_c}' does not belong to industry '{catalog.industries[0].industry_id if catalog.industries else 'selected'}'. "
                    f"Valid companies: {sorted(known_companies)}."
                )

    known_periods = {p.period_id for p in catalog.reporting_periods}
    seq_map = {p.period_id: p.period_seq for p in catalog.reporting_periods}
    for pid in period_ids or []:
        clean_p = validate_identifier(pid, field_name="period_id")
        if clean_p not in known_periods:
            raise ValueError(
                f"Period '{clean_p}' is outside covered catalog periods: {sorted(known_periods, key=lambda p: seq_map[p])}."
            )
    if ordered_range is not None:
        start_p, end_p = ordered_range
        if start_p is not None and end_p is not None and seq_map[start_p] > seq_map[end_p]:
            raise ValueError(
                f"start_period_id '{start_p}' must not be after end_period_id '{end_p}'."
            )

    known_scope_groups = {sg.scope_group: sg for sg in catalog.scope_groups}
    norm_sg = None
    if scope_group is not None:
        norm_sg = validate_identifier(scope_group, field_name="scope_group").lower()
        if norm_sg not in known_scope_groups:
            raise ValueError(
                f"Unknown scope_group '{norm_sg}' for selected industry. Valid scope_groups: {sorted(known_scope_groups)}."
            )

    if reporting_scope is not None:
        norm_rs = validate_identifier(reporting_scope, field_name="reporting_scope").lower()
        observed_scopes = {rs for c in catalog.companies for rs in c.observed_reporting_scopes}
        compatible_all = {rs for sg in catalog.scope_groups for rs in sg.compatible_scopes}
        if norm_rs not in observed_scopes and norm_rs not in compatible_all:
            raise ValueError(
                f"Unknown reporting_scope '{norm_rs}' for selected industry. "
                f"Valid reporting_scopes: {sorted(observed_scopes | compatible_all)}."
            )
        if norm_sg is not None and norm_rs not in known_scope_groups[norm_sg].compatible_scopes:
            return DiagnosticMessage(
                code="INCOMPATIBLE_SCOPE",
                severity="ERROR",
                message=(
                    f"reporting_scope '{norm_rs}' is not compatible with scope_group '{norm_sg}' "
                    f"(allowed scopes: {known_scope_groups[norm_sg].compatible_scopes})."
                ),
            )
        if company_ids:
            matching_cos = [
                c.company_id
                for c in catalog.companies
                if c.company_id in company_ids and norm_rs in c.observed_reporting_scopes
            ]
            if not matching_cos:
                return DiagnosticMessage(
                    code="SCOPE_NOT_OBSERVED_FOR_COMPANIES",
                    severity="WARNING",
                    message=(
                        f"reporting_scope '{norm_rs}' has no observed rows for requested companies {company_ids}."
                    ),
                )
    return None


def _infer_scope_group_for_reporting_scope(
    catalog: SemanticCatalog,
    reporting_scope: str | None,
) -> str | None:
    if not reporting_scope:
        return None
    norm_rs = reporting_scope.strip().lower()
    matches = [sg.scope_group for sg in catalog.scope_groups if norm_rs in sg.compatible_scopes]
    return matches[0] if len(matches) == 1 else None


def _coverage_summary_dict(cov_res: AnalyticsResult) -> dict[str, Any]:
    val = cov_res.value if isinstance(cov_res.value, dict) else {}
    return redact_sensitive_fields(
        {
            "status": cov_res.status,
            "period": cov_res.period,
            "reporting_scope": cov_res.reporting_scope,
            "scope_group": cov_res.scope_group,
            "counts_by_status": val.get("counts_by_status", {}),
            "limitations": cov_res.limitations,
        }
    )


def _format_tool_execution(
    res: ToolExecutionResult,
    *,
    industry_id: str,
    limit: int,
    coverage_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    total_rows = len(res.rows)
    bounded_rows = res.rows[:limit]
    truncated = total_rows > limit
    diagnostics = [d.to_dict() for d in res.diagnostics]
    limitations = list(res.limitations)
    if truncated:
        limitations.append(f"Result truncated to {limit} of {total_rows} rows (bounded MCP response limit).")
    return redact_sensitive_fields(
        {
            "industry_id": industry_id,
            "status": res.status,
            "abstention_reason": res.abstention_reason,
            "total_rows": total_rows,
            "returned_rows": len(bounded_rows),
            "truncated": truncated,
            "columns": list(res.columns),
            "rows": bounded_rows,
            "summary_metrics": res.summary_metrics,
            "units": list(res.units),
            "periods": list(res.periods),
            "reporting_scopes": list(res.reporting_scopes),
            "scope_groups": list(res.scope_groups),
            "methodology": res.methodology,
            "formula": res.formula,
            "sources": _serialize_source_refs(res.sources),
            "diagnostics": diagnostics,
            "coverage_diagnostics": coverage_summary or {},
            "limitations": limitations,
        }
    )


class QuantourMCPService:
    """Stateless read-only service backing Quantour's Phase 10 MCP tools and resources."""

    def __init__(self, config: QuantourMCPConfig | None = None) -> None:
        self.config = config or QuantourMCPConfig()
        self._retriever_cache: tuple[tuple[Any, ...], HybridRetriever] | None = None

    def _resolve_retrieval_mode(self, requested_mode: str | None = None) -> tuple[str, str | None]:
        """Resolve effective retrieval mode while honoring strict server-level mode caps."""
        cfg_mode = self.config.rag_retrieval_mode
        req_mode = str(requested_mode or "auto").strip().lower()
        if cfg_mode == "disabled" or req_mode == "disabled":
            return "disabled", "RAG retrieval is disabled in configuration."
        if cfg_mode == "bm25_only":
            note = (
                "Server configured with --rag-mode bm25_only; skipping dense embeddings."
                if req_mode == "hybrid"
                else None
            )
            return "bm25_only", note
        if req_mode == "auto":
            return cfg_mode, None
        return req_mode, None

    def _get_retriever(
        self,
        ro_db: QuantourDatabase,
        *,
        retrieval_mode: str | None = None,
    ) -> tuple[HybridRetriever | None, str | None]:
        mode, note = self._resolve_retrieval_mode(retrieval_mode)
        if mode == "disabled":
            return None, note or "RAG retrieval is disabled in configuration."

        manifest_path = self.config.rag_index_dir / "manifest.json"
        if not manifest_path.exists():
            return None, (
                "RAG retrieval index manifest is not present; "
                "run `quantour build-rag-index` to generate local search artifacts."
            )

        manifest_stat = manifest_path.stat()
        cache_key = (
            str(self.config.rag_index_dir.resolve()),
            str(self.config.db_path.resolve()),
            compute_dataset_version(self.config.db_path, db=ro_db),
            manifest_stat.st_ino,
            manifest_stat.st_mtime_ns,
            mode,
            self.config.rag_embedding_backend,
            self.config.rag_embedding_model,
            self.config.rag_embedding_device,
        )
        if self._retriever_cache and self._retriever_cache[0] == cache_key:
            return self._retriever_cache[1], None

        expected_model = (
            "disabled"
            if mode == "bm25_only" or self.config.rag_embedding_backend == "disabled"
            else self.config.rag_embedding_model
        )
        try:
            loaded: LoadedRAGIndex = load_index(
                self.config.rag_index_dir,
                db_path=self.config.db_path,
                expected_embedding_model_id=expected_model,
                strict_compatibility=False,
                load_vectors=mode != "bm25_only",
            )
        except (IndexCompatibilityError, IndexIntegrityError) as exc:
            return None, str(exc)

        provider = None
        if loaded.vector_ready and mode != "bm25_only" and self.config.rag_embedding_backend != "disabled":
            try:
                candidate = build_embedding_provider(
                    EmbeddingConfig(
                        backend=self.config.rag_embedding_backend,
                        model_id=loaded.manifest.embedding_model_id,
                        model_version=loaded.manifest.embedding_model_version,
                        device=self.config.rag_embedding_device,
                    )
                )
                if candidate is not None and candidate.is_available():
                    provider = candidate
            except Exception:
                provider = None

        retriever = HybridRetriever(
            loaded,
            embedding_provider=provider,
            catalog=build_semantic_catalog(db=ro_db, db_path=self.config.db_path),
        )
        self._retriever_cache = (cache_key, retriever)
        return retriever, None

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------
    def get_catalog_resource(self, industry_id: str | None = None) -> dict[str, Any]:
        """Build read-only SemanticCatalog snapshot (overall summary or single industry)."""
        norm_ind = _normalize_industry(industry_id) if industry_id is not None else None
        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            if norm_ind is None:
                supported = list_supported_industries()
                industries = [i for i in catalog.industries if i.industry_id in supported]
                companies = [c for c in catalog.companies if c.industry_id in supported]
                metrics = [m for m in catalog.metrics if m.industry_id in supported]
                scope_groups = [sg for sg in catalog.scope_groups if (sg.industry_id or "") in supported]
            else:
                industries = catalog.industries
                companies = catalog.companies
                metrics = catalog.metrics
                scope_groups = catalog.scope_groups
        return redact_sensitive_fields(
            {
                "catalog_version": catalog.catalog_version,
                "dataset_version": catalog.dataset_version,
                "supported_industries": list_supported_industries(),
                "selected_industry_id": norm_ind,
                "industries": [i.model_dump() for i in industries],
                "companies": [c.model_dump() for c in companies],
                "reporting_periods": [p.model_dump() for p in catalog.reporting_periods],
                "metrics_count": len(metrics),
                "scope_groups": [sg.model_dump() for sg in scope_groups],
                "approved_views": [v.model_dump() for v in catalog.approved_views],
                "comparability_constraints": catalog.comparability_constraints,
                "provenance_requirements": catalog.provenance_requirements,
            }
        )

    def get_metrics_resource(self, industry_id: str) -> dict[str, Any]:
        """Expose authoritative metric definitions and validation bounds for an industry."""
        norm_ind = _normalize_industry(industry_id)
        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "catalog_version": catalog.catalog_version,
                "dataset_version": catalog.dataset_version,
                "metrics": [m.model_dump() for m in catalog.metrics],
                "formulas": catalog.formulas,
                "aggregation_rules": catalog.aggregation_rules,
            }
        )

    def get_methodology_resource(self, industry_id: str) -> dict[str, Any]:
        """Expose financial methodology, scope isolation rules, and comparability constraints."""
        norm_ind = _normalize_industry(industry_id)
        adapter = get_adapter(norm_ind)
        formulas = TELECOM_FORMULAS if norm_ind == "telecom" else BANKING_FORMULAS
        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
        notes = [
            "All analytical queries execute strictly against Quantour's read-only DuckDB analytical views.",
            "Metrics with aggregation_method in {'ratio', 'share_percent'} use percentage-point (pp) deltas and disallow peer summation.",
            "CAGR computations gate to >= 8 quarters (>= 2.0 years) cleanly to prevent annualizing noisy short spans.",
            "Out-of-coverage reporting periods fail closed rather than substituting adjacent quarters.",
            NON_CAUSAL_DISCLAIMER,
        ]
        if norm_ind == "telecom":
            notes.extend((
                "National market concentration uses trai_regulatory_wireless (mobile plus fixed wireless access). "
                "HHI requires at least 80% covered share and zero unresolved quarantines.",
                "Use trai_regulatory_mobile for national mobile-only subscribers or market_share. "
                "Use trai_regulatory_rural_wireless for rural wireless subscribers, rural market share, or rural_wireless_mix "
                "(rural subscribers divided by the operator's own national wireless base).",
            ))
        else:
            notes.extend((
                "RBI Scheduled Commercial Bank (SCB) deposit and credit share comparisons restrict to banking_standalone entities.",
                "For HDFC Bank's as-filed non-annualised return on average assets, query quarterly_roa in hdfc_standalone. "
                "Use roa for annualised peer comparisons and banking_consolidated for ICICI group balance sheet figures.",
            ))
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "primary_analytical_scope_group": adapter.get_primary_analytical_scope_group(),
                "formulas": formulas,
                "scope_groups": [sg.model_dump() for sg in catalog.scope_groups],
                "aggregation_rules": catalog.aggregation_rules,
                "comparability_constraints": catalog.comparability_constraints,
                "provenance_requirements": catalog.provenance_requirements,
                "methodology_notes": notes,
            }
        )

    # ------------------------------------------------------------------
    # Typed MCP Tools
    # ------------------------------------------------------------------
    def discover_industries_and_companies(self, industry_id: str | None = None) -> dict[str, Any]:
        """Discover registered industries, covered companies, reporting periods, and comparable scope groups."""
        norm_ind = _normalize_industry(industry_id) if industry_id is not None else None
        target_industries = [norm_ind] if norm_ind is not None else list_supported_industries()

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            companies_df = execute_readonly_sql(
                """
                SELECT company_id, industry_id, company_name, legal_entity_name, ticker,
                       exchange, parent_company, reporting_fiscal_start_month, default_reporting_scope
                FROM companies
                WHERE industry_id = ANY(?)
                ORDER BY industry_id, company_id
                """,
                [target_industries],
                db=ro_db,
            )
            cov_df = query_coverage_diagnostics_by_industry(ro_db, target_industries)
            comp_df = query_comparable_peer_groups(db=ro_db, industry_id=norm_ind)
            if not comp_df.empty:
                comp_df = comp_df[comp_df["industry_id"].isin(target_industries)]

        scope_rows = []
        if not comp_df.empty:
            for (ind, sg), group in comp_df.groupby(["industry_id", "scope_group"], sort=True):
                scope_rows.append(
                    {
                        "industry_id": str(ind),
                        "scope_group": str(sg),
                        "company_count": int(group["company_id"].nunique()),
                        "companies": sorted({str(c) for c in group["company_id"].tolist()}),
                        "metric_ids": sorted({str(metric) for metric in group["metric_id"]}),
                        "is_peer_comparable": bool(group["is_peer_comparable"].any()),
                    }
                )

        return redact_sensitive_fields(
            {
                "catalog_version": catalog.catalog_version,
                "dataset_version": catalog.dataset_version,
                "industries": [
                    i.model_dump() for i in catalog.industries if i.industry_id in target_industries
                ],
                "companies": companies_df.to_dict(orient="records"),
                "reporting_periods": [p.model_dump() for p in catalog.reporting_periods],
                "comparable_scope_groups": scope_rows,
                "coverage_diagnostics": cov_df,
                "methodology": (
                    "Industry and company catalog grounded strictly in registered Quantour industry adapters and read-only DuckDB dimensions."
                ),
            }
        )

    def get_metric_definitions(
        self,
        industry_id: str = "telecom",
        metric_id: str | None = None,
    ) -> dict[str, Any]:
        """Inspect canonical metric definitions, units, aggregation rules, and formulas for an industry."""
        norm_ind = _normalize_industry(industry_id)
        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            if metric_id is not None:
                _extract_catalog_constraints(catalog, metric_id=metric_id)
                norm_m = validate_identifier(metric_id, field_name="metric_id").lower()
                metrics = [m for m in catalog.metrics if m.metric_id == norm_m]
            else:
                metrics = list(catalog.metrics)
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "catalog_version": catalog.catalog_version,
                "dataset_version": catalog.dataset_version,
                "metric_count": len(metrics),
                "metrics": [m.model_dump() for m in metrics],
                "formulas": {
                    m.metric_id: m.formula for m in metrics if m.formula
                }
                or catalog.formulas,
                "aggregation_rules": catalog.aggregation_rules,
                "comparability_constraints": catalog.comparability_constraints,
            }
        )

    def query_historical_observations(
        self,
        industry_id: str,
        metric_id: str,
        company_ids: list[str] | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Fetch verified historical observations across compatible scopes and periods."""
        norm_ind = _normalize_industry(industry_id)
        bound = _clamp_limit(limit, maximum=self.config.max_result_rows)
        norm_companies = _normalize_id_list(company_ids, field_name="company_id")
        periods_check = [p for p in (start_period_id, end_period_id) if p is not None]

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            mismatch = _extract_catalog_constraints(
                catalog,
                metric_id=metric_id,
                company_ids=norm_companies,
                period_ids=periods_check,
                ordered_range=(start_period_id.strip() if start_period_id else None, end_period_id.strip() if end_period_id else None),
                scope_group=scope_group,
                reporting_scope=reporting_scope,
            )
            eff_sg = (
                scope_group.strip().lower()
                if scope_group
                else _infer_scope_group_for_reporting_scope(catalog, reporting_scope)
            )
            cov = get_coverage_diagnostics(
                industry_id=norm_ind,
                company_id=norm_companies or None,
                metric_id=metric_id.strip().lower(),
                reporting_scope=reporting_scope,
                scope_group=eff_sg,
                only_gaps=False,
                db=ro_db,
            )
            cov_dict = _coverage_summary_dict(cov)
            if mismatch is not None:
                return redact_sensitive_fields(
                    {
                        "industry_id": norm_ind,
                        "status": "incompatible_scope",
                        "abstention_reason": mismatch.message,
                        "total_rows": 0,
                        "returned_rows": 0,
                        "truncated": False,
                        "columns": [],
                        "rows": [],
                        "units": [],
                        "periods": [],
                        "reporting_scopes": [reporting_scope] if reporting_scope else [],
                        "scope_groups": [eff_sg] if eff_sg else [],
                        "methodology": "Stopped due to incompatible reporting scope/scope_group request.",
                        "formula": None,
                        "sources": [],
                        "diagnostics": [mismatch.to_dict()],
                        "coverage_diagnostics": cov_dict,
                        "limitations": [mismatch.message],
                    }
                )

            args = LookupTimeseriesArgs(
                metric_id=metric_id.strip().lower(),
                company_ids=norm_companies,
                scope_group=eff_sg,
                reporting_scope=reporting_scope.strip().lower() if reporting_scope else None,
                start_period_id=start_period_id.strip() if start_period_id else None,
                end_period_id=end_period_id.strip() if end_period_id else None,
            )
            res = run_lookup_metric_timeseries(args, catalog, db=ro_db)

        return _format_tool_execution(res, industry_id=norm_ind, limit=bound, coverage_summary=cov_dict)

    def analyze_financial_growth(
        self,
        industry_id: str,
        metric_id: str,
        company_ids: list[str] | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        include_cagr: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Compute QoQ, YoY, rolling trends, and CAGR (when span >= 8 quarters) via analytics engine."""
        norm_ind = _normalize_industry(industry_id)
        bound = _clamp_limit(limit, maximum=self.config.max_result_rows)
        norm_companies = _normalize_id_list(company_ids, field_name="company_id")
        periods_check = [p for p in (start_period_id, end_period_id) if p is not None]

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            mismatch = _extract_catalog_constraints(
                catalog,
                metric_id=metric_id,
                company_ids=norm_companies,
                period_ids=periods_check,
                ordered_range=(start_period_id.strip() if start_period_id else None, end_period_id.strip() if end_period_id else None),
                scope_group=scope_group,
                reporting_scope=reporting_scope,
            )
            eff_sg = (
                scope_group.strip().lower()
                if scope_group
                else _infer_scope_group_for_reporting_scope(catalog, reporting_scope)
            )
            cov = get_coverage_diagnostics(
                industry_id=norm_ind,
                company_id=norm_companies or None,
                metric_id=metric_id.strip().lower(),
                reporting_scope=reporting_scope,
                scope_group=eff_sg,
                only_gaps=False,
                db=ro_db,
            )
            cov_dict = _coverage_summary_dict(cov)
            if mismatch is not None:
                return redact_sensitive_fields(
                    {
                        "industry_id": norm_ind,
                        "status": "incompatible_scope",
                        "abstention_reason": mismatch.message,
                        "total_rows": 0,
                        "returned_rows": 0,
                        "truncated": False,
                        "columns": [],
                        "rows": [],
                        "summary_metrics": {},
                        "units": [],
                        "periods": [],
                        "reporting_scopes": [reporting_scope] if reporting_scope else [],
                        "scope_groups": [eff_sg] if eff_sg else [],
                        "methodology": "Stopped due to incompatible reporting scope/scope_group request.",
                        "formula": None,
                        "sources": [],
                        "diagnostics": [mismatch.to_dict()],
                        "coverage_diagnostics": cov_dict,
                        "limitations": [mismatch.message],
                    }
                )

            args = GrowthAnalyticsArgs(
                metric_id=metric_id.strip().lower(),
                company_ids=norm_companies,
                scope_group=eff_sg,
                reporting_scope=reporting_scope.strip().lower() if reporting_scope else None,
                start_period_id=start_period_id.strip() if start_period_id else None,
                end_period_id=end_period_id.strip() if end_period_id else None,
                include_cagr=bool(include_cagr),
            )
            res = run_growth_analytics(args, catalog, db=ro_db)

        return _format_tool_execution(res, industry_id=norm_ind, limit=bound, coverage_summary=cov_dict)

    def benchmark_competitors(
        self,
        industry_id: str,
        metric_id: str,
        period_id: str,
        company_ids: list[str] | None = None,
        scope_group: str | None = None,
        reporting_scope: str | None = None,
        compare_company_a: str | None = None,
        compare_company_b: str | None = None,
        higher_is_better: bool = True,
        tie_method: Literal["min", "dense", "average"] = "min",
    ) -> dict[str, Any]:
        """Compute cross-company peer ranking, peer aggregates, and optional head-to-head deltas."""
        norm_ind = _normalize_industry(industry_id)
        norm_metric = validate_identifier(metric_id, field_name="metric_id").lower()
        norm_period = validate_identifier(period_id, field_name="period_id")
        norm_companies = _normalize_id_list(company_ids, field_name="company_id")
        compare_pair: list[str] = []
        if (compare_company_a is None) ^ (compare_company_b is None):
            raise ValueError("Supply both compare_company_a and compare_company_b, or omit both.")
        if compare_company_a is not None and compare_company_b is not None:
            ca = validate_identifier(compare_company_a, field_name="compare_company_a").lower()
            cb = validate_identifier(compare_company_b, field_name="compare_company_b").lower()
            if ca == cb:
                raise ValueError(f"compare_company_a and compare_company_b must be distinct (got '{ca}').")
            compare_pair = [ca, cb]

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            all_check_cos = list(dict.fromkeys([*norm_companies, *compare_pair]))
            mismatch = _extract_catalog_constraints(
                catalog,
                metric_id=norm_metric,
                company_ids=all_check_cos,
                period_ids=[norm_period],
                scope_group=scope_group,
                reporting_scope=reporting_scope,
            )
            eff_scope_group = (
                scope_group.strip().lower()
                if scope_group
                else _infer_scope_group_for_reporting_scope(catalog, reporting_scope)
            )
            if eff_scope_group is None and reporting_scope is None:
                eff_scope_group = get_adapter(norm_ind).get_primary_analytical_scope_group()

            cov = get_coverage_diagnostics(
                industry_id=norm_ind,
                company_id=norm_companies or None,
                period_id=norm_period,
                metric_id=norm_metric,
                reporting_scope=reporting_scope,
                scope_group=eff_scope_group,
                only_gaps=False,
                db=ro_db,
            )
            cov_dict = _coverage_summary_dict(cov)

            if mismatch is not None:
                return redact_sensitive_fields(
                    {
                        "industry_id": norm_ind,
                        "metric_id": norm_metric,
                        "period_id": norm_period,
                        "status": "incompatible_scope",
                        "abstention_reason": mismatch.message,
                        "rankings": [],
                        "aggregate": {},
                        "pairwise_comparison": None,
                        "units": [],
                        "periods": [norm_period],
                        "reporting_scopes": [reporting_scope] if reporting_scope else [],
                        "scope_groups": [eff_scope_group] if eff_scope_group else [],
                        "methodology": "Comparability guard stopped peer benchmarking cleanly.",
                        "formula": None,
                        "sources": [],
                        "diagnostics": [mismatch.to_dict()],
                        "coverage_diagnostics": cov_dict,
                        "limitations": [mismatch.message],
                    }
                )

            bench = get_peer_benchmark_summary(
                metric_id=norm_metric,
                period_id=norm_period,
                scope_group=eff_scope_group,
                reporting_scope=reporting_scope.strip().lower() if reporting_scope else None,
                company_id=norm_companies or None,
                tie_method=tie_method,
                higher_is_better=higher_is_better,
                include_sum=False,
                industry_id=norm_ind,
                db=ro_db,
            )

            pairwise_payload = None
            if compare_pair:
                norm_rs = reporting_scope.strip().lower() if reporting_scope else None
                comp_scopes_map = {c.company_id: c.observed_reporting_scopes for c in catalog.companies}
                scope_covers_pair = norm_rs is None or all(
                    norm_rs in comp_scopes_map.get(cid, []) for cid in compare_pair
                )
                if not scope_covers_pair or bench.status != "ok" or eff_scope_group is None:
                    reason = (
                        f"reporting_scope '{norm_rs}' does not span both '{compare_pair[0]}' and '{compare_pair[1]}' for pairwise comparison."
                        if not scope_covers_pair
                        else (
                            f"Pairwise comparison withheld because benchmark slice ({eff_scope_group or norm_rs}) has status={bench.status!r}."
                        )
                    )
                    pairwise_payload = redact_sensitive_fields(
                        {
                            "industry_id": norm_ind,
                            "status": "incompatible_scope" if bench.status == "blocked" else "insufficient_data",
                            "abstention_reason": reason,
                            "total_rows": 0,
                            "returned_rows": 0,
                            "truncated": False,
                            "columns": [],
                            "rows": [],
                            "summary_metrics": {},
                            "units": [],
                            "periods": [norm_period],
                            "reporting_scopes": [norm_rs] if norm_rs else [],
                            "scope_groups": [eff_scope_group] if eff_scope_group else [],
                            "methodology": "Pairwise comparison strictly shares benchmark scope_group/reporting_scope guards.",
                            "formula": None,
                            "sources": [],
                            "diagnostics": [d.to_dict() for d in bench.diagnostics],
                            "coverage_diagnostics": cov_dict,
                            "limitations": [reason],
                        }
                    )
                else:
                    pair_res = run_compare_entities(
                        CompareEntitiesArgs(
                            company_a=compare_pair[0],
                            company_b=compare_pair[1],
                            metric_id=norm_metric,
                            period_id=norm_period,
                            scope_group=eff_scope_group,
                        ),
                        catalog,
                        db=ro_db,
                    )
                    pairwise_payload = _format_tool_execution(
                        pair_res, industry_id=norm_ind, limit=self.config.max_result_rows, coverage_summary=cov_dict
                    )

        bdict = bench.to_dict()
        val = bdict.get("value") if isinstance(bdict.get("value"), dict) else {}
        rankings = val.get("rankings", [])
        aggregate = val.get("aggregate", {})
        status = "incompatible_scope" if bench.status == "blocked" else bench.status
        abstention = None
        if status != "ok":
            diags = bdict.get("diagnostics", [])
            abstention = (
                diags[0].get("message")
                if diags and isinstance(diags[0], dict)
                else f"Peer benchmark {status} for {norm_metric} in {norm_period}."
            )

        reporting_scopes = sorted(
            {
                str(r.get("reporting_scope"))
                for r in rankings
                if r.get("reporting_scope")
            }
            | ({reporting_scope} if reporting_scope else set())
        )
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "metric_id": norm_metric,
                "period_id": norm_period,
                "status": status,
                "abstention_reason": abstention,
                "rankings": rankings,
                "aggregate": aggregate,
                "pairwise_comparison": pairwise_payload,
                "units": [bdict["unit"]] if bdict.get("unit") else [],
                "currency": bdict.get("currency"),
                "periods": [norm_period],
                "reporting_scopes": reporting_scopes,
                "scope_groups": [bdict["scope_group"]] if bdict.get("scope_group") else [],
                "methodology": "Phase 3 peer ranking + comparable peer aggregate (weighted/unweighted mean/median; ratio/stock sums blocked).",
                "formula": bdict.get("formula"),
                "sources": bdict.get("sources", []),
                "diagnostics": bdict.get("diagnostics", []),
                "coverage_diagnostics": cov_dict,
                "limitations": bdict.get("limitations", []),
            }
        )

    def analyze_industry_vertical(
        self,
        industry_id: Literal["telecom", "banking"],
        analysis_type: VerticalAnalysisType,
        period_id: str | None = None,
        company_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        start_period_id: str | None = None,
        end_period_id: str | None = None,
        min_covered_share: float = 80.0,
    ) -> dict[str, Any]:
        """Run specialized Telecom or Banking domain analytics without cross-industry bleed."""
        norm_ind = _normalize_industry(industry_id)
        if analysis_type.startswith("telecom_") and norm_ind != "telecom":
            raise ValueError(f"analysis_type '{analysis_type}' is only valid for industry_id='telecom'.")
        if analysis_type.startswith("banking_") and norm_ind != "banking":
            raise ValueError(f"analysis_type '{analysis_type}' is only valid for industry_id='banking'.")

        norm_co = validate_identifier(company_id, field_name="company_id").lower() if company_id else None
        period_id = validate_identifier(period_id, field_name="period_id") if period_id is not None else None
        start_period_id = (
            validate_identifier(start_period_id, field_name="start_period_id") if start_period_id is not None else None
        )
        end_period_id = (
            validate_identifier(end_period_id, field_name="end_period_id") if end_period_id is not None else None
        )
        is_decomposition = analysis_type == "telecom_revenue_decomposition"
        if not is_decomposition and (start_period_id is not None or end_period_id is not None):
            if start_period_id is None or start_period_id != end_period_id:
                raise InvalidVerticalPeriod(
                    f"{analysis_type} accepts one quarter. Supply period_id or matching start and end periods."
                )
            if period_id is not None and period_id != start_period_id:
                raise InvalidVerticalPeriod("period_id must match start_period_id and end_period_id when supplied together.")
            period_id = start_period_id
        if is_decomposition and period_id is not None and period_id != end_period_id:
            raise InvalidVerticalPeriod("For telecom_revenue_decomposition, period_id must match end_period_id when supplied.")
        periods_check = [p for p in (period_id, start_period_id, end_period_id) if p is not None]

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            mismatch = _extract_catalog_constraints(
                catalog,
                company_ids=[norm_co] if norm_co else None,
                period_ids=periods_check,
                ordered_range=(start_period_id, end_period_id) if is_decomposition else None,
                scope_group=scope_group,
                reporting_scope=reporting_scope,
            )
            cov = get_coverage_diagnostics(
                industry_id=norm_ind,
                company_id=norm_co,
                period_id=period_id,
                reporting_scope=reporting_scope,
                scope_group=scope_group,
                only_gaps=False,
                db=ro_db,
            )
            cov_dict = _coverage_summary_dict(cov)
            if mismatch is not None:
                return redact_sensitive_fields(
                    {
                        "industry_id": norm_ind,
                        "analysis_type": analysis_type,
                        "status": "incompatible_scope",
                        "abstention_reason": mismatch.message,
                        "coverage_diagnostics": cov_dict,
                        "diagnostics": [mismatch.to_dict()],
                        "limitations": [mismatch.message],
                    }
                )

            if norm_ind == "telecom":
                if analysis_type == "telecom_market_share_hhi":
                    res = run_market_share_and_hhi(
                        MarketShareHHIArgs(period_id=period_id, min_covered_share=min_covered_share),
                        catalog,
                        db=ro_db,
                    )
                elif is_decomposition:
                    if not (norm_co and reporting_scope and start_period_id and end_period_id):
                        raise ValueError(
                            "telecom_revenue_decomposition requires company_id, reporting_scope, start_period_id, and end_period_id."
                        )
                    res = run_revenue_decomposition(
                        RevenueDecompositionArgs(
                            company_id=norm_co,
                            reporting_scope=reporting_scope.strip().lower(),
                            start_period_id=start_period_id,
                            end_period_id=end_period_id,
                            scope_group=scope_group.strip().lower() if scope_group else None,
                        ),
                        catalog,
                        db=ro_db,
                    )
                elif analysis_type == "telecom_indas116_reconciliation":
                    res = run_indas116_reconciliation(
                        IndAs116ReconciliationArgs(company_id=norm_co or "vi", period_id=period_id),
                        catalog,
                        db=ro_db,
                    )
                else:
                    res = run_capex_intensity(
                        CapexIntensityArgs(
                            company_ids=[norm_co] if norm_co else [],
                            period_id=period_id,
                            scope_group=scope_group.strip().lower() if scope_group else "india_operator_reported",
                        ),
                        catalog,
                        db=ro_db,
                    )
                payload = _format_tool_execution(
                    res, industry_id="telecom", limit=self.config.max_result_rows, coverage_summary=cov_dict
                )
                payload["analysis_type"] = analysis_type
                return payload

            norm_rs = reporting_scope.strip().lower() if reporting_scope else None
            eff_sg = (
                scope_group.strip().lower()
                if scope_group
                else (_infer_scope_group_for_reporting_scope(catalog, norm_rs) or "banking_standalone")
            )
            eff_co = norm_co
            if eff_co is None and norm_rs is not None:
                matching_cos = [
                    c.company_id for c in catalog.companies if norm_rs in c.observed_reporting_scopes
                ]
                if len(matching_cos) == 1:
                    eff_co = matching_cos[0]

            banking_dispatch = {
                "banking_overview": lambda: summarize_banking_overview(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, db=ro_db
                ),
                "banking_nii_nim": lambda: analyze_nii_and_nim(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_deposits_advances": lambda: analyze_deposits_and_advances(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_funding_casa": lambda: analyze_funding_and_casa(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_asset_quality": lambda: analyze_asset_quality_trend(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_profitability_efficiency": lambda: analyze_profitability_and_efficiency(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_capital_adequacy": lambda: analyze_capital_adequacy(
                    period_id=period_id, scope_group=eff_sg, company_id=eff_co, raise_on_incompatible=False, db=ro_db
                ),
                "banking_sector_context": lambda: compute_banking_sector_context(
                    period_id=period_id, scope_group=eff_sg, db=ro_db
                ),
            }
            raw_result = banking_dispatch[analysis_type]()
            diags = raw_result.get("diagnostics", [])
            raw_status = raw_result.get("status", "ok")
            status = "incompatible_scope" if raw_status == "blocked" else raw_status
            abstention = (
                diags[0].get("message")
                if status != "ok" and diags and isinstance(diags[0], dict)
                else None
            )
            return redact_sensitive_fields(
                {
                    "industry_id": "banking",
                    "analysis_type": analysis_type,
                    "status": status,
                    "abstention_reason": abstention,
                    "reporting_scopes": [norm_rs] if norm_rs else [],
                    "scope_groups": [eff_sg],
                    "periods": [period_id] if period_id else [p.period_id for p in catalog.reporting_periods],
                    "data": raw_result,
                    "methodology": (
                        "Banking pillar computations delegated strictly to quantour.industries.banking.analytics (Indian GAAP / Basel III / RBI SCB)."
                    ),
                    "coverage_diagnostics": cov_dict,
                }
            )

    def get_research_insights(
        self,
        industry_id: str = "telecom",
        company_id: str | None = None,
        metric_id: str | None = None,
        period_id: str | None = None,
        category: str | None = None,
        scope_group: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Return deterministic, zero-LLM insights with units, sources, and non-causal disclaimers."""
        norm_ind = _normalize_industry(industry_id)
        bound = _clamp_limit(limit, maximum=50)
        norm_co = validate_identifier(company_id, field_name="company_id").lower() if company_id else None
        norm_m = validate_identifier(metric_id, field_name="metric_id").lower() if metric_id else None

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            _extract_catalog_constraints(
                catalog,
                metric_id=norm_m,
                company_ids=[norm_co] if norm_co else None,
                period_ids=[period_id] if period_id else None,
                scope_group=scope_group,
            )
            cov = get_coverage_diagnostics(industry_id=norm_ind, db=ro_db)
            res = run_deterministic_insights(
                DeterministicInsightsArgs(
                    company_id=norm_co,
                    metric_id=norm_m,
                    period_id=period_id,
                    category=category.strip().lower() if category else None,
                    industry_id=norm_ind,
                ),
                catalog,
                db=ro_db,
            )
            if scope_group:
                norm_sg = scope_group.strip().lower()
                filtered_rows = [
                    r for r in res.rows if norm_sg in (r.get("scope_group") or "") or not r.get("scope_group")
                ]
                res.rows = filtered_rows
                if not filtered_rows and res.status == "ok":
                    res.status = "insufficient_data"
                    res.abstention_reason = f"No deterministic insights matched scope_group '{norm_sg}'."
        payload = _format_tool_execution(
            res,
            industry_id=norm_ind,
            limit=bound,
            coverage_summary=_coverage_summary_dict(cov),
        )
        payload["non_causal_disclaimer"] = NON_CAUSAL_DISCLAIMER
        return payload

    def search_financial_documents(
        self,
        query: str,
        industry_id: str = "telecom",
        company_ids: list[str] | None = None,
        period_ids: list[str] | None = None,
        reporting_scopes: list[str] | None = None,
        document_types: list[str] | None = None,
        source_ids: list[str] | None = None,
        retrieval_mode: Literal["auto", "hybrid", "bm25_only"] = "auto",
        top_k: int = 6,
        exclude_disclaimers: bool = True,
        exclude_ocr_noisy: bool = False,
        only_management_commentary: bool = False,
    ) -> dict[str, Any]:
        """Search verified industry filings, presentations, and regulatory documents cleanly."""
        norm_ind = _normalize_industry(industry_id)
        cleaned_query = str(query or "").strip()
        if not cleaned_query or len(cleaned_query) > 500:
            raise ValueError("query must be a non-empty string up to 500 characters.")
        k = _clamp_limit(top_k, maximum=self.config.max_passages, field_name="top_k")
        norm_cos = _normalize_id_list(company_ids, field_name="company_id")
        norm_periods = [validate_identifier(p, field_name="period_id") for p in (period_ids or [])]
        norm_sources = [validate_identifier(s, field_name="source_id") for s in (source_ids or [])]

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            _extract_catalog_constraints(
                catalog,
                company_ids=norm_cos,
                period_ids=norm_periods,
            )
            if norm_sources:
                src_df = query_source_provenance(db=ro_db, industry_id=norm_ind)
                valid_sources = set(src_df["source_id"].astype(str).tolist()) if not src_df.empty else set()
                for sid in norm_sources:
                    if sid not in valid_sources:
                        raise ValueError(
                            f"source_id '{sid}' does not belong to industry '{norm_ind}'."
                        )

            eff_mode, mode_note = self._resolve_retrieval_mode(retrieval_mode)
            retriever, err = self._get_retriever(ro_db, retrieval_mode=eff_mode)
            if retriever is None:
                return redact_sensitive_fields(
                    {
                        "industry_id": norm_ind,
                        "query": cleaned_query,
                        "status": "insufficient_data",
                        "insufficient_evidence": True,
                        "insufficiency_reason": err or "RAG retrieval index unavailable.",
                        "retrieval_mode": "disabled" if eff_mode == "disabled" else "insufficient",
                        "passages": [],
                        "conflicts": [],
                        "sources": [],
                        "diagnostics": [{"code": "RAG_UNAVAILABLE", "severity": "WARNING", "message": err or "Unavailable"}],
                        "methodology": "Hybrid BM25 + FAISS RRF retrieval over industry-partitioned filings with injection sanitization.",
                    }
                )

            filters = RetrievalFilters(
                industry_id=norm_ind,
                company_ids=norm_cos,
                period_ids=norm_periods,
                reporting_scopes=[s.strip().lower() for s in (reporting_scopes or []) if s.strip()],
                document_types=[d.strip().lower() for d in (document_types or []) if d.strip()],
                source_ids=norm_sources,
                exclude_disclaimers=exclude_disclaimers,
                exclude_ocr_noisy=exclude_ocr_noisy,
                only_management_commentary=only_management_commentary,
            )
            res = retriever.retrieve(
                cleaned_query,
                filters=filters,
                mode=eff_mode,
                top_k=k,
                use_reranker=False,
            )
            sanitized_ev, inj_diags = sanitize_retrieved_passages(res.evidence)
            insufficient = bool(res.insufficient_evidence or not sanitized_ev)
            reason = res.insufficiency_reason or (
                "All matching passages were held back by prompt-injection defense."
                if res.evidence and not sanitized_ev
                else None
            )
            mode_diags = (
                [{"code": "RAG_SERVER_MODE_POLICY", "severity": "INFO", "message": mode_note}]
                if mode_note
                else []
            )
            try:
                pdocs = load_processed_documents(self.config.rag_processed_dir, industry_id=norm_ind)
            except FileNotFoundError:
                pdocs = []
            indexed_chunks = sum(
                1
                for ch in retriever.index.chunks
                if getattr(ch, "industry_id", None) == norm_ind
            )
            doc_summary = {
                "processed_docs_for_industry": len(pdocs),
                "indexed_chunks_for_industry": indexed_chunks,
            }

        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "query": res.query,
                "normalized_query": res.normalized_query,
                "status": "insufficient_data" if insufficient else "ok",
                "insufficient_evidence": insufficient,
                "insufficiency_reason": reason,
                "retrieval_mode": res.retrieval_mode,
                "fallback_reason": res.fallback_reason,
                "index_version": res.index_version,
                "dataset_version": res.dataset_version,
                "total_candidates_after_filter": res.total_candidates_after_filter,
                "duplicates_removed": res.duplicates_removed,
                "returned_passages": len(sanitized_ev),
                "passages": [e.model_dump() for e in sanitized_ev],
                "conflicts": [c.model_dump() for c in res.conflicts],
                "diagnostics": list(res.diagnostics) + mode_diags + [d.to_dict() for d in inj_diags],
                "coverage_diagnostics": doc_summary,
                "methodology": (
                    "Industry-isolated BM25 + FAISS RRF retrieval with SHA-256 manifest verification and prompt-injection quarantine."
                ),
            }
        )

    def inspect_source_evidence(
        self,
        industry_id: str | None = None,
        observation_id: str | None = None,
        source_id: str | None = None,
        company_id: str | None = None,
        period_id: str | None = None,
        metric_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        validation_status: Literal["valid", "quarantined", "missing", "pending"] | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Inspect observation-level audit lineage and verified source provenance read-only."""
        bound = _clamp_limit(limit, maximum=self.config.max_result_rows)
        norm_ind = _normalize_industry(industry_id) if industry_id is not None else None
        clean_obs = validate_identifier(observation_id, field_name="observation_id") if observation_id else None
        clean_src = validate_identifier(source_id, field_name="source_id") if source_id else None
        norm_co = validate_identifier(company_id, field_name="company_id").lower() if company_id else None
        norm_m = validate_identifier(metric_id, field_name="metric_id").lower() if metric_id else None

        if not any([norm_ind, clean_obs, clean_src, norm_co, period_id, norm_m]):
            raise ValueError(
                "Supply at least one filter (industry_id, observation_id, source_id, company_id, period_id, or metric_id)."
            )

        with self.config.open_ro_db() as ro_db:
            if norm_ind is not None:
                catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
                _extract_catalog_constraints(
                    catalog,
                    metric_id=norm_m,
                    company_ids=[norm_co] if norm_co else None,
                    period_ids=[period_id] if period_id else None,
                    scope_group=scope_group,
                    reporting_scope=reporting_scope,
                )

            norm_rs = reporting_scope.strip().lower() if reporting_scope else None
            norm_sg = scope_group.strip().lower() if scope_group else None
            if clean_obs is not None:
                raw_df = execute_readonly_sql(
                    "SELECT * FROM v_observation_audit WHERE observation_id = ?",
                    [clean_obs],
                    db=ro_db,
                )
                if raw_df.empty:
                    return redact_sensitive_fields(
                        {
                            "industry_id": norm_ind,
                            "status": "insufficient_data",
                            "abstention_reason": f"Observation '{clean_obs}' was not found.",
                            "total_observations": 0,
                            "returned_observations": 0,
                            "truncated": False,
                            "observations": [],
                            "sources": [],
                        }
                    )
                actual_ind = str(raw_df["industry_id"].iloc[0])
                if norm_ind is not None and actual_ind != norm_ind:
                    raise ValueError(
                        f"Observation '{clean_obs}' belongs to industry '{actual_ind}', not '{norm_ind}'."
                    )
                audit_df = _filter_observation_audit_df(
                    raw_df,
                    source_id=clean_src,
                    company_id=norm_co,
                    period_id=period_id,
                    metric_id=norm_m,
                    reporting_scope=norm_rs,
                    scope_group=norm_sg,
                    validation_status=validation_status,
                )
                sid = str(raw_df["source_id"].iloc[0])
                prov_df = query_source_provenance(db=ro_db, source_id=sid)
                resolved_ind = actual_ind
            elif clean_src is not None:
                prov_df = query_source_provenance(db=ro_db, source_id=clean_src)
                if prov_df.empty:
                    return redact_sensitive_fields(
                        {
                            "industry_id": norm_ind,
                            "status": "insufficient_data",
                            "abstention_reason": f"Source '{clean_src}' was not found.",
                            "total_observations": 0,
                            "returned_observations": 0,
                            "truncated": False,
                            "observations": [],
                            "sources": [],
                        }
                    )
                actual_ind = str(prov_df["industry_id"].iloc[0])
                if norm_ind is not None and actual_ind != norm_ind:
                    raise ValueError(
                        f"Source '{clean_src}' belongs to industry '{actual_ind}', not '{norm_ind}'."
                    )
                raw_df = execute_readonly_sql(
                    """
                    SELECT * FROM v_observation_audit
                    WHERE source_id = ?
                    ORDER BY company_id, metric_id, reporting_scope, period_id, observation_id
                    """,
                    [clean_src],
                    db=ro_db,
                )
                audit_df = _filter_observation_audit_df(
                    raw_df,
                    company_id=norm_co,
                    period_id=period_id,
                    metric_id=norm_m,
                    reporting_scope=norm_rs,
                    scope_group=norm_sg,
                    validation_status=validation_status,
                )
                resolved_ind = actual_ind
            else:
                audit_df = query_observation_audit(
                    db=ro_db,
                    industry_id=norm_ind,
                    company_id=norm_co,
                    period_id=period_id,
                    metric_id=norm_m,
                    reporting_scope=norm_rs,
                    scope_group=norm_sg,
                    validation_status=validation_status,
                )
                prov_df = query_source_provenance(
                    db=ro_db,
                    industry_id=norm_ind,
                    company_id=norm_co,
                    period_id=period_id,
                )
                resolved_ind = norm_ind

        obs_models = observation_evidence_from_frames(audit_df, prov_df)
        total_obs = len(obs_models)
        bounded_obs = obs_models[:bound]
        referenced_sids = {o.source_id for o in bounded_obs}
        src_models = [s for s in source_provenance_from_df(prov_df) if s.source_id in referenced_sids]

        return redact_sensitive_fields(
            {
                "industry_id": resolved_ind,
                "status": "ok" if bounded_obs else "insufficient_data",
                "abstention_reason": None if bounded_obs else "No observation evidence rows matched the requested filters.",
                "total_observations": total_obs,
                "returned_observations": len(bounded_obs),
                "truncated": total_obs > bound,
                "observations": [o.model_dump() for o in bounded_obs],
                "sources": [s.model_dump() for s in src_models],
                "methodology": "Read-only evidence inspection preserving units, scopes, SHA-256 checksums, and nullable confidence/page metadata.",
            }
        )

    def get_data_quality_diagnostics(
        self,
        industry_id: str = "telecom",
        company_id: str | None = None,
        period_id: str | None = None,
        metric_id: str | None = None,
        reporting_scope: str | None = None,
        scope_group: str | None = None,
        only_gaps: bool = False,
        include_quarantined_records: bool = True,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Run read-only completeness, quarantine, scope comparability, and validation checks."""
        norm_ind = _normalize_industry(industry_id)
        bound = _clamp_limit(limit, maximum=self.config.max_result_rows)
        norm_co = validate_identifier(company_id, field_name="company_id").lower() if company_id else None
        norm_m = validate_identifier(metric_id, field_name="metric_id").lower() if metric_id else None

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            _extract_catalog_constraints(
                catalog,
                metric_id=norm_m,
                company_ids=[norm_co] if norm_co else None,
                period_ids=[period_id] if period_id else None,
                scope_group=scope_group,
                reporting_scope=reporting_scope,
            )
            norm_rs = reporting_scope.strip().lower() if reporting_scope else None
            eff_sg = (
                scope_group.strip().lower()
                if scope_group
                else _infer_scope_group_for_reporting_scope(catalog, norm_rs)
            )
            obs_df = execute_readonly_sql(
                "SELECT * FROM observations WHERE industry_id = ? ORDER BY observation_id",
                [norm_ind],
                db=ro_db,
            )
            obs_df = _filter_observation_audit_df(
                obs_df,
                company_id=norm_co,
                period_id=period_id,
                metric_id=norm_m,
                reporting_scope=norm_rs,
                scope_group=eff_sg,
            )
            sources_df = execute_readonly_sql(
                "SELECT * FROM sources WHERE industry_id = ? ORDER BY source_id",
                [norm_ind],
                db=ro_db,
            )
            if not obs_df.empty and "source_id" in obs_df.columns:
                active_sids = set(obs_df["source_id"].astype(str).tolist())
                sources_df = sources_df[sources_df["source_id"].astype(str).isin(active_sids)]
            elif any([norm_co, period_id, norm_m, norm_rs, eff_sg]):
                sources_df = sources_df.iloc[0:0]

            profile = run_full_profile(
                obs_df,
                sources_df,
                companies=[norm_co] if norm_co else [c.company_id for c in catalog.companies],
                periods=[period_id] if period_id else [p.period_id for p in catalog.reporting_periods],
                metrics=[norm_m] if norm_m else [m.metric_id for m in catalog.metrics],
            )
            full_cov = get_coverage_diagnostics(
                industry_id=norm_ind,
                company_id=norm_co,
                period_id=period_id,
                metric_id=norm_m,
                reporting_scope=norm_rs,
                scope_group=eff_sg,
                only_gaps=False,
                db=ro_db,
            )
            gaps_df = query_data_coverage_gaps(
                db=ro_db,
                industry_id=norm_ind,
                company_id=norm_co,
                period_id=period_id,
                metric_id=norm_m,
                reporting_scope=norm_rs,
                scope_group=eff_sg,
                only_gaps=only_gaps,
            )
            coverage_cells = [c.model_dump() for c in coverage_cells_from_df(gaps_df)[:bound]]

            prov_df = query_source_provenance(db=ro_db, industry_id=norm_ind)
            quarantined_items: list[dict[str, Any]] = []
            missing_items: list[dict[str, Any]] = []
            if include_quarantined_records:
                q_df = query_observation_audit(
                    db=ro_db,
                    industry_id=norm_ind,
                    company_id=norm_co,
                    period_id=period_id,
                    metric_id=norm_m,
                    reporting_scope=norm_rs,
                    scope_group=eff_sg,
                    validation_status="quarantined",
                )
                m_df = query_observation_audit(
                    db=ro_db,
                    industry_id=norm_ind,
                    company_id=norm_co,
                    period_id=period_id,
                    metric_id=norm_m,
                    reporting_scope=norm_rs,
                    scope_group=eff_sg,
                    validation_status="missing",
                )
                quarantined_items = [
                    o.model_dump() for o in observation_evidence_from_frames(q_df, prov_df)[:bound]
                ]
                missing_items = [
                    o.model_dump() for o in observation_evidence_from_frames(m_df, prov_df)[:bound]
                ]

            issues_df = execute_readonly_sql(
                """
                SELECT issue_seq, run_timestamp, rule_id, severity, category, entity_ref, message, details_json
                FROM validation_issues
                WHERE industry_id = ?
                ORDER BY issue_seq ASC
                """,
                [norm_ind],
                db=ro_db,
            )
            comparable = get_comparable_scopes(
                industry_id=norm_ind,
                scope_group=eff_sg,
                reporting_scope=norm_rs,
                company_id=norm_co,
                metric_id=norm_m,
                db=ro_db,
            )

        issues = [
            {
                "issue_seq": clean_int(row.get("issue_seq")) or 0,
                "run_timestamp": clean_iso_datetime(row.get("run_timestamp")),
                "rule_id": clean_req_str(row.get("rule_id")),
                "severity": clean_req_str(row.get("severity")),
                "category": clean_req_str(row.get("category")),
                "entity_ref": clean_req_str(row.get("entity_ref")),
                "message": clean_req_str(row.get("message")),
            }
            for _, row in issues_df.iterrows()
            if _matches_validation_issue(
                row,
                catalog=catalog,
                company_id=norm_co,
                period_id=period_id,
                metric_id=norm_m,
                reporting_scope=norm_rs,
                scope_group=eff_sg,
            )
        ][:bound]
        val_states = (
            profile["missing"]["value_state_breakdown"].to_dict(orient="records")
            if profile.get("missing", {}).get("value_state_breakdown") is not None
            else []
        )
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "status": "ok",
                "counts_by_status": full_cov.value.get("counts_by_status", {}) if isinstance(full_cov.value, dict) else {},
                "value_state_breakdown": val_states,
                "comparable_scopes": comparable.value if isinstance(comparable.value, list) else comparable.to_dict(),
                "total_coverage_cells": int(len(gaps_df)),
                "returned_coverage_cells": len(coverage_cells),
                "coverage_cells": coverage_cells,
                "quarantined_observations": quarantined_items,
                "missing_observations": missing_items,
                "validation_issues": issues,
                "limitations": full_cov.limitations,
                "methodology": (
                    "Industry-isolated observation profiling combining coverage matrix, quarantined validation rules, and comparable peer scopes."
                ),
            }
        )

    def generate_deterministic_report(
        self,
        industry_id: str = "telecom",
        report_type: ReportType | None = None,
        company_ids: list[str] | None = None,
        reporting_period: str = "2026-Q3",
        comparison_period: str | None = "2026-Q2",
        reporting_scope: str | None = None,
        research_depth: ResearchDepth = "standard",
        include_rag_evidence: bool = True,
        include_markdown: bool = True,
    ) -> dict[str, Any]:
        """Generate a verified zero-LLM deterministic research briefing in memory (no disk writes)."""
        norm_ind = _normalize_industry(industry_id)
        norm_cos = _normalize_id_list(company_ids, field_name="company_id")
        clean_period = validate_identifier(reporting_period, field_name="reporting_period")
        clean_comp = (
            validate_identifier(comparison_period, field_name="comparison_period")
            if comparison_period
            else None
        )

        with self.config.open_ro_db() as ro_db:
            catalog = build_semantic_catalog(db=ro_db, db_path=self.config.db_path, industry_id=norm_ind)
            mismatch = _extract_catalog_constraints(
                catalog,
                company_ids=norm_cos,
                period_ids=[p for p in (clean_period, clean_comp) if p is not None],
                scope_group=reporting_scope,
            )
            if mismatch is not None:
                raise ValueError(mismatch.message)

            eff_type = report_type
            if eff_type is None:
                eff_type = (
                    "quarterly_banking_benchmark"
                    if norm_ind == "banking"
                    else "quarterly_industry_benchmark"
                )
            cfg_kwargs: dict[str, Any] = {
                "industry_id": norm_ind,
                "report_type": eff_type,
                "reporting_period": clean_period,
                "comparison_period": clean_comp,
                "research_depth": research_depth,
                "synthesis_mode": "deterministic",
                "include_rag_evidence": bool(include_rag_evidence),
            }
            if norm_cos:
                cfg_kwargs["company_ids"] = norm_cos
            if reporting_scope:
                cfg_kwargs["reporting_scope"] = reporting_scope.strip().lower()

            cfg = ReportConfig(**cfg_kwargs)
            validated_cfg, _template, _coverage = validate_report_config(cfg, db=ro_db)

            retriever = None
            if validated_cfg.include_rag_evidence:
                retriever, _err = self._get_retriever(ro_db, retrieval_mode=self.config.rag_retrieval_mode)

            artifact = generate_research_report(
                validated_cfg,
                db=ro_db,
                db_path=self.config.db_path,
                rag_retriever=retriever,
                rag_index_dir=self.config.rag_index_dir,
                rag_processed_dir=self.config.rag_processed_dir,
                rag_retrieval_mode=self.config.rag_retrieval_mode,
                rag_embedding_backend=self.config.rag_embedding_backend,
                rag_embedding_model=self.config.rag_embedding_model,
                rag_embedding_device=self.config.rag_embedding_device,
                llm_provider=None,
            )

        markdown = render_report_markdown(artifact) if include_markdown else None
        payload = artifact.model_dump()
        # Omit large chart objects and raw observation lists to keep MCP responses compact while retaining tables/claims/sources.
        payload.pop("charts", None)
        obs_list = payload.pop("observations", [])
        payload["observation_count"] = len(obs_list) if isinstance(obs_list, list) else 0
        val_summary = artifact.validation
        return redact_sensitive_fields(
            {
                "industry_id": norm_ind,
                "status": "ok" if val_summary.validation_passed else "partial",
                "report_id": artifact.report_id,
                "report_type": artifact.config.report_type,
                "synthesis_mode": "deterministic",
                "validation_passed": val_summary.validation_passed,
                "review_state": val_summary.review_state,
                "available_templates": [t.report_type for t in list_report_templates(norm_ind)],
                "artifact": payload,
                "markdown": markdown,
            }
        )


def query_coverage_diagnostics_by_industry(
    ro_db: QuantourDatabase,
    industries: list[str],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for ind in industries:
        cov = get_coverage_diagnostics(industry_id=ind, only_gaps=False, db=ro_db)
        out[ind] = _coverage_summary_dict(cov)
    return out
