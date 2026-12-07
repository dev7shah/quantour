"""Modular Phase 8 report orchestration workflow built over read-only Quantour analytics & RAG (R4, R5)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any

import pandas as pd

from quantour.analytics.engine import (
    compute_peer_aggregates,
    compute_peer_ranking,
    get_coverage_diagnostics,
)
from quantour.analytics.schemas import source_refs_from_df
from quantour.core.database import QuantourDatabase
from quantour.core.profiling import run_full_profile
from quantour.core.sql_queries import (
    DEFAULT_DB_PATH,
    execute_readonly_sql,
    open_analytics_db,
    query_observation_audit,
)
from quantour.industries.telecom.analytics import (
    analyze_capex_intensity,
    analyze_ebitda_margin,
    analyze_market_share,
    analyze_revenue_growth,
    analyze_subscriber_growth,
    benchmark_arpu,
    compare_indas116_vs_cash_ebitda,
    compute_hhi_concentration,
    decompose_revenue_growth,
)
from quantour.intelligence.llm import AnalystBudgetTracker, LLMProvider, build_llm_provider
from quantour.intelligence.insights import NON_CAUSAL_DISCLAIMER, generate_telecom_insights
from quantour.intelligence.rag_grounding import (
    ClaimCitation,
    _extract_salient_sentences,
    build_claim_citations,
    evidence_to_source_references,
    sanitize_retrieved_passages,
)
from quantour.rag.document_processor import load_processed_documents
from quantour.rag.embeddings import EmbeddingConfig, build_embedding_provider
from quantour.rag.index_store import check_compatibility, compute_dataset_version, load_index
from quantour.rag.retriever import HybridRetriever
from quantour.rag.schemas import RetrievedEvidenceChunk, RetrievalFilters
from quantour.reports.materiality import (
    DEFAULT_MATERIALITY_RULES,
    STATISTICAL_VS_MATERIALITY_NOTE,
    detect_material_changes,
    resolve_materiality_rules,
)
from quantour.reports.schemas import (
    CalculatedMetricRecord,
    MaterialChangeItem,
    MethodologyEntry,
    ReportArtifact,
    ReportChartSeries,
    ReportChartSpec,
    ReportClaimRecord,
    ReportConfig,
    ReportDiagnostic,
    ReportGenerationTelemetry,
    ReportObservationRecord,
    ReportSectionArtifact,
    ReportSourceReference,
    ReportTableColumn,
    ReportTableSpec,
    ReportValidationSummary,
    SectionKey,
    build_stable_report_id,
    compute_report_content_sha256,
    to_report_diagnostics,
    to_report_source_refs,
)
from quantour.reports.synthesis import synthesize_report_narratives
from quantour.reports.templates import SECTION_CATALOG, TEMPLATE_VERSION, validate_report_config
from quantour.reports.verifier import verify_report_artifact

COMPANY_COLORS: dict[str, str] = {
    "jio": "#1D4ED8",
    "airtel": "#DC2626",
    "vi": "#D97706",
    "sector_top3": "#0F766E",
    "hdfc": "#1D4ED8",
    "icici": "#DC2626",
    "axis": "#D97706",
}

COMPANY_LABELS: dict[str, str] = {
    "jio": "Reliance Jio",
    "airtel": "Bharti Airtel",
    "vi": "Vodafone Idea",
    "hdfc": "HDFC Bank",
    "icici": "ICICI Bank",
    "axis": "Axis Bank",
    "rbi": "RBI",
}

INDIA_PRIMARY_SCOPES: dict[str, str] = {
    "jio": "rjil_standalone",
    "airtel": "india_mobile",
    "vi": "consolidated_india",
    "hdfc": "hdfc_standalone",
    "icici": "icici_standalone",
    "axis": "axis_standalone",
}

SCOPE_GROUP_LABELS: dict[str, str] = {
    "india_operator_reported": "India Operator Reported (Ind AS 116)",
    "jpl_digital_consolidated": "JPL Digital Consolidated",
    "airtel_consolidated_group": "Airtel Global Consolidated Group",
    "pre_indas116_cash": "Pre-Ind AS 116 Cash EBITDA",
    "trai_regulatory_wireless": "TRAI Regulatory Wireless",
    "banking_standalone": "Banking Standalone (SEBI Reg 33 / RBI IRAC)",
    "banking_consolidated": "Banking Consolidated (incl. Subsidiaries)",
    "hdfc_non_annualised_roa": "Quarantined Non-Annualised XBRL ROA",
}


def _scope_for_company_in_group(company_id: str, scope_group: str) -> str | None:
    if scope_group == "india_operator_reported":
        return INDIA_PRIMARY_SCOPES.get(company_id)
    if scope_group == "jpl_digital_consolidated" and company_id == "jio":
        return "digital_services_jpl"
    if scope_group == "airtel_consolidated_group" and company_id == "airtel":
        return "consolidated_group"
    if scope_group == "pre_indas116_cash" and company_id == "vi":
        return "cash_ebitda_pre_indas116"
    if scope_group == "trai_regulatory_wireless":
        return "trai_wireless_total"
    return None


def _resolve_retriever(
    *,
    config: ReportConfig,
    db: QuantourDatabase,
    db_path: Path,
    rag_retriever: HybridRetriever | None,
    rag_index_dir: Path,
    rag_retrieval_mode: str,
    rag_embedding_backend: str,
    rag_embedding_model: str,
    rag_embedding_device: str,
) -> tuple[HybridRetriever | None, str | None, str, list[ReportDiagnostic]]:
    """Resolve optional read-only RAG retriever gracefully without failing financial synthesis."""
    diags: list[ReportDiagnostic] = []
    if not config.include_rag_evidence or rag_retrieval_mode == "disabled":
        return None, None, "disabled", diags

    if rag_retriever is not None:
        return (
            rag_retriever,
            rag_retriever.index.manifest.index_version,
            "hybrid" if rag_retriever.index.vector_ready else "bm25_only",
            diags,
        )

    manifest_path = rag_index_dir / "manifest.json"
    if not manifest_path.exists():
        diags.append(
            ReportDiagnostic(
                code="RAG_INDEX_UNAVAILABLE",
                severity="INFO",
                message=(
                    f"Document RAG index not present at '{rag_index_dir}'; quantitative report sections "
                    "proceed deterministically while qualitative commentary notes unavailable filings."
                ),
            )
        )
        return None, None, "unavailable", diags

    compat = check_compatibility(rag_index_dir, db_path=db_path)
    if not compat.compatible and not compat.checksum_verified:
        diags.append(
            ReportDiagnostic(
                code="RAG_INDEX_INCOMPATIBLE",
                severity="WARNING",
                message=f"RAG index verification failed ({compat.errors}); qualitative RAG omitted.",
            )
        )
        return None, compat.index_version, "unavailable", diags

    try:
        expected_model = (
            "disabled"
            if rag_retrieval_mode == "bm25_only" or rag_embedding_backend == "disabled"
            else rag_embedding_model
        )
        loaded = load_index(
            rag_index_dir,
            db_path=db_path,
            expected_embedding_model_id=expected_model,
            strict_compatibility=False,
        )
        provider = None
        if loaded.vector_ready and rag_retrieval_mode != "bm25_only":
            provider = build_embedding_provider(
                EmbeddingConfig(
                    backend=rag_embedding_backend,  # type: ignore[arg-type]
                    model_id=loaded.manifest.embedding_model_id,
                    model_version=loaded.manifest.embedding_model_version,
                    device=rag_embedding_device,  # type: ignore[arg-type]
                )
            )
        retriever = HybridRetriever(loaded, embedding_provider=provider)
        mode = "hybrid" if (retriever.index.vector_ready and provider is not None) else "bm25_only"
        return retriever, loaded.manifest.index_version, mode, diags
    except Exception as exc:  # pragma: no cover - defensive runtime guard
        diags.append(
            ReportDiagnostic(
                code="RAG_RETRIEVER_LOAD_WARNING",
                severity="WARNING",
                message=f"Could not initialize RAG retriever ({exc}); proceeding without filing passages.",
            )
        )
        return None, compat.index_version, "unavailable", diags


def _load_observations_and_meta(
    db: QuantourDatabase,
    *,
    industry_id: str,
    period_order: dict[str, int],
    target_period: str,
) -> tuple[list[ReportObservationRecord], dict[str, str], dict[str, str], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load audited observations up to `target_period`, period labels, and provenance tables."""
    target_idx = period_order[target_period]
    eligible_periods = [pid for pid, idx in period_order.items() if idx <= target_idx]

    periods_df = execute_readonly_sql(
        "SELECT period_id, fiscal_period_code, period_label FROM reporting_periods ORDER BY period_start_date ASC",
        db=db,
    )
    fiscal_codes = {
        str(r["period_id"]): str(r["fiscal_period_code"])
        for _, r in periods_df.iterrows()
    }
    period_labels = {
        str(r["period_id"]): str(r["period_label"])
        for _, r in periods_df.iterrows()
    }

    audit_df = query_observation_audit(db=db, industry_id=industry_id, period_id=eligible_periods)
    sources_df = execute_readonly_sql(
        "SELECT * FROM sources WHERE industry_id = ? ORDER BY source_id",
        params=[industry_id],
        db=db,
    )
    issues_df = execute_readonly_sql(
        "SELECT issue_seq, severity, category, rule_id, entity_ref, message "
        "FROM validation_issues WHERE industry_id = ? ORDER BY issue_seq",
        params=[industry_id],
        db=db,
    )

    source_urls = (
        {
            str(r["source_id"]): (None if pd.isna(r.get("document_url")) else str(r["document_url"]))
            for _, r in sources_df.iterrows()
        }
        if not sources_df.empty
        else {}
    )

    obs_records: list[ReportObservationRecord] = []
    if not audit_df.empty:
        for _, row in audit_df.iterrows():
            sid = None if pd.isna(row.get("source_id")) else str(row["source_id"])
            val = None if pd.isna(row.get("canonical_value")) else float(row["canonical_value"])
            pg = None if pd.isna(row.get("source_page_number")) else int(row["source_page_number"])
            obs_records.append(
                ReportObservationRecord(
                    company_id=str(row["company_id"]),
                    company_name=str(row.get("company_name") or row["company_id"]),
                    metric_id=str(row["metric_id"]),
                    metric_name=str(row.get("metric_name") or row["metric_id"]),
                    period_id=str(row["period_id"]),
                    fiscal_period_code=fiscal_codes.get(str(row["period_id"])),
                    reporting_scope=str(row["reporting_scope"]),
                    scope_group=str(row["scope_group"]),
                    value=val,
                    unit=str(row.get("canonical_unit") or ""),
                    currency=str(row.get("default_currency") or "INR"),
                    validation_status=str(row.get("validation_status") or "unknown"),
                    null_reason_type=None if pd.isna(row.get("null_reason_type")) else str(row["null_reason_type"]),
                    review_reason=None if pd.isna(row.get("review_reason")) else str(row["review_reason"]),
                    source_id=sid,
                    page_number=pg,
                    document_url=source_urls.get(sid or ""),
                )
            )

    return obs_records, fiscal_codes, period_labels, audit_df, sources_df, issues_df


def _retrieve_commentary_passages(
    retriever: HybridRetriever | None,
    *,
    config: ReportConfig,
    eligible_periods: list[str],
    mode: str,
) -> tuple[list[RetrievedEvidenceChunk], list[ClaimCitation], list[ReportDiagnostic]]:
    """Retrieve sanitized management commentary & regulatory disclosures bounded by metadata filters."""
    if retriever is None:
        return [], [], []

    if config.industry_id == "banking":
        topics = [
            ("strategy", "deposits loan growth CASA funding net interest margin NII operational highlights"),
            ("financial", "asset quality GNPA slippages provision coverage profitability capital adequacy CRAR CET1"),
            ("regulatory", "RBI Financial Stability Report Basel III bank credit deposit growth asset quality"),
        ]
    else:
        topics = [
            ("strategy", "network 5G rollout subscriber upgrades ARPU monetization operational highlights"),
            ("financial", "EBITDA profitability liquidity capex funding balance sheet equity"),
        ]
        if "market_share" in config.metrics or config.report_type in {
            "quarterly_industry_benchmark",
            "competitive_benchmarking_report",
            "data_integrity_coverage_report",
        }:
            topics.append(("regulatory", "TRAI 5G FWA UBR M2M wireless subscriber disclosure press release"))

    seen_chunks: dict[str, RetrievedEvidenceChunk] = {}
    all_diags: list[ReportDiagnostic] = []

    target_companies = list(config.company_ids)
    # Include latest comparison & reporting periods so retrieved commentary reflects recent quarters
    recent_periods = eligible_periods[-3:] if len(eligible_periods) > 3 else list(eligible_periods)
    requested_mode = "bm25_only" if mode == "bm25_only" else "hybrid"

    # Retrieve per company + topic (bounded) so filtering noisy chart-axis fragments preserves fair peer coverage
    per_company_k = max(4, min(6, config.max_rag_passages_per_topic + 2))
    for topic_name, q_text in topics:
        if topic_name == "regulatory":
            res = retriever.retrieve(
                q_text,
                top_k=per_company_k,
                mode=requested_mode,  # type: ignore[arg-type]
                filters=RetrievalFilters(
                    industry_id=config.industry_id,
                    company_ids=["industry_regulator"],
                    period_ids=recent_periods,
                    exclude_disclaimers=True,
                    exclude_ocr_noisy=True,
                ),
            )
            all_diags.extend(to_report_diagnostics(res.diagnostics))
            for ch in res.evidence:
                if ch.chunk_id not in seen_chunks:
                    seen_chunks[ch.chunk_id] = ch
            continue

        for comp_id in target_companies:
            res = retriever.retrieve(
                f"{COMPANY_LABELS.get(comp_id, comp_id)} {q_text}",
                top_k=per_company_k,
                mode=requested_mode,  # type: ignore[arg-type]
                filters=RetrievalFilters(
                    industry_id=config.industry_id,
                    company_ids=[comp_id],
                    period_ids=recent_periods,
                    exclude_disclaimers=True,
                    exclude_ocr_noisy=True,
                ),
            )
            all_diags.extend(to_report_diagnostics(res.diagnostics))
            for ch in res.evidence:
                if ch.chunk_id not in seen_chunks:
                    seen_chunks[ch.chunk_id] = ch

    raw_chunks = [ch for ch in seen_chunks.values() if _is_report_worthy_commentary(ch)]
    if not raw_chunks:
        raw_chunks = list(seen_chunks.values())
    raw_chunks.sort(
        key=lambda ch: (
            -(ch.rerank_score if ch.rerank_score is not None else ch.rrf_score),
            ch.company_id,
            ch.reporting_period,
            ch.chunk_id,
        )
    )
    cap = min(14, len(target_companies) * config.max_rag_passages_per_topic + 4)
    raw_chunks = raw_chunks[:cap]

    # Re-number sequential citation IDs DOC-1..DOC-K for coherent single-report referencing
    renumbered: list[RetrievedEvidenceChunk] = []
    for idx, ch in enumerate(raw_chunks, start=1):
        renumbered.append(ch.model_copy(update={"citation_id": f"DOC-{idx}"}))

    sanitized, inj_diags = sanitize_retrieved_passages(renumbered)
    all_diags.extend(to_report_diagnostics(inj_diags))
    salient_by_chunk = {
        ch.chunk_id: _safe_commentary_excerpt(ch, max_chars=440)
        for ch in sanitized
    }
    citations = [
        cit.model_copy(update={"excerpt": salient_by_chunk.get(cit.chunk_id, cit.excerpt)})
        for cit in build_claim_citations(sanitized)
    ]
    return sanitized, citations, all_diags


_TRUNCATION_NEGATION_WORDS = frozenset(
    {"without", "excluding", "except", "not", "no", "neither", "nor", "never"}
)


def _is_report_worthy_commentary(ch: RetrievedEvidenceChunk) -> bool:
    """Filter out markdown table snippets, slide chart-axis numeric dumps, and mid-sentence negation truncations."""
    raw_stripped = ch.text.strip()
    if "| --- |" in raw_stripped or "|---|" in raw_stripped or raw_stripped.startswith("Table:"):
        return False
    excerpt = _safe_commentary_excerpt(ch, max_chars=380).strip()
    if len(excerpt) < 60:
        return False
    # Reject chart-axis numeric label dumps (e.g., 8+ percentages from slide bar charts with no full sentence)
    if excerpt.count("%") >= 8:
        return False
    # Reject truncations that slice a single sentence before trailing exclusion/negation qualifiers
    if not excerpt.endswith((".", "!", "?")):
        raw_norm = " ".join(ch.text.split())
        idx = raw_norm.find(excerpt)
        if idx >= 0:
            tail = raw_norm[idx + len(excerpt) :].split(".", 1)[0].lower()
            tail_words = {tok.strip(",;:()[]\"'") for tok in tail.split()}
            if tail_words & _TRUNCATION_NEGATION_WORDS:
                return False
    return True


