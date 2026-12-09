"""Pydantic v2 API response and request contracts for Corporate Intelligence (Part 2)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from quantour.api.schemas import ApiBaseModel
from quantour.corporate.models import (
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    CorporateDocumentRecord,
    CorporateEventRecord,
    EarningsCalendarEventRecord,
    EarningsReleaseRecord,
    ProviderHealthStatus,
)


class CorporateEntitiesResponse(ApiBaseModel):
    total: int
    items: list[dict[str, Any]]


class CorporateAnnouncementsResponse(ApiBaseModel):
    total: int
    limit: int
    offset: int
    items: list[CorporateAnnouncementRecord]


class CorporateEventsResponse(ApiBaseModel):
    total: int
    limit: int
    offset: int
    items: list[CorporateEventRecord]


class CorporateEventDetailResponse(ApiBaseModel):
    event: CorporateEventRecord
    sources: list[CorporateAnnouncementRecord]
    documents: list[CorporateDocumentRecord]
    market_reaction: dict[str, Any] | None = None


class CorporateCalendarResponse(ApiBaseModel):
    total: int
    upcoming_count: int
    confirmed_count: int
    tentative_count: int
    methodology_note: str
    items: list[dict[str, Any]]


class CorporateEarningsReleasesResponse(ApiBaseModel):
    total: int
    items: list[EarningsReleaseRecord]


class CorporateActionsResponse(ApiBaseModel):
    total: int
    items: list[CorporateActionRecord]


class CorporateDocumentsResponse(ApiBaseModel):
    total: int
    items: list[CorporateDocumentRecord]


class CorporateDocumentSearchResponse(ApiBaseModel):
    query: str
    entity_id: str | None = None
    citation_count: int
    citations: list[dict[str, Any]] = Field(default_factory=list)


class CorporateProvidersStatusResponse(ApiBaseModel):
    providers: list[ProviderHealthStatus]
    coverage: dict[str, Any]


class CorporateSyncRequest(ApiBaseModel):
    entity_id: str
    providers: list[str] | None = None
    lookback_days: int = Field(default=90, ge=1, le=3650)
    include_annual_reports: bool = True


class CorporateBackfillRequest(ApiBaseModel):
    entity_ids: list[str] | None = None
    providers: list[str] | None = None
    lookback_months: int = Field(default=24, ge=1, le=120)
    annual_report_years: int = Field(default=5, ge=1, le=20)


class CorporateBseImportRequest(ApiBaseModel):
    kind: str = Field(default="announcements", pattern="^(announcements|actions)$")
    default_entity_id: str | None = None
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class CorporateProcessDocsRequest(ApiBaseModel):
    entity_id: str | None = None
    document_types: list[str] | None = None
    limit: int = Field(default=10, ge=1, le=100)
    download_missing: bool = True
    rebuild_rag: bool = True
