"""Converters bridging Phase 1-3 dataclasses/DataFrames to Pydantic v2 API models."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

import pandas as pd

from quantour.analytics.schemas import (
    AnalyticsResult,
    AnomalyDetectionResult,
    CAGRResult,
    DiagnosticMessage,
    GrowthObservation,
    HHIResult,
    HistoricalComparisonResult,
    IndexedPoint,
    InsightRecord,
    MovingAveragePoint,
    PeerAggregateResult,
    PeerRankEntry,
    SourceReference,
    TelecomDecompositionResult,
)
from quantour.api.schemas import (
    AnomalyDetectionModel,
    CAGRResultModel,
    CapexIntensityItem,
    CapexIntensityValuesModel,
    ComparableSeriesItem,
    CoverageCellModel,
    DiagnosticMessageModel,
    GrowthObservationModel,
    HHIResultModel,
    HistoricalComparisonModel,
    IndAs116ReconciliationItem,
    IndAs116ValuesModel,
    IndexedPointModel,
    InsightCategoryLiteral,
    InsightItemModel,
    MovingAveragePointModel,
    ObservationEvidenceModel,
    PeerAggregateModel,
    PeerRankEntryModel,
    SourceProvenanceModel,
    SourceReferenceModel,
    SupportingMetricItem,
    TelecomDecompositionModel,
)
from quantour.api.utils import (
    clean_float,
    clean_int,
    clean_iso_date,
    clean_iso_datetime,
    clean_req_str,
    clean_str,
    sanitize_json_value,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import query_observation_audit, query_source_provenance

INSIGHT_CATEGORY_MAP: dict[str, InsightCategoryLiteral] = {
    "RULE_REVENUE_GROWTH_DESPITE_SUBSCRIBER_DECLINE": "growth_divergence",
    "RULE_ARPU_GROWTH_EXCEEDS_SUBSCRIBER_GROWTH": "monetization",
    "RULE_MARGIN_COMPRESSION_DESPITE_REV_GROWTH": "margin_dynamics",
    "RULE_PEER_OUTPERFORMANCE": "peer_leadership",
    "RULE_MARKET_CONCENTRATION_AND_SHARE_SHIFT": "market_structure",
    "RULE_CAPEX_INTENSITY_SURGE": "capital_intensity",
    "RULE_INDAS116_ACCOUNTING_WEDGE": "accounting_reconciliation",
    "BANK_LOAN_EXCEEDS_DEPOSIT_GROWTH": "funding_growth",
    "BANK_NII_GROWTH_WITH_NIM_COMPRESSION": "margin_spread",
    "BANK_ASSET_QUALITY_SHIFT": "asset_quality",
    "BANK_CASA_RATIO_SHIFT": "funding_growth",
    "BANK_NIM_TRAJECTORY": "margin_spread",
    "BANK_PROFITABILITY_AND_EFFICIENCY": "operating_efficiency",
    "BANK_CAPITAL_ADEQUACY_BUFFER": "capital_adequacy",
    "BANK_PEER_POSITION_SHIFT": "peer_leadership",
    "BANK_SECTOR_SCALE_AND_CD_DIVERGENCE": "sector_context",
}


def source_ref_to_model(ref: SourceReference | dict[str, Any]) -> SourceReferenceModel:
    data = ref.to_dict() if isinstance(ref, SourceReference) else sanitize_json_value(ref)
    return SourceReferenceModel.model_validate(data)


def diagnostic_to_model(diag: DiagnosticMessage | dict[str, Any]) -> DiagnosticMessageModel:
    data = diag.to_dict() if isinstance(diag, DiagnosticMessage) else sanitize_json_value(diag)
    return DiagnosticMessageModel.model_validate(data)


def dedup_source_models(items: Iterable[SourceReferenceModel]) -> list[SourceReferenceModel]:
    seen: set[tuple[str, int | None, str | None]] = set()
    out: list[SourceReferenceModel] = []
    for item in items:
        key = (item.source_id, item.page_number, item.evidence_snippet)
        if key not in seen:
            seen.add(key)
            out.append(item)
    out.sort(key=lambda r: (r.source_id, r.page_number is None, r.page_number or 0, r.evidence_snippet or ""))
    return out


def dedup_diagnostic_models(items: Iterable[DiagnosticMessageModel]) -> list[DiagnosticMessageModel]:
    seen: set[tuple[str, str, str]] = set()
    out: list[DiagnosticMessageModel] = []
    for item in items:
        key = (item.code, item.severity, item.message)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def dedup_strings(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(s for s in items if s))


def growth_to_model(obj: GrowthObservation | dict[str, Any]) -> GrowthObservationModel:
    data = obj.to_dict() if isinstance(obj, GrowthObservation) else sanitize_json_value(obj)
    return GrowthObservationModel.model_validate(data)


def cagr_to_model(obj: CAGRResult | dict[str, Any]) -> CAGRResultModel:
    data = obj.to_dict() if isinstance(obj, CAGRResult) else sanitize_json_value(obj)
    return CAGRResultModel.model_validate(data)


def ma_to_model(obj: MovingAveragePoint | dict[str, Any]) -> MovingAveragePointModel:
    data = obj.to_dict() if isinstance(obj, MovingAveragePoint) else sanitize_json_value(obj)
    return MovingAveragePointModel.model_validate(data)


def indexed_to_model(obj: IndexedPoint | dict[str, Any]) -> IndexedPointModel:
    data = obj.to_dict() if isinstance(obj, IndexedPoint) else sanitize_json_value(obj)
    return IndexedPointModel.model_validate(data)


def anomaly_to_model(obj: AnomalyDetectionResult | dict[str, Any]) -> AnomalyDetectionModel:
    data = obj.to_dict() if isinstance(obj, AnomalyDetectionResult) else sanitize_json_value(obj)
    return AnomalyDetectionModel.model_validate(data)


def peer_rank_to_model(obj: PeerRankEntry | dict[str, Any]) -> PeerRankEntryModel:
    data = obj.to_dict() if isinstance(obj, PeerRankEntry) else sanitize_json_value(obj)
    return PeerRankEntryModel.model_validate(data)


def peer_agg_to_model(obj: PeerAggregateResult | dict[str, Any]) -> PeerAggregateModel:
    data = obj.to_dict() if isinstance(obj, PeerAggregateResult) else sanitize_json_value(obj)
    return PeerAggregateModel.model_validate(data)


def comparison_to_model(obj: HistoricalComparisonResult | dict[str, Any]) -> HistoricalComparisonModel:
    data = obj.to_dict() if isinstance(obj, HistoricalComparisonResult) else sanitize_json_value(obj)
    return HistoricalComparisonModel.model_validate(data)


def hhi_to_model(obj: HHIResult | dict[str, Any]) -> HHIResultModel:
    data = obj.to_dict() if isinstance(obj, HHIResult) else sanitize_json_value(obj)
    return HHIResultModel.model_validate(data)


def decomposition_to_model(
    obj: TelecomDecompositionResult | dict[str, Any],
) -> TelecomDecompositionModel:
    data = obj.to_dict() if isinstance(obj, TelecomDecompositionResult) else sanitize_json_value(obj)
    return TelecomDecompositionModel.model_validate(data)


def capex_result_to_model(res: AnalyticsResult) -> CapexIntensityItem:
    data = res.to_dict()
    val = data.get("value")
    typed_val = CapexIntensityValuesModel.model_validate(val) if isinstance(val, dict) else None
    data["value"] = typed_val
    return CapexIntensityItem.model_validate(data)


def indas116_result_to_model(res: AnalyticsResult) -> IndAs116ReconciliationItem:
    data = res.to_dict()
    val = data.get("value")
    typed_val = IndAs116ValuesModel.model_validate(val) if isinstance(val, dict) else None
    data["value"] = typed_val
    return IndAs116ReconciliationItem.model_validate(data)


def insight_to_model(ins: InsightRecord) -> InsightItemModel:
    data = ins.to_dict()
    category: InsightCategoryLiteral = INSIGHT_CATEGORY_MAP.get(ins.rule_id, "peer_leadership")
    supporting = [SupportingMetricItem.model_validate(item) for item in data.get("supporting_metrics", [])]
    return InsightItemModel(
        insight_id=data["insight_id"],
        rule_id=data["rule_id"],
        category=category,
        headline=data["headline"],
        business_observation=data["business_observation"],
        company_id=data["company_id"],
        reporting_scope=data["reporting_scope"],
        scope_group=data["scope_group"],
        period_range=data["period_range"],
        supporting_metrics=supporting,
        calculation_methodology=data["calculation_methodology"],
        formula=data["formula"],
        sources=[SourceReferenceModel.model_validate(s) for s in data.get("sources", [])],
        limitations=list(data.get("limitations", [])),
        non_causal_note=data["non_causal_note"],
    )


def comparable_series_from_df(df: pd.DataFrame) -> list[ComparableSeriesItem]:
    if df is None or df.empty:
        return []
    items: list[ComparableSeriesItem] = []
    for _, row in df.iterrows():
        items.append(
            ComparableSeriesItem(
                industry_id=clean_req_str(row.get("industry_id")),
                scope_group=clean_req_str(row.get("scope_group")),
                reporting_scope=clean_req_str(row.get("reporting_scope")),
                company_id=clean_req_str(row.get("company_id")),
                company_name=clean_req_str(row.get("company_name")),
                metric_id=clean_req_str(row.get("metric_id")),
                metric_name=clean_req_str(row.get("metric_name")),
                canonical_unit=clean_req_str(row.get("canonical_unit")),
                default_currency=clean_req_str(row.get("default_currency")),
                aggregation_method=clean_req_str(row.get("aggregation_method")),
                valid_periods_count=clean_int(row.get("valid_periods_count")) or 0,
                min_period_id=clean_req_str(row.get("min_period_id")),
                max_period_id=clean_req_str(row.get("max_period_id")),
                min_period_start_date=clean_iso_date(row.get("min_period_start_date")),
                max_period_end_date=clean_iso_date(row.get("max_period_end_date")),
                peer_group_company_count=clean_int(row.get("peer_group_company_count")) or 0,
                is_peer_comparable=bool(row.get("is_peer_comparable")),
            )
        )
    return items


def coverage_cells_from_df(df: pd.DataFrame) -> list[CoverageCellModel]:
    if df is None or df.empty:
        return []
    items: list[CoverageCellModel] = []
    for _, row in df.iterrows():
        items.append(
            CoverageCellModel(
                industry_id=clean_req_str(row.get("industry_id")),
                company_id=clean_req_str(row.get("company_id")),
                company_name=clean_req_str(row.get("company_name")),
                reporting_scope=clean_req_str(row.get("reporting_scope")),
                scope_group=clean_req_str(row.get("scope_group")),
                period_id=clean_req_str(row.get("period_id")),
                fiscal_period_code=clean_req_str(row.get("fiscal_period_code")),
                fiscal_year=clean_req_str(row.get("fiscal_year")),
                period_start_date=clean_iso_date(row.get("period_start_date")),
                period_end_date=clean_iso_date(row.get("period_end_date")),
                period_seq=clean_int(row.get("period_seq")) or 0,
                metric_id=clean_req_str(row.get("metric_id")),
                metric_name=clean_req_str(row.get("metric_name")),
                metric_category=clean_req_str(row.get("metric_category")),
                canonical_unit=clean_req_str(row.get("canonical_unit")),
                aggregation_method=clean_req_str(row.get("aggregation_method")),
                is_series_observed=bool(row.get("is_series_observed")),
                observation_count=clean_int(row.get("observation_count")) or 0,
                valid_count=clean_int(row.get("valid_count")) or 0,
                quarantined_count=clean_int(row.get("quarantined_count")) or 0,
                missing_na_count=clean_int(row.get("missing_na_count")) or 0,
                missing_unknown_count=clean_int(row.get("missing_unknown_count")) or 0,
                null_reason_type=clean_str(row.get("null_reason_type")),
                review_reasons=clean_str(row.get("review_reasons")),
                coverage_status=clean_req_str(row.get("coverage_status")),
            )
        )
    return items


def source_provenance_from_df(df: pd.DataFrame) -> list[SourceProvenanceModel]:
    if df is None or df.empty:
        return []
    items: list[SourceProvenanceModel] = []
    for _, row in df.iterrows():
        items.append(
            SourceProvenanceModel(
                source_id=clean_req_str(row.get("source_id")),
                industry_id=clean_req_str(row.get("industry_id")),
                industry_name=clean_req_str(row.get("industry_name")),
                company_id=clean_str(row.get("company_id")),
                entity_name=clean_req_str(row.get("entity_name")),
                period_id=clean_req_str(row.get("period_id")),
                fiscal_period_code=clean_req_str(row.get("fiscal_period_code")),
                fiscal_year=clean_req_str(row.get("fiscal_year")),
                period_end_date=clean_iso_date(row.get("period_end_date")),
                source_type=clean_req_str(row.get("source_type")),
                publisher=clean_req_str(row.get("publisher")),
                title=clean_req_str(row.get("title")),
                publication_date=clean_iso_date(row.get("publication_date")),
                expected_status=clean_req_str(row.get("expected_status")),
                download_status=clean_req_str(row.get("download_status")),
                http_status=clean_int(row.get("http_status")),
                local_path=clean_str(row.get("local_path")),
                sha256_checksum=clean_str(row.get("sha256_checksum")),
                file_size_bytes=clean_int(row.get("file_size_bytes")),
                page_count=clean_int(row.get("page_count")),
                downloaded_at=clean_iso_datetime(row.get("downloaded_at")),
                document_url=clean_str(row.get("document_url")),
                landing_page_url=clean_req_str(row.get("landing_page_url")),
                notes=clean_str(row.get("notes")),
                total_observations=clean_int(row.get("total_observations")) or 0,
                valid_count=clean_int(row.get("valid_count")) or 0,
                quarantined_count=clean_int(row.get("quarantined_count")) or 0,
                missing_count=clean_int(row.get("missing_count")) or 0,
            )
        )
    return items


def observation_evidence_from_frames(
    audit_df: pd.DataFrame,
    prov_df: pd.DataFrame | None = None,
) -> list[ObservationEvidenceModel]:
    """Build `ObservationEvidenceModel` list enriching `v_observation_audit` with `v_source_provenance`."""
    if audit_df is None or audit_df.empty:
        return []

    prov_lookup: dict[str, dict[str, Any]] = {}
    if prov_df is not None and not prov_df.empty:
        for _, prow in prov_df.iterrows():
            sid = clean_req_str(prow.get("source_id"))
            if sid:
                prov_lookup[sid] = prow.to_dict()

    items: list[ObservationEvidenceModel] = []
    for _, row in audit_df.iterrows():
        sid = clean_req_str(row.get("source_id"))
        pinfo = prov_lookup.get(sid, {})
        items.append(
            ObservationEvidenceModel(
                observation_id=clean_req_str(row.get("observation_id")),
                industry_id=clean_req_str(row.get("industry_id")),
                company_id=clean_req_str(row.get("company_id")),
                company_name=clean_req_str(row.get("company_name")),
                period_id=clean_req_str(row.get("period_id")),
                fiscal_period_code=clean_req_str(row.get("fiscal_period_code")),
                period_end_date=clean_iso_date(row.get("period_end_date")),
                metric_id=clean_req_str(row.get("metric_id")),
                metric_name=clean_req_str(row.get("metric_name")),
                canonical_value=clean_float(row.get("canonical_value")),
                canonical_unit=clean_req_str(row.get("canonical_unit")),
                raw_value=clean_str(row.get("raw_value")),
                raw_unit=clean_str(row.get("raw_unit")),
                transformation_factor=clean_float(row.get("transformation_factor")),
                transformation_note=clean_str(row.get("transformation_note")),
                null_reason_type=clean_str(row.get("null_reason_type")),
                reporting_scope=clean_req_str(row.get("reporting_scope")),
                scope_group=clean_req_str(row.get("scope_group")),
                accounting_standard=clean_req_str(row.get("accounting_standard")),
                extraction_method=clean_req_str(row.get("extraction_method")),
                confidence_score=clean_float(row.get("confidence_score")),
                review_status=clean_req_str(row.get("review_status")),
                validation_status=clean_req_str(row.get("validation_status")),
                review_reason=clean_str(row.get("review_reason")),
                source_id=sid,
                source_type=clean_req_str(row.get("source_type")),
                source_title=clean_req_str(row.get("source_title")),
                publisher=clean_str(pinfo.get("publisher") or row.get("publisher")),
                publication_date=clean_iso_date(pinfo.get("publication_date") or row.get("publication_date")),
                document_url=clean_str(row.get("document_url") or pinfo.get("document_url")),
                landing_page_url=clean_str(pinfo.get("landing_page_url") or row.get("landing_page_url")),
                sha256_checksum=clean_str(pinfo.get("sha256_checksum") or row.get("sha256_checksum")),
                local_path=clean_str(pinfo.get("local_path")),
                download_status=clean_str(pinfo.get("download_status")),
                source_page_number=clean_int(row.get("source_page_number")),
                evidence_snippet=clean_str(row.get("evidence_snippet")),
                ingested_at=clean_iso_datetime(row.get("ingested_at")),
            )
        )
    return items


def collect_unavailable_peer_diagnostics(
    db: QuantourDatabase,
    *,
    industry_id: str,
    metric_id: str,
    period_id: str | Sequence[str] | None = None,
    scope_group: str | None = None,
    reporting_scope: str | None = None,
    company_ids: Sequence[str] | None = None,
    ranked_companies: set[str] | None = None,
) -> tuple[list[DiagnosticMessageModel], list[SourceReferenceModel]]:
    """Inspect `v_observation_audit` to emit structured diagnostics for unavailable or quarantined peers."""
    audit_df = query_observation_audit(
        db=db,
        industry_id=industry_id,
        metric_id=metric_id,
        period_id=period_id,
        scope_group=scope_group,
        reporting_scope=reporting_scope,
        company_id=company_ids,
    )
    diags: list[DiagnosticMessageModel] = []
    sources: list[SourceReferenceModel] = []

    if not audit_df.empty:
        prov_df = query_source_provenance(db=db, industry_id=industry_id)
        prov_map = (
            prov_df.drop_duplicates(subset=["source_id"]).set_index("source_id").to_dict(orient="index")
            if not prov_df.empty
            else {}
        )
        non_valid = audit_df[audit_df["validation_status"] != "valid"]
        for _, row in non_valid.iterrows():
            comp = clean_req_str(row.get("company_id"))
            r_scope = clean_req_str(row.get("reporting_scope"))
            pid = clean_req_str(row.get("period_id"))
            val_status = clean_req_str(row.get("validation_status"))
            null_type = clean_str(row.get("null_reason_type")) or val_status
            reason = clean_str(row.get("review_reason")) or "Observation unavailable for requested slice."

            if null_type == "not_applicable":
                code = "INCOMPATIBLE_SCOPE"
                severity = "INFO"
                msg = f"{comp}.{r_scope} {metric_id} is not_applicable in {pid}: {reason}"
            elif val_status == "quarantined":
                code = "QUARANTINED_DATA_EXCLUDED"
                severity = "WARNING"
                msg = f"{comp}.{r_scope} {metric_id} quarantined in {pid}: {reason}"
            else:
                code = "MISSING_PERIOD"
                severity = "INFO"
                msg = f"{comp}.{r_scope} {metric_id} unavailable ({null_type}) in {pid}: {reason}"

            diags.append(
                DiagnosticMessageModel(
                    code=code,
                    severity=severity,
                    message=msg,
                    details={
                        "company_id": comp,
                        "reporting_scope": r_scope,
                        "period_id": pid,
                        "validation_status": val_status,
                        "null_reason_type": null_type,
                    },
                )
            )

            sid = clean_str(row.get("source_id"))
            if sid:
                pmeta = prov_map.get(sid, {})
                sources.append(
                    SourceReferenceModel(
                        source_id=sid,
                        title=clean_req_str(row.get("source_title")),
                        publisher=clean_req_str(pmeta.get("publisher")),
                        publication_date=clean_iso_date(pmeta.get("publication_date")),
                        page_number=clean_int(row.get("source_page_number")),
                        document_url=clean_str(row.get("document_url")),
                        landing_page_url=clean_str(pmeta.get("landing_page_url")),
                        sha256_checksum=clean_str(pmeta.get("sha256_checksum")),
                        evidence_snippet=clean_str(row.get("evidence_snippet")),
                    )
                )

    if (
        industry_id == "telecom"
        and metric_id == "arpu"
        and scope_group == "india_operator_reported"
        and (company_ids is None or "jio" in company_ids)
        and (ranked_companies is None or "jio" not in ranked_companies)
    ):
        diags.append(
            DiagnosticMessageModel(
                code="INCOMPATIBLE_SCOPE",
                severity="INFO",
                message=(
                    "Reliance Jio does not disclose ARPU in rjil_standalone (india_operator_reported); "
                    "Jio ARPU is reported under digital_services_jpl (jpl_digital_consolidated)."
                ),
                details={"company_id": "jio", "available_scope_group": "jpl_digital_consolidated"},
            )
        )
    if (
        industry_id == "banking"
        and metric_id == "roa"
        and scope_group == "banking_standalone"
        and (company_ids is None or "hdfc" in company_ids)
        and (ranked_companies is None or "hdfc" not in ranked_companies)
    ):
        diags.append(
            DiagnosticMessageModel(
                code="INCOMPATIBLE_SCOPE",
                severity="INFO",
                message=(
                    "HDFC Bank's covered filings report quarterly ROA. Annualised peer rankings exclude HDFC "
                    "because its quarterly figure uses a different reporting basis."
                ),
                details={
                    "company_id": "hdfc",
                    "available_scope_group": "hdfc_non_annualised_roa",
                    "quarterly_metric_id": "quarterly_roa",
                },
            )
        )

    return dedup_diagnostic_models(diags), dedup_source_models(sources)