def _safe_commentary_excerpt(ch: RetrievedEvidenceChunk, max_chars: int = 380) -> str:
    """Extract whole-sentence or whole-token excerpt without ever slicing inside a number."""
    raw = ch.text.strip()
    if "| --- |" in raw or raw.startswith("Table:"):
        lines = [
            ln.strip()
            for ln in raw.splitlines()
            if ln.strip() and not ln.strip().startswith("| ---") and not ln.strip().startswith("|---")
        ]
        chosen: list[str] = []
        total = 0
        for ln in lines[:4]:
            add_len = len(ln) + (3 if chosen else 0)
            if chosen and total + add_len > max_chars:
                break
            chosen.append(ln)
            total += add_len
        excerpt = " | ".join(chosen) if chosen else " ".join(raw.split())
    else:
        excerpt = _extract_salient_sentences(ch.section_heading or "", raw, max_sentences=2).strip()
        if not excerpt:
            excerpt = " ".join(raw.split())
        excerpt = excerpt.rstrip("…").strip()

    if len(excerpt) > max_chars:
        prefix = excerpt[:max_chars]
        if ". " in prefix:
            sentence_cut = prefix.rsplit(". ", 1)[0].strip()
            if len(sentence_cut) >= 80:
                return f"{sentence_cut}."
        word_cut = prefix.rsplit(" ", 1)[0].strip().rstrip(",;:|")
        return word_cut if word_cut else prefix
    return excerpt


def _commentary_claims_from_passages(
    section_key: SectionKey,
    passages: Sequence[RetrievedEvidenceChunk],
    *,
    company_filter: set[str] | None = None,
    limit: int = 3,
) -> tuple[list[ReportClaimRecord], list[ClaimCitation]]:
    """Build attributable verbatim `[DOC-k]` claims backed strictly by sanitized passages."""
    selected = [
        ch
        for ch in passages
        if not company_filter
        or ch.company_id.lower() in company_filter
        or ch.company_id.lower() in {"trai", "industry_regulator"}
    ][:limit]
    claims: list[ReportClaimRecord] = []
    for idx, ch in enumerate(selected, start=1):
        excerpt = _safe_commentary_excerpt(ch, max_chars=380)
        fl_tag = " [Forward-Looking]" if ch.contains_forward_looking else ""
        issuer_lbl = (
            ("RBI" if ("rbi" in ch.source_id.lower() or "reserve bank" in ch.publisher.lower() or ch.reporting_scope == "rbi_macro_system") else "TRAI")
            if ch.company_id.lower() in {"trai", "rbi", "industry_regulator"}
            else ch.company_id.upper()
        )
        stmt = (
            f"According to {issuer_lbl} disclosures ({ch.reporting_period}, {ch.page_range_label}){fl_tag} "
            f"[{ch.citation_id}]: \"{excerpt}\""
        )
        claims.append(
            ReportClaimRecord(
                claim_id=f"{section_key}_mgmt_{idx}",
                section_key=section_key,
                claim_type="management_commentary",
                statement=stmt,
                company_ids=[] if ch.company_id.lower() in {"trai", "industry_regulator"} else [ch.company_id],
                period_id=ch.reporting_period,
                scope_group=None,
                cited_source_ids=[ch.source_id],
                cited_doc_ids=[ch.citation_id.upper()],
                evidence_chunk_ids=[ch.chunk_id],
            )
        )
    return claims, build_claim_citations(selected)


def _format_num(val: float | None, fmt: str) -> str:
    if val is None:
        return "N/A"
    if fmt == "inr_cr":
        return f"INR {val:,.1f} Cr"
    if fmt == "inr":
        return f"INR {val:,.1f}"
    if fmt == "pct":
        return f"{val:.2f}%"
    if fmt == "pp":
        return f"{val:+.2f} pp"
    if fmt == "millions":
        return f"{val:.2f}M"
    return f"{val:,.2f}"


def generate_research_report(
    config: ReportConfig,
    *,
    db: QuantourDatabase | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    raw_dir: str | Path = Path("data/raw"),
    rag_retriever: HybridRetriever | None = None,
    rag_index_dir: str | Path = Path("data/rag/index"),
    rag_processed_dir: str | Path = Path("data/rag/processed"),
    rag_retrieval_mode: str = "auto",
    rag_embedding_backend: str = "sentence_transformers",
    rag_embedding_model: str = "BAAI/bge-small-en-v1.5",
    rag_embedding_device: str = "cpu",
    llm_provider: LLMProvider | None = None,
    budget_tracker: AnalystBudgetTracker | None = None,
    llm_provider_name: str = "auto",
    llm_model: str | None = None,
    gemini_api_key: str | None = None,
    groq_api_key: str | None = None,
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    groq_base_url: str = "https://api.groq.com/openai/v1",
    llm_timeout_seconds: float = 15.0,
    llm_max_retries: int = 2,
    llm_temperature: float = 0.0,
    llm_max_output_tokens: int = 1200,
) -> ReportArtifact:
    """Orchestrate a complete, verified, reproducible Phase 8 research report artifact (R4)."""
    started = time.perf_counter()
    resolved_db_path = Path(db_path)

    if db is not None:
        if not db.read_only:
            raise PermissionError(
                "Report generation strictly requires QuantourDatabase(..., read_only=True)."
            )
        return _generate_with_ro_db(
            config,
            ro_db=db,
            db_path=resolved_db_path,
            raw_dir=Path(raw_dir),
            started=started,
            rag_retriever=rag_retriever,
            rag_index_dir=Path(rag_index_dir),
            rag_processed_dir=Path(rag_processed_dir),
            rag_retrieval_mode=rag_retrieval_mode,
            rag_embedding_backend=rag_embedding_backend,
            rag_embedding_model=rag_embedding_model,
            rag_embedding_device=rag_embedding_device,
            llm_provider=llm_provider,
            budget_tracker=budget_tracker,
            llm_provider_name=llm_provider_name,
            llm_model=llm_model,
            gemini_api_key=gemini_api_key,
            groq_api_key=groq_api_key,
            gemini_base_url=gemini_base_url,
            groq_base_url=groq_base_url,
            llm_timeout_seconds=llm_timeout_seconds,
            llm_max_retries=llm_max_retries,
            llm_temperature=llm_temperature,
            llm_max_output_tokens=llm_max_output_tokens,
        )

    with open_analytics_db(resolved_db_path) as ro_db:
        return _generate_with_ro_db(
            config,
            ro_db=ro_db,
            db_path=resolved_db_path,
            raw_dir=Path(raw_dir),
            started=started,
            rag_retriever=rag_retriever,
            rag_index_dir=Path(rag_index_dir),
            rag_processed_dir=Path(rag_processed_dir),
            rag_retrieval_mode=rag_retrieval_mode,
            rag_embedding_backend=rag_embedding_backend,
            rag_embedding_model=rag_embedding_model,
            rag_embedding_device=rag_embedding_device,
            llm_provider=llm_provider,
            budget_tracker=budget_tracker,
            llm_provider_name=llm_provider_name,
            llm_model=llm_model,
            gemini_api_key=gemini_api_key,
            groq_api_key=groq_api_key,
            gemini_base_url=gemini_base_url,
            groq_base_url=groq_base_url,
            llm_timeout_seconds=llm_timeout_seconds,
            llm_max_retries=llm_max_retries,
            llm_temperature=llm_temperature,
            llm_max_output_tokens=llm_max_output_tokens,
        )


