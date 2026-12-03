"""Auditable observation and primary source provenance explorer endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query

from quantour.api.cache import get_ro_cache
from quantour.api.config import ApiSettings, get_settings
from quantour.api.converters import observation_evidence_from_frames, source_provenance_from_df
from quantour.api.dependencies import get_ro_db, validate_supported_industry
from quantour.api.errors import ResourceNotFoundError
from quantour.api.schemas import (
    ObservationEvidenceListResponse,
    ObservationEvidenceModel,
    SourceDetailResponse,
    SourceProvenanceListResponse,
    ValidationStatusLiteral,
)
from quantour.core.database import QuantourDatabase
from quantour.core.sql_queries import (
    execute_readonly_sql,
    query_observation_audit,
    query_source_provenance,
)

router = APIRouter(tags=["Evidence & Provenance"])


def _is_public_mode(settings: ApiSettings) -> bool:
    return settings.deployment_mode == "public" or settings.environment == "production"


def _redact_local_path_if_public(items: list[Any], settings: ApiSettings) -> list[Any]:
    """Strip host filesystem `local_path` values from responses in public/production modes."""
    if not _is_public_mode(settings):
        return items
    for item in items:
        if hasattr(item, "local_path"):
            item.local_path = None
    return items


def _matches_search(item: ObservationEvidenceModel, needle: str) -> bool:
    q = needle.strip().lower()
    haystack = " ".join(
        part
        for part in (
            item.observation_id,
            item.company_id,
            item.company_name,
            item.period_id,
            item.metric_id,
            item.metric_name,
            item.reporting_scope,
            item.scope_group,
            item.source_id,
            item.source_title,
            item.publisher,
            item.evidence_snippet,
            item.raw_value,
            item.review_reason,
        )
        if part
    ).lower()
    return q in haystack


@router.get(
    "/evidence/observations",
    response_model=ObservationEvidenceListResponse,
    summary="Search and filter audited observations with source provenance",
)
def list_observation_evidence(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    company_id: str | None = Query(default=None, description="Optional company filter."),
    period_id: str | None = Query(default=None, description="Optional period filter."),
    metric_id: str | None = Query(default=None, description="Optional metric filter."),
    reporting_scope: str | None = Query(default=None, description="Optional reporting scope filter."),
    scope_group: str | None = Query(default=None, description="Optional scope group filter."),
    validation_status: ValidationStatusLiteral | None = Query(
        default=None, description="Optional validation status filter (valid, quarantined, missing, pending)."
    ),
    source_id: str | None = Query(default=None, description="Optional source document ID filter."),
    extraction_method: str | None = Query(default=None, description="Optional extraction method filter."),
    search: str | None = Query(default=None, description="Case-insensitive text search across snippets, titles, and IDs."),
    limit: int = Query(default=250, ge=1, le=1000, description="Maximum rows to return."),
    offset: int = Query(default=0, ge=0, description="Pagination offset."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ObservationEvidenceListResponse:
    """Return audited observations enriched with `v_source_provenance` metadata."""
    norm_industry = validate_supported_industry(industry_id)
    is_pub = _is_public_mode(settings)

    def _compute() -> ObservationEvidenceListResponse:
        audit_df = query_observation_audit(
            db=db,
            industry_id=norm_industry,
            company_id=company_id,
            period_id=period_id,
            metric_id=metric_id,
            reporting_scope=reporting_scope,
            scope_group=scope_group,
            validation_status=validation_status,
        )
        if not audit_df.empty and source_id is not None:
            audit_df = audit_df[audit_df["source_id"] == source_id]
        if not audit_df.empty and extraction_method is not None:
            audit_df = audit_df[audit_df["extraction_method"] == extraction_method]

        prov_df = query_source_provenance(db=db, industry_id=norm_industry)
        all_items = _redact_local_path_if_public(observation_evidence_from_frames(audit_df, prov_df), settings)

        if search is not None and search.strip():
            all_items = [item for item in all_items if _matches_search(item, search)]

        total = len(all_items)
        sliced = all_items[offset : offset + limit]
        return ObservationEvidenceListResponse(
            industry_id=norm_industry,
            total=total,
            limit=limit,
            offset=offset,
            items=sliced,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="evidence.observations",
        key=(
            norm_industry,
            company_id,
            period_id,
            metric_id,
            reporting_scope,
            scope_group,
            validation_status,
            source_id,
            extraction_method,
            search.strip().lower() if search else None,
            limit,
            offset,
            is_pub,
        ),
        builder=_compute,
    )


@router.get(
    "/evidence/observations/{observation_id}",
    response_model=ObservationEvidenceModel,
    summary="Fetch single observation audit record with full source provenance",
)
def get_observation_evidence(
    observation_id: str = Path(description="Canonical observation ID."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> ObservationEvidenceModel:
    """Return a single audited observation enriched with source metadata."""
    audit_df = execute_readonly_sql(
        "SELECT * FROM v_observation_audit WHERE observation_id = ?",
        [observation_id],
        db=db,
    )
    if audit_df.empty:
        raise ResourceNotFoundError(
            f"Observation '{observation_id}' was not found.",
            code="OBSERVATION_NOT_FOUND",
            details={"observation_id": observation_id},
        )
    sid = str(audit_df["source_id"].iloc[0])
    prov_df = query_source_provenance(db=db, source_id=sid)
    items = _redact_local_path_if_public(observation_evidence_from_frames(audit_df, prov_df), settings)
    return items[0]


@router.get(
    "/evidence/sources",
    response_model=SourceProvenanceListResponse,
    summary="List official filings and regulatory sources with observation counts",
)
def list_sources(
    industry_id: str = Query(default="telecom", description="Supported industry vertical ID."),
    company_id: str | None = Query(default=None, description="Optional company filter."),
    period_id: str | None = Query(default=None, description="Optional period filter."),
    source_type: str | None = Query(default=None, description="Optional source type filter."),
    download_status: str | None = Query(default=None, description="Optional download status filter."),
    source_id: str | None = Query(default=None, description="Optional exact source ID filter."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> SourceProvenanceListResponse:
    """Query `v_source_provenance` read-only with optional metadata filters."""
    norm_industry = validate_supported_industry(industry_id)
    is_pub = _is_public_mode(settings)

    def _compute() -> SourceProvenanceListResponse:
        prov_df = query_source_provenance(
            db=db,
            industry_id=norm_industry,
            company_id=company_id,
            period_id=period_id,
            source_id=source_id,
            source_type=source_type,
            download_status=download_status,
        )
        items = _redact_local_path_if_public(source_provenance_from_df(prov_df), settings)
        return SourceProvenanceListResponse(
            industry_id=norm_industry,
            total=len(items),
            items=items,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="evidence.sources",
        key=(norm_industry, company_id, period_id, source_type, download_status, source_id, is_pub),
        builder=_compute,
    )


@router.get(
    "/evidence/sources/{source_id}",
    response_model=SourceDetailResponse,
    summary="Fetch source metadata and all linked observation records",
)
def get_source_detail(
    source_id: str = Path(description="Canonical source document ID."),
    settings: ApiSettings = Depends(get_settings),
    db: QuantourDatabase = Depends(get_ro_db),
) -> SourceDetailResponse:
    """Return primary source provenance and every audited observation derived from it."""
    is_pub = _is_public_mode(settings)

    def _compute() -> SourceDetailResponse:
        prov_df = query_source_provenance(db=db, source_id=source_id)
        if prov_df.empty:
            raise ResourceNotFoundError(
                f"Source '{source_id}' was not found.",
                code="SOURCE_NOT_FOUND",
                details={"source_id": source_id},
            )
        source_model = _redact_local_path_if_public(source_provenance_from_df(prov_df), settings)[0]
        audit_df = execute_readonly_sql(
            """
            SELECT * FROM v_observation_audit
            WHERE source_id = ?
            ORDER BY company_id, metric_id, reporting_scope, period_id, observation_id
            """,
            [source_id],
            db=db,
        )
        observations = _redact_local_path_if_public(
            observation_evidence_from_frames(audit_df, prov_df), settings
        )
        return SourceDetailResponse(
            source=source_model,
            observation_count=len(observations),
            observations=observations,
        )

    return get_ro_cache().get_or_compute_for_db(
        db,
        namespace="evidence.source_detail",
        key=(source_id, is_pub),
        builder=_compute,
    )