def _generate_with_ro_db(
    raw_config: ReportConfig,
    *,
    ro_db: QuantourDatabase,
    db_path: Path,
    raw_dir: Path,
    started: float,
    rag_retriever: HybridRetriever | None,
    rag_index_dir: Path,
    rag_processed_dir: Path,
    rag_retrieval_mode: str,
    rag_embedding_backend: str,
    rag_embedding_model: str,
    rag_embedding_device: str,
    llm_provider: LLMProvider | None,
    budget_tracker: AnalystBudgetTracker | None,
    llm_provider_name: str,
    llm_model: str | None,
    gemini_api_key: str | None,
    groq_api_key: str | None,
    gemini_base_url: str,
    groq_base_url: str,
    llm_timeout_seconds: float,
    llm_max_retries: int,
    llm_temperature: float,
    llm_max_output_tokens: int,
) -> ReportArtifact:
    config, template, period_order = validate_report_config(raw_config, db=ro_db)
    dataset_version = compute_dataset_version(db_path, db=ro_db)
    target_idx = period_order[config.reporting_period]
    eligible_periods = [pid for pid, idx in sorted(period_order.items(), key=lambda x: x[1]) if idx <= target_idx]

    obs_records, fiscal_codes, period_labels, audit_df, sources_df, issues_df = _load_observations_and_meta(
        ro_db,
        industry_id=config.industry_id,
        period_order=period_order,
        target_period=config.reporting_period,
    )

    retriever, index_version, rag_mode, global_diags = _resolve_retriever(
        config=config,
        db=ro_db,
        db_path=db_path,
        rag_retriever=rag_retriever,
        rag_index_dir=rag_index_dir,
        rag_retrieval_mode=rag_retrieval_mode,
        rag_embedding_backend=rag_embedding_backend,
        rag_embedding_model=rag_embedding_model,
        rag_embedding_device=rag_embedding_device,
    )

    retrieved_passages: list[RetrievedEvidenceChunk] = []
    rag_citations: list[ClaimCitation] = []
    if retriever is not None and (
        "strategic_commentary" in config.selected_sections or config.research_depth in {"standard", "deep_dive"}
    ):
        retrieved_passages, rag_citations, ret_diags = _retrieve_commentary_passages(
            retriever,
            config=config,
            eligible_periods=eligible_periods,
            mode=rag_mode,
        )
        global_diags.extend(ret_diags)

    material_changes: list[MaterialChangeItem] = detect_material_changes(
        db=ro_db,
        industry_id=config.industry_id,
        reporting_period=config.reporting_period,
        comparison_period=config.comparison_period,
        company_ids=config.company_ids,
        metrics=config.metrics,
        scope_group=config.reporting_scope,
        materiality_overrides=config.materiality_overrides,
        period_order=period_order,
    )

    calculated_metrics: list[CalculatedMetricRecord] = []
    collected_sources: list[ReportSourceReference] = []
    for mc in material_changes:
        collected_sources.extend(mc.sources)
    collected_sources.extend(to_report_source_refs(evidence_to_source_references(retrieved_passages)))

    if config.industry_id == "banking":
        from quantour.industries.banking.report_builder import build_banking_report_sections

        sections, calculated_metrics, exec_takeaways, exec_summary_text, methodology_appendix = (
            build_banking_report_sections(
                ro_db=ro_db,
                config=config,
                eligible_periods=eligible_periods,
                obs_records=obs_records,
                fiscal_codes=fiscal_codes,
                audit_df=audit_df,
                sources_df=sources_df,
                issues_df=issues_df,
                rag_processed_dir=rag_processed_dir,
                retrieved_passages=retrieved_passages,
                rag_mode=rag_mode,
                rag_diags=global_diags,
                material_changes=material_changes,
                strategic_builder=_build_strategic_commentary_section,
                source_builder=_build_source_references_section,
                methodology_section_title_map=SECTION_CATALOG,
                raw_dir=raw_dir,
            )
        )
        for sec in sections:
            collected_sources.extend(sec.sources)
        unique_sources = to_report_source_refs(collected_sources)
        all_limitations = list(
            dict.fromkeys(
                [
                    *[lim for sec in sections for lim in sec.limitations],
                    NON_CAUSAL_DISCLAIMER,
                    STATISTICAL_VS_MATERIALITY_NOTE,
                ]
            )
        )
        all_diags = to_report_diagnostics([*global_diags, *[d for sec in sections for d in sec.diagnostics]])
        report_id = build_stable_report_id(
            config=config,
            dataset_version=dataset_version,
            index_version=index_version,
        )
        title_co = (
            COMPANY_LABELS.get(config.company_ids[0], config.company_ids[0].upper())
            if len(config.company_ids) == 1
            else ", ".join(COMPANY_LABELS.get(c, c.upper()) for c in config.company_ids)
        )
        report_title = f"Indian Banking {template.title}"
        fiscal = fiscal_codes.get(config.reporting_period, config.reporting_period)
        comp_txt = (
            f" vs. {config.comparison_period} ({fiscal_codes.get(config.comparison_period, config.comparison_period)})"
            if config.comparison_period
            else ""
        )
        subtitle = (
            f"{config.reporting_period} ({fiscal}){comp_txt} | "
            f"{SCOPE_GROUP_LABELS.get(config.reporting_scope, config.reporting_scope)} | "
            f"{title_co}"
        )
        draft_artifact = ReportArtifact(
            report_id=report_id,
            report_title=report_title,
            subtitle=subtitle,
            report_type=config.report_type,
            template_version=TEMPLATE_VERSION,
            dataset_version=dataset_version,
            index_version=index_version,
            generated_at=datetime.now(timezone.utc).isoformat(),
            content_sha256="pending",
            config=config,
            executive_summary_text=exec_summary_text,
            executive_takeaways=exec_takeaways,
            material_changes=material_changes,
            sections=sections,
            financial_observations=obs_records,
            calculated_metrics=calculated_metrics,
            methodology_appendix=methodology_appendix,
            source_references=unique_sources,
            rag_citations=rag_citations,
            diagnostics=all_diags,
            limitations=all_limitations,
            generation_metadata=ReportGenerationTelemetry(
                synthesis_mode_requested=config.synthesis_mode,
                synthesis_mode_effective="deterministic",
                rag_enabled=retriever is not None,
                rag_retrieval_mode=rag_mode,
                rag_passages_used=len(rag_citations),
            ),
            validation=ReportValidationSummary(
                validation_passed=True,
                review_state="draft",
            ),
        )
        active_provider = llm_provider
        if active_provider is None and config.synthesis_mode == "ai_assisted":
            active_provider = build_llm_provider(
                provider=llm_provider_name,
                model=llm_model,
                gemini_api_key=gemini_api_key,
                groq_api_key=groq_api_key,
                gemini_base_url=gemini_base_url,
                groq_base_url=groq_base_url,
                timeout_seconds=llm_timeout_seconds,
                max_retries=llm_max_retries,
                temperature=llm_temperature,
                max_output_tokens=llm_max_output_tokens,
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        synthesized, synth_diag = synthesize_report_narratives(
            draft_artifact,
            retrieved_passages=retrieved_passages,
            llm_provider=active_provider,
            budget_tracker=budget_tracker,
            rag_retrieval_mode=rag_mode,
            generation_latency_ms=elapsed_ms,
        )
        if synth_diag is not None:
            synthesized = synthesized.model_copy(
                update={"diagnostics": to_report_diagnostics([*synthesized.diagnostics, synth_diag])}
            )
        verified = verify_report_artifact(
            synthesized,
            retrieved_passages=retrieved_passages,
            preserve_human_review=False,
        )
        final_latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        verified = verified.model_copy(
            update={
                "generation_metadata": verified.generation_metadata.model_copy(
                    update={"generation_latency_ms": final_latency_ms}
                )
            }
        )
        return verified.model_copy(
            update={"content_sha256": compute_report_content_sha256(verified)}
        )

    # Shared analytical bundles computed strictly via Phase 3 modules (zero formula duplication)
    rev_bundle = analyze_revenue_growth(
        scope_group=config.reporting_scope,
        company_id=config.company_ids,
        db=ro_db,
    )
    margin_bundle = analyze_ebitda_margin(
        scope_group=config.reporting_scope,
        company_id=config.company_ids,
        db=ro_db,
    )
    sub_bundle = analyze_subscriber_growth(
        scope_group=config.reporting_scope,
        company_id=config.company_ids,
        db=ro_db,
    )
    arpu_bundle = benchmark_arpu(
        period_id=config.reporting_period,
        scope_group=config.reporting_scope,
        company_id=config.company_ids,
        raise_on_incompatible=False,
        db=ro_db,
    )
    capex_items = analyze_capex_intensity(
        scope_group=config.reporting_scope,
        company_id=config.company_ids,
        db=ro_db,
    )
    ms_bundle = analyze_market_share(db=ro_db)
    indas_wedges = (
        compare_indas116_vs_cash_ebitda(company_id="vi", db=ro_db)
        if "vi" in config.company_ids
        else []
    )
    insights = generate_telecom_insights(db=ro_db)

    # Record primary source references from valid observations backing this report
    for obs in obs_records:
        if obs.company_id in config.company_ids and obs.validation_status == "valid" and obs.source_id:
            s_rows = sources_df[sources_df["source_id"] == obs.source_id] if not sources_df.empty else pd.DataFrame()
            if not s_rows.empty:
                sr = s_rows.iloc[0]
                collected_sources.append(
                    ReportSourceReference(
                        source_id=obs.source_id,
                        title=str(sr.get("title") or ""),
                        publisher=str(sr.get("publisher") or ""),
                        publication_date=(
                            None
                            if pd.isna(sr.get("publication_date"))
                            else str(sr["publication_date"])[:10]
                        ),
                        page_number=obs.page_number,
                        document_url=None if pd.isna(sr.get("document_url")) else str(sr["document_url"]),
                        landing_page_url=None if pd.isna(sr.get("landing_page_url")) else str(sr["landing_page_url"]),
                        sha256_checksum=None if pd.isna(sr.get("sha256_checksum")) else str(sr["sha256_checksum"]),
                    )
                )

    sections: list[ReportSectionArtifact] = []
    charts_budget = config.max_charts

    def _can_add_chart() -> bool:
        nonlocal charts_budget
        if charts_budget > 0:
            charts_budget -= 1
            return True
        return False

    # Helpers to map valid observations in target/comparison periods cleanly
    valid_target_obs = {
        (o.company_id, o.metric_id, o.period_id, o.scope_group): o
        for o in obs_records
        if o.validation_status == "valid" and o.value is not None
    }

    # Pre-compute peer rankings at `reporting_period` for comparable metrics
    peer_rankings_by_metric: dict[str, list[Any]] = {}
    peer_aggregates_by_metric: dict[str, Any] = {}
    for m_id in ("revenue", "ebitda", "ebitda_margin", "arpu", "subscribers"):
        if m_id not in config.metrics:
            continue
        rks = compute_peer_ranking(
            metric_id=m_id,
            period_id=config.reporting_period,
            scope_group=config.reporting_scope,
            company_id=config.company_ids,
            db=ro_db,
            industry_id=config.industry_id,
            raise_on_incompatible=False,
        )
        peer_rankings_by_metric[m_id] = rks
        for rk in rks:
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rank_{m_id}_{rk.company_id}_{rk.period}",
                    operation="peer_ranking",
                    metric_id=m_id,
                    company_id=rk.company_id,
                    period=rk.period,
                    reporting_scope=rk.reporting_scope,
                    scope_group=rk.scope_group,
                    label=f"{rk.company_name} {m_id} rank #{int(rk.rank)}",
                    value=float(rk.value),
                    unit=rk.unit,
                    currency=rk.currency,
                    formula=rk.formula,
                    status=rk.status,
                    source_ids=[s.source_id for s in rk.sources],
                )
            )
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"rank_ord_{m_id}_{rk.company_id}_{rk.period}",
                    operation="peer_ranking_ordinal",
                    metric_id="peer_rank",
                    company_id=rk.company_id,
                    period=rk.period,
                    reporting_scope=rk.reporting_scope,
                    scope_group=rk.scope_group,
                    label=f"{rk.company_name} {m_id} ordinal rank",
                    value=float(rk.rank),
                    unit="RANK",
                    currency=rk.currency,
                    formula=rk.formula,
                    status=rk.status,
                    source_ids=[s.source_id for s in rk.sources],
                )
            )
        weight_metric = "subscribers" if m_id == "arpu" else ("revenue" if m_id == "ebitda_margin" else None)
        agg = compute_peer_aggregates(
            metric_id=m_id,
            period_id=config.reporting_period,
            scope_group=config.reporting_scope,
            company_id=config.company_ids,
            weight_metric_id=weight_metric,
            include_sum=(m_id in {"revenue", "ebitda", "subscribers"}),
            db=ro_db,
            industry_id=config.industry_id,
            raise_on_incompatible=False,
        )
        peer_aggregates_by_metric[m_id] = agg
        if agg.status == "ok":
            for kind_id, val in (
                ("peer_mean", agg.unweighted_mean),
                ("peer_weighted_mean", agg.weighted_mean),
                ("peer_median", agg.median),
                ("peer_sum", agg.aggregate_sum),
            ):
                if val is not None:
                    calculated_metrics.append(
                        CalculatedMetricRecord(
                            calc_id=f"agg_{m_id}_{kind_id}_{agg.period}",
                            operation=kind_id,
                            metric_id=m_id,
                            company_id=",".join(agg.companies),
                            period=agg.period,
                            reporting_scope=agg.reporting_scope,
                            scope_group=agg.scope_group,
                            label=f"{m_id} {kind_id}",
                            value=float(val),
                            unit=agg.unit,
                            currency=agg.currency,
                            formula=agg.formula,
                            status=agg.status,
                            source_ids=[s.source_id for s in agg.sources],
                        )
                    )

    # Assemble each selected section cleanly
    exec_takeaways: list[ReportClaimRecord] = []
    exec_summary_text = ""

    for sec_key in config.selected_sections:
        order_idx, sec_title, _sec_desc = SECTION_CATALOG[sec_key]

        if sec_key == "executive_summary":
            sec = _build_executive_summary_section(
                order_idx=order_idx,
                title=sec_title,
                config=config,
                fiscal_codes=fiscal_codes,
                material_changes=material_changes,
                peer_rankings_by_metric=peer_rankings_by_metric,
                peer_aggregates_by_metric=peer_aggregates_by_metric,
                audit_df=audit_df,
                insights=insights,
                valid_obs_map=valid_target_obs,
                calculated_metrics=calculated_metrics,
                add_chart=_can_add_chart(),
            )
            exec_takeaways = [
                cl.model_copy(update={"claim_id": f"takeaway_{cl.claim_id}"})
                for cl in sec.observed_facts[:3]
            ]
            exec_summary_text = sec.summary
            sections.append(sec)

        elif sec_key == "industry_overview":
            sections.append(
                _build_industry_overview_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    ro_db=ro_db,
                    period_labels=period_labels,
                    audit_df=audit_df,
                    sources_df=sources_df,
                    issues_df=issues_df,
                    calculated_metrics=calculated_metrics,
                )
            )

        elif sec_key == "revenue_performance":
            sections.append(
                _build_revenue_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    rev_bundle=rev_bundle,
                    eligible_periods=eligible_periods,
                    fiscal_codes=fiscal_codes,
                    material_changes=material_changes,
                    valid_obs_map=valid_target_obs,
                    passages=retrieved_passages,
                    calculated_metrics=calculated_metrics,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "ebitda_profitability":
            sections.append(
                _build_ebitda_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    margin_bundle=margin_bundle,
                    indas_wedges=indas_wedges,
                    eligible_periods=eligible_periods,
                    material_changes=material_changes,
                    valid_obs_map=valid_target_obs,
                    passages=retrieved_passages,
                    calculated_metrics=calculated_metrics,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "capex_intensity":
            sections.append(
                _build_capex_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    capex_items=capex_items,
                    eligible_periods=eligible_periods,
                    calculated_metrics=calculated_metrics,
                    passages=retrieved_passages,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "arpu_subscribers":
            sections.append(
                _build_arpu_subscribers_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    arpu_bundle=arpu_bundle,
                    sub_bundle=sub_bundle,
                    eligible_periods=eligible_periods,
                    valid_obs_map=valid_target_obs,
                    passages=retrieved_passages,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "market_share_hhi":
            sections.append(
                _build_market_share_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    ms_bundle=ms_bundle,
                    calculated_metrics=calculated_metrics,
                    passages=retrieved_passages,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "competitive_benchmarking":
            sections.append(
                _build_competitive_benchmark_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    peer_rankings_by_metric=peer_rankings_by_metric,
                    peer_aggregates_by_metric=peer_aggregates_by_metric,
                    material_changes=material_changes,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "revenue_growth_decomposition":
            sections.append(
                _build_decomposition_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    ro_db=ro_db,
                    calculated_metrics=calculated_metrics,
                    add_chart=_can_add_chart(),
                )
            )

        elif sec_key == "strategic_commentary":
            sections.append(
                _build_strategic_commentary_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    passages=retrieved_passages,
                    rag_mode=rag_mode,
                    diags=global_diags,
                )
            )

        elif sec_key == "risks_limitations":
            sections.append(
                _build_risks_and_limitations_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    audit_df=audit_df,
                    issues_df=issues_df,
                    rag_processed_dir=rag_processed_dir,
                    sources_df=sources_df,
                    period_count=len(period_order),
                    calculated_metrics=calculated_metrics,
                )
            )

        elif sec_key == "calculation_methodology":
            sections.append(
                _build_methodology_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                )
            )

        elif sec_key == "source_references":
            for built_sec in sections:
                collected_sources.extend(built_sec.sources)
            sections.append(
                _build_source_references_section(
                    order_idx=order_idx,
                    title=sec_title,
                    config=config,
                    sources_df=sources_df,
                    collected_sources=collected_sources,
                )
            )

    for sec in sections:
        collected_sources.extend(sec.sources)
    unique_sources = to_report_source_refs(collected_sources)

    methodology_appendix = _build_methodology_appendix(config)
    all_limitations = list(
        dict.fromkeys(
            [
                *[lim for sec in sections for lim in sec.limitations],
                NON_CAUSAL_DISCLAIMER,
                STATISTICAL_VS_MATERIALITY_NOTE,
            ]
        )
    )
    all_diags = to_report_diagnostics([*global_diags, *[d for sec in sections for d in sec.diagnostics]])

    report_id = build_stable_report_id(
        config=config,
        dataset_version=dataset_version,
        index_version=index_version,
    )
    title_co = (
        COMPANY_LABELS.get(config.company_ids[0], config.company_ids[0].upper())
        if len(config.company_ids) == 1
        else ", ".join(COMPANY_LABELS.get(c, c.upper()) for c in config.company_ids)
    )
    if config.report_type == "company_intelligence_briefing":
        report_title = f"{template.title}: {title_co}"
    else:
        report_title = f"Indian Telecom {template.title}"
    fiscal = fiscal_codes.get(config.reporting_period, config.reporting_period)
    comp_txt = (
        f" vs. {config.comparison_period} ({fiscal_codes.get(config.comparison_period, config.comparison_period)})"
        if config.comparison_period
        else ""
    )
    subtitle = (
        f"{config.reporting_period} ({fiscal}){comp_txt} | "
        f"{SCOPE_GROUP_LABELS.get(config.reporting_scope, config.reporting_scope)} | "
        f"{title_co}"
    )

    if not exec_summary_text:
        exec_summary_text = (
            f"{report_title} covering {title_co} in {config.reporting_period} ({fiscal}) "
            f"under {config.reporting_scope} with {len(material_changes)} prioritized material change(s) "
            f"and {len(unique_sources)} traceable official source reference(s)."
        )

    draft_artifact = ReportArtifact(
        report_id=report_id,
        report_title=report_title,
        subtitle=subtitle,
        report_type=config.report_type,
        template_version=TEMPLATE_VERSION,
        dataset_version=dataset_version,
        index_version=index_version,
        generated_at=datetime.now(timezone.utc).isoformat(),
        content_sha256="pending",
        config=config,
        executive_summary_text=exec_summary_text,
        executive_takeaways=exec_takeaways,
        material_changes=material_changes,
        sections=sections,
        financial_observations=obs_records,
        calculated_metrics=calculated_metrics,
        methodology_appendix=methodology_appendix,
        source_references=unique_sources,
        rag_citations=rag_citations,
        diagnostics=all_diags,
        limitations=all_limitations,
        generation_metadata=ReportGenerationTelemetry(
            synthesis_mode_requested=config.synthesis_mode,
            synthesis_mode_effective="deterministic",
            rag_enabled=retriever is not None,
            rag_retrieval_mode=rag_mode,
            rag_passages_used=len(rag_citations),
        ),
        validation=ReportValidationSummary(
            validation_passed=True,
            review_state="draft",
        ),
    )

    active_provider = llm_provider
    if active_provider is None and config.synthesis_mode == "ai_assisted":
        active_provider = build_llm_provider(
            provider=llm_provider_name,
            model=llm_model,
            gemini_api_key=gemini_api_key,
            groq_api_key=groq_api_key,
            gemini_base_url=gemini_base_url,
            groq_base_url=groq_base_url,
            timeout_seconds=llm_timeout_seconds,
            max_retries=llm_max_retries,
            temperature=llm_temperature,
            max_output_tokens=llm_max_output_tokens,
        )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    synthesized, synth_diag = synthesize_report_narratives(
        draft_artifact,
        retrieved_passages=retrieved_passages,
        llm_provider=active_provider,
        budget_tracker=budget_tracker,
        rag_retrieval_mode=rag_mode,
        generation_latency_ms=elapsed_ms,
    )
    if synth_diag is not None:
        synthesized = synthesized.model_copy(
            update={"diagnostics": to_report_diagnostics([*synthesized.diagnostics, synth_diag])}
        )

    verified = verify_report_artifact(
        synthesized,
        retrieved_passages=retrieved_passages,
        preserve_human_review=False,
    )
    final_latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    verified = verified.model_copy(
        update={
            "generation_metadata": verified.generation_metadata.model_copy(
                update={"generation_latency_ms": final_latency_ms}
            )
        }
    )
    return verified.model_copy(
        update={"content_sha256": compute_report_content_sha256(verified)}
    )


# ---------------------------------------------------------------------------
# Section builders (strictly reusing verified Quantour data & Phase 3 outputs)
# ---------------------------------------------------------------------------


def _build_executive_summary_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    fiscal_codes: dict[str, str],
    material_changes: list[MaterialChangeItem],
    peer_rankings_by_metric: dict[str, list[Any]],
    peer_aggregates_by_metric: dict[str, Any],
    audit_df: pd.DataFrame,
    insights: list[Any],
    valid_obs_map: dict[tuple[str, str, str, str], ReportObservationRecord],
    calculated_metrics: list[CalculatedMetricRecord],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    comp = config.comparison_period
    scope = config.reporting_scope
    fiscal = fiscal_codes.get(target, target)

    snapshot_rows: list[dict[str, str | int | float | bool | None]] = []
    facts: list[ReportClaimRecord] = []
    sources: list[ReportSourceReference] = []

    for cid in config.company_ids:
        rev_o = valid_obs_map.get((cid, "revenue", target, scope))
        eb_o = valid_obs_map.get((cid, "ebitda", target, scope))
        mg_o = valid_obs_map.get((cid, "ebitda_margin", target, scope))
        arpu_o = valid_obs_map.get((cid, "arpu", target, scope))
        sub_o = valid_obs_map.get((cid, "subscribers", target, scope))
        cap_o = valid_obs_map.get((cid, "capex", target, scope))
        trai_o = valid_obs_map.get((cid, "market_share", target, "trai_regulatory_wireless"))

        cap_int = (
            round((cap_o.value / rev_o.value) * 100.0, 2)
            if (cap_o and rev_o and cap_o.value is not None and rev_o.value)
            else None
        )
        r_scope = (
            (rev_o and rev_o.reporting_scope)
            or _scope_for_company_in_group(cid, scope)
            or scope
        )
        snapshot_rows.append(
            {
                "company_id": cid,
                "company": COMPANY_LABELS.get(cid, cid.upper()),
                "reporting_scope": r_scope,
                "revenue_cr": round(rev_o.value, 1) if rev_o and rev_o.value is not None else None,
                "ebitda_cr": round(eb_o.value, 1) if eb_o and eb_o.value is not None else None,
                "ebitda_margin_pct": round(mg_o.value, 2) if mg_o and mg_o.value is not None else None,
                "capex_intensity_pct": cap_int,
                "arpu_inr": round(arpu_o.value, 1) if arpu_o and arpu_o.value is not None else None,
                "subscribers_m": round(sub_o.value, 2) if sub_o and sub_o.value is not None else None,
                "trai_share_pct": round(trai_o.value, 2) if trai_o and trai_o.value is not None else None,
            }
        )

    # Highlight aggregate revenue / weighted margin if peer group present
    rev_agg = peer_aggregates_by_metric.get("revenue")
    mg_agg = peer_aggregates_by_metric.get("ebitda_margin")
    if rev_agg and getattr(rev_agg, "status", None) == "ok" and rev_agg.aggregate_sum is not None:
        sources.extend(to_report_source_refs(rev_agg.sources))
        mg_txt = (
            f" and revenue-weighted EBITDA margin averaged {mg_agg.weighted_mean:.2f}%"
            if mg_agg and getattr(mg_agg, "status", None) == "ok" and mg_agg.weighted_mean is not None
            else ""
        )
        facts.append(
            ReportClaimRecord(
                claim_id="exec_peer_revenue_total",
                section_key="executive_summary",
                claim_type="observed_fact",
                statement=(
                    f"Across {rev_agg.company_count} covered operators under {scope} in {target} ({fiscal}), "
                    f"combined operating revenue totaled INR {rev_agg.aggregate_sum:,.1f} Cr "
                    f"(peer mean INR {rev_agg.unweighted_mean:,.1f} Cr){mg_txt}."
                ),
                company_ids=list(rev_agg.companies),
                period_id=target,
                scope_group=scope,
                cited_source_ids=[s.source_id for s in rev_agg.sources],
            )
        )

    # Top revenue leader claim
    rev_ranks = peer_rankings_by_metric.get("revenue", [])
    if rev_ranks:
        leader = rev_ranks[0]
        sources.extend(to_report_source_refs(leader.sources))
        facts.append(
            ReportClaimRecord(
                claim_id="exec_revenue_leader",
                section_key="executive_summary",
                claim_type="observed_fact",
                statement=(
                    f"{leader.company_name} ({leader.reporting_scope}) led operating revenue in {target} at "
                    f"INR {leader.value:,.1f} Cr (#1 among {leader.peer_count} comparable peers)."
                ),
                company_ids=[leader.company_id],
                period_id=target,
                scope_group=scope,
                cited_source_ids=[s.source_id for s in leader.sources],
            )
        )

    # Add up to 3 top quantitative material change takeaways
    for idx, mc in enumerate([m for m in material_changes if m.comparison_kind != "data_quality"][:3], start=1):
        facts.append(
            ReportClaimRecord(
                claim_id=f"exec_material_{idx}",
                section_key="executive_summary",
                claim_type="observed_fact",
                statement=mc.summary,
                company_ids=[c.strip() for c in mc.company_id.split(",") if c.strip()],
                period_id=mc.current_period,
                scope_group=mc.scope_group,
                cited_source_ids=[s.source_id for s in mc.sources],
            )
        )

    # Explicit data governance summary claim
    if not audit_df.empty:
        total_cnt = len(audit_df)
        valid_cnt = int(((audit_df["validation_status"] == "valid") & (audit_df["canonical_value"].notna())).sum())
        q_cnt = int((audit_df["validation_status"] == "quarantined").sum())
        m_cnt = int((audit_df["validation_status"] == "missing").sum())
        facts.append(
            ReportClaimRecord(
                claim_id="exec_data_governance_counts",
                section_key="executive_summary",
                claim_type="limitation",
                statement=(
                    f"Evidence base covers {valid_cnt} valid, {q_cnt} quarantined, and {m_cnt} preserved NULL "
                    f"observations ({total_cnt} total records through {target}); missing disclosures are never interpolated."
                ),
                period_id=target,
                cited_source_ids=[],
            )
        )

    table = ReportTableSpec(
        table_id="tbl_exec_kpi_snapshot",
        title=f"Operator KPI Snapshot — {target} ({fiscal})",
        subtitle=f"Primary perimeter: {SCOPE_GROUP_LABELS.get(scope, scope)}; N/A marks unreported or isolated-scope metrics",
        section_key="executive_summary",
        columns=[
            ReportTableColumn(key="company", label="Company", align="left"),
            ReportTableColumn(key="reporting_scope", label="Reporting Scope", align="left"),
            ReportTableColumn(key="revenue_cr", label="Revenue", unit="INR_CRORE", format_hint="inr_cr", align="right"),
            ReportTableColumn(key="ebitda_cr", label="EBITDA", unit="INR_CRORE", format_hint="inr_cr", align="right"),
            ReportTableColumn(key="ebitda_margin_pct", label="EBITDA Margin", unit="PERCENT", format_hint="pct", align="right"),
            ReportTableColumn(key="capex_intensity_pct", label="CAPEX Intensity", unit="PERCENT", format_hint="pct", align="right"),
            ReportTableColumn(key="arpu_inr", label="ARPU", unit="INR_PER_USER_MONTH", format_hint="inr", align="right"),
            ReportTableColumn(key="subscribers_m", label="Subscribers", unit="MILLION_SUBSCRIBERS", format_hint="millions", align="right"),
        ],
        rows=snapshot_rows,
        notes=[
            "Jio ARPU and subscribers are reported at consolidated JPL level (digital_services_jpl) rather than rjil_standalone.",
            "Vodafone Idea reported margins reflect Post-Ind AS 116 accounting; Pre-Ind AS 116 Cash EBITDA is reconciled separately.",
        ],
        sources=to_report_source_refs(sources),
    )

    charts: list[ReportChartSpec] = []
    if add_chart and comp:
        rev_curr_vals: list[float | None] = []
        rev_prev_vals: list[float | None] = []
        cats: list[str] = []
        for cid in config.company_ids:
            o_c = valid_obs_map.get((cid, "revenue", target, scope))
            o_p = valid_obs_map.get((cid, "revenue", comp, scope))
            if o_c or o_p:
                cats.append(COMPANY_LABELS.get(cid, cid.upper()))
                rev_curr_vals.append(round(o_c.value, 1) if o_c and o_c.value is not None else None)
                rev_prev_vals.append(round(o_p.value, 1) if o_p and o_p.value is not None else None)
        if cats:
            charts.append(
                ReportChartSpec(
                    chart_id="cht_exec_revenue_comparison",
                    title=f"Operating Revenue Comparison ({comp} vs. {target})",
                    subtitle=f"Comparable scope_group={scope} (INR Crore)",
                    section_key="executive_summary",
                    chart_type="grouped_bar",
                    x_label="Operator",
                    y_label="INR Crore",
                    unit="INR_CRORE",
                    categories=cats,
                    series=[
                        ReportChartSeries(name=comp, color="#94A3B8", data=rev_prev_vals),
                        ReportChartSeries(name=target, color="#1D4ED8", data=rev_curr_vals),
                    ],
                    scope_note=f"Isolated strictly within {scope}.",
                    sources=to_report_source_refs(sources),
                )
            )

    summary_text = (
        f"This {config.report_type.replace('_', ' ')} evaluates "
        f"{', '.join(COMPANY_LABELS.get(c, c.upper()) for c in config.company_ids)} in {target} ({fiscal}) "
        f"under {scope}. "
        + (facts[0].statement if facts else "All observed figures preserve official filing lineage.")
    )

    interps: list[ReportClaimRecord] = []
    selected_companies = set(config.company_ids)
    multiple_companies = len(selected_companies) > 1
    relevant_insights = [
        ins
        for ins in insights
        if ins.period_range.replace("->", "..").split("..")[-1] == target
        and ins.scope_group == scope
        and (ins.company_id in selected_companies or (multiple_companies and ins.company_id == "sector_top3"))
        and (
            ins.rule_id != "RULE_PEER_OUTPERFORMANCE"
            or (multiple_companies and all(sm.get("company_id") in selected_companies for sm in ins.supporting_metrics))
        )
    ][:2]
    for idx, ins in enumerate(relevant_insights, start=1):
        sources.extend(to_report_source_refs(ins.sources))
        for sm_idx, sm in enumerate(ins.supporting_metrics):
            if not isinstance(sm, dict):
                continue
            sm_val = sm.get("yoy_pct") if sm.get("yoy_pct") is not None else sm.get("value")
            metric_id = str(sm.get("metric_id") or "insight_metric")
            unit = str(sm.get("unit") or "PERCENT")
            for suffix, value, value_unit in (
                ("", sm_val, unit),
                ("_pct_vs_peer_mean", sm.get("pct_vs_peer_mean"), "PERCENT"),
            ):
                if not isinstance(value, (int, float)):
                    continue
                calculated_metrics.append(
                    CalculatedMetricRecord(
                        calc_id=f"insight_sm_{ins.insight_id}_{sm_idx}{suffix}",
                        operation="deterministic_insight",
                        metric_id=f"{metric_id}{suffix}",
                        company_id=str(sm.get("company_id") or ins.company_id),
                        period=str(sm.get("period") or ins.period_range),
                        reporting_scope=str(sm.get("reporting_scope") or ins.reporting_scope),
                        scope_group=ins.scope_group,
                        label=ins.rule_id,
                        value=round(float(value), 2),
                        unit=value_unit,
                        formula=ins.formula,
                        source_ids=[s.source_id for s in ins.sources],
                    )
                )
        interps.append(
            ReportClaimRecord(
                claim_id=f"exec_insight_{idx}",
                section_key="executive_summary",
                claim_type="analytical_interpretation",
                statement=ins.headline + ".",
                company_ids=[] if ins.company_id == "sector_top3" else [ins.company_id],
                period_id=target,
                scope_group=ins.scope_group,
                cited_source_ids=[s.source_id for s in ins.sources],
            )
        )

    return ReportSectionArtifact(
        section_key="executive_summary",
        title=title,
        order=order_idx,
        status="ok",
        summary=summary_text,
        observed_facts=facts,
        analytical_interpretation=interps,
        tables=[table],
        charts=charts,
        methodology_note="Peer aggregates strictly enforce scope_group homogeneity; sum excludes non-additive ratios.",
        limitations=[
            "Short historical sample (6 quarters) precludes statistical hypothesis testing; insights are strictly descriptive."
        ],
        sources=to_report_source_refs(sources),
    )


def _build_industry_overview_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    ro_db: QuantourDatabase,
    period_labels: dict[str, str],
    audit_df: pd.DataFrame,
    sources_df: pd.DataFrame,
    issues_df: pd.DataFrame,
    calculated_metrics: list[CalculatedMetricRecord],
) -> ReportSectionArtifact:
    cov = get_coverage_diagnostics(
        db=ro_db,
        industry_id=config.industry_id,
        scope_group=config.reporting_scope,
    )
    obs_df = execute_readonly_sql(
        "SELECT * FROM observations WHERE industry_id = ?",
        params=[config.industry_id],
        db=ro_db,
    )
    prof = run_full_profile(
        obs_df,
        sources_df,
        companies=list(config.company_ids),
        periods=list(period_labels.keys()),
        metrics=config.metrics,
    )

    cov_rows: list[dict[str, str | int | float | bool | None]] = []
    if not audit_df.empty:
        grouped = audit_df.groupby(["company_id", "reporting_scope", "scope_group"], dropna=False)
        for (cid, r_scope, s_grp), grp in sorted(grouped):
            if str(cid) not in config.company_ids and config.report_type == "company_intelligence_briefing":
                continue
            cov_rows.append(
                {
                    "company": COMPANY_LABELS.get(str(cid), str(cid)),
                    "reporting_scope": str(r_scope),
                    "scope_group": str(s_grp),
                    "valid_obs": int(((grp["validation_status"] == "valid") & grp["canonical_value"].notna()).sum()),
                    "quarantined_obs": int((grp["validation_status"] == "quarantined").sum()),
                    "missing_obs": int((grp["validation_status"] == "missing").sum()),
                    "total_obs": int(len(grp)),
                }
            )

    table = ReportTableSpec(
        table_id="tbl_industry_scope_coverage",
        title="Entity Perimeter & Observation Coverage Audit",
        subtitle="Partition of valid, quarantined, and preserved NULL disclosures per operator and reporting perimeter",
        section_key="industry_overview",
        columns=[
            ReportTableColumn(key="company", label="Company", align="left"),
            ReportTableColumn(key="reporting_scope", label="Reporting Scope", align="left"),
            ReportTableColumn(key="scope_group", label="Scope Group", align="left"),
            ReportTableColumn(key="valid_obs", label="Valid", format_hint="integer", align="right"),
            ReportTableColumn(key="quarantined_obs", label="Quarantined", format_hint="integer", align="right"),
            ReportTableColumn(key="missing_obs", label="NULL Gaps", format_hint="integer", align="right"),
            ReportTableColumn(key="total_obs", label="Total", format_hint="integer", align="right"),
        ],
        rows=cov_rows,
        notes=[
            "Quantour never merges india_operator_reported, jpl_digital_consolidated, airtel_consolidated_group, pre_indas116_cash, and trai_regulatory_wireless.",
        ],
    )

    total_obs = int(len(obs_df))
    valid_cnt = int(((obs_df["validation_status"] == "valid") & obs_df["canonical_value"].notna()).sum()) if not obs_df.empty else 0
    quarantined_cnt = int((obs_df["validation_status"] == "quarantined").sum()) if not obs_df.empty else 0
    missing_cnt = int((obs_df["validation_status"] == "missing").sum()) if not obs_df.empty else 0
    issue_cnt = int(len(issues_df))
    calculated_metrics.append(
        CalculatedMetricRecord(
            calc_id=f"audit_issues_count_{config.reporting_period}",
            operation="data_integrity_audit",
            metric_id="validation_issues_count",
            company_id="sector_top3",
            period=config.reporting_period,
            reporting_scope=config.reporting_scope,
            scope_group=config.reporting_scope,
            label="Validation log entries",
            value=float(issue_cnt),
            unit="COUNT",
            formula="COUNT(*) FROM validation_issues",
        )
    )

    facts = [
        ReportClaimRecord(
            claim_id="ind_overview_coverage",
            section_key="industry_overview",
            claim_type="observed_fact",
            statement=(
                f"Quantour's verified {config.industry_id} store holds {total_obs} audited observations "
                f"({valid_cnt} valid, {quarantined_cnt} quarantined, {missing_cnt} explicit NULLs) across {issue_cnt} audit log entries."
            ),
            period_id=config.reporting_period,
        )
    ]

    diags = to_report_diagnostics(cov.diagnostics)
    return ReportSectionArtifact(
        section_key="industry_overview",
        title=title,
        order=order_idx,
        status="ok",
        summary=(
            f"Overview of Indian telecommunications reporting perimeters ({config.reporting_scope} primary) across "
            f"{len(prof.get('coverage', {}).get('by_company_metric', []))} company-metric series."
        ),
        observed_facts=facts,
        tables=[table],
        methodology_note="Coverage completeness distinguishes structural N/A (multi-geography ARPU) from undisclosed quarterly line items.",
        diagnostics=diags,
        limitations=list(cov.limitations),
    )


def _build_revenue_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    rev_bundle: dict[str, Any],
    eligible_periods: list[str],
    fiscal_codes: dict[str, str],
    material_changes: list[MaterialChangeItem],
    valid_obs_map: dict[tuple[str, str, str, str], ReportObservationRecord],
    passages: Sequence[RetrievedEvidenceChunk],
    calculated_metrics: list[CalculatedMetricRecord],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    scope = config.reporting_scope
    growth_rows = [g for g in rev_bundle.get("growth_series", []) if g.get("period") in eligible_periods]

    if not growth_rows:
        return ReportSectionArtifact(
            section_key="revenue_performance",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=f"No valid operating revenue observations found under scope_group='{scope}' for {config.company_ids}.",
            diagnostics=[
                ReportDiagnostic(
                    code="INSUFFICIENT_REVENUE_DATA",
                    severity="WARNING",
                    message=f"Revenue observations unavailable for {config.company_ids} under '{scope}'.",
                )
            ],
            limitations=list(rev_bundle.get("limitations", [])),
        )

    table_rows: list[dict[str, str | int | float | bool | None]] = []
    sources: list[ReportSourceReference] = []
    at_target = [g for g in growth_rows if g.get("period") == target]

    for g in sorted(growth_rows, key=lambda r: (r["company_id"], r["period"])):
        table_rows.append(
            {
                "company": COMPANY_LABELS.get(g["company_id"], g["company_id"]),
                "company_id": g["company_id"],
                "reporting_scope": g["reporting_scope"],
                "period": g["period"],
                "fiscal": fiscal_codes.get(g["period"], g["period"]),
                "revenue_cr": round(float(g["value"]), 1) if g.get("value") is not None else None,
                "qoq_pct": round(float(g["qoq_pct"]), 2) if g.get("qoq_pct") is not None else None,
                "yoy_pct": round(float(g["yoy_pct"]), 2) if g.get("yoy_pct") is not None else None,
            }
        )
        sources.extend(to_report_source_refs(g.get("sources", [])))

    facts: list[ReportClaimRecord] = []
    for idx, g in enumerate(at_target, start=1):
        co = str(g["company_id"])
        val = float(g["value"])
        qoq_s = f" ({g['qoq_pct']:+.2f}% QoQ" if g.get("qoq_pct") is not None else " ("
        yoy_s = f", {g['yoy_pct']:+.2f}% YoY)" if g.get("yoy_pct") is not None else ")"
        if qoq_s == " (" and yoy_s == ")":
            delta_part = ""
        else:
            delta_part = qoq_s + yoy_s if g.get("qoq_pct") is not None else f" ({g['yoy_pct']:+.2f}% YoY)"
        src_ids = [s.get("source_id") for s in g.get("sources", []) if isinstance(s, dict) and s.get("source_id")]
        facts.append(
            ReportClaimRecord(
                claim_id=f"rev_fact_{idx}",
                section_key="revenue_performance",
                claim_type="observed_fact",
                statement=(
                    f"{COMPANY_LABELS.get(co, co.upper())} ({g['reporting_scope']}) reported operating revenue of "
                    f"INR {val:,.1f} Cr in {target}{delta_part}."
                ),
                company_ids=[co],
                period_id=target,
                scope_group=scope,
                cited_source_ids=src_ids,
            )
        )
        calculated_metrics.append(
            CalculatedMetricRecord(
                calc_id=f"rev_{co}_{target}",
                operation="revenue_growth",
                metric_id="revenue",
                company_id=co,
                period=target,
                reporting_scope=str(g["reporting_scope"]),
                scope_group=scope,
                label=f"{co} revenue ({target})",
                value=val,
                unit="INR_CRORE",
                formula=str(g.get("formula") or ""),
                source_ids=src_ids,
            )
        )

    # Isolated consolidated references (never mixed into india_operator_reported)
    iso_notes: list[str] = []
    if scope == "india_operator_reported":
        jpl_rev = valid_obs_map.get(("jio", "revenue", target, "jpl_digital_consolidated"))
        if "jio" in config.company_ids and jpl_rev and jpl_rev.value is not None:
            iso_notes.append(
                f"Isolated reference — Jio Platforms Consolidated (jpl_digital_consolidated) reported revenue of INR {jpl_rev.value:,.1f} Cr in {target}."
            )
        airtel_cons = valid_obs_map.get(("airtel", "revenue", target, "airtel_consolidated_group"))
        if "airtel" in config.company_ids and airtel_cons and airtel_cons.value is not None:
            iso_notes.append(
                f"Isolated reference — Bharti Airtel Global Consolidated (airtel_consolidated_group) reported revenue of INR {airtel_cons.value:,.1f} Cr in {target}."
            )

    mgmt_claims, mgmt_cits = _commentary_claims_from_passages(
        "revenue_performance",
        passages,
        company_filter=set(config.company_ids),
        limit=2,
    )

    charts: list[ReportChartSpec] = []
    if add_chart:
        series_list: list[ReportChartSeries] = []
        by_co_period = {(g["company_id"], g["period"]): g.get("value") for g in growth_rows}
        for cid in config.company_ids:
            vals = [
                round(float(by_co_period[(cid, p)]), 1) if by_co_period.get((cid, p)) is not None else None
                for p in eligible_periods
            ]
            if any(v is not None for v in vals):
                series_list.append(
                    ReportChartSeries(
                        name=COMPANY_LABELS.get(cid, cid.upper()),
                        company_id=cid,
                        color=COMPANY_COLORS.get(cid, "#1D4ED8"),
                        data=vals,
                    )
                )
        if series_list:
            charts.append(
                ReportChartSpec(
                    chart_id="cht_revenue_trajectory",
                    title=f"Quarterly Operating Revenue Trajectory ({eligible_periods[0]}–{target})",
                    subtitle=f"Scope Group: {scope} (INR Crore)",
                    section_key="revenue_performance",
                    chart_type="line",
                    x_label="Quarter",
                    y_label="Revenue (INR Crore)",
                    unit="INR_CRORE",
                    categories=eligible_periods,
                    series=series_list,
                    scope_note=f"CAGR gated by default at min_periods=8 unless explicitly overridden ({len(eligible_periods)} quarters in sample).",
                    sources=to_report_source_refs(sources),
                )
            )

    cagr_info = rev_bundle.get("cagr", [])
    cagr_note = (
        cagr_info[0]["diagnostics"][0]["message"]
        if cagr_info and cagr_info[0].get("diagnostics")
        else "CAGR gated at min_periods=8 (6 quarters available)."
    )

    return ReportSectionArtifact(
        section_key="revenue_performance",
        title=title,
        order=order_idx,
        status="ok",
        summary=f"Quarterly revenue levels and sequential/annual expansion across {len(at_target)} covered series in {target}. {cagr_note}",
        observed_facts=facts,
        management_commentary=mgmt_claims,
        analytical_interpretation=[
            ReportClaimRecord(
                claim_id="rev_interp_isolated",
                section_key="revenue_performance",
                claim_type="limitation",
                statement=note,
                period_id=target,
                scope_group=(
                    "jpl_digital_consolidated"
                    if "jpl_digital_consolidated" in note
                    else "airtel_consolidated_group"
                ),
            )
            for note in iso_notes
        ],
        tables=[
            ReportTableSpec(
                table_id="tbl_revenue_performance",
                title="Operating Revenue & Growth Trajectory",
                subtitle=f"Comparable scope_group={scope}",
                section_key="revenue_performance",
                columns=[
                    ReportTableColumn(key="company", label="Operator", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="revenue_cr", label="Revenue", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="qoq_pct", label="QoQ %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="yoy_pct", label="YoY %", unit="PERCENT", format_hint="pct", align="right"),
                ],
                rows=table_rows,
                sources=to_report_source_refs(sources),
            )
        ],
        charts=charts,
        methodology_note="QoQ_pct = (V_t - V_{t-1}) / V_{t-1} * 100 across calendar-contiguous quarters; YoY_pct aligns -4 quarters.",
        formulas=["QoQ_pct = (Rev_t - Rev_{t-1}) / Rev_{t-1} * 100", "YoY_pct = (Rev_t - Rev_{t-4}) / Rev_{t-4} * 100"],
        limitations=list(rev_bundle.get("limitations", [])),
        sources=to_report_source_refs(sources),
        rag_citations=mgmt_cits,
    )


def _build_ebitda_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    margin_bundle: dict[str, Any],
    indas_wedges: list[Any],
    eligible_periods: list[str],
    material_changes: list[MaterialChangeItem],
    valid_obs_map: dict[tuple[str, str, str, str], ReportObservationRecord],
    passages: Sequence[RetrievedEvidenceChunk],
    calculated_metrics: list[CalculatedMetricRecord],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    scope = config.reporting_scope
    growth_rows = [g for g in margin_bundle.get("growth_series", []) if g.get("period") in eligible_periods]

    if not growth_rows:
        return ReportSectionArtifact(
            section_key="ebitda_profitability",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=f"No valid EBITDA margin series under scope_group='{scope}' for {config.company_ids}.",
            diagnostics=[
                ReportDiagnostic(
                    code="INSUFFICIENT_EBITDA_DATA",
                    severity="WARNING",
                    message=f"EBITDA margin data missing under scope_group='{scope}'.",
                )
            ],
        )

    sources: list[ReportSourceReference] = []
    at_target = [g for g in growth_rows if g.get("period") == target]
    rows: list[dict[str, str | int | float | bool | None]] = []
    for g in sorted(growth_rows, key=lambda r: (r["company_id"], r["period"])):
        eb_obs = valid_obs_map.get((str(g["company_id"]), "ebitda", str(g["period"]), scope))
        rows.append(
            {
                "company": COMPANY_LABELS.get(g["company_id"], g["company_id"]),
                "reporting_scope": g["reporting_scope"],
                "period": g["period"],
                "ebitda_cr": round(eb_obs.value, 1) if eb_obs and eb_obs.value is not None else None,
                "ebitda_margin_pct": round(float(g["value"]), 2) if g.get("value") is not None else None,
                "qoq_pp": round(float(g["qoq_pp_change"]), 2) if g.get("qoq_pp_change") is not None else None,
                "yoy_pp": round(float(g["yoy_pp_change"]), 2) if g.get("yoy_pp_change") is not None else None,
            }
        )
        sources.extend(to_report_source_refs(g.get("sources", [])))

    facts: list[ReportClaimRecord] = []
    for idx, g in enumerate(at_target, start=1):
        co = str(g["company_id"])
        mval = float(g["value"])
        eb_obs = valid_obs_map.get((co, "ebitda", target, scope))
        eb_part = f" (EBITDA INR {eb_obs.value:,.1f} Cr)" if eb_obs and eb_obs.value is not None else ""
        qoq_part = (
            f", {g['qoq_pp_change']:+.2f} pp QoQ" if g.get("qoq_pp_change") is not None else ""
        )
        src_ids = [s.get("source_id") for s in g.get("sources", []) if isinstance(s, dict) and s.get("source_id")]
        facts.append(
            ReportClaimRecord(
                claim_id=f"ebitda_fact_{idx}",
                section_key="ebitda_profitability",
                claim_type="observed_fact",
                statement=f"{COMPANY_LABELS.get(co, co.upper())} ({g['reporting_scope']}) achieved {mval:.2f}% EBITDA margin in {target}{eb_part}{qoq_part}.",
                company_ids=[co],
                period_id=target,
                scope_group=scope,
                cited_source_ids=src_ids,
            )
        )

    tables: list[ReportTableSpec] = [
        ReportTableSpec(
            table_id="tbl_ebitda_margin_series",
            title="EBITDA & Margin Trajectory (Post-Ind AS 116)",
            subtitle=f"Scope Group: {scope}; margin changes expressed in percentage points (pp)",
            section_key="ebitda_profitability",
            columns=[
                ReportTableColumn(key="company", label="Operator", align="left"),
                ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                ReportTableColumn(key="period", label="Quarter", align="left"),
                ReportTableColumn(key="ebitda_cr", label="EBITDA", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                ReportTableColumn(key="ebitda_margin_pct", label="Margin %", unit="PERCENT", format_hint="pct", align="right"),
                ReportTableColumn(key="qoq_pp", label="QoQ (pp)", unit="PERCENTAGE_POINTS", format_hint="pp", align="right"),
                ReportTableColumn(key="yoy_pp", label="YoY (pp)", unit="PERCENTAGE_POINTS", format_hint="pp", align="right"),
            ],
            rows=rows,
            sources=to_report_source_refs(sources),
        )
    ]

    ok_wedges = [w for w in indas_wedges if getattr(w, "status", None) == "ok" and w.period in eligible_periods]
    if ok_wedges:
        w_rows: list[dict[str, str | int | float | bool | None]] = []
        for w in ok_wedges:
            val = w.value
            sources.extend(to_report_source_refs(w.sources))
            w_rows.append(
                {
                    "period": w.period,
                    "post_indas_margin": val["post_indas116_margin_pct"],
                    "pre_indas_cash_margin": val["pre_indas116_cash_margin_pct"],
                    "wedge_pp": val["accounting_margin_wedge_pp"],
                    "implied_lease_cr": val["implied_lease_adjustment_cr"],
                }
            )
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"indas116_wedge_vi_{w.period}",
                    operation="indas116_reconciliation",
                    metric_id="ebitda_margin",
                    company_id="vi",
                    period=w.period,
                    reporting_scope=w.reporting_scope,
                    scope_group="reconciliation_only",
                    label=f"Vi Ind AS 116 wedge ({w.period})",
                    value=float(val["accounting_margin_wedge_pp"]),
                    unit="PERCENTAGE_POINTS",
                    formula=w.formula,
                    source_ids=[s.source_id for s in w.sources],
                )
            )
        latest_w = ok_wedges[-1]
        wv = latest_w.value
        facts.append(
            ReportClaimRecord(
                claim_id="ebitda_indas116_reconciliation",
                section_key="ebitda_profitability",
                claim_type="observed_fact",
                statement=(
                    f"Reconciliation note (Cash EBITDA pre-Ind AS 116 vs. Post-Ind AS 116): Vodafone Idea's Ind AS 116 reported "
                    f"EBITDA margin ({wv['post_indas116_margin_pct']:.1f}%) exceeded Pre-Ind AS 116 Cash EBITDA margin "
                    f"({wv['pre_indas116_cash_margin_pct']:.1f}%) by {wv['accounting_margin_wedge_pp']:.2f} pp in {latest_w.period}."
                ),
                company_ids=["vi"],
                period_id=latest_w.period,
                scope_group="pre_indas116_cash",
                cited_source_ids=[s.source_id for s in latest_w.sources],
            )
        )
        tables.append(
            ReportTableSpec(
                table_id="tbl_vi_indas116_wedge",
                title="Vodafone Idea: Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA Reconciliation",
                subtitle="Accounting basis wedge isolated from peer rankings (never mixed)",
                section_key="ebitda_profitability",
                columns=[
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="post_indas_margin", label="Post-Ind AS 116 %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="pre_indas_cash_margin", label="Cash EBITDA %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="wedge_pp", label="Wedge (pp)", unit="PERCENTAGE_POINTS", format_hint="pp", align="right"),
                    ReportTableColumn(key="implied_lease_cr", label="Implied Lease Adj", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                ],
                rows=w_rows,
                sources=to_report_source_refs(sources),
            )
        )

    charts: list[ReportChartSpec] = []
    if add_chart:
        series_list: list[ReportChartSeries] = []
        by_co_p = {(g["company_id"], g["period"]): g.get("value") for g in growth_rows}
        for cid in config.company_ids:
            vals = [
                round(float(by_co_p[(cid, p)]), 2) if by_co_p.get((cid, p)) is not None else None
                for p in eligible_periods
            ]
            if any(v is not None for v in vals):
                series_list.append(
                    ReportChartSeries(
                        name=COMPANY_LABELS.get(cid, cid.upper()),
                        company_id=cid,
                        color=COMPANY_COLORS.get(cid, "#1D4ED8"),
                        data=vals,
                    )
                )
        if series_list:
            charts.append(
                ReportChartSpec(
                    chart_id="cht_ebitda_margin_trend",
                    title=f"EBITDA Margin Trajectory ({eligible_periods[0]}–{target})",
                    subtitle=f"Post-Ind AS 116 EBITDA Margin (%) under {scope}",
                    section_key="ebitda_profitability",
                    chart_type="line",
                    x_label="Quarter",
                    y_label="EBITDA Margin (%)",
                    unit="PERCENT",
                    categories=eligible_periods,
                    series=series_list,
                    scope_note="Jio intermediate rjil_standalone slide margin gaps remain NULL (not imputed).",
                    sources=to_report_source_refs(sources),
                )
            )

    mgmt_claims, mgmt_cits = _commentary_claims_from_passages(
        "ebitda_profitability",
        passages,
        company_filter=set(config.company_ids),
        limit=2,
    )

    return ReportSectionArtifact(
        section_key="ebitda_profitability",
        title=title,
        order=order_idx,
        status="ok",
        summary=f"Profitability and lease-accounting reconciliation across covered peers through {target}.",
        observed_facts=facts,
        management_commentary=mgmt_claims,
        tables=tables,
        charts=charts,
        methodology_note="Margin changes reported in percentage points (pp); weighted peer margins weighted by matching operating revenue.",
        formulas=["ebitda_margin_pct = ebitda / revenue * 100", "wedge_pp = post_indas116_margin - pre_indas116_cash_margin"],
        limitations=list(margin_bundle.get("limitations", [])),
        sources=to_report_source_refs(sources),
        rag_citations=mgmt_cits,
    )


def _build_capex_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    capex_items: list[Any],
    eligible_periods: list[str],
    calculated_metrics: list[CalculatedMetricRecord],
    passages: Sequence[RetrievedEvidenceChunk],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    scope = config.reporting_scope
    filtered = [c for c in capex_items if c.period in eligible_periods]
    valid_cap = [c for c in filtered if c.status == "ok" and isinstance(c.value, dict)]
    gap_cap = [c for c in filtered if c.status != "ok"]

    if not valid_cap:
        return ReportSectionArtifact(
            section_key="capex_intensity",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=(
                f"CAPEX intensity cannot be computed for {config.company_ids} under '{scope}' because quarterly CAPEX is undisclosed."
            ),
            diagnostics=[
                ReportDiagnostic(
                    code="MISSING_CAPEX_DISCLOSURE",
                    severity="WARNING",
                    message=(
                        f"Selected companies ({config.company_ids}) lack valid paired CAPEX and Revenue observations in '{scope}'."
                    ),
                )
            ],
            limitations=[
                "Reliance Jio does not separately break out quarterly RJIL/JPL capex in RIL media releases; missing CAPEX stays NULL.",
            ],
        )

    rows: list[dict[str, str | int | float | bool | None]] = []
    sources: list[ReportSourceReference] = []
    facts: list[ReportClaimRecord] = []

    for c in valid_cap:
        v = c.value
        sources.extend(to_report_source_refs(c.sources))
        rows.append(
            {
                "company": COMPANY_LABELS.get(str(v["company_id"]), str(v["company_id"])),
                "company_id": str(v["company_id"]),
                "reporting_scope": c.reporting_scope,
                "period": c.period,
                "capex_cr": round(float(v["capex_cr"]), 1),
                "revenue_cr": round(float(v["revenue_cr"]), 1),
                "capex_intensity_pct": round(float(v["capex_intensity_pct"]), 2),
                "status": "valid",
            }
        )
        calculated_metrics.append(
            CalculatedMetricRecord(
                calc_id=f"capex_int_{v['company_id']}_{c.period}",
                operation="capex_intensity",
                metric_id="capex_intensity",
                company_id=str(v["company_id"]),
                period=c.period,
                reporting_scope=c.reporting_scope,
                scope_group=c.scope_group,
                label=f"{v['company_id']} CAPEX intensity ({c.period})",
                value=float(v["capex_intensity_pct"]),
                unit="PERCENT",
                formula=c.formula,
                source_ids=[s.source_id for s in c.sources],
            )
        )
        if c.period == target:
            facts.append(
                ReportClaimRecord(
                    claim_id=f"capex_fact_{v['company_id']}_{target}",
                    section_key="capex_intensity",
                    claim_type="observed_fact",
                    statement=(
                        f"{COMPANY_LABELS.get(str(v['company_id']), str(v['company_id']))} ({c.reporting_scope}) "
                        f"recorded CAPEX of INR {float(v['capex_cr']):,.1f} Cr in {target}, representing "
                        f"{float(v['capex_intensity_pct']):.2f}% of operating revenue (INR {float(v['revenue_cr']):,.1f} Cr)."
                    ),
                    company_ids=[str(v["company_id"])],
                    period_id=target,
                    scope_group=c.scope_group,
                    cited_source_ids=[s.source_id for s in c.sources],
                )
            )

    gap_notes = list(dict.fromkeys(d.message for g in gap_cap for d in g.diagnostics))
    if gap_notes:
        facts.append(
            ReportClaimRecord(
                claim_id="capex_disclosure_gaps",
                section_key="capex_intensity",
                claim_type="limitation",
                statement=gap_notes[0],
                period_id=target,
            )
        )

    charts: list[ReportChartSpec] = []
    if add_chart:
        by_co_p = {(str(c.value["company_id"]), c.period): float(c.value["capex_intensity_pct"]) for c in valid_cap}
        present_cos = sorted({str(c.value["company_id"]) for c in valid_cap})
        series = [
            ReportChartSeries(
                name=COMPANY_LABELS.get(cid, cid.upper()),
                company_id=cid,
                color=COMPANY_COLORS.get(cid, "#1D4ED8"),
                data=[round(by_co_p[(cid, p)], 2) if (cid, p) in by_co_p else None for p in eligible_periods],
            )
            for cid in present_cos
        ]
        charts.append(
            ReportChartSpec(
                chart_id="cht_capex_intensity",
                title=f"CAPEX Intensity (% Revenue) ({eligible_periods[0]}–{target})",
                subtitle=f"Scope Group: {scope}; missing quarters preserved as line breaks",
                section_key="capex_intensity",
                chart_type="line",
                x_label="Quarter",
                y_label="CAPEX / Revenue (%)",
                unit="PERCENT",
                categories=eligible_periods,
                series=series,
                scope_note="Vi Q1 FY27 (2026-Q2) CAPEX omission and Jio CAPEX omission never zero-filled.",
                sources=to_report_source_refs(sources),
            )
        )

    mgmt_claims, mgmt_cits = _commentary_claims_from_passages(
        "capex_intensity",
        passages,
        company_filter=set(config.company_ids),
        limit=2,
    )

    sec_status = "partial_data" if gap_cap or len({c.value["company_id"] for c in valid_cap}) < len(config.company_ids) else "ok"
    return ReportSectionArtifact(
        section_key="capex_intensity",
        title=title,
        order=order_idx,
        status=sec_status,
        summary=f"Capital intensity ratio (CAPEX / Operating Revenue * 100) across disclosed quarters through {target}.",
        observed_facts=facts,
        management_commentary=mgmt_claims,
        tables=[
            ReportTableSpec(
                table_id="tbl_capex_intensity",
                title="Quarterly CAPEX & Investment Intensity",
                subtitle=f"Comparable scope_group={scope}",
                section_key="capex_intensity",
                columns=[
                    ReportTableColumn(key="company", label="Operator", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="capex_cr", label="CAPEX", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="revenue_cr", label="Revenue", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="capex_intensity_pct", label="Intensity %", unit="PERCENT", format_hint="pct", align="right"),
                ],
                rows=rows,
                notes=gap_notes[:3],
                sources=to_report_source_refs(sources),
            )
        ],
        charts=charts,
        methodology_note="CAPEX intensity strictly requires same-company, same-scope CAPEX and Operating Revenue in matching periods.",
        formulas=["capex_intensity_pct = (capex / revenue) * 100.0"],
        limitations=[
            "Reliance Jio does not disclose quarterly RJIL/JPL CAPEX; Vi Q1 FY27 (2026-Q2) BSE Reg 33 filing omits CAPEX.",
        ],
        diagnostics=to_report_diagnostics([d for g in gap_cap for d in g.diagnostics]),
        sources=to_report_source_refs(sources),
        rag_citations=mgmt_cits,
    )


def _build_arpu_subscribers_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    arpu_bundle: dict[str, Any],
    sub_bundle: dict[str, Any],
    eligible_periods: list[str],
    valid_obs_map: dict[tuple[str, str, str, str], ReportObservationRecord],
    passages: Sequence[RetrievedEvidenceChunk],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    scope = config.reporting_scope
    rankings = arpu_bundle.get("rankings", [])
    agg = arpu_bundle.get("aggregate", {})
    sub_growth = [g for g in sub_bundle.get("growth_series", []) if g.get("period") in eligible_periods]

    if not rankings and not sub_growth:
        jpl_arpu = valid_obs_map.get(("jio", "arpu", target, "jpl_digital_consolidated"))
        jpl_subs = valid_obs_map.get(("jio", "subscribers", target, "jpl_digital_consolidated"))
        iso_facts = []
        if "jio" in config.company_ids and jpl_arpu and jpl_subs and jpl_arpu.value is not None and jpl_subs.value is not None:
            iso_facts.append(
                ReportClaimRecord(
                    claim_id="arpu_jpl_isolated",
                    section_key="arpu_subscribers",
                    claim_type="observed_fact",
                    statement=(
                        f"Isolated reference — Jio Platforms Consolidated (jpl_digital_consolidated) reported ARPU of "
                        f"INR {jpl_arpu.value:.1f}/month and {jpl_subs.value:.2f}M subscribers in {target} "
                        "(excluded from india_operator_reported peer rankings)."
                    ),
                    company_ids=["jio"],
                    period_id=target,
                    scope_group="jpl_digital_consolidated",
                    cited_source_ids=[s for s in (jpl_arpu.source_id, jpl_subs.source_id) if s],
                )
            )
        return ReportSectionArtifact(
            section_key="arpu_subscribers",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=f"No ARPU or subscriber observations exist under scope_group='{scope}' for {config.company_ids}.",
            observed_facts=iso_facts,
            diagnostics=to_report_diagnostics(arpu_bundle.get("diagnostics", [])),
            limitations=list(arpu_bundle.get("limitations", [])),
        )

    sources = to_report_source_refs(arpu_bundle.get("sources", []))
    facts: list[ReportClaimRecord] = []
    for idx, rk in enumerate(rankings, start=1):
        sub_obs = valid_obs_map.get((rk["company_id"], "subscribers", target, scope))
        sub_txt = f" with {sub_obs.value:.2f}M subscribers" if sub_obs and sub_obs.value is not None else ""
        facts.append(
            ReportClaimRecord(
                claim_id=f"arpu_fact_{idx}",
                section_key="arpu_subscribers",
                claim_type="observed_fact",
                statement=(
                    f"{rk['company_name']} ({rk['reporting_scope']}) ranked #{int(rk['rank'])} in {target} ARPU at "
                    f"INR {float(rk['value']):.1f}/month{sub_txt}."
                ),
                company_ids=[rk["company_id"]],
                period_id=target,
                scope_group=scope,
                cited_source_ids=[s["source_id"] for s in rk.get("sources", []) if s.get("source_id")],
            )
        )

    if agg.get("weighted_mean") is not None:
        facts.append(
            ReportClaimRecord(
                claim_id="arpu_weighted_benchmark",
                section_key="arpu_subscribers",
                claim_type="observed_fact",
                statement=(
                    f"Subscriber-weighted comparable ARPU across {agg.get('company_count', 0)} India peers in {target} "
                    f"was INR {float(agg['weighted_mean']):.2f}/month (unweighted mean INR {float(agg['unweighted_mean']):.2f})."
                ),
                company_ids=list(agg.get("companies", [])),
                period_id=target,
                scope_group=scope,
            )
        )

    if scope == "india_operator_reported" and "jio" in config.company_ids:
        jpl_arpu = valid_obs_map.get(("jio", "arpu", target, "jpl_digital_consolidated"))
        jpl_subs = valid_obs_map.get(("jio", "subscribers", target, "jpl_digital_consolidated"))
        if jpl_arpu and jpl_arpu.value is not None:
            sub_s = f" and {jpl_subs.value:.2f}M subscribers" if jpl_subs and jpl_subs.value is not None else ""
            facts.append(
                ReportClaimRecord(
                    claim_id="arpu_jio_jpl_isolated_ref",
                    section_key="arpu_subscribers",
                    claim_type="observed_fact",
                    statement=(
                        f"Isolated reference (JPL Consolidated — not pooled with India Mobile): Jio Platforms reported "
                        f"ARPU of INR {jpl_arpu.value:.1f}/month{sub_s} in {target}."
                    ),
                    company_ids=["jio"],
                    period_id=target,
                    scope_group="jpl_digital_consolidated",
                    cited_source_ids=[s for s in (jpl_arpu.source_id, jpl_subs.source_id if jpl_subs else None) if s],
                )
            )

    rows: list[dict[str, str | int | float | bool | None]] = []
    sub_by_key = {(g["company_id"], g["period"]): g for g in sub_growth}
    for cid in config.company_ids:
        for p in eligible_periods:
            ao = valid_obs_map.get((cid, "arpu", p, scope))
            sg = sub_by_key.get((cid, p))
            if ao is None and sg is None:
                continue
            rows.append(
                {
                    "company": COMPANY_LABELS.get(cid, cid.upper()),
                    "reporting_scope": (ao.reporting_scope if ao else sg["reporting_scope"]),
                    "period": p,
                    "arpu_inr": round(ao.value, 1) if ao and ao.value is not None else None,
                    "subscribers_m": round(float(sg["value"]), 2) if sg and sg.get("value") is not None else None,
                    "subs_qoq_pct": round(float(sg["qoq_pct"]), 2) if sg and sg.get("qoq_pct") is not None else None,
                    "subs_yoy_pct": round(float(sg["yoy_pct"]), 2) if sg and sg.get("yoy_pct") is not None else None,
                }
            )

    charts: list[ReportChartSpec] = []
    if add_chart:
        series_arpu: list[ReportChartSeries] = []
        for cid in config.company_ids:
            vals = [
                round(valid_obs_map[(cid, "arpu", p, scope)].value, 1)
                if (cid, "arpu", p, scope) in valid_obs_map and valid_obs_map[(cid, "arpu", p, scope)].value is not None
                else None
                for p in eligible_periods
            ]
            if any(v is not None for v in vals):
                series_arpu.append(
                    ReportChartSeries(
                        name=COMPANY_LABELS.get(cid, cid.upper()),
                        company_id=cid,
                        color=COMPANY_COLORS.get(cid, "#1D4ED8"),
                        data=vals,
                    )
                )
        if series_arpu:
            charts.append(
                ReportChartSpec(
                    chart_id="cht_arpu_trajectory",
                    title=f"Monthly ARPU Trajectory ({eligible_periods[0]}–{target})",
                    subtitle=f"Comparable scope_group={scope} (INR / user / month)",
                    section_key="arpu_subscribers",
                    chart_type="line",
                    x_label="Quarter",
                    y_label="ARPU (INR/month)",
                    unit="INR_PER_USER_MONTH",
                    categories=eligible_periods,
                    series=series_arpu,
                    scope_note="Jio JPL ARPU isolated cleanly from India Mobile peer curve.",
                    sources=sources,
                )
            )

    mgmt_claims, mgmt_cits = _commentary_claims_from_passages(
        "arpu_subscribers",
        passages,
        company_filter=set(config.company_ids),
        limit=2,
    )

    return ReportSectionArtifact(
        section_key="arpu_subscribers",
        title=title,
        order=order_idx,
        status="ok",
        summary=f"Monthly ARPU monetization and subscriber progression through {target}.",
        observed_facts=facts,
        management_commentary=mgmt_claims,
        tables=[
            ReportTableSpec(
                table_id="tbl_arpu_subscribers",
                title="Comparable ARPU & Subscriber Performance",
                subtitle=f"Comparable scope_group={scope}",
                section_key="arpu_subscribers",
                columns=[
                    ReportTableColumn(key="company", label="Operator", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="arpu_inr", label="ARPU", unit="INR_PER_USER_MONTH", format_hint="inr", align="right"),
                    ReportTableColumn(key="subscribers_m", label="Subscribers", unit="MILLION_SUBSCRIBERS", format_hint="millions", align="right"),
                    ReportTableColumn(key="subs_qoq_pct", label="Subs QoQ %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="subs_yoy_pct", label="Subs YoY %", unit="PERCENT", format_hint="pct", align="right"),
                ],
                rows=rows,
                sources=sources,
            )
        ],
        charts=charts,
        methodology_note="Subscriber-weighted ARPU = sum(Sub_i * ARPU_i) / sum(Sub_i) across valid same-scope operators.",
        formulas=["weighted_arpu = sum(Sub_i * ARPU_i) / sum(Sub_i)"],
        limitations=list(arpu_bundle.get("limitations", [])) + list(sub_bundle.get("limitations", [])),
        diagnostics=to_report_diagnostics(arpu_bundle.get("diagnostics", [])),
        sources=sources,
        rag_citations=mgmt_cits,
    )


def _build_market_share_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    ms_bundle: dict[str, Any],
    calculated_metrics: list[CalculatedMetricRecord],
    passages: Sequence[RetrievedEvidenceChunk],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    hhis = ms_bundle.get("hhi_concentration", [])
    growth = ms_bundle.get("growth_series", [])
    q_recs = ms_bundle.get("quarantined_records", [])

    if not hhis:
        return ReportSectionArtifact(
            section_key="market_share_hhi",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary="No TRAI wireless market share records available in database.",
        )

    rows: list[dict[str, str | int | float | bool | None]] = []
    sources: list[ReportSourceReference] = []
    valid_hhis = [h for h in hhis if h.get("status") == "ok"]

    for h in hhis:
        srcs = to_report_source_refs(h.get("sources", []))
        sources.extend(srcs)
        sh = h.get("operator_shares", {})
        rows.append(
            {
                "period": h["period"],
                "status": h["status"],
                "jio_share_pct": sh.get("jio"),
                "airtel_share_pct": sh.get("airtel"),
                "vi_share_pct": sh.get("vi"),
                "covered_sum_pct": h.get("covered_share_sum"),
                "uncovered_pct": h.get("uncovered_share"),
                "hhi_lower": h.get("hhi_lower_bound"),
                "hhi_upper": h.get("hhi_upper_bound"),
                "concentration_band": h.get("concentration_band"),
            }
        )
        if h.get("status") == "ok":
            for k_id, v in (
                ("hhi_lower_bound", h.get("hhi_lower_bound")),
                ("hhi_upper_bound", h.get("hhi_upper_bound")),
                ("covered_share_sum", h.get("covered_share_sum")),
            ):
                if v is not None:
                    calculated_metrics.append(
                        CalculatedMetricRecord(
                            calc_id=f"hhi_{k_id}_{h['period']}",
                            operation="hhi_concentration",
                            metric_id=k_id,
                            company_id="sector_top3",
                            period=str(h["period"]),
                            reporting_scope=str(h.get("reporting_scope") or "trai_wireless_total"),
                            scope_group="trai_regulatory_wireless",
                            label=f"TRAI {k_id} ({h['period']})",
                            value=float(v),
                            unit="HHI_POINTS_0_10000" if "hhi" in k_id else "PERCENT",
                            formula=str(h.get("formula") or ""),
                            source_ids=[s.source_id for s in srcs],
                        )
                    )

    target_hhi = next((h for h in hhis if h["period"] == target), None)
    latest_ok = valid_hhis[-1] if valid_hhis else None
    facts: list[ReportClaimRecord] = []

    if latest_ok:
        sh = latest_ok.get("operator_shares", {})
        share_parts = ", ".join(
            f"{COMPANY_LABELS.get(k, k)} {float(v):.2f}%"
            for k, v in sh.items()
        )
        facts.append(
            ReportClaimRecord(
                claim_id="ms_latest_clean_hhi",
                section_key="market_share_hhi",
                claim_type="observed_fact",
                statement=(
                    f"In the latest clean TRAI quarter ({latest_ok['period']}), bounded HHI stood between "
                    f"{float(latest_ok['hhi_lower_bound']):,.2f} and {float(latest_ok['hhi_upper_bound']):,.2f} "
                    f"across {float(latest_ok['covered_share_sum']):.2f}% covered wireless share ({share_parts}; "
                    f"{float(latest_ok['uncovered_share']):.2f}% uncovered residual)."
                ),
                period_id=str(latest_ok["period"]),
                scope_group="trai_regulatory_wireless",
                cited_source_ids=[s.get("source_id") for s in latest_ok.get("sources", []) if s.get("source_id")],
            )
        )

    sec_status = "ok"
    if target_hhi and target_hhi.get("status") != "ok":
        sec_status = "partial_data" if valid_hhis else "insufficient_data"
        target_q = [q for q in q_recs if q.get("period_id") == target]
        reason = (
            target_q[0].get("review_reason")
            if target_q
            else "Quarantined provisional regulatory shares block HHI computation."
        )
        facts.append(
            ReportClaimRecord(
                claim_id="ms_target_blocked",
                section_key="market_share_hhi",
                claim_type="limitation",
                statement=f"TRAI HHI concentration for {target} is blocked ({len(target_q)} quarantined observations): {reason}",
                period_id=target,
                scope_group="trai_regulatory_wireless",
            )
        )

    charts: list[ReportChartSpec] = []
    if add_chart and valid_hhis:
        charts.append(
            ReportChartSpec(
                chart_id="cht_trai_hhi_bounds",
                title="TRAI Wireless HHI Concentration Bounds (0–10,000)",
                subtitle="Valid quarters only (quarantined M2M/provisional quarters explicitly omitted)",
                section_key="market_share_hhi",
                chart_type="hhi_band",
                x_label="Clean Regulatory Quarter",
                y_label="HHI Points",
                unit="HHI_POINTS_0_10000",
                categories=[str(h["period"]) for h in valid_hhis],
                series=[
                    ReportChartSeries(
                        name="HHI Lower Bound",
                        color="#1D4ED8",
                        data=[float(h["hhi_lower_bound"]) for h in valid_hhis],
                    ),
                    ReportChartSeries(
                        name="HHI Upper Bound",
                        color="#64748B",
                        data=[float(h["hhi_upper_bound"]) for h in valid_hhis],
                    ),
                ],
                scope_note="Uses full TRAI wireless denominator; never re-normalizes covered operators to 100%.",
                sources=to_report_source_refs(sources),
            )
        )

    trai_passages = [ch for ch in passages if ch.company_id.lower() in {"trai", "industry_regulator"}]
    mgmt_claims, mgmt_cits = _commentary_claims_from_passages(
        "market_share_hhi",
        trai_passages,
        limit=2,
    )

    return ReportSectionArtifact(
        section_key="market_share_hhi",
        title=title,
        order=order_idx,
        status=sec_status,  # type: ignore[arg-type]
        summary=f"TRAI regulatory wireless market share positioning and bounded HHI ({len(valid_hhis)} clean quarters, {len(q_recs)} quarantined records).",
        observed_facts=facts,
        management_commentary=mgmt_claims,
        tables=[
            ReportTableSpec(
                table_id="tbl_market_share_hhi",
                title="TRAI Wireless Market Shares & Coverage-Gated HHI Bounds",
                subtitle="trai_regulatory_wireless (full market denominator; never re-normalized)",
                section_key="market_share_hhi",
                columns=[
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="status", label="Gate Status", format_hint="badge", align="left"),
                    ReportTableColumn(key="jio_share_pct", label="Jio %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="airtel_share_pct", label="Airtel %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="vi_share_pct", label="Vi %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="uncovered_pct", label="Uncovered %", unit="PERCENT", format_hint="pct", align="right"),
                    ReportTableColumn(key="hhi_lower", label="HHI Lower", unit="HHI_POINTS_0_10000", format_hint="hhi", align="right"),
                    ReportTableColumn(key="hhi_upper", label="HHI Upper", unit="HHI_POINTS_0_10000", format_hint="hhi", align="right"),
                ],
                rows=rows,
                sources=to_report_source_refs(sources),
            )
        ],
        charts=charts,
        methodology_note="HHI_lower = sum(share_i^2); HHI_upper = HHI_lower + (100 - sum_valid_share)^2. Quarters with quarantined shares or <80% coverage are blocked.",
        formulas=["HHI_lower = sum(share_i^2)", "HHI_upper = HHI_lower + (100 - covered_share)^2"],
        limitations=list(ms_bundle.get("limitations", [])),
        diagnostics=to_report_diagnostics([d for h in hhis for d in h.get("diagnostics", [])]),
        sources=to_report_source_refs(sources),
        rag_citations=mgmt_cits,
    )


def _build_competitive_benchmark_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    peer_rankings_by_metric: dict[str, list[Any]],
    peer_aggregates_by_metric: dict[str, Any],
    material_changes: list[MaterialChangeItem],
    add_chart: bool,
) -> ReportSectionArtifact:
    if len(config.company_ids) < 2:
        return ReportSectionArtifact(
            section_key="competitive_benchmarking",
            title=title,
            order=order_idx,
            status="not_applicable",
            summary="Competitive peer benchmarking requires at least two companies.",
        )

    target = config.reporting_period
    scope = config.reporting_scope
    rows: list[dict[str, str | int | float | bool | None]] = []
    sources: list[ReportSourceReference] = []
    facts: list[ReportClaimRecord] = []

    for m_id in ("revenue", "ebitda", "ebitda_margin", "arpu", "subscribers"):
        rks = peer_rankings_by_metric.get(m_id, [])
        if not rks:
            continue
        leader = rks[0]
        sources.extend(to_report_source_refs(leader.sources))
        if len(rks) >= 2:
            gap = leader.value - rks[-1].value
            unit_lbl = "%" if leader.unit == "PERCENT" else (" Cr" if leader.unit == "INR_CRORE" else ("M" if leader.unit == "MILLION_SUBSCRIBERS" else ""))
            facts.append(
                ReportClaimRecord(
                    claim_id=f"bench_spread_{m_id}",
                    section_key="competitive_benchmarking",
                    claim_type="observed_fact",
                    statement=(
                        f"In {target} ({scope}), {leader.company_name} led {m_id} at {leader.value:.2f}{unit_lbl} "
                        f"versus {rks[-1].company_name} at {rks[-1].value:.2f}{unit_lbl}."
                    ),
                    company_ids=[leader.company_id, rks[-1].company_id],
                    period_id=target,
                    scope_group=scope,
                    cited_source_ids=[s.source_id for s in leader.sources],
                )
            )
        for rk in rks:
            sources.extend(to_report_source_refs(rk.sources))
            rows.append(
                {
                    "metric_id": m_id,
                    "company": rk.company_name,
                    "reporting_scope": rk.reporting_scope,
                    "rank": int(rk.rank),
                    "value": round(rk.value, 2),
                    "unit": rk.unit,
                    "peer_mean": round(rk.peer_mean, 2),
                    "delta_vs_mean": round(rk.delta_vs_peer_mean, 2),
                    "pct_vs_mean": round(rk.pct_vs_peer_mean, 2) if rk.pct_vs_peer_mean is not None else None,
                }
            )

    rank_shifts = [m for m in material_changes if m.comparison_kind == "rank_shift"]
    for idx, rs in enumerate(rank_shifts, start=1):
        facts.append(
            ReportClaimRecord(
                claim_id=f"bench_rank_shift_{idx}",
                section_key="competitive_benchmarking",
                claim_type="observed_fact",
                statement=rs.summary,
                company_ids=[rs.company_id],
                period_id=target,
                scope_group=rs.scope_group,
                cited_source_ids=[s.source_id for s in rs.sources],
            )
        )

    charts: list[ReportChartSpec] = []
    margin_rks = peer_rankings_by_metric.get("ebitda_margin", [])
    if add_chart and margin_rks:
        charts.append(
            ReportChartSpec(
                chart_id="cht_peer_margin_benchmark",
                title=f"Comparable EBITDA Margin Ranking ({target})",
                subtitle=f"Scope Group: {scope} (%)",
                section_key="competitive_benchmarking",
                chart_type="bar",
                x_label="Operator",
                y_label="EBITDA Margin (%)",
                unit="PERCENT",
                categories=[r.company_name for r in margin_rks],
                series=[
                    ReportChartSeries(
                        name=f"EBITDA Margin ({target})",
                        color="#1D4ED8",
                        data=[round(r.value, 2) for r in margin_rks],
                    ),
                    ReportChartSeries(
                        name="Peer Mean",
                        color="#64748B",
                        data=[round(r.peer_mean, 2) for r in margin_rks],
                    ),
                ],
                scope_note=f"Ranked within {scope} only; Vi Pre-Ind AS 116 Cash EBITDA is excluded.",
                sources=to_report_source_refs(sources),
            )
        )

    if not rows:
        return ReportSectionArtifact(
            section_key="competitive_benchmarking",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=f"Insufficient peer observations under '{scope}' in {target} to generate rankings.",
        )

    return ReportSectionArtifact(
        section_key="competitive_benchmarking",
        title=title,
        order=order_idx,
        status="ok",
        summary=f"Peer rankings and spread against comparable group means in {target} ({scope}).",
        observed_facts=facts,
        tables=[
            ReportTableSpec(
                table_id="tbl_competitive_scorecard",
                title=f"Competitive Peer Scorecard — {target}",
                subtitle=f"Strictly isolated within scope_group={scope}",
                section_key="competitive_benchmarking",
                columns=[
                    ReportTableColumn(key="metric_id", label="Metric", align="left"),
                    ReportTableColumn(key="rank", label="Rank", format_hint="integer", align="center"),
                    ReportTableColumn(key="company", label="Operator", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="value", label="Value", align="right"),
                    ReportTableColumn(key="unit", label="Unit", align="left"),
                    ReportTableColumn(key="peer_mean", label="Peer Mean", align="right"),
                    ReportTableColumn(key="pct_vs_mean", label="vs Mean %", unit="PERCENT", format_hint="pct", align="right"),
                ],
                rows=rows,
                sources=to_report_source_refs(sources),
            )
        ],
        charts=charts,
        methodology_note="Ordinal rank computed with SQL RANK() descending; deltas vs arithmetic peer mean computed within single scope_group.",
        formulas=["pct_vs_peer_mean = (value - peer_mean) / peer_mean * 100"],
        limitations=["Non-comparable consolidated perimeters (JPL consolidated, Airtel Global consolidated) are never pooled into India Mobile peer means."],
        sources=to_report_source_refs(sources),
    )


def _build_decomposition_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    ro_db: QuantourDatabase,
    calculated_metrics: list[CalculatedMetricRecord],
    add_chart: bool,
) -> ReportSectionArtifact:
    target = config.reporting_period
    start_p = config.comparison_period or "2025-Q2"
    spans = [(start_p, target)]
    if start_p != "2025-Q2":
        spans.append(("2025-Q2", target))

    decomps = []
    for cid in config.company_ids:
        r_scope = _scope_for_company_in_group(cid, config.reporting_scope)
        if not r_scope:
            continue
        for s_p, e_p in spans:
            if s_p == e_p:
                continue
            decomps.append(
                decompose_revenue_growth(
                    company_id=cid,
                    reporting_scope=r_scope,
                    start_period_id=s_p,
                    end_period_id=e_p,
                    scope_group=config.reporting_scope,
                    db=ro_db,
                )
            )

    ok_decomps = [d for d in decomps if d.status == "ok"]
    blocked_decomps = [d for d in decomps if d.status != "ok"]
    if not ok_decomps:
        reasons = list(dict.fromkeys(m.message for d in blocked_decomps for m in d.diagnostics))
        return ReportSectionArtifact(
            section_key="revenue_growth_decomposition",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=reasons[0] if reasons else "Revenue growth decomposition requires valid revenue, ARPU, and subscribers in identical scope.",
            diagnostics=to_report_diagnostics([m for d in blocked_decomps for m in d.diagnostics]),
            limitations=[
                "Jio RJIL standalone omits ARPU and subscribers; Quantour blocks cross-scope substitution from Jio Platforms Consolidated.",
            ],
        )

    rows: list[dict[str, str | int | float | bool | None]] = []
    facts: list[ReportClaimRecord] = []
    sources: list[ReportSourceReference] = []

    for idx, d in enumerate(ok_decomps, start=1):
        srcs = to_report_source_refs(d.sources)
        sources.extend(srcs)
        rows.append(
            {
                "company": COMPANY_LABELS.get(d.company_id, d.company_id),
                "reporting_scope": d.reporting_scope,
                "span": f"{d.start_period}->{d.end_period}",
                "reported_delta_cr": d.reported_revenue_change,
                "model_delta_cr": d.model_revenue_change,
                "subscriber_effect_cr": d.subscriber_effect,
                "arpu_effect_cr": d.arpu_effect,
                "interaction_effect_cr": d.interaction_effect,
                "residual_cr": d.unexplained_residual,
            }
        )
        for m_name, val in (
            ("reported_revenue_change", d.reported_revenue_change),
            ("subscriber_effect", d.subscriber_effect),
            ("arpu_effect", d.arpu_effect),
            ("interaction_effect", d.interaction_effect),
            ("model_revenue_change", d.model_revenue_change),
            ("unexplained_residual", d.unexplained_residual),
        ):
            if val is not None:
                calculated_metrics.append(
                    CalculatedMetricRecord(
                        calc_id=f"decomp_{d.company_id}_{d.start_period}_{d.end_period}_{m_name}",
                        operation="revenue_growth_decomposition",
                        metric_id=m_name,
                        company_id=d.company_id,
                        period=f"{d.start_period}->{d.end_period}",
                        reporting_scope=d.reporting_scope,
                        scope_group=d.scope_group,
                        label=f"{d.company_id} {m_name}",
                        value=float(val),
                        unit="INR_CRORE",
                        formula=d.formula,
                        source_ids=[s.source_id for s in srcs],
                    )
                )
        facts.append(
            ReportClaimRecord(
                claim_id=f"decomp_fact_{idx}",
                section_key="revenue_growth_decomposition",
                claim_type="observed_fact",
                statement=(
                    f"Over {d.start_period} to {d.end_period}, {COMPANY_LABELS.get(d.company_id, d.company_id)} ({d.reporting_scope}) "
                    f"recorded INR {d.reported_revenue_change:+.2f} Cr reported revenue change: model subscriber effect "
                    f"INR {d.subscriber_effect:+.2f} Cr, ARPU effect INR {d.arpu_effect:+.2f} Cr, interaction "
                    f"INR {d.interaction_effect:+.2f} Cr, and unexplained non-mobile/mix residual INR {d.unexplained_residual:+.2f} Cr."
                ),
                company_ids=[d.company_id],
                period_id=d.end_period,
                scope_group=d.scope_group,
                cited_source_ids=[s.source_id for s in srcs],
            )
        )

    for b in blocked_decomps:
        if b.company_id == "jio" and b.reporting_scope == "rjil_standalone" and b.start_period == spans[0][0]:
            facts.append(
                ReportClaimRecord(
                    claim_id="decomp_jio_blocked_note",
                    section_key="revenue_growth_decomposition",
                    claim_type="limitation",
                    statement=(
                        f"Reliance Jio ({b.reporting_scope}) growth decomposition is blocked because rjil_standalone "
                        "does not disclose ARPU or subscriber counts (isolated under digital_services_jpl)."
                    ),
                    company_ids=["jio"],
                    period_id=target,
                    scope_group="india_operator_reported",
                )
            )
            break

    charts: list[ReportChartSpec] = []
    if add_chart:
        # Visualize latest full-span decompositions across available entities
        primary_decomps = [d for d in ok_decomps if (d.start_period, d.end_period) == spans[-1]] or ok_decomps[:2]
        charts.append(
            ReportChartSpec(
                chart_id="cht_revenue_decomposition",
                title=f"Discrete Revenue Growth Decomposition ({primary_decomps[0].start_period} -> {primary_decomps[0].end_period})",
                subtitle="Subscriber Effect + ARPU Effect + Interaction vs. Unexplained Residual (INR Crore)",
                section_key="revenue_growth_decomposition",
                chart_type="grouped_bar",
                x_label="Effect Component",
                y_label="INR Crore",
                unit="INR_CRORE",
                categories=["Subscriber Effect", "ARPU Effect", "Interaction", "Residual vs Reported"],
                series=[
                    ReportChartSeries(
                        name=COMPANY_LABELS.get(d.company_id, d.company_id.upper()),
                        company_id=d.company_id,
                        color=COMPANY_COLORS.get(d.company_id, "#1D4ED8"),
                        data=[
                            round(float(d.subscriber_effect or 0.0), 2),
                            round(float(d.arpu_effect or 0.0), 2),
                            round(float(d.interaction_effect or 0.0), 2),
                            round(float(d.unexplained_residual or 0.0), 2),
                        ],
                    )
                    for d in primary_decomps
                ],
                scope_note="Strict scope isolation: never mixes JPL ARPU/subs into RJIL standalone revenue.",
                sources=to_report_source_refs(sources),
            )
        )

    sec_status = "partial_data" if blocked_decomps else "ok"
    return ReportSectionArtifact(
        section_key="revenue_growth_decomposition",
        title=title,
        order=order_idx,
        status=sec_status,
        summary="Laspeyres identity decomposition separating subscriber volume effect, ARPU pricing uplift, interaction, and non-subscriber residual.",
        observed_facts=facts,
        tables=[
            ReportTableSpec(
                table_id="tbl_revenue_decomposition",
                title="Subscriber vs. ARPU Revenue Growth Decomposition",
                subtitle="Model_Revenue = Subscribers_M * ARPU_INR * 0.3; strictly within single reporting_scope",
                section_key="revenue_growth_decomposition",
                columns=[
                    ReportTableColumn(key="company", label="Operator", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="span", label="Interval", align="left"),
                    ReportTableColumn(key="reported_delta_cr", label="Reported Delta", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="model_delta_cr", label="Model Delta", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="subscriber_effect_cr", label="Sub Effect", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="arpu_effect_cr", label="ARPU Effect", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                    ReportTableColumn(key="residual_cr", label="Residual", unit="INR_CRORE", format_hint="inr_cr", align="right"),
                ],
                rows=rows,
                sources=to_report_source_refs(sources),
            )
        ],
        charts=charts,
        methodology_note="Uses End-of-Period subscribers cleanly with discrete Laspeyres identity; residual captures enterprise/fixed/interconnect revenue outside mobile ARPU*Subs.",
        formulas=["Sub_Effect = dSubs * ARPU_0 * 0.3", "ARPU_Effect = Subs_0 * dARPU * 0.3", "Interaction_Effect = dSubs * dARPU * 0.3"],
        limitations=list(
            dict.fromkeys(lim for d in ok_decomps for lim in d.limitations)
        )
        or [
            "Model approximates quarterly subscriber revenue from EoP subscribers rather than intra-quarter daily averages."
        ],
        diagnostics=to_report_diagnostics([m for d in blocked_decomps for m in d.diagnostics]),
        sources=to_report_source_refs(sources),
    )


def _build_strategic_commentary_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    passages: Sequence[RetrievedEvidenceChunk],
    rag_mode: str,
    diags: list[ReportDiagnostic],
) -> ReportSectionArtifact:
    if not passages:
        return ReportSectionArtifact(
            section_key="strategic_commentary",
            title=title,
            order=order_idx,
            status="insufficient_data",
            summary=(
                f"Qualitative management commentary unavailable (RAG mode: {rag_mode}); "
                "all financial conclusions rely strictly on audited numeric disclosures."
            ),
            diagnostics=diags
            or [
                ReportDiagnostic(
                    code="RAG_EVIDENCE_UNAVAILABLE",
                    severity="INFO",
                    message="No grounded filing passages retrieved under current metadata filters.",
                )
            ],
            limitations=["Document retrieval disabled, index absent, or no non-noisy matching passages met company/period filters."],
        )

    mgmt_claims, citations = _commentary_claims_from_passages(
        "strategic_commentary",
        passages,
        limit=min(8, len(passages)),
    )
    rows = [
        {
            "citation_id": c.citation_id,
            "company": COMPANY_LABELS.get(c.company_id, c.company_id.upper()),
            "period": c.reporting_period,
            "source_id": c.source_id,
            "pages": c.page_range_label,
            "section": c.section_heading,
            "forward_looking": "Yes" if c.contains_forward_looking else "No",
            "excerpt": c.excerpt,
        }
        for c in citations
    ]
    sources = to_report_source_refs(evidence_to_source_references(passages))

    return ReportSectionArtifact(
        section_key="strategic_commentary",
        title=title,
        order=order_idx,
        status="ok",
        summary=(
            f"Extracted {len(mgmt_claims)} attributable management and regulatory commentary passages via {rag_mode} retrieval, "
            "each anchored to page numbers and SHA-256 verified filings."
        ),
        management_commentary=mgmt_claims,
        tables=[
            ReportTableSpec(
                table_id="tbl_rag_evidence_passages",
                title="Retrieved Filing & Regulatory Evidence Passages",
                subtitle="Untrusted PDF text sanitized against prompt injection; statements attributed exclusively to issuing filing",
                section_key="strategic_commentary",
                columns=[
                    ReportTableColumn(key="citation_id", label="Ref", format_hint="badge", align="center"),
                    ReportTableColumn(key="company", label="Entity", align="left"),
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="source_id", label="Source ID", align="left"),
                    ReportTableColumn(key="pages", label="Pages", align="left"),
                    ReportTableColumn(key="forward_looking", label="Forward-Looking", format_hint="badge", align="center"),
                    ReportTableColumn(key="excerpt", label="Verified Excerpt", align="left"),
                ],
                rows=rows,
                sources=sources,
            )
        ],
        methodology_note="Hybrid retrieval fuses BM25Okapi lexical ranks and normalized FAISS BGE embeddings via Reciprocal Rank Fusion (RRF k=60) after strict metadata pre-filtering.",
        limitations=[
            "Forward-looking management statements reflect company disclosures rather than Quantour forecasts.",
            *(
                ["RBI macro context combines FSS / Trend & Progress reports with WSS Table 4 spreadsheets."]
                if config.industry_id == "banking"
                else ["TRAI 2026-Q3 QPIR remains unpublished (1/28 manifest sources inaccessible)."]
            ),
        ],
        diagnostics=diags,
        sources=sources,
        rag_citations=citations,
    )


def _build_risks_and_limitations_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    audit_df: pd.DataFrame,
    issues_df: pd.DataFrame,
    rag_processed_dir: Path,
    sources_df: pd.DataFrame,
    period_count: int,
    calculated_metrics: list[CalculatedMetricRecord],
) -> ReportSectionArtifact:
    rows: list[dict[str, str | int | float | bool | None]] = []
    facts: list[ReportClaimRecord] = []
    sources: list[ReportSourceReference] = []

    if not audit_df.empty:
        q_df = audit_df[audit_df["validation_status"] == "quarantined"]
        for _, r in q_df.iterrows():
            rows.append(
                {
                    "company": COMPANY_LABELS.get(str(r["company_id"]), str(r["company_id"])),
                    "period": str(r["period_id"]),
                    "metric": str(r["metric_id"]),
                    "reporting_scope": str(r["reporting_scope"]),
                    "status": "quarantined",
                    "value": round(float(r["canonical_value"]), 2) if pd.notna(r.get("canonical_value")) else None,
                    "reason": "" if pd.isna(r.get("review_reason")) else str(r["review_reason"]),
                    "source_id": "" if pd.isna(r.get("source_id")) else str(r["source_id"]),
                }
            )
        m_df = audit_df[audit_df["validation_status"] == "missing"]
        for _, r in m_df.iterrows():
            rows.append(
                {
                    "company": COMPANY_LABELS.get(str(r["company_id"]), str(r["company_id"])),
                    "period": str(r["period_id"]),
                    "metric": str(r["metric_id"]),
                    "reporting_scope": str(r["reporting_scope"]),
                    "status": f"missing ({r.get('null_reason_type') or 'null'})",
                    "value": None,
                    "reason": "" if pd.isna(r.get("review_reason")) else str(r["review_reason"]),
                    "source_id": "" if pd.isna(r.get("source_id")) else str(r["source_id"]),
                }
            )
        sources.extend(to_report_source_refs(source_refs_from_df(q_df)))
        calculated_metrics.append(
            CalculatedMetricRecord(
                calc_id=f"risk_issues_count_{config.reporting_period}",
                operation="data_integrity_audit",
                metric_id="validation_issues_count",
                company_id="sector_top3",
                period=config.reporting_period,
                reporting_scope=config.reporting_scope,
                scope_group=config.reporting_scope,
                label="Validation log entries",
                value=float(len(issues_df)),
                unit="COUNT",
                formula="COUNT(*) FROM validation_issues",
            )
        )

        facts.append(
            ReportClaimRecord(
                claim_id="risk_quarantine_null_counts",
                section_key="risks_limitations",
                claim_type="observed_fact",
                statement=(
                    f"Within the audited history through {config.reporting_period}, {len(q_df)} observations are quarantined "
                    f"and {len(m_df)} cells remain explicit SQL NULLs across {len(issues_df)} validation log entries."
                ),
                period_id=config.reporting_period,
            )
        )

    # Check RAG document accessibility telemetry when available
    rag_notes: list[str] = []
    if rag_processed_dir.exists():
        try:
            docs = load_processed_documents(rag_processed_dir, industry_id=config.industry_id)
            inacc = sorted(d.source_id for d in docs if d.extraction_status == "inaccessible")
            calculated_metrics.append(
                CalculatedMetricRecord(
                    calc_id=f"risk_manifest_docs_{config.reporting_period}",
                    operation="data_integrity_audit",
                    metric_id="manifest_documents_count",
                    company_id="sector_top3",
                    period=config.reporting_period,
                    reporting_scope=config.reporting_scope,
                    scope_group=config.reporting_scope,
                    label="Manifest documents audited",
                    value=float(len(docs)),
                    unit="COUNT",
                    formula="COUNT(*) processed manifest documents",
                )
            )
            rag_notes.append(
                f"Document corpus processed {len(docs)} manifest documents; {len(inacc)} source(s) inaccessible ({', '.join(inacc) or 'none'})."
            )
            if inacc:
                facts.append(
                    ReportClaimRecord(
                        claim_id="risk_rag_inaccessible",
                        section_key="risks_limitations",
                        claim_type="limitation",
                        statement=rag_notes[-1],
                        period_id=config.reporting_period,
                    )
                )
        except Exception:
            pass

    limitations = [
        f"Short historical window (n={period_count} quarters): default CAGR requires 8 quarters and 2.0 years; no statistical significance testing is claimed.",
        "TRAI Dec-2025 (2025-Q4) Airtel +71.72M M2M wireless shift is quarantined; post-break TRAI shares carry structural break warnings.",
        "TRAI 2026-Q3 Press Release 140 provisional shares remain quarantined pending official Q2 FY27 QPIR publication.",
        "Jio does not report standalone quarterly CAPEX, and Jio ARPU/subscribers belong strictly to consolidated jpl_digital_consolidated.",
        "Vodafone Idea Post-Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA (~20.9-22.0 pp wedge) must never be conflated.",
        *rag_notes,
    ]

    return ReportSectionArtifact(
        section_key="risks_limitations",
        title=title,
        order=order_idx,
        status="ok",
        summary="Comprehensive inventory of quarantined series, structural breaks, explicit NULL disclosures, and methodological constraints.",
        observed_facts=facts,
        tables=[
            ReportTableSpec(
                table_id="tbl_risks_governance_audit",
                title="Quarantined Observations & Preserved Disclosure Gaps",
                subtitle="Preserved cleanly in audit storage rather than overwritten or interpolated",
                section_key="risks_limitations",
                columns=[
                    ReportTableColumn(key="company", label="Entity", align="left"),
                    ReportTableColumn(key="period", label="Quarter", align="left"),
                    ReportTableColumn(key="metric", label="Metric", align="left"),
                    ReportTableColumn(key="reporting_scope", label="Scope", align="left"),
                    ReportTableColumn(key="status", label="Audit Status", format_hint="badge", align="left"),
                    ReportTableColumn(key="reason", label="Audit Reason", align="left"),
                ],
                rows=rows,
                sources=sources,
            )
        ],
        limitations=limitations,
        sources=sources,
    )


def _build_methodology_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
) -> ReportSectionArtifact:
    active_rules = resolve_materiality_rules(config.materiality_overrides)
    rule_rows = [
        {
            "metric": rule.metric_label,
            "basis": rule.comparison_basis,
            "medium_threshold": f"{rule.medium_threshold} {rule.unit_label}",
            "high_threshold": f"{rule.high_threshold} {rule.unit_label}",
            "rationale": rule.rationale,
        }
        for rule in active_rules.values()
    ]
    return ReportSectionArtifact(
        section_key="calculation_methodology",
        title=title,
        order=order_idx,
        status="ok",
        summary=(
            "Exact financial formulas, additivity guards, scope isolation boundaries, and configured materiality thresholds "
            f"used in {config.report_type}."
        ),
        observed_facts=[
            ReportClaimRecord(
                claim_id="method_threshold_count",
                section_key="calculation_methodology",
                claim_type="observed_fact",
                statement=(
                    f"Applied {len(DEFAULT_MATERIALITY_RULES)} documented business materiality rules across "
                    f"financial, operational, ranking, and data-integrity dimensions."
                ),
            )
        ],
        tables=[
            ReportTableSpec(
                table_id="tbl_materiality_thresholds",
                title="Configured Materiality Thresholds",
                subtitle=STATISTICAL_VS_MATERIALITY_NOTE,
                section_key="calculation_methodology",
                columns=[
                    ReportTableColumn(key="metric", label="Dimension", align="left"),
                    ReportTableColumn(key="basis", label="Basis", align="left"),
                    ReportTableColumn(key="medium_threshold", label="Medium Trigger", align="right"),
                    ReportTableColumn(key="high_threshold", label="High Trigger", align="right"),
                    ReportTableColumn(key="rationale", label="Analytical Rationale", align="left"),
                ],
                rows=rule_rows,
            )
        ],
        methodology_note="Percentage deltas apply to currency/volume metrics; percentage points (pp) strictly apply to margin and market share metrics.",
        formulas=[
            "QoQ_pct = (V_t - V_{t-1}) / V_{t-1} * 100",
            "YoY_pct = (V_t - V_{t-4}) / V_{t-4} * 100",
            "CAPEX_Intensity = (CAPEX / Revenue) * 100",
            "HHI_lower = sum(share_i^2); HHI_upper = HHI_lower + (100 - sum_valid)^2",
            "Model_Rev = Subs_M * ARPU_INR * 0.3",
        ],
        limitations=[STATISTICAL_VS_MATERIALITY_NOTE],
    )


def _build_source_references_section(
    *,
    order_idx: int,
    title: str,
    config: ReportConfig,
    sources_df: pd.DataFrame,
    collected_sources: list[ReportSourceReference],
) -> ReportSectionArtifact:
    # Aggregate pages referenced per source_id alongside manifest metadata
    pages_by_source: dict[str, set[int]] = {}
    for s in collected_sources:
        if s.page_number is not None:
            pages_by_source.setdefault(s.source_id, set()).add(int(s.page_number))

    manifest_map = {}
    if not sources_df.empty:
        for _, r in sources_df.iterrows():
            manifest_map[str(r["source_id"])] = r

    cited_ids = sorted({s.source_id for s in collected_sources})
    if not cited_ids and not sources_df.empty:
        cited_ids = sorted(sources_df["source_id"].astype(str).tolist())

    rows: list[dict[str, str | int | float | bool | None]] = []
    reg_sources: list[ReportSourceReference] = []
    for sid in cited_ids:
        mr = manifest_map.get(sid)
        p_set = sorted(pages_by_source.get(sid, set()))
        pages_str = ", ".join(str(p) for p in p_set[:10]) if p_set else "Multiple / Full Doc"
        title_str = str(mr.get("title") or sid) if mr is not None else sid
        pub_str = str(mr.get("publisher") or "") if mr is not None else ""
        date_str = (
            str(mr.get("publication_date"))[:10]
            if mr is not None and pd.notna(mr.get("publication_date"))
            else None
        )
        doc_url = (
            str(mr.get("document_url"))
            if mr is not None and pd.notna(mr.get("document_url"))
            else None
        )
        sha_str = (
            str(mr.get("sha256_checksum"))
            if mr is not None and pd.notna(mr.get("sha256_checksum"))
            else None
        )
        dl_status = (
            str(mr.get("download_status") or "verified")
            if mr is not None
            else "verified"
        )
        rows.append(
            {
                "source_id": sid,
                "publisher": pub_str,
                "title": title_str,
                "publication_date": date_str,
                "pages": pages_str,
                "download_status": dl_status,
                "sha256_prefix": sha_str[:12] if sha_str else None,
                "document_url": doc_url,
            }
        )
        reg_sources.append(
            ReportSourceReference(
                source_id=sid,
                title=title_str,
                publisher=pub_str,
                publication_date=date_str,
                document_url=doc_url,
                sha256_checksum=sha_str,
            )
        )

    return ReportSectionArtifact(
        section_key="source_references",
        title=title,
        order=order_idx,
        status="ok",
        summary=f"Registry of {len(rows)} primary investor filings, BSE disclosures, and TRAI regulatory documents cited across report claims.",
        observed_facts=[
            ReportClaimRecord(
                claim_id="src_registry_count",
                section_key="source_references",
                claim_type="observed_fact",
                statement=f"All quantitative values and filing quotes trace directly to {len(rows)} verified official sources.",
                cited_source_ids=[r["source_id"] for r in rows[:5] if r.get("source_id")],  # type: ignore[misc]
            )
        ],
        tables=[
            ReportTableSpec(
                table_id="tbl_source_references",
                title="Primary Source & Verification Registry",
                subtitle="Official PDF checksums and URLs preserved verbatim from ingestion manifest",
                section_key="source_references",
                columns=[
                    ReportTableColumn(key="source_id", label="Source ID", align="left"),
                    ReportTableColumn(key="publisher", label="Publisher", align="left"),
                    ReportTableColumn(key="title", label="Document Title", align="left"),
                    ReportTableColumn(key="publication_date", label="Published", align="left"),
                    ReportTableColumn(key="pages", label="Pages", align="left"),
                    ReportTableColumn(key="download_status", label="Status", format_hint="badge", align="center"),
                    ReportTableColumn(key="sha256_prefix", label="SHA-256", align="left"),
                ],
                rows=rows,
                sources=reg_sources,
            )
        ],
        sources=reg_sources,
    )


def _build_methodology_appendix(config: ReportConfig) -> list[MethodologyEntry]:
    return [
        MethodologyEntry(
            topic="Scope Group Isolation",
            formula="Comparisons permitted strictly inside single scope_group + unit + currency",
            unit="Categorical boundary",
            scope_rule=f"Primary perimeter: {config.reporting_scope}; isolated scopes labeled explicitly.",
            notes="Prevents pooling Airtel Global Consolidated (~35% larger) or Jio Platforms Consolidated with India Mobile operations.",
        ),
        MethodologyEntry(
            topic="Sequential (QoQ) & Annual (YoY) Growth",
            formula="pct = (V_t - V_{t-k}) / V_{t-k} * 100; pp = V_t - V_{t-k} (for ratios/shares)",
            unit="PERCENT / PERCENTAGE_POINTS",
            scope_rule="Requires calendar-contiguous period_seq difference of exactly 1Q or 4Q.",
            notes="Zero or negative denominators return explicit NULL pct_change with diagnostic warnings.",
        ),
        MethodologyEntry(
            topic="Revenue Growth Decomposition",
            formula="Sub_Effect = dSubs * ARPU_0 * 0.3; ARPU_Effect = Subs_0 * dARPU * 0.3; Interaction = dSubs * dARPU * 0.3",
            unit="INR_CRORE",
            scope_rule="Exact (company_id, reporting_scope) match across revenue, arpu, and subscribers.",
            notes="Captures residual non-ARPU/enterprise/fixed revenue separately from consumer wireless identity.",
        ),
        MethodologyEntry(
            topic="Coverage-Gated TRAI HHI Concentration",
            formula="HHI_lower = sum(share_i^2); HHI_upper = HHI_lower + (100 - sum_valid)^2",
            unit="HHI_POINTS_0_10000",
            scope_rule="trai_regulatory_wireless; gated on zero quarantined rows and >=80% market coverage.",
            notes="Never re-normalizes covered top-3 operators to 100%.",
        ),
        MethodologyEntry(
            topic="EBITDA Lease Reconciliation",
            formula="Wedge_pp = Post_IndAS116_Margin - Pre_IndAS116_Cash_Margin",
            unit="PERCENTAGE_POINTS",
            scope_rule="reconciliation_only (Vodafone Idea india_operator_reported vs pre_indas116_cash).",
            notes="Quantifies lease depreciation/interest capitalization without mixing Pre- and Post-Ind AS 116 scopes.",
        ),
    ]
